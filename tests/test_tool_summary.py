import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME, reply_tool
from astrbot_plugin_tavern.clean import visible
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Preset, Turn, dumps


def make(**config):
    return Turn(config, "sample", {"name": "雨"}, [], "cid", None)


def user(s):
    return dict(role="user", content=s)


def assistant(s):
    return dict(role="assistant", content=s)


def tools():
    return [
        dict(
            role="assistant",
            tool_calls=[
                dict(id=str(i), function=dict(name=n, arguments="{}"))
                for i, n in enumerate(["search", "recall"])
            ],
        ),
        dict(role="tool", tool_call_id="0", content="原始返回" * 90),
        dict(role="tool", tool_call_id="1", content="[]"),
    ]


def final(**fields):
    body = fields.pop("text", "见面吧")
    parts = [f"<game>{body}</game>"]
    summary = fields.pop("summary", "")
    comment = fields.pop("comment", "")
    if summary:
        parts.append(f"<summary>{summary}</summary>")
    if comment or summary:
        parts.append(f"<comment>{comment or '已收到'}</comment>")
    ts = fields.pop("tool_summary", "")
    if ts:
        parts.append(f"<tool_summary>{ts}</tool_summary>")
    mn = fields.pop("media_notes", None)
    if mn:
        items = []
        for item in mn:
            mid = item.get("id", "")
            inner = []
            if item.get("recognition"):
                inner.append(f"<recognition>{item['recognition']}</recognition>")
            if item.get("description"):
                inner.append(f"<description>{item['description']}</description>")
            if item.get("impression"):
                inner.append(f"<impression>{item['impression']}</impression>")
            items.append(f'<media id="{mid}">{"".join(inner)}</media>')
        parts.append(f"<media_notes>{''.join(items)}</media_notes>")
    return LLMResponse(
        "tool",
        tools_call_name=[NAME],
        tools_call_args=[{"game_content": "".join(parts), **fields}],
        tools_call_ids=["abc"],
        tools_call_extra_content={"abc": {"google": {"thought_signature": "c2ln"}}},
    )


class ToolSummaryTests(unittest.TestCase):
    def setUp(self):
        self.b = Bridge()
        self.addCleanup(self.b.close)
        self.p = self.b.preset

    def capable(self, **config):
        t = make(**config)
        t.media_notes = SimpleNamespace(
            structured=True, enable_media_notes=lambda: True, rows=[], enabled=True
        )
        return t

    def test_attachment_schema_and_mixed_ledger_replay(self):
        t = self.capable()
        wire = self.p.project(t, [user("看一下")], True)
        schema = reply_tool(t).parameters
        self.assertEqual(schema["required"], ["think_nya", "game_content"])
        self.assertIn("media_notes", schema["properties"]["game_content"]["description"])
        self.assertNotIn("最后写工具摘要时记得按号", dumps(wire))
        t.media_notes.rows.append({"number": 1})
        self.assertEqual(reply_tool(t).parameters, schema)
        item = {
            "id": "媒体1",
            "recognition": "星港",
            "description": "一艘船",
            "impression": "好美",
        }
        self.b.complete(t, final(media_notes=[item], tool_summary=""))
        self.assertEqual(t.pending[1]["media_notes"], [item])
        self.assertEqual(t.pending[1]["tool_summary"], "")
        self.assertNotIn("好美", t.media_notes.rows[0]["observation"])
        history = [user("看一下"), assistant("见面吧"), user("再看一次")]
        legacy = "【媒体1】旧版海面【/媒体1】"
        old = make(prompt_backend="SillyTavern")
        old.media_notes = SimpleNamespace(rows=[{"number": 1}])
        self.p.project(old, history, True)
        self.b.complete(
            old,
            LLMResponse(
                "tool",
                tools_call_name=["say"],
                tools_call_args=[{"text": "见面吧", "tool_summary": legacy}],
                tools_call_ids=["old"],
            ),
        )
        history.extend([assistant("见面吧"), user("后来呢")])
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "db")
            for turn in (t, old):
                db.save(turn.scope, *turn.pending)
            for nxt in (
                self.capable(),
                make(),
                self.capable(tool_budget=1),
                self.capable(b_edits=dumps({"media_guide": {"enabled": False}})),
            ):
                nxt.records = db.read(t.scope)
                before = dumps(nxt.records)
                replay = dumps(Preset().project(nxt, history, True))
                self.assertEqual(before, dumps(nxt.records))
                if nxt.config.get("tool_budget"):
                    self.assertNotIn("星港", replay)
                    self.assertNotIn(legacy, replay)
                    continue
                self.assertEqual(replay.count("星港"), 1)
                self.assertEqual(replay.count(legacy), 1)
                self.assertEqual(
                    replay.count("好美"), int(not nxt.config.get("b_edits"))
                )
                if not nxt.media_notes:
                    self.assertIn("【媒体1】辨认", replay)

    def test_only_final_registered_attachments_are_accepted(self):
        t = self.capable()
        self.p.project(t, [user("你好")], True)
        item = {"id": "媒体1", "description": "无关"}
        self.b.complete(t, final(media_notes=[item]))
        self.assertNotIn("media_notes", t.pending[1])
        t.media_notes.rows.append({"number": 1})
        answer = final(media_notes=[item])
        answer.tools_call_name.append(NAME)
        answer.tools_call_ids.append("last")
        answer.tools_call_args.append(
            {
                "game_content": (
                    "<game>再见</game>"
                    '<media_notes><media id="媒体1"><description>密码=private</description></media></media_notes>'
                ),
            }
        )
        self.b.complete(t, answer)
        self.assertNotIn("media_notes", t.pending[1])
        self.assertNotIn("无关", answer.completion_text)
        self.assertEqual(visible("<media_notes>私有</media_notes>正文")[0], "正文")
        self.assertEqual(visible('{"media_notes":[{"description":"隐藏"}]}')[0], "")

    def test_whole_turn_replay_and_budget(self):
        t = make(summaries="必填")
        first = self.p.project(t, [user("哪里")], True)
        declaration = reply_tool(t).parameters
        history = [user("哪里"), *tools()]
        before = dumps(history)
        out = self.p.project(t, history, True)
        self.assertEqual(out[-3:], tools())
        self.assertEqual(out[:-3], first)
        self.assertEqual(declaration, reply_tool(t).parameters)
        self.assertNotIn("tool_summary_request", dumps(out))
        self.assertEqual(t.tool_names, ["search", "recall"])
        self.assertEqual(reply_tool(t).parameters["required"], ["think_nya", "game_content"])
        brief = "查询活动场地，" + "首选室内。" * 60 + "记忆查询无匹配。"
        r = final(summary="约好见面", tool_summary=brief)
        self.b.complete(t, r)
        self.assertEqual(r.completion_text, "见面吧")
        self.assertEqual(t.pending[1]["tool_summary"], brief)
        self.assertEqual(t.pending[1]["summary"], "约好见面")
        self.assertNotIn(brief, dumps(t.steps))
        self.assertEqual(before, dumps(history))
        history += [assistant("见面吧"), user("带什么")]
        nxt = make()
        replay = self.p.project(nxt, history, True)
        self.assertEqual(nxt.stats["replayed"], 1)
        self.assertEqual(dumps(replay).count(brief), 1)
        self.assertNotIn("原始返回", dumps(replay))
        self.assertEqual(reply_tool(nxt).parameters["required"], ["think_nya", "game_content"])
        self.assertEqual(nxt.tool_names, [])
        nxt.config["tool_budget"] = 1
        capped = self.p.project(nxt, history, True)
        self.assertEqual(nxt.stats["replayed"], 0)
        self.assertEqual(nxt.stats["omitted_tools"], 1)
        self.assertNotIn(brief, dumps(capped))
        self.assertIn("见面吧", dumps(capped))
        self.assertNotIn("原始返回", dumps(capped))
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "db")
            db.save(t.scope, *t.pending)
            nxt = make(tool_budget=0)
            nxt.records = db.read(t.scope)
            restored = Preset().project(nxt, [history[0], *history[-2:]], True)
            replayed_call = next(
                m["tool_calls"][0]
                for m in restored
                if m.get("tool_calls")
                and m["tool_calls"][0]["function"]["name"] == NAME
            )
            self.assertEqual(
                json.loads(replayed_call["function"]["arguments"])["tool_summary"],
                brief,
            )
            self.assertEqual(nxt.stats["tool_summaries"], 1)
            changed = Preset().project(nxt, [user("改动"), *history[-2:]], True)
            self.assertNotIn(brief, dumps(changed))

    def test_only_append_tool_results(self):
        for structured in (True, False):
            t = make(structured=structured)
            history = [user("找场地")]
            previous = self.p.project(t, history, True)
            for i in range(2):
                batch = tools()
                for call, result in zip(batch[0]["tool_calls"], batch[1:]):
                    call["id"] = result["tool_call_id"] = f"{i}-{call['id']}"
                history.extend(batch)
                current = self.p.project(t, history, True)
                self.assertEqual(current, previous + batch)
                previous = current

    def test_unmarked_tool_text_never_replayed(self):
        t = make(force_reply=True)
        history = [user("查场地")]
        live = self.p.project(t, history, True)
        batch = tools()
        batch[0]["content"] = [
            {"type": "think", "think": "隐藏推理"},
            {"type": "text", "text": "我先查查。<think>隐藏"},
            {"type": "text", "text": "过程</think>"},
            {"type": "text", "text": "临时资料", "_no_save": True},
        ]
        batch[0]["tool_calls"][0]["function"]["arguments"] = '{"text":"工具参数"}'
        more = tools()
        more[0]["content"] = "再看下时间。<comment>后台留言</comment>"
        history.extend(batch + more)
        projected = self.p.project(t, history, True)
        self.assertEqual(projected[: len(live)], live)
        self.assertNotIn("我先查查", dumps(projected))
        self.assertNotIn("再看下时间", dumps(projected))
        self.b.complete(t, final(summary="约定", tool_summary="查过时间和场地"))
        history.extend([assistant("见面吧"), user("明天呢")])
        original = dumps(history)
        for structured in (True, False):
            for budget in (0, 1):
                nxt = make(
                    structured=structured, tool_budget=budget, history_clean="深度"
                )
                replay = self.p.project(nxt, history, True)
                if structured:
                    replayed_call = next(
                        m["tool_calls"][0]
                        for m in replay
                        if m.get("tool_calls")
                        and m["tool_calls"][0]["function"]["name"] == NAME
                    )
                    reply = json.loads(replayed_call["function"]["arguments"])
                    self.assertEqual(reply["game_content"], "<game>见面吧</game>")
                else:
                    reply = json.loads(replay[2]["content"])["soliumbra_reply"]
                    self.assertEqual(reply["game_content"], "<game>见面吧</game>")
                self.assertEqual("tool_summary" in reply, budget == 0)
                self.assertEqual(nxt.stats["matched"], 1)
                wire = dumps(replay)
                self.assertNotIn("我先查查。", wire)
                self.assertNotIn("再看下时间。", wire)
                for s in (
                    "隐藏推理",
                    "隐藏过程",
                    "临时资料",
                    "后台留言",
                    "工具参数",
                    "原始返回",
                ):
                    self.assertNotIn(s, wire)
                self.assertEqual(dumps(history), original)
                self.assertEqual(replay, self.p.project(nxt, history, True))

    def test_tool_speech_without_final_and_history_limit(self):
        history = [user("查一下"), *tools(), user("之后呢")]
        history[1]["content"] = "我去确认一下。"
        replay = self.p.project(make(), history, True)
        self.assertNotIn("我去确认一下。", dumps(replay))
        self.assertNotIn("原始返回", dumps(replay))
        history[1]["content"] *= 100
        self.assertNotIn(
            "我去确认", dumps(self.p.project(make(history_budget=40), history, True))
        )
        history[1]["_no_save"] = True
        self.assertNotIn("我去确认", dumps(self.p.project(make(), history, True)))

    def test_silent_tool_does_not_invent_a_message(self):
        batch = tools()
        batch[0]["content"] = [{"type": "think", "think": "保密"}]
        history = [user("问题"), *batch, assistant("结论"), user("继续")]
        out = self.p.project(make(), history, True)
        replayed_call = next(
            m["tool_calls"][0]
            for m in out
            if m.get("tool_calls")
            and m["tool_calls"][0]["function"]["name"] == NAME
        )
        reply = json.loads(replayed_call["function"]["arguments"])
        self.assertEqual(reply, {"game_content": "<game>结论</game>"})
        self.assertNotIn("保密", dumps(out))

    def test_steer_and_legacy(self):
        marker = "<system_reminder>This is a steer for the current turn. If needed, adjust.</system_reminder>"
        steer = user(
            [dict(type="text", text="再查一次"), dict(type="text", text=marker)]
        )
        t = make(history_budget=1, summaries="关闭")
        t.qq = {"mentions": ["78"]}
        msgs = [user("搜一下"), *tools(), steer, *tools()]
        out = self.p.project(t, msgs, True)
        self.assertIn("mentions", json.loads(out[-8]["content"]))
        follow = json.loads(out[-4]["content"][0]["text"])["messages"][0]
        self.assertNotIn("mentions", follow)
        self.assertNotIn("sender", follow)
        self.assertEqual(t.tool_names, ["search", "recall"] * 2)
        self.assertEqual(dumps(out).count("原始返回"), 180)
        self.assertEqual(
            reply_tool(t).parameters["required"],
            ["think_nya", "game_content"],
        )
        self.b.complete(t, final())
        self.assertEqual(t.steps[-1]["tool_summary_chars"], 0)
        self.assertEqual(t.pending[1]["tool_summary"], "")
        later = self.p.project(
            make(), [*msgs, assistant("见面吧"), user("下一题")], True
        )
        self.assertNotIn("原始返回", dumps(later))
        later_init = next(
            json.loads(m["content"])
            for m in later
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertIn("mentions", later_init["messages"][0])
        self.assertNotIn("tool_history", dumps(later))

    def test_b_media_reaction_follows_budget_but_not_the_native_index(self):
        # Legacy say bracket-tag format compatibility
        t = make(prompt_backend="SillyTavern")
        t.media_notes = SimpleNamespace(enabled=True, rows=[{"number": 1}])
        self.p.project(t, [user("听一下")], True)
        t.stats["media_guide"] = True
        fact = "【媒体1】雨停了。【/媒体1】"
        reaction = "【媒体1感受】突然安静下来很舒服。【/媒体1感受】"
        r = LLMResponse(
            "tool",
            tools_call_name=["say"],
            tools_call_args=[{"text": "见面吧" + reaction, "tool_summary": fact + reaction}],
            tools_call_ids=["m1"],
        )
        self.b.complete(t, r)
        self.assertEqual(r.completion_text, "见面吧")
        self.assertEqual(t.media_summary, fact)
        self.assertEqual(t.pending[1]["tool_summary"], fact + reaction)
        history = [user("听一下"), assistant("见面吧"), user("还记得吗")]
        for enabled, budget in (
            (True, 0),
            (False, 0),
            (True, 1),
        ):
            edits = {"media_guide": {"enabled": enabled}}
            nxt = make(b_edits=dumps(edits), tool_budget=budget)
            replay = dumps(self.p.project(nxt, history, True))
            self.assertEqual(replay.count(fact), int(not budget))
            self.assertEqual(replay.count(reaction), int(enabled and not budget))
        self.assertEqual(t.pending[1]["tool_summary"], fact + reaction)

    def test_direct_media_uses_same_summary_without_a_tool_call(self):
        # Legacy say bracket-tag format compatibility
        t = make(prompt_backend="SillyTavern")
        t.media_notes = SimpleNamespace(rows=[{"number": 1}])
        self.p.project(t, [user("看一下")], True)
        self.assertFalse(t.tool_names)
        brief = "【媒体1】窗外在下雨。【/媒体1】"
        r = LLMResponse(
            "tool",
            tools_call_name=["say"],
            tools_call_args=[{"text": "下雨了。" + brief, "tool_summary": brief}],
            tools_call_ids=["m2"],
        )
        self.b.complete(t, r)
        self.assertEqual(r.completion_text, "下雨了")
        self.assertEqual(t.pending[1]["tool_summary"], brief)
        self.assertEqual(t.media_summary, brief)
        self.assertNotIn(brief, dumps(t.steps))

    def test_media_plain_reply(self):
        t = make(structured=False)
        marker = "[nm:" + "1" * 32 + "] video"
        messages = self.p.project(
            t,
            [user("看一下"), *tools(), dict(role="tool", name="watch", content=marker)],
            True,
        )
        self.assertFalse(t.structured)
        self.assertIn("<tool_summary>", messages[0]["content"])
        r = LLMResponse(
            "assistant",
            completion_text="看到了。<think><tool_summary>不保存</tool_summary></think>\n<tool_summary>搜索后读取了短片，记忆查询无结果。</tool_summary>\n[[NM_a1]]媒体记录",
        )
        self.b.complete(t, r)
        self.assertEqual(r.completion_text, "看到了。")
        self.assertEqual(
            t.pending[1]["tool_summary"], "搜索后读取了短片，记忆查询无结果。"
        )

    def test_summary_is_private(self):
        self.assertEqual(visible("回复<tool_summary>摘要</tool_summary>"), ("回复", ""))
        self.assertEqual(visible('{"tool_summary":"摘要"}'), ("", ""))
        t = make()
        self.p.project(t, [user("早")], True)
        self.b.complete(t, final(tool_summary="凭空生成"))
        self.assertFalse(t.pending[1]["tool_summary"])
        self.assertNotIn(
            "凭空生成",
            dumps(
                self.p.project(
                    make(), [user("早"), assistant("见面吧"), user("晚")], True
                )
            ),
        )
        self.p.project(t, [user("重新查"), *tools()], True)
        self.b.complete(
            t, final(tool_summary="查询无结果<think>隐藏</think> 密码=private")
        )
        self.assertNotIn("private", dumps(t.pending))
        self.assertNotIn("隐藏</think>", dumps(t.pending))
