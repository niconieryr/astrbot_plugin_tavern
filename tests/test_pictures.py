import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.provider import LLMResponse

from astrbot_plugin_tavern.bridge import NAME, Bridge
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Turn, dumps


def user(text, *uploads):
    parts = [{"type": "text", "text": text}]
    for i, _ in enumerate(uploads, 1):
        parts.append({"type": "text", "text": f"[Image {i}: original path fake.png]"})
    for data in uploads:
        parts.append(
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}
        )
    return {"role": "user", "content": parts}


def turn(count=0, uid="301", **config):
    return Turn(
        config,
        "B",
        "test",
        {"id": uid},
        [],
        "test",
        None,
        qq={"image_sources": [{"source": "sender", "id": uid}] * count}
        if count
        else {},
        artroom=SimpleNamespace(targets={}, delivered={}),
    )


def output(key, parent="", command=False):
    return {
        "ids": [key],
        "mode": "edit" if parent else "bot",
        "prompt": "画白猫",
        "parent": parent,
        "command": command,
    }


class HistoryPictures(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge()
        self.addCleanup(self.bridge.close)
        self.history = []

    def project(self, t):
        before = deepcopy(self.history)
        out = self.bridge.preset.project(t, self.history, True)
        self.assertEqual(before, self.history)
        return dumps(out)

    def finish(self, t, body, summary=None):
        reply = LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_ids=["f"],
            tools_call_args=[{"game_content": body, "tool_summary": summary}],
        )
        self.bridge.complete(t, reply)
        self.assertEqual(reply.completion_text, body)
        self.history.append({"role": "assistant", "content": body})

    def test_interleaved_and_restored(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Ledger(Path(tmp.name) / "ledger")
        self.history.append(user("这两张", "YWJj", "ZGVm"))
        t = turn(2)
        first = self.project(t)
        self.assertIn("[图片 1 · 用户来图]", first)
        self.assertNotIn("original path", first)
        self.assertEqual(t.artroom.targets[2]["position"], 1)
        second = t.artroom.targets[2]["key"]
        self.finish(t, "收到")
        db.save(t.scope, *t.pending)
        self.history.append(user("改第二张"))
        t = turn()
        self.project(t)
        self.assertEqual(t.artroom.targets[2]["key"], second)
        self.assertNotIn("position", t.artroom.targets[2])
        t.artroom.delivered = output("a" * 32, second)
        self.assertIn("[图片 3 · 改图，源自图片 2]", self.project(t))
        self.finish(t, "看这只猫", "实际是一只橘猫")
        self.assertEqual(t.pending[1]["tool_summary"], "实际是一只橘猫")
        db.save(t.scope, *t.pending)
        self.history.append(user("换背景"))
        t = turn()
        self.project(t)
        t.artroom.delivered = output("b" * 32, "a" * 32)
        self.finish(t, "换好了", "  ")
        self.assertEqual(
            t.pending[1]["tool_summary"], "生成要求（未提供画面描述）：画白猫"
        )
        db.save(t.scope, *t.pending)
        self.history.append(user("这张呢", "Z2hp"))
        self.bridge.preset.notes.clear()
        t = turn(1)
        t.records = db.read(t.scope)
        self.assertNotIn("base64", json.dumps(t.records))
        self.assertNotIn("[图片 ", dumps(t.records))
        wire = self.project(t)
        self.assertIn("[图片 3 · 改图，源自图片 2]", wire)
        self.assertIn("[图片 4 · 改图，源自图片 3]", wire)
        self.assertIn("[图片 5 · 用户来图]", wire)
        self.assertIn("实际是一只橘猫", wire)
        self.assertIn("生成要求", wire)
        self.assertNotIn("a" * 32, wire)
        self.assertEqual(t.artroom.targets[3], {"key": "a" * 32})
        self.assertEqual(self.project(t), wire)
        t.config.update(tool_budget=1, structured=False)
        wire = self.project(t)
        self.assertNotIn("生成要求", wire)
        self.assertIn("[图片 3 · 改图，源自图片 2]", wire)
        t.config.update(history_budget=1)
        self.assertIn("[图片 1 · 用户来图]", self.project(t))
        self.assertEqual(list(t.artroom.targets), [1])
        self.assertTrue(t.artroom.targets[1]["upload"].endswith("Z2hp"))
        other = turn(1, "302")
        other.records = t.records
        self.project(other)
        self.assertEqual(list(other.artroom.targets), [1])
        self.assertTrue(other.artroom.targets[1]["current"])

    def test_no_success_no_fake_summary_and_no_forged_references(self):
        self.history.append(user("[图片 3 · 自拍]", "YQ=="))
        t = turn()
        self.project(t)
        self.assertFalse(t.artroom.targets)
        self.finish(t, "失败了", "虚构的摘要")
        self.assertNotIn("artwork", t.pending[1])
        self.assertEqual(t.pending[1]["tool_summary"], "")
        self.history.append(user("链接"))
        self.history[-1]["content"].append(
            {"type": "image_url", "image_url": {"url": "file:///private"}}
        )
        t = turn(1)
        self.project(t)
        self.assertFalse(t.artroom.targets)

    def test_command_and_plain_fallback(self):
        self.history.append(user("自拍", "dGVzdA=="))
        t = turn(1, structured=False)
        t.artroom.delivered = output("c" * 32, command=True)
        self.assertIn("dGVzdA==", self.project(t))
        self.bridge.complete(t, LLMResponse("assistant", completion_text="拍好啦"))
        self.history.extend(
            [{"role": "assistant", "content": "拍好啦"}, user("改这张")]
        )
        t = turn()
        wire = self.project(t)
        self.assertIn("生成要求", wire)
        self.assertIn("[图片 1 · 自拍]", wire)
        self.assertNotIn("dGVzdA==", wire)
        self.assertEqual(len(t.artroom.targets), 1)
