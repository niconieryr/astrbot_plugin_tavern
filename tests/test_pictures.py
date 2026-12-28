import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from astrbot.api.provider import LLMResponse
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI

from astrbot_plugin_tavern.bridge import NAME, Bridge
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Turn, dumps
from astrbot_plugin_tavern.speech import SAY, SayTool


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


def delivery(tool="artroom_selfie", path="test-preview.png", index=0):
    return [
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "tool1", "function": {"name": tool, "arguments": "{}"}}
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "tool1",
            "content": (
                f"Image returned and cached at path='{path}'. Review the image below. "
                "Use send_message_to_user to send it to the user if satisfied, "
                f"with type='image' and path='{path}'.\n\n"
                "画室已将图片发送给用户。不要再次发图。请在 tool_summary 中描述画面。"
            ),
        },
        {
            "role": "user",
            "_turn_continuation": True,
            "content": [
                {"type": "text", "text": f"[Image from tool '{tool}', path='{path}']"},
                {
                    "type": "image_url",
                    "image_url": {
                        "id": path,
                        "url": "data:image/png;base64,YWJj",
                        "tool_result_index": index,
                    },
                },
            ],
        },
    ]


class HistoryPictures(unittest.TestCase):
    def test_search_grid_and_view_survive_projection_without_host_send_advice(self):
        t = turn(1)
        from unittest.mock import Mock

        t.playback = Mock(current=[])
        self.history = [
            user("找图", "YWJk"),
            *delivery("image_search", "grid.jpg"),
            *delivery("image_extract", "page.jpg"),
            *delivery("image_view", "view.jpg"),
        ]
        text = self.project(t)
        t.playback.reset.assert_called_with(
            ["input", "search_grid", "search_grid", "search_view"]
        )
        self.assertEqual(t.playback.total, 4)
        self.assertIn("搜图候选拼图", text)
        self.assertIn("网页配图拼图", text)
        self.assertNotIn("page.jpg", text)
        self.assertIn("放大查看", text)
        self.assertNotIn("grid.jpg", text)
        self.assertNotIn("view.jpg", text)
        self.assertNotIn("Use send_message_to_user", text)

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
            tools_call_args=[{"text": body, "tool_summary": summary}],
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
        self.history.extend(delivery("artroom_edit"))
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

    def test_parallel_images_and_rejected_call_are_untouched(self):
        t = turn()
        t.artroom.delivered = output("a" * 32)
        call, result, preview = delivery(index=1)
        other, other_result, other_preview = delivery("lookup", "other.png")
        other["tool_calls"][0]["id"] = other_result["tool_call_id"] = "other"
        call["tool_calls"].insert(0, other["tool_calls"][0])
        preview["content"] = other_preview["content"] + preview["content"]
        rejected = {**result, "content": "这条消息已处理，请勿重复调用绘图工具。"}
        self.history = [user("自拍"), call, other_result, result, rejected, preview]
        wire = self.project(t)
        self.assertIn("other.png", wire)
        self.assertEqual(wire.count("send_message_to_user"), 1)
        self.assertIn(rejected["content"], wire)
        self.assertNotIn("test-preview.png", wire)
        self.assertEqual(wire.count("[图片 1 · 自拍]"), 1)
        self.assertEqual(self.project(t), wire)
        # Missing delivery confirmation must not suppress the original result.
        t.artroom.delivered = {}
        self.assertEqual(self.project(t).count("send_message_to_user"), 2)

    def test_preview_omitted(self):
        t = turn()
        t.artroom.delivered = {**output("a" * 32), "mode": "text"}
        self.history = [user("画只猫"), *delivery("artroom_draw")]
        parts = self.history[-1]["content"]
        parts.pop()
        parts[0]["text"] = (
            parts[0]["text"][:-1] + " (omitted: batch size limit reached)]"
        )
        wire = self.project(t)
        self.assertIn("[图片 1 · 画图]", wire)
        self.assertIn("预览不可用", wire)
        self.assertNotIn("test-preview.png", wire)
        self.assertNotIn("send_message_to_user", wire)


class DeliveryPrefix(unittest.IsolatedAsyncioTestCase):
    async def test_say_keeps_preview_bound_to_drawing(self):
        for pos in (0, 1):
            t = turn()
            t.say = SayTool()
            t.artroom.delivered = output("a" * 32)
            batch = delivery(index=1 - pos)
            batch[0]["content"] = "找个好角度。"
            batch[0]["tool_calls"].insert(
                pos,
                {
                    "id": "say",
                    "function": {
                        "name": SAY,
                        "arguments": dumps({"text": "找个好角度。"}),
                    },
                },
            )
            batch.insert(
                1 + pos,
                {"role": "tool", "tool_call_id": "say", "content": "中途发言记录"},
            )
            b = Bridge()
            self.addCleanup(b.close)
            messages = b.preset.project(t, [user("拍照"), *batch], True)
            self.assertEqual(dumps(messages).count("找个好角度。"), 1)
            wire = await ProviderGoogleGenAI._prepare_conversation(
                None, {"messages": messages, "model": "gemini-3"}
            )
            responses = [
                p.function_response for p in wire[-1].parts if p.function_response
            ]
            self.assertEqual(responses[pos].name, SAY)
            self.assertFalse(responses[pos].parts)
            self.assertEqual(responses[1 - pos].name, "artroom_selfie")
            self.assertIn("[图片 1 · 自拍]", responses[1 - pos].response["content"])
            self.assertEqual(responses[1 - pos].parts[0].inline_data.data, b"abc")

    async def test_gemini_prefix_and_preview(self):
        async def wire(messages, model):
            return await ProviderGoogleGenAI._prepare_conversation(
                None, {"messages": messages, "model": model}
            )

        bridge = Bridge()
        self.addCleanup(bridge.close)
        for count in (0, 1):
            with self.subTest(uploads=count):
                t = turn(count, force_reply=True)
                history = [user("自拍", *(["ZGVm"] * count))]
                before = bridge.preset.project(t, history, True)
                t.artroom.delivered = output("a" * 32)
                history.extend(delivery())
                copy = deepcopy(history)
                after = bridge.preset.project(t, history, True)
                self.assertEqual(history, copy)
                self.assertEqual(before, after[: len(before)])
                self.assertEqual("image_selection" in dumps(before), bool(count))
                self.assertNotIn("current_artwork", dumps(after))
                self.assertNotIn("test-preview.png", dumps(after))
                self.assertNotIn("send_message_to_user", dumps(after))
                self.assertEqual(t.artroom.targets[count + 1], {"key": "a" * 32})
                for model in ("gemini-2.5-flash", "gemini-3"):
                    start, end = await wire(before, model), await wire(after, model)
                    self.assertEqual(start, end[: len(start)])
                    parts = end[-1].parts
                    response = parts[0].function_response
                    self.assertEqual(response.name, "artroom_selfie")
                    status = response.response["content"]
                    self.assertIn(f"[图片 {count + 1} · 自拍]", status)
                    self.assertIn("不要再次发图", status)
                    self.assertIn("tool_summary", status)
                    image = (response.parts or parts)[-1].inline_data
                    self.assertEqual(image.data, b"abc")
                history.extend(delivery("lookup", "other.png"))
                later = bridge.preset.project(t, history, True)
                self.assertEqual(after, later[: len(after)])
                self.assertIn("other.png", dumps(later))

    def test_other_sender_paths_stripped_and_expired_uploads_skip_selection(self):
        bridge = Bridge()
        self.addCleanup(bridge.close)
        first = {
            "role": "user",
            "content": [
                {"type": "text", "text": "看图"},
                {
                    "type": "text",
                    "text": "<system_reminder>User ID: 301, Nickname: 甲\nCurrent datetime: 2026-12-28 02:43 (CST), Weekday: Monday</system_reminder>",
                },
                {
                    "type": "text",
                    "text": "[Image 1: original path /home/secret/temp.png]",
                },
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,YWJj"},
                },
            ],
        }
        t1 = turn(1, "301")
        bridge.preset.project(t1, [first], True)
        bridge.preset.remember(t1, "看到了", "小结")
        # Another user speaks 1 minute later: path must not leak, stays unnumbered.
        second = {
            "role": "user",
            "content": [
                {"type": "text", "text": "聊点别的"},
                {
                    "type": "text",
                    "text": "<system_reminder>User ID: 302, Nickname: 乙\nCurrent datetime: 2026-12-28 02:44 (CST), Weekday: Monday</system_reminder>",
                },
            ],
        }
        t2 = turn(0, "302")
        out2 = dumps(
            bridge.preset.project(
                t2, [first, {"role": "assistant", "content": "看到了"}, second], True
            )
        )
        self.assertNotIn("/home/secret/temp.png", out2)
        self.assertIn("[用户来图]", out2)
        self.assertNotIn("image_selection", out2)
        # Same user speaks after >=10 min idle gap: old upload expired -> no ghost image_selection.
        third = {
            "role": "user",
            "content": [
                {"type": "text", "text": "在吗"},
                {
                    "type": "text",
                    "text": "<system_reminder>User ID: 301, Nickname: 甲\nCurrent datetime: 2026-12-28 03:30 (CST), Weekday: Monday</system_reminder>",
                },
            ],
        }
        t3 = turn(0, "301")
        out3 = dumps(
            bridge.preset.project(
                t3, [first, {"role": "assistant", "content": "看到了"}, third], True
            )
        )
        self.assertNotIn("image_selection", out3)
        self.assertFalse(t3.artroom.targets)
