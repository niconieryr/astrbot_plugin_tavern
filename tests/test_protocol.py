import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import (
    Bridge,
    NAME,
    reply_tool,
    check_context,
    ContextRequested,
)
from astrbot_plugin_tavern.input_view import describe
from astrbot_plugin_tavern.clean import visible
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import HISTORY_MARKER, Preset, Turn, dumps, entries


def turn(**config):
    return Turn(config, "demo", {"name": "小雨"}, [], "abc", None)


def user(s):
    return {"role": "user", "content": s}


def answer(s):
    return {"role": "assistant", "content": s}


def output(*args):
    return LLMResponse(
        "tool",
        tools_call_name=[NAME] * len(args),
        tools_call_args=list(args),
        tools_call_ids=["demo" + str(i) for i in range(len(args))],
        tools_call_extra_content={
            "demo0": {"google": {"thought_signature": "dGVzdA=="}}
        },
    )


class ProtocolTests(unittest.TestCase):
    def test_adjacent_inputs_keep_original_lookup_and_trigger(self):
        p = Preset()
        t = turn(
            guide_entries='{"_layout":{"opening":["custom_0"],"format":["custom_1"]},"custom_0":{"title":"条目0","text":"开场白"},"custom_1":{"title":"条目1","text":"结束语"}}'
        )
        prior = user(
            [
                dict(type="text", text="甲\n\n🐾"),
                dict(
                    type="text",
                    text="<system_reminder>User ID: 11, Nickname: 阿星</system_reminder>",
                ),
                dict(type="text", text="<Quoted Message>(星): 你好</Quoted Message>"),
            ]
        )
        h = [user("上回"), answer("收到"), prior, user("乙"), user("丙")]
        original = deepcopy(h)
        result = p.project(t, h, True)
        self.assertEqual(original, h)
        init = next(
            json.loads(m["content"])
            for m in result
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertIn("开场白", dumps(init))
        # v1.0 15-step order: custom sections sit in init_world before history
        self.assertIn("结束语", dumps(init))
        self.assertEqual(dumps(result).count("开场白"), 1)
        self.assertEqual(dumps(result).count("结束语"), 1)
        self.assertEqual(result[-3]["name"], "soliumbra_reply")
        payload = json.loads(result[-3]["content"])
        self.assertEqual(
            [v["user_input"] for v in payload["messages"]], ["甲\n\n🐾", "乙", "丙"]
        )
        self.assertEqual(payload["messages"][0]["sender"]["name"], "阿星")
        self.assertEqual(payload["messages"][0]["quoted_messages"][0]["text"], "你好")
        view = describe({"contexts": result})
        self.assertEqual(
            (view["question"], view["sender"], view["quotes"]), ("丙", "小雨", [])
        )
        self.assertEqual(t.user, "丙")
        p.remember(t, "知道啦", "已回复")
        again = p.project(turn(), h + [answer("知道啦"), user("下回")], True)
        self.assertEqual(dumps(again).count("甲"), 1)
        self.assertEqual(json.loads(again[-3]["content"])["user_input"], "下回")
        first = p.project(turn(), [prior, user("乙"), answer("好的"), user("丙")], True)
        first_init = next(
            json.loads(m["content"])
            for m in first
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertEqual(
            [r["user_input"] for r in first_init["messages"]],
            ["甲\n\n🐾", "乙"],
        )
        only = p.project(turn(), [prior, user("乙")], True)
        self.assertEqual(
            [r["user_input"] for r in json.loads(only[-1]["content"])["messages"]],
            ["甲\n\n🐾", "乙"],
        )
        self.assertEqual(describe({"contexts": only})["question"], "乙")

    def test_bot_mention_only_normalizes_verified_temporary_part(self):
        t = turn()
        t.bot_id = "42"
        label = "<system_reminder>@小雨 refers to you (Your ID: 42).</system_reminder>"
        other = label.replace("42", "99")
        original = user(
            [
                dict(type="text", text=label),
                dict(type="text", text=label, _no_save=True),
                dict(type="text", text=other, _no_save=True),
            ]
        )
        sync = json.loads(Preset().project(t, [original], True)[-1]["content"])
        self.assertEqual(sync["user_input"], label)
        self.assertEqual(sync["bot_mentions"], ["@小雨"])
        self.assertEqual(sync["plugin_context"], [other])

    def test_high_chapter_boundaries_and_budget(self):
        schema = reply_tool(turn()).parameters
        # v1.0 built-in Cat-God daily reply removes chapter and 80-char summary conflict.
        self.assertNotIn("chapter", schema["properties"])
        self.assertNotIn("chapter", schema["required"])
        self.assertEqual(schema["required"], ["think_nya", "game_content"])
        self.assertIn("think_nya", schema["properties"])
        self.assertFalse(schema["properties"]["think_nya"].get("nullable"))
        self.assertEqual(
            reply_tool(turn(archive="高", chapters=True)).parameters, schema
        )
        # ST backend keeps legacy say schema isolation.
        st_schema = reply_tool(turn(prompt_backend="SillyTavern")).parameters
        self.assertIn("chapter", st_schema["required"])

    def test_sync_is_a_paired_response_and_preserves_first_media(self):
        t = turn()
        image = dict(type="image_url", image_url={"url": "demo"})
        msgs = Preset().project(
            t, [user([dict(type="text", text="看这里"), image])], True
        )
        self.assertEqual(dumps(msgs).count("看这里"), 1)
        self.assertEqual(describe({"contexts": msgs})["media"], 1)
        self.assertEqual(describe({"contexts": msgs})["question"], "看这里")
        init = next(
            json.loads(m["content"])
            for m in msgs
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertNotIn("user_input", init)
        self.assertEqual(json.loads(msgs[-2]["content"])["user_input"], "看这里")
        response = dict(
            name="context",
            id="call_sync_final",
            response={"content": msgs[-2]["content"]},
        )
        body = dict(
            contents=[
                dict(
                    role="user",
                    parts=[dict(functionResponse=response), dict(inlineData="hidden")],
                )
            ]
        )
        self.assertEqual(describe(body), describe({"contexts": msgs}))
        response["id"] = "external"
        self.assertFalse(describe(body))

    def test_context_name_collision(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = turn()
        t.provider = type("Provider", (), {"provider_config": {}})()
        b.active[id(t)] = t
        real = FunctionTool(
            name="context", description="real", parameters={"type": "object"}
        )
        _, req = b.prepare(
            t.provider,
            dict(
                contexts=[user("查一下")],
                conversation_id=t.cid,
                extra_user_content_parts=t.parts,
                func_tool=ToolSet(tools=[real]),
            ),
        )
        self.assertFalse(t.stats["context_tools"])
        self.assertEqual(req["func_tool"].get_tool("context").description, "real")
        self.assertFalse(any(m.get("tool_calls") for m in req["contexts"]))
        r = output({"query": "lookup"})
        r.tools_call_name = ["context"]
        check_context(t, r)
        self.assertEqual(r.tools_call_name, ["context"])

    def test_context_is_not_dispatched(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = turn()
        b.preset.project(t, [user("查一下")], True)
        r = output({"query": "sync"}, {"q": "查询"})
        r.tools_call_name = ["context", "search"]
        check_context(t, r)
        self.assertEqual(r.tools_call_name, ["search"])
        self.assertEqual(r.tools_call_ids, ["demo1"])
        r = output({"query": "sync"})
        r.tools_call_name = ["context"]
        with self.assertRaises(ContextRequested) as exc:
            check_context(t, r)
        self.assertTrue(b.retry_text(t, exc.exception))
        self.assertFalse(b.retry_text(t, exc.exception))
        b.preset.project(t, [user("查一下")], True)
        self.assertFalse(t.stats["context_tools"])

    def test_delta(self):
        t = turn(entries="背景|社团|*|周四排练")
        p = Preset()
        history = [user("hi"), answer("嗯"), user("继续")]
        self.assertEqual(dumps(p.project(t, history, True)).count("周四排练"), 1)
        t.config["delta"] = False
        self.assertEqual(dumps(p.project(t, history, True)).count("周四排练"), 2)
        t.cleared = True
        p.remember(t, "hi", "hi")
        self.assertFalse(p.notes)

    def test_json(self):
        for raw in [
            '{"game_content":"晚安","summary":"约定"',
            '{"soliumbra_reply":{"game_content":"晚安","summary":"约定"}}',
            '```json\n{"game":"晚安","summary":"约定"}\n```',
        ]:
            self.assertEqual(visible(raw), ("晚安", "约定"))
        self.assertEqual(visible('{"game_content":"晚安'), ("晚安", ""))
        self.assertEqual(visible('{"think_nya":"不应出现'), ("", ""))
        self.assertEqual(visible('{"data":11}')[0], '{"data":11}')

    def test_foreign(self):
        self.assertEqual(
            visible(
                "<details><summary>状态</summary>测试</details><JSONPatch>abc</JSONPatch>嗨<update><analysis>x</analysis></update>"
            ),
            ("嗨", ""),
        )
        self.assertEqual(visible("好<details>test"), ("好", ""))
        self.assertEqual(
            visible("<StatusPlaceHolderImpl/>好<bbi_image>test</bbi_image>"), ("好", "")
        )

    def test_temporary(self):
        marker = "<RAG-Faiss-Memory>测试</RAG-Faiss-Memory>"
        t = turn()
        t.parts = [{"type": "text", "text": marker, "_no_save": True}] * 2
        msgs = [user([{"type": "text", "text": marker}] * 3)]
        before = deepcopy(msgs)
        r = Preset().project(t, msgs, True)
        self.assertEqual(msgs, before)
        self.assertEqual(json.loads(r[-1]["content"])["user_input"], marker)
        sync_payload = next(
            json.loads(m["content"])
            for m in r
            if m.get("tool_call_id") == "call_sync_final"
        )
        self.assertEqual(sync_payload["memory_briefing"], [marker])
        self.assertEqual(t.stats["duplicates"], 1)
        self.assertNotIn(marker, dumps(t.snapshot))

    def test_align(self):
        t = turn()
        t.original = [user("早呀"), answer("早")]
        marker = user("<RAG-Faiss-Memory>试验</RAG-Faiss-Memory>")
        msgs = [user("早呀"), marker, answer("早"), user("hi")]
        r = Preset().project(t, msgs, True)
        self.assertEqual(t.stats["aligned"], 1)
        self.assertEqual(t.stats["recent"], 1)
        sync_msg = next(
            m for m in r if m.get("tool_call_id") == "call_sync_final"
        )
        self.assertIn("memory_briefing", dumps(sync_msg))
        self.assertNotIn("试验", dumps([m for m in r if m is not sync_msg]))
        t.original.insert(1, marker)
        Preset().project(t, msgs, True)
        self.assertEqual(t.stats["aligned"], 0)

    def test_rules(self):
        t = turn(
            scan=1,
            entries="规则|普通|*|检查\n规则@100,2,1|加急|排练|带琴",
            director="今天下雨",
        )
        r = Preset().project(t, [user("排练"), answer("嗯"), user("出门")], True)
        self.assertEqual(list(t.snapshot), ["加急", "普通"])
        self.assertIn("depth_injections", dumps(r))
        self.assertIn("director_note", dumps(r[-1]))
        Preset().project(
            t,
            [user("排练"), answer("嗯"), user("出门"), answer("好"), user("到家")],
            True,
        )
        self.assertNotIn("加急", t.snapshot)
        self.assertRaises(ValueError, entries, "背景@1,0,1|a|b|c")

    def test_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "demo.db")
            t = turn(scan=1, entries="规则|问候|你好|早上好")
            p = Preset()
            p.project(t, [user("你好")], True)
            p.remember(t, "早呀", "问候")
            db.save(t.scope, *t.pending)
            t = turn(scan=1)
            t.records = Ledger(db.path).read(t.scope)
            self.assertNotIn("signature", dumps(t.records))
            r = Preset().project(t, [user("你好"), answer("早呀"), user("睡觉")], True)
            self.assertIn("deactivated_rules", dumps(r[-3]))
            self.assertEqual(t.stats["matched"], 1)
            self.assertFalse(db.read("another"))
            with patch("time.time", return_value=9999999999):
                self.assertFalse(db.read(t.scope))
            db.clear(t.scope)
            self.assertFalse(db.read(t.scope))

    def test_chapter_only_stored_and_replayed_when_requested(self):
        for due, chapter in [(False, ""), (False, "误填"), (True, "阶段要点")]:
            b = Bridge()
            t = turn()
            history = [user("问题")]
            b.preset.project(t, history, True)
            t.chapter_key = "batch" if due else ""
            b.complete(
                t,
                output(
                    {
                        "game_content": (
                            f"<game>回复</game><chapter>{chapter}</chapter>"
                            "<summary>小结</summary><comment>备注</comment>"
                        )
                    }
                ),
            )
            # Daily built-in replies ALWAYS ignore <chapter>.
            self.assertEqual(t.pending[1]["chapter"], "")
            msgs = b.preset.project(t, history + [answer("回复"), user("继续")], True)
            self.assertNotIn("误填", dumps(msgs))
            self.assertNotIn("阶段要点", dumps(msgs))
            self.assertEqual(t.stats["replayed"], 1)

    def test_chapter(self):
        # v1.0: daily replies never pre-allocate chapter_key or expose chapter.
        # Background chaptering uses 16-pair threshold (archive="短" at >= 18 pairs).
        p = Preset()
        t = turn(archive="短", summaries="必填")
        msgs = []
        for i in range(18):
            msgs.append(user(f"问{i}"))
            p.project(t, msgs, True)
            self.assertFalse(t.chapter_key)
            self.assertNotIn("chapter", reply_tool(t).parameters["properties"])
            p.remember(t, f"答{i}", f"小结{i}", "")
            msgs.append(answer(f"答{i}"))
        # Next request has 18 completed pairs -> archive="短" archives 16 pairs -> 1 gap batch.
        msgs.append(user("继续"))
        p.project(t, msgs, True)
        self.assertEqual(len(t.gaps), 1)
        # Stored chapter is injected when covering the archived range.
        batch_key = next(iter(t.gaps))
        t.chapters[batch_key] = "本章简介"
        r = p.project(t, msgs, True)
        self.assertIn("本章简介", dumps(r))
        self.assertNotIn("小结0", dumps(r))
        msgs[1] = answer("修改后的回复")
        r = p.project(t, msgs, True)
        self.assertNotIn("本章简介", dumps(r))
        self.assertIn("修改后的回复", dumps(r))

    def test_multiple(self):
        b = Bridge()
        t = turn()
        t.structured = True
        r = output(
            {"game_content": "<game>你好</game>"},
            {"game_content": "<game>在吗</game>"},
        )
        b.complete(t, r)
        self.assertEqual(r.completion_text, "你好\n在吗")
        self.assertNotIn("在吗", dumps(list(b.traces)))

    def test_real_history(self):
        b = Bridge()
        t = turn()
        b.preset.project(t, [user("约定")], True)
        r = output(
            {
                "game_content": (
                    "<game>记得</game><summary>约定时间</summary><comment>留言</comment>"
                )
            }
        )
        b.complete(t, r)
        self.assertEqual(b.traces[0]["tools"], [])
        self.assertEqual(b.traces[0]["summary_chars"], 4)
        self.assertEqual(b.traces[0]["storage"], "待写入")
        self.assertNotIn("约定时间", dumps(list(b.traces)))
        question = "约定在蓝莓琴房几点集合"
        h = [user("约定"), answer("记得"), user(question)]
        msgs = b.preset.project(t, h, True)
        roles = [m["role"] for m in msgs]
        self.assertEqual(roles[0], "system")
        self.assertEqual(roles[-1], "tool")
        paired = [(i, msgs[i : i + 2]) for i in range(len(msgs) - 1) if msgs[i].get("tool_calls")]
        self.assertEqual(len(paired), 3)
        for _, (call, response) in paired:
            self.assertEqual(call["tool_calls"][0]["id"], response["tool_call_id"])
        self.assertEqual(
            paired[1][1][0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"],
            HISTORY_MARKER,
        )
        self.assertEqual(dumps(msgs).count(question), 1)
        self.assertNotIn("thought_signature", dumps(t.pending))
        self.assertTrue(b.retry_text(t, ValueError("signature invalid")))
        fallback = b.preset.project(t, h, True)
        self.assertFalse(any(m.get("tool_calls") for m in fallback))
        self.assertEqual(t.stats["replayed"], 0)
        t.suppress_replay = False
        t.model = "different"
        b.preset.project(t, h, True)
        self.assertEqual(t.stats["replayed"], 1)

    def test_force(self):
        b = Bridge()

        class Provider:
            provider_config = {}

        t = turn(force_reply=True, summaries="关闭")
        t.provider = Provider()
        b.active[id(t)] = t
        kwargs = dict(
            contexts=[user("hi")],
            extra_user_content_parts=t.parts,
            conversation_id=t.cid,
        )
        _, request = b.prepare(t.provider, kwargs)
        self.assertEqual(request["tool_choice"], "required")
        self.assertNotIn(
            "summary", request["func_tool"].get_tool(NAME).parameters["properties"]
        )
        t.config["structured"] = False
        _, request = b.prepare(t.provider, kwargs)
        self.assertNotIn("func_tool", request)
        self.assertNotIn("tool_choice", request)
