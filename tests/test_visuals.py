import unittest
from types import SimpleNamespace

from astrbot_plugin_tavern.visuals import (
    age_map,
    captions,
    live_images,
    replace,
    report,
    summarize,
)


class WindowTests(unittest.TestCase):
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
