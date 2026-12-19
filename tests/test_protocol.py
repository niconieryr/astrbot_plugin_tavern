import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME, reply_tool
from astrbot_plugin_tavern.clean import visible
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Preset, Turn, dumps, entries


def turn(**config):
    return Turn(config, "A", "demo", {"name": "小雨"}, [], "abc", None)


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
        self.assertEqual(json.loads(r[-1]["content"][0]["text"])["user_input"], marker)
        self.assertEqual(
            json.loads(r[-1]["content"][-1]["text"])["memory_briefing"], [marker]
        )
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
        self.assertIn("memory_briefing", dumps(r[-1]))
        self.assertNotIn("试验", dumps(r[:-1]))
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
        self.assertIn("depth_injections", dumps(r[1]))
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
            p.remember(t, "早呀", "问候", signed={"sensitive": "signature"})
            db.save(t.scope, *t.pending)
            t = turn(scan=1)
            t.records = Ledger(db.path).read(t.scope)
            self.assertNotIn("signature", dumps(t.records))
            r = Preset().project(t, [user("你好"), answer("早呀"), user("睡觉")], True)
            self.assertIn("deactivated_rules", dumps(r[-1]))
            self.assertEqual(t.stats["matched"], 1)
            self.assertFalse(db.read("another"))
            with patch("time.time", return_value=9999999999):
                self.assertFalse(db.read(t.scope))
            db.clear(t.scope)
            self.assertFalse(db.read(t.scope))

    def test_chapter(self):
        p = Preset()
        t = turn(archive="短", summaries="必填")
        msgs = []
        for i in range(6):
            msgs.append(user(f"问{i}"))
            p.project(t, msgs, True)
            self.assertEqual("chapter" in reply_tool(t).parameters["required"], i == 5)
            p.remember(t, f"答{i}", f"小结{i}", "本章简介" if i == 5 else "")
            msgs.append(answer(f"答{i}"))
        msgs.append(user("继续"))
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
            {"game_content": "你好"}, {"game_content": "在吗"}, {"game_content": "在吗"}
        )
        b.complete(t, r)
        self.assertEqual(r.completion_text, "你好\n在吗")
        self.assertNotIn("在吗", dumps(list(b.traces)))

    def test_real_history(self):
        b = Bridge()
        t = turn()
        b.preset.project(t, [user("约定")], True)
        r = output({"game_content": "记得", "summary": "约定时间"})
        b.complete(t, r)
        self.assertEqual(b.traces[0]["tools"], [NAME])
        self.assertEqual(b.traces[0]["summary_chars"], 4)
        self.assertEqual(b.traces[0]["storage"], "待写入")
        self.assertNotIn("约定时间", dumps(list(b.traces)))
        h = [user("约定"), answer("记得"), user("几点")]
        msgs = b.preset.project(t, h, True)
        self.assertEqual(
            [m["role"] for m in msgs], ["system", "user", "assistant", "tool", "user"]
        )
        self.assertEqual(msgs[2]["tool_calls"][0]["id"], msgs[3]["tool_call_id"])
        self.assertEqual(dumps(msgs).count("几点"), 1)
        self.assertNotIn("thought_signature", dumps(t.pending))
        self.assertTrue(b.retry_text(t, ValueError("signature invalid")))
        b.preset.project(t, h, True)
        self.assertEqual(t.stats["replayed"], 0)
        t.suppress_replay = False
        t.model = "different"
        b.preset.project(t, h, True)
        self.assertEqual(t.stats["replayed"], 0)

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
