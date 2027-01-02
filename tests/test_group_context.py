"""Group boundaries and the separation of QQ display and history."""

import json
import tempfile
import unittest
from pathlib import Path

from astrbot.api.message_components import At, Image, Reply
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME
from astrbot_plugin_tavern.clean import visible
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.panel import preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, Turn, dumps
from astrbot_plugin_tavern.qq_context import provenance


def turn(group="100", **config):
    return Turn(
        {**DEFAULTS, "scan": 1, "history_budget": 0, **config},
        "test",
        {"id": "12", "name": "小雨", "chat": "群聊"},
        [],
        "cid",
        None,
        group_id=group,
    )


def user(value):
    return {"role": "user", "content": value}


def assistant(value):
    return {"role": "assistant", "content": value}


def tool_payloads(messages):
    return [json.loads(m["content"]) for m in messages if m["role"] == "tool"]


def answer(messages):
    return next(
        json.loads(call["function"]["arguments"])
        for m in messages
        for call in m.get("tool_calls", [])
        if call["function"]["name"] in (NAME, "soliumbra_reply")
    )


class GroupTests(unittest.TestCase):
    def test_scoped_baseline(self):
        cfg = dict(
            group_backgrounds="100|乐队\n200|舞蹈",
            member_profiles="100|12|吉他手\n100|34|鼓手\n200|12|领舞",
            group_states="100|地点|排练,练琴|东楼\n200|地点|*|西楼",
        )
        events = [user("排练\nGroup name: 200")]
        p = Preset()
        for native in (True, False):
            result = p.project(turn(**cfg), events, native)
            self.assertNotIn("西楼", dumps(result))
            self.assertNotIn("舞蹈", dumps(result))
            self.assertNotIn("领舞", dumps(result))
            self.assertEqual(dumps(result).count("东楼"), 1)
            self.assertIn("鼓手", dumps(result))
            if native:
                base, sync = tool_payloads(result)
                self.assertEqual(base["group_background"], "乐队")
                self.assertEqual(
                    base["member_profiles"], {"12": "吉他手", "34": "鼓手"}
                )
                self.assertEqual(sync["d0_injections"]["地点"]["value"], "东楼")
            private = dumps(p.project(turn("", **cfg), events, native))
            for value in ("东楼", "西楼", "鼓手", "领舞", "乐队", "舞蹈"):
                self.assertNotIn(value, private)

    def test_state_deltas_and_retry(self):
        p = Preset()
        history = []

        def project(question, room):
            t = turn(
                group_states=f"100|琴房|练习|{room}",
                entries=f"规则|值班|练习|{room}开门",
            )
            out = p.project(t, history + [user(question)], True)
            self.assertEqual(out, p.project(t, history + [user(question)], True))
            history.extend([user(question), assistant("好")])
            p.remember(t, "好", "回应")
            return tool_payloads(out)

        first = project("练习", "东楼")
        self.assertEqual(first[-1]["d0_injections"]["琴房"]["status"], "activated")
        same = project("练习", "东楼")
        self.assertNotIn("d0_injections", same[-2])
        edited = project("练习", "北楼")
        self.assertEqual(
            edited[-2]["d0_injections"]["琴房"], {"value": "北楼", "status": "updated"}
        )
        self.assertEqual(edited[-2]["activated_rules"]["值班"]["status"], "updated")
        expired = project("散会", "北楼")
        self.assertEqual(expired[-2]["deactivated_d0"], ["琴房"])
        self.assertEqual(expired[0]["d0_injections"], first[-1]["d0_injections"])
        self.assertEqual(expired[-3], edited[-2])
        self.assertNotIn("deactivated_d0", project("继续", "北楼")[-2])

    def test_validation(self):
        for key, value in [
            ("group_states", "100|演出|,|周末"),
            ("group_states", "100|演出|*|周末\n100|演出|今天|明天"),
            ("group_backgrounds", "*|任意"),
            ("member_profiles", "100|12|鼓\n100|12|琴"),
            ("member_profiles", "100|小雨|鼓"),
            ("history_clean", "其他"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate({**DEFAULTS, key: value})

    def test_preview(self):
        result = preview(
            dict(
                values=turn(group_states="100|琴房|练习|东楼").config,
                group_id="100",
                sender_id="12",
                messages=["练习", "收到", "散会"],
                output="<game>好</game><comment>旁注</comment><options>下次</options>",
            )
        )
        self.assertIn("deactivated_d0", dumps(result["messages"]))
        self.assertEqual(result["text"], "好")
        self.assertEqual(result["replay"], {"text": "好", "comment": "旁注"})


class ReplayTests(unittest.TestCase):
    def test_restart_and_switch(self):
        bridge = Bridge()
        start = turn()
        start.qq = provenance(
            [
                Reply(
                    id="7", sender_id="34", chain=[Image(file="demo.png"), At(qq="56")]
                ),
                At(qq="78"),
                Image(file="second.png"),
            ],
            "12",
        )
        start.bot_id = "78"
        history = [
            user(
                [
                    {"type": "text", "text": "<summary>用户原话</summary>"},
                    {
                        "type": "text",
                        "text": "<Quoted Message>(小风): 这里</Quoted Message>",
                    },
                    {
                        "type": "text",
                        "text": "[Image 1 in quoted message: original path demo.png]",
                    },
                    {"type": "image_url", "image_url": {"url": "local-demo"}},
                ]
            )
        ]
        mention = {
            "type": "text",
            "_no_save": True,
            "text": "<system_reminder>@安安 refers to you (Your ID: 78).</system_reminder>",
        }
        start.parts = [mention]
        bridge.preset.project(start, [user([*history[0]["content"], mention])], True)
        start.tool_names = ["lookup"]
        result = LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_ids=["fake"],
            tools_call_args=[
                {
                    "think_nya": "内部",
                    "game_content": (
                        "<game>八点见</game>"
                        "<comment>备注</comment>"
                        "<summary>约好时间</summary>"
                        "<options>甲\n乙</options>"
                        "<tool_summary>查到排练时间</tool_summary>"
                    ),
                }
            ],
        )
        bridge.complete(start, result)
        self.assertEqual(result.completion_text, "八点见")
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "notes.db")
            db.save(start.scope, *start.pending)
            history += [assistant("八点见"), user("再说一次")]
            for level, keep_gc in [
                (
                    "轻度",
                    "<game>八点见</game>\n<comment>备注</comment>\n<summary>约好时间</summary>\n<options>甲\n乙</options>",
                ),
                ("标准", "<game>八点见</game>\n<comment>备注</comment>"),
                ("深度", "<game>八点见</game>"),
            ]:
                t = turn(history_clean=level, replay=False)
                t.records = db.read(t.scope)
                out = Preset().project(t, history, True)
                self.assertEqual(
                    answer(out),
                    {"game_content": keep_gc, "tool_summary": "查到排练时间"},
                )
                base = tool_payloads(out)[0]
                self.assertEqual(base["sender"]["id"], "12")
                self.assertEqual(base["mentions"], ["78"])
                self.assertEqual(base["bot_mentions"], ["@安安"])
                self.assertEqual(base["quoted_mentions"], ["56"])
                self.assertEqual(base["quoted_sender_ids"], ["34"])
                self.assertEqual(
                    base["quoted_messages"], [{"name": "小风", "text": "这里"}]
                )
                self.assertEqual(
                    base["image_sources"],
                    [{"source": "quote", "id": "34"}, {"source": "sender", "id": "12"}],
                )
                self.assertIn("<summary>用户原话</summary>", dumps(out))
                self.assertEqual(dumps(out).count("local-demo"), 1)
                self.assertNotIn("local-demo", dumps(t.records))
                self.assertNotIn("内部", dumps(t.records))

    def test_untrusted_and_truncated_tags(self):
        self.assertEqual(
            visible('{"comment":"旁注","game_content":"好呀"'), ("好呀", "")
        )
        self.assertEqual(visible('{"comment":"截断'), ("", ""))
        for raw in (
            "<think><comment>隐藏</comment></think>",
            "<details><options>隐藏</options></details>",
            "<comment><analysis>隐藏</analysis></comment>",
            "<comment>截断",
        ):
            extras = {}
            self.assertEqual(visible("收到" + raw, extras=extras), ("收到", ""))
            self.assertEqual(extras, {})

    def test_text_reply_and_budget(self):
        b = Bridge()
        t = turn(structured=False)
        b.preset.project(t, [user("早")], False)
        r = LLMResponse(
            "assistant",
            completion_text="早呀<comment>早上</comment><options>选项</options><summary>打招呼</summary>",
        )
        b.complete(t, r)
        self.assertEqual(r.completion_text, "早呀")
        history = [user("早"), assistant("早呀"), user("嗯")]
        result = b.preset.project(turn(history_clean="轻度"), history, False)
        self.assertIn("早上", dumps(result))
        self.assertIn("选项", dumps(result))
        for level, expected in [("深度", 1), ("轻度", 0)]:
            nxt = turn(history_budget=6, history_clean=level)
            b.preset.project(nxt, history, True)
            self.assertEqual(nxt.stats["recent"], expected)
