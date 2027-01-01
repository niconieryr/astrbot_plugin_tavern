import unittest
from types import SimpleNamespace

from astrbot_plugin_tavern.speech import spoken_text
from astrbot_plugin_tavern.visuals import (
    age_map,
    captions,
    eviction_set,
    live_images,
    observations,
    replace,
    report,
    summarize,
)


class WindowTests(unittest.TestCase):
    def test_structured_notes_win_per_real_slot_and_keep_legacy_fallback(self):
        rows = [
            {"image": 1, "kind": "input"},
            {"image": 2, "kind": "quote"},
            {"media": 1, "kind": "video"},
        ]
        media = [{"number": 1}]
        turn = SimpleNamespace(
            playback=SimpleNamespace(current=rows, placeholder=lambda r, *a: r),
            media_notes=SimpleNamespace(enabled=True, rows=media),
            stats={"media_guide": True},
        )
        legacy = "结果。【图像1】冲突【/图像1】【图像1感受】旧感受【/图像1感受】【图像2】灰猫【/图像2】"
        img = {
            "id": "图像1",
            "recognition": "《月港》的小舟",
            "description": "紫色帽子",
            "impression": "好看",
        }
        video = {"id": "媒体1", "description": "海面", "recognition": "疑似蓝湾"}
        bad = {"id": "图像2", "description": "重复"}
        items = [
            video,
            bad,
            img,
            bad,
            {"id": "图像3", "description": "捏造"},
            None,
            {"id": []},
        ]
        result = summarize(turn, legacy, items)
        self.assertEqual(result, "结果。【图像2】灰猫【/图像2】")
        self.assertEqual(turn.media_entries, [video, img])
        self.assertIn("小舟", rows[0]["summary"])
        self.assertEqual(rows[0]["reaction"], "好看")
        self.assertEqual(rows[1]["summary"], "灰猫")
        self.assertEqual(rows[2]["summary"], media[0]["observation"])
        self.assertIn("疑似蓝湾", rows[2]["summary"])
        payload = {"media_notes": turn.media_entries, "tool_summary": result}
        replay = replace(turn, [], (rows, payload), 4, "")
        self.assertTrue(replay[0]["in_media_notes"])
        self.assertNotIn("in_media_notes", rows[0])
        self.assertEqual(replay[0]["reaction"], "好看")
        self.assertNotIn("reaction", replace(turn, [], (rows, ""), 4, "")[0])
        for value in (
            None,
            [],
            "",
            "【图像2】串位",
            "<think>隐藏</think>",
            "〔已隐藏〕",
            "a" * 201,
        ):
            summarize(turn, legacy, [dict(img, description=value)])
            self.assertEqual(rows[0]["summary"], "冲突")
            self.assertFalse(turn.media_entries)
            self.assertNotIn("observation", media[0])

    def test_merged_inputs_share_one_age(self):
        a, b = [{"image": 1}], [{"media": 1}]
        ages, origins = age_map(
            [("ok",), ("",), ("ok",), ("ok",)],
            4,
            [{"visuals": a}, None, {"visuals": b, "steers": 1}, None],
            {2: "clip"},
        )
        self.assertEqual(ages, {0: 4, 1: 3, 2: 3, 3: 2})
        self.assertEqual(origins, {0: (a, ""), 1: (b, "clip")})

    def test_legacy_images_fall_back_to_short_note(self):
        turn = SimpleNamespace(legacy_images=[], playback=None)
        parts = [
            dict(type="text", text="[Image 1 in quoted message: original path demo]"),
            dict(type="image_url", image_url=dict(url="demo")),
        ]
        self.assertEqual(live_images([[dict(role="user", content=parts)]]), ["quote"])
        self.assertEqual(replace(turn, parts, None, 3, "小结"), parts)
        after = replace(turn, parts, None, 4, "小结")
        self.assertEqual(len(after), 1)
        self.assertIn("小结", after[0]["text"])
        self.assertNotIn("demo", str(after))
        self.assertEqual(report(turn)[0]["status"], "legacy")

    def test_attachments_are_independent_and_untrusted(self):
        text = "查资料。【媒体1】湖面【/媒体1】【图像1】山峰【/图像1】"
        self.assertEqual(captions(text), {("媒体", "1"): "湖面", ("图像", "1"): "山峰"})
        for value in [
            text + text,
            "【媒体1】X【/图像1】",
            "【图像1】〔已隐藏〕【/图像1】",
        ]:
            self.assertFalse(captions(value))

    def test_reactions_match_only_new_numbered_items(self):
        images = [dict(kind="quote", image=1), dict(kind="input", image=2)]
        clips = [dict(kind="audio", media=i) for i in (1, 2)]
        media = [dict(id="same", number=i) for i in (1, 2)]
        view = SimpleNamespace(
            current=images + clips, placeholder=lambda row, age, brief: row
        )
        turn = SimpleNamespace(
            playback=view,
            media_notes=SimpleNamespace(enabled=True, rows=media),
            stats={"media_guide": True},
        )
        facts = "搜索完毕。【媒体1】雨声【/媒体1】【图像1】猫【/图像1】【图像2】狗【/图像2】【媒体2】雷声【/媒体2】"
        feelings = "【媒体2感受】吓一跳【/媒体2感受】【图像1感受】可爱【/图像1感受】"
        brief = summarize(turn, facts + feelings)
        self.assertEqual(brief, facts + feelings)
        self.assertEqual(observations(brief), facts)
        self.assertEqual(
            [v.get("reaction") for v in view.current], ["可爱", None, None, "吓一跳"]
        )
        self.assertEqual([v.get("reaction") for v in media], [None, "吓一跳"])
        self.assertEqual(clips[1]["summary"], "雷声")
        self.assertEqual(
            spoken_text({"text": "好哦" + brief[len("搜索完毕。") :]}), "好哦"
        )
        self.assertEqual(spoken_text({"text": "好哦【媒体1感受】未闭合"}), "好哦")
        self.assertNotIn("reaction", replace(turn, [], (view.current, ""), 4, "")[0])
        self.assertEqual(
            replace(turn, [], (view.current, brief), 4, "")[0]["reaction"], "可爱"
        )
        for bad in [
            feelings + feelings,
            "【图像3感受】不存在【/图像3感受】",
            "【媒体1感受】错误【/媒体2感受】",
            "【图像1感受】〔已隐藏〕【/图像1感受】",
            "【媒体2感受】" + "长" * 61 + "【/媒体2感受】",
        ]:
            with self.subTest(bad=bad):
                self.assertEqual(summarize(turn, bad + facts), facts)
                self.assertFalse(any("reaction" in r for r in view.current + media))
        self.assertEqual(summarize(turn, feelings), "")
        self.assertFalse(clips[0].get("turn_summary"))
        turn.stats.clear()
        self.assertEqual(summarize(turn, facts + feelings), facts)
        turn.stats["media_guide"] = True
        turn.media_notes.enabled = False
        self.assertEqual(summarize(turn, facts + feelings), facts)

    def test_missing_audio_uses_only_a_reference_when_brief_is_replayed(self):
        rows = [dict(kind="audio", media=i) for i in (1, 2)]
        view = SimpleNamespace(current=rows, placeholder=lambda row, age, brief: row)
        turn = SimpleNamespace(playback=view, media_notes=SimpleNamespace(enabled=True))
        summary = "网页搜索结果。【媒体1】环境音【/媒体1】"
        summarize(turn, summary)
        self.assertEqual(rows[0]["summary"], "环境音")
        self.assertEqual(rows[1]["summary"], "")
        self.assertNotIn("网页搜索结果", str(rows))
        self.assertTrue(replace(turn, [], (rows, summary), 4, "")[1]["turn_summary"])
        self.assertFalse(replace(turn, [], (rows, ""), 4, "")[1]["turn_summary"])
        self.assertTrue(rows[1]["turn_summary"])
        summarize(turn, summary + "【媒体2】雨声【/媒体2】")
        self.assertEqual(rows[1]["summary"], "雨声")
        self.assertNotIn("turn_summary", rows[1])

    def test_batch_eviction_idle_gap_and_hot_batch(self):
        img = [
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": "x"}}],
            }
        ]
        txt = [{"role": "user", "content": "hi"}]
        # Hot turns (<10 min apart, <=4 images) stay live for cache stability.
        rounds = [img, txt, txt, txt, txt]
        fields = [
            {"time": "2026-12-28 02:40"},
            {"time": "2026-12-28 02:41"},
            {"time": "2026-12-28 02:42"},
            {"time": "2026-12-28 02:43"},
            {"time": "2026-12-28 02:44"},
        ]
        self.assertEqual(eviction_set(rounds, fields, 0, 4, {}), set())
        # A >=10-minute idle gap evicts everything before the gap in one sweep.
        fields[4] = {"time": "2026-12-28 02:55"}
        self.assertEqual(eviction_set(rounds, fields, 0, 4, {}), {0, 1, 2, 3})
        # Continuous hot streak with >4 images evicts in batches of 4.
        hot_rounds = [img] * 6 + [txt]
        hot_fields = [{"time": f"2026-12-28 02:4{i}"} for i in range(7)]
        self.assertEqual(eviction_set(hot_rounds, hot_fields, 0, 4, {}), set())
        self.assertEqual(eviction_set(hot_rounds, hot_fields, 0, 5, {}), {0, 1, 2, 3})
        self.assertEqual(eviction_set(hot_rounds, hot_fields, 0, 6, {}), {0, 1, 2, 3})
