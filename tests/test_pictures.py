import hashlib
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
        self.assertIn("[图片 2 · 搜图放大]", text)
        self.assertEqual(list(t.artroom.targets), [1, 2])
        self.assertFalse(t.artroom.targets[2]["current"])
        self.assertNotIn("position", t.artroom.targets[2])

    def test_search_is_bound_to_its_tool_and_not_to_text_or_missing_media(self):
        for url, index in (
            ("file:///fake.png", 0),
            ("https://example.invalid/a", 0),
            ("data:image/png;base64,!", 0),
            ("data:image/png;base64,YWJj", 1),
            ("data:image/png;base64,YWJj", None),
        ):
            t = turn()
            tool = delivery("image_send", "chosen.jpg", index)
            tool[-1]["content"][-1]["image_url"]["url"] = url
            self.history = [user("[搜图 · 已发送选图]"), *tool]
            self.project(t)
            self.assertFalse(t.artroom.targets)
        t = turn()
        self.history = [user("看看"), *delivery("image_view", "omit.jpg")]
        parts = self.history[-1]["content"]
        parts.pop()
        parts[0]["text"] = parts[0]["text"][:-1] + " (omitted: too big)]"
        self.assertIn("搜图附件未载入", self.project(t))
        self.assertFalse(t.artroom.targets)
        self.history = [user("看看"), *delivery("lookup", "unrelated.jpg")]
        self.assertNotIn("reference_images", self.project(t))
        self.assertFalse(t.artroom.targets)

    def test_search_and_draw_sync_is_stable_with_and_without_artroom(self):
        t = turn()
        self.history = [user("找一件衣服")]
        before = self.bridge.preset.project(t, self.history, True)
        self.history.extend(delivery("image_view", "look.jpg"))
        after = self.bridge.preset.project(t, self.history, True)
        self.assertEqual(before, after[: len(before)])
        self.assertIn("[图片 1 · 搜图放大]", dumps(after))
        self.assertNotIn("image_selection", dumps(after))
        self.assertNotIn("reference_images", dumps(after))
        self.assertNotIn("image_number", dumps(after))
        # A view followed by a send may return only a receipt or the same bytes.
        self.history.extend(delivery("image_send", "send.jpg"))
        self.assertIn("[图片 1 · 搜图选图]", self.project(t))
        self.assertEqual(list(t.artroom.targets), [1])
        self.history.extend(delivery("artroom", "result.jpg"))
        t.artroom.delivered = output("e" * 32, t.artroom.targets[1]["key"])
        result = self.bridge.preset.project(t, self.history, True)
        self.assertEqual(after, result[: len(after)])
        self.assertIn("[图片 2 · 改图，源自图片 1]", dumps(result))
        self.assertEqual(list(t.artroom.targets), [1, 2])
        t.artroom = None
        wire = self.project(t)
        self.assertNotIn("reference_images", wire)
        self.assertIn("[搜图 · 放大查看]", wire)

    def test_replay_requires_the_actual_scoped_bytes_and_matching_chat(self):
        class View:
            def __init__(self):
                self.current = []
                self.cache = {}

            def reset(self, images):
                self.history = []

            def placeholder(self, row, age, brief, *, expired):
                self.history.append(
                    {**row, "status": "summary" if expired else "pending"}
                )
                return {"type": "text", "text": "placeholder"}

        self.history = [user("找衣服"), *delivery("image_send", "chosen.png")]
        t = turn()
        t.playback = View()
        self.project(t)
        key = t.artroom.targets[1]["key"]
        t.playback.current = [
            {
                "kind": "search_sent",
                "id": "image_test",
                "ref": "image_test",
                "mime": "image/png",
                "image": 1,
                "digest": hashlib.sha256(b"abc").hexdigest(),
            }
        ]
        self.finish(t, "发给你了", "【图像1】蓝色外套【/图像1】")
        records = {t.pending[0]: t.pending[1]}
        original = deepcopy(records)
        self.bridge.preset.notes.clear()
        self.history = [self.history[0], self.history[-1], user("就穿这套", "ZGVm")]
        for who, group, saved_group, status, data, visible in (
            ("301", "", "", "original", b"abc", True),
            ("302", "", "", "original", b"abc", False),
            ("302", "777", "777", "original", b"abc", True),
            ("302", "777", "888", "original", b"abc", False),
            ("301", "777", "", "original", b"abc", False),
            ("302", "777", "777", "pending", b"abc", True),
            ("302", "777", "777", "summary", b"abc", True),
            ("302", "777", "777", "unavailable", b"abc", True),
            ("302", "777", "777", "original", b"xyz", True),
            ("302", "777", "777", "original", None, True),
        ):
            t = turn(1, who)
            t.group_id = group
            t.playback = View()
            t.records = deepcopy(records)
            t.records[next(iter(records))]["group_id"] = saved_group
            wire = self.project(t)
            self.assertIn("蓝色外套", wire)
            row = t.playback.history[0]
            self.assertEqual("label" in row, visible)
            if visible:
                self.assertIn("[图片 1 · 搜图选图]", row["label"])
                self.assertIn("[图片 2 · 用户来图]", wire)
                self.assertNotIn(1, t.artroom.targets)
            row["status"] = status
            t.playback.cache["image_test"] = data
            self.bridge.complete(
                t,
                LLMResponse(
                    "tool",
                    tools_call_name=["artroom"],
                    tools_call_ids=["s"],
                    tools_call_args=[
                        {"mode": "selfie", "prompt": "换装", "images": [1]}
                    ],
                ),
            )
            ok = visible and status == "original" and data == b"abc"
            self.assertEqual(key in [v["key"] for v in t.artroom.targets.values()], ok)
            if ok:
                self.assertEqual(
                    t.artroom.targets[1]["upload"], "data:image/png;base64,YWJj"
                )
                self.assertFalse(t.artroom.targets[1]["current"])
        self.assertEqual(records, original)
        t = turn(1, history_budget=1)
        t.playback, t.records = View(), records
        self.project(t)
        self.assertFalse(t.search_slots)
        self.assertEqual(list(t.artroom.targets), [1])
        self.assertTrue(t.artroom.targets[1]["current"])

    def test_reviewable_summary_keeps_media_id_without_selection_prompt(self):
        from unittest.mock import Mock

        ref = "image_" + "a" * 24
        row = {
            "kind": "search_sent",
            "image": 1,
            "id": ref,
            "ref": ref,
            "digest": hashlib.sha256(b"abc").hexdigest(),
            "mime": "image/png",
        }
        first = turn()
        first.qq = {"time": "2026-12-15 10:00"}
        first.playback = Mock(current=[row])
        self.history = [user("搜一件外套"), *delivery("image_send", "coat.jpg")]
        self.project(first)
        self.finish(first, "看这件", "【图像1】蓝色外套【/图像1】")
        self.history = [self.history[0], self.history[-1], user("聊点别的")]
        later = turn()
        later.qq = {"time": "2026-12-15 10:15"}
        later.playback = Mock(
            current=[],
            review_labels={},
            placeholder=Mock(return_value={"type": "text", "text": ref}),
        )
        wire = self.project(later)
        self.assertTrue(later.playback.placeholder.call_args.kwargs["expired"])
        self.assertIn(ref, wire)
        self.assertFalse(later.artroom.targets)
        self.assertNotIn("image_selection", wire)
        self.assertNotIn("native_media_review", wire)
        self.assertNotIn("reference_images", wire)

    def test_only_confirmed_review_of_a_visible_summary_can_supply_bytes(self):
        from astrbot_plugin_tavern.pictures import PictureIndex, bind_replayed

        ref = "image_" + "a" * 24
        marker = "[nm:" + "b" * 32 + "]"
        digest = hashlib.sha256(b"abc").hexdigest()
        row = {
            "id": ref,
            "ref": ref,
            "image": 1,
            "kind": "search_sent",
            "mime": "image/png",
            "digest": digest,
        }
        note = {
            "visuals": [row],
            "scope": "test",
            "group_id": "777",
            "sender": {"id": "301"},
        }
        t = turn(0, "302")
        t.group_id = "777"
        t.playback = SimpleNamespace(review_labels={}, reviewed={}, history=[])
        index = PictureIndex(t, [note])
        source = note["visuals"], ""
        self.assertEqual(index.replay(source, True), source)
        self.assertFalse(index.numbers)
        self.assertFalse(t.search_slots)
        tool = "native_media_review"
        call = {
            "role": "assistant",
            "tool_calls": [{"id": "r", "function": {"name": tool}}],
        }
        result = {
            "role": "tool",
            "tool_call_id": "r",
            "content": f"{marker} {ref} 图片 已载入原图。",
        }
        for bad in (
            {**result, "tool_call_id": "other"},
            {**result, "name": "other"},
            {**result, "content": "图片已过期"},
            {**result, "content": f"{marker} image_{'c' * 24}"},
        ):
            index.attach_tools([[user("换装"), call, bad]], {})
            self.assertFalse(t.playback.review_labels)
        index.attach_tools([[user("换装"), call, result]], {})
        _, expected, title = t.playback.review_labels[marker]
        self.assertEqual(expected, digest)
        self.assertEqual(title, "[图片 1 · 回看图]")
        bind_replayed(t)
        self.assertFalse(t.artroom.targets)
        clip = SimpleNamespace(key=ref, mime="image/png", data=b"abc")
        t.playback.reviewed[ref, title] = clip
        bind_replayed(t)
        self.assertEqual(t.artroom.targets[1]["upload"], "data:image/png;base64,YWJj")
        self.assertEqual(t.artroom.targets[1]["key"], "search/" + digest)
        self.assertFalse(t.artroom.targets[1]["current"])
        self.assertNotIn("label", row)
        t.cleared = True
        t.artroom.targets.clear()
        bind_replayed(t)
        self.assertFalse(t.artroom.targets)

    def test_review_requires_matched_history_and_supported_original(self):
        from astrbot_plugin_tavern.pictures import PictureIndex

        ref = "image_" + "a" * 24
        row = {
            "id": ref,
            "ref": ref,
            "image": 1,
            "mime": "image/png",
            "digest": "f" * 64,
        }
        t = turn(0, "302")
        t.group_id = "777"
        t.playback = SimpleNamespace(review_labels={})
        for kind in (
            "input",
            "quote",
            "search_view",
            "search_sent",
            "tool",
            "search_grid",
            "review",
        ):
            data = [{**row, "kind": kind}]
            note = {
                "visuals": data,
                "scope": "test",
                "group_id": "777",
                "sender": {"id": "301"},
            }
            for override in (
                {},
                {"scope": "other"},
                {"group_id": "888"},
                {"sender": None},
            ):
                index = PictureIndex(t, [{**note, **override}])
                index.replay((data, ""), True)
                self.assertEqual(
                    ref in index.reviewable,
                    not override
                    and kind in ("input", "quote", "search_view", "search_sent"),
                )
        t.playback = SimpleNamespace()
        data = [{**row, "kind": "search_sent"}]
        index = PictureIndex(t, [{**note, "visuals": data}])
        index.replay((data, ""), True)
        self.assertFalse(index.reviewable)

    def test_search_after_drawing_preserves_order_when_replayed(self):
        from unittest.mock import Mock

        t = turn()
        t.artroom.delivered = output("c" * 32)
        self.history = [
            user("画一幅，再找对比图"),
            *delivery("artroom_selfie", "first.png"),
            *delivery("image_send", "later.png"),
        ]
        row = {
            "kind": "search_sent",
            "image": 2,
            "id": "image_demo",
            "ref": "image_demo",
            "digest": hashlib.sha256(b"abc").hexdigest(),
            "mime": "image/png",
        }
        t.playback = Mock(current=[row])
        self.assertIn("[图片 2 · 搜图选图]", self.project(t))
        self.finish(t, "两张都好了")
        self.assertNotIn("[图片 ", dumps(t.pending))
        self.history.append(user("改第一张"))
        t = turn()
        t.playback = Mock(
            current=[],
            placeholder=lambda row, *args, **kw: {"type": "text", "text": row["label"]},
        )
        wire = self.project(t)
        self.assertIn("[图片 1 · 自拍]", wire)
        self.assertIn("[图片 2 · 搜图选图]", wire)
        self.assertEqual(t.artroom.targets[1], {"key": "c" * 32})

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
        gc = f"<game>{body}</game>"
        if summary:
            if "【图像1】" in summary:
                desc = summary.replace("【图像1】", "").replace("【/图像1】", "")
                gc += f'<media_notes><media id="图像1"><description>{desc}</description></media></media_notes>'
            else:
                gc += f"<tool_summary>{summary}</tool_summary>"
        reply = LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_ids=["f"],
            tools_call_args=[{"game_content": gc}],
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

    def test_group_members_share_inputs_quotes_and_gallery_with_attribution(self):
        alice = turn(2)
        alice.group_id = "777"
        alice.qq["image_sources"][1] = {"source": "quote", "id": "303"}
        self.history = [user("参考这两张", "YWJj", "ZGVm")]
        self.history[0]["content"][2]["text"] = (
            "[Image 2 in quoted message: original path fake.png]"
        )
        self.project(alice)
        alice.artroom.delivered = output("a" * 32, alice.artroom.targets[1]["key"])
        self.finish(alice, "画好了", "橘色的猫")
        key, note = alice.pending
        original = deepcopy(note)
        self.bridge.preset.notes.clear()
        self.history.append(user("给刚才那只猫换背景"))
        bob = turn(0, "302")
        bob.group_id = "777"
        bob.records = {key: note}
        wire = self.project(bob)
        self.assertIn("[图片 1 · 用户来图]", wire)
        self.assertIn("[图片 2 · 引用图]", wire)
        self.assertIn("[图片 3 · 改图，源自图片 1]", wire)
        self.assertNotIn("image_selection", wire)
        self.assertIn("橘色的猫", wire)
        self.assertIn("301", wire)
        self.assertIn("302", wire)
        self.assertNotIn("legacy_sender", wire)
        self.assertNotIn("fake.png", wire)
        self.assertNotIn("a" * 32, wire)
        self.assertEqual(note, original)
        self.assertFalse(bob.artroom.targets[1]["current"])
        self.assertNotIn("position", bob.artroom.targets[1])
        self.assertTrue(bob.artroom.targets[2]["upload"].endswith("ZGVm"))
        self.assertEqual(
            bob.artroom.targets[3], {"key": "a" * 32, "legacy_sender": "301"}
        )
        bob.artroom.delivered = output("b" * 32, "a" * 32)
        self.finish(bob, "换好啦")
        self.history.append(user("再换一下"))
        carol = turn(0, "303")
        carol.group_id = "777"
        carol.records = bob.records
        self.assertIn("[图片 4 · 改图，源自图片 3]", self.project(carol))
        self.assertEqual(carol.artroom.targets[4]["legacy_sender"], "302")

    def test_group_history_rejects_unverified_or_different_chat(self):
        alice = turn(1)
        alice.group_id = "777"
        self.history = [user("看图", "YWJj")]
        self.project(alice)
        alice.artroom.delivered = output("a" * 32)
        self.finish(alice, "看到了")
        key, note = alice.pending
        self.bridge.preset.notes.clear()
        self.history.append(user("改那张"))
        for override in (
            {"group_id": "888"},
            {"group_id": ""},
            {"scope": "other"},
            {"sender": None},
        ):
            t = turn(0, "302")
            t.group_id = "777"
            t.records = {key: {**note, **override}}
            wire = self.project(t)
            self.assertFalse(t.artroom.targets)
            self.assertNotIn("original path", wire)
            self.assertNotIn("image_selection", wire)
        for group, scope in (("", "test"), ("888", "test"), ("777", "different")):
            t = turn()
            t.group_id = group
            t.scope = scope
            t.records = {key: note}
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

    def test_unified_tool_uses_the_confirmed_mode_and_preserves_legacy_calls(self):
        for mode, title, legacy in (
            ("text", "画图", "artroom_draw"),
            ("bot", "自拍", "artroom_selfie"),
            ("edit", "改图", "artroom_edit"),
        ):
            for name in ("artroom", legacy):
                with self.subTest(mode=mode, name=name):
                    t = turn()
                    t.artroom.delivered = {**output("a" * 32), "mode": mode}
                    self.history = [user("来一张"), *delivery(name)]
                    wire = self.project(t)
                    self.assertIn(f"[图片 1 · {title}]", wire)
                    self.assertNotIn("test-preview.png", wire)
                    self.assertNotIn("send_message_to_user", wire)
                    self.assertNotIn("image_selection", wire)
                    self.assertEqual(t.artroom.targets[1]["key"], "a" * 32)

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
    async def test_parallel_grid_and_selection_labels_follow_function_response(self):
        t = turn()
        grid, result, preview = delivery("image_extract", "sheet.jpg")
        chosen, selected, image = delivery("image_send", "pick.jpg", 1)
        chosen["tool_calls"][0]["id"] = selected["tool_call_id"] = "pick"
        grid["tool_calls"].extend(chosen["tool_calls"])
        image["content"][-1]["image_url"]["url"] = "data:image/png;base64,ZGVm"
        preview["content"].extend(image["content"])
        b = Bridge()
        self.addCleanup(b.close)
        projected = b.preset.project(
            t, [user("找图"), grid, result, selected, preview], True
        )
        self.assertEqual(list(t.artroom.targets), [1])
        self.assertTrue(t.artroom.targets[1]["upload"].endswith("ZGVm"))
        for model in ("gemini-2.5-flash", "gemini-3", "gemini-helium"):
            wire = await ProviderGoogleGenAI._prepare_conversation(
                None, {"messages": projected, "model": model}
            )
            parts = wire[-1].parts
            responses = [p.function_response for p in parts if p.function_response]
            self.assertNotIn("[图片 ", responses[0].response["content"])
            self.assertIn("[图片 1 · 搜图选图]", responses[1].response["content"])
            blobs = [
                p.inline_data.data
                for part in parts
                for p in (getattr(part.function_response, "parts", None) or [part])
                if p.inline_data
            ]
            self.assertEqual(blobs, [b"abc", b"def"])

    async def test_say_keeps_preview_bound_to_drawing(self):
        for pos in (0, 1):
            t = turn()
            t.say = SayTool()
            t.artroom.delivered = output("a" * 32)
            batch = delivery("artroom", index=1 - pos)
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
            self.assertEqual(responses[1 - pos].name, "artroom")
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
                self.assertNotIn("image_selection", dumps(before))
                self.assertNotIn("image_selection", dumps(after))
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
