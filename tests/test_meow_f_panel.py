"""Task F (I6) tests: panel validation, _fixed slots, preview, schema, and observability."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from astrbot_plugin_tavern.cache_report import compare
from astrbot_plugin_tavern.input_view import describe
from astrbot_plugin_tavern.inspection import HIDDEN, clean
from astrbot_plugin_tavern.panel import (
    FIXED_SLOTS,
    ORDER_STEPS,
    Panel,
    preview,
    validate,
)
from astrbot_plugin_tavern.preset import DEFAULTS
from astrbot_plugin_tavern.trace_store import TraceStore


class _Config(dict):
    def save_config(self):
        self.saved = dict(self)


class MeowFPanelTests(unittest.TestCase):
    def test_schema_removes_outdated_copy(self):
        schema_path = Path(__file__).resolve().parent.parent / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        raw = json.dumps(schema, ensure_ascii=False)
        self.assertNotIn("say.text", raw)
        self.assertNotIn("优先随正常回复生成", raw)
        self.assertNotIn("聊天记录后的大类", raw)
        self.assertIn("soliumbra_reply", schema["structured"]["description"])
        self.assertIn("300", schema["summaries"]["hint"])
        self.assertIn("16 对", schema["chapters"]["hint"])
        self.assertIn("1200", schema["chapters"]["hint"])
        self.assertIn("think_nya", schema["history_clean"]["hint"])
        self.assertIn("完整重建", schema["delta"]["hint"])

    def test_snapshot_exposes_fixed_slots_and_15_steps(self):
        panel = Panel(SimpleNamespace(config=_Config(DEFAULTS)))
        snap = panel.snapshot()
        for key in ("values", "defaults", "revision", "injections", "slots"):
            self.assertIn(key, snap)
        self.assertEqual(set(snap["fixed_slots"]), set(FIXED_SLOTS))
        self.assertEqual([s["step"] for s in snap["order_steps"]], [f"{i:02d}" for i in range(1, 16)])
        self.assertEqual(snap["order_steps"], ORDER_STEPS)

    def test_validate_fixed_slots_and_empty_sections(self):
        guide = {
            "active": "profile_a",
            "profiles": [
                {
                    "id": "profile_a",
                    "name": "主配置",
                    "entries": {
                        "_sections": [],
                        "_fixed": {
                            "system_extra": {"text": "系统补充"},
                            "startup": {"text": "启动", "enabled": False},
                            "opening": {"text": "开场"},
                            "continuation": {"text": "继续"},
                            "init_end": {"text": "初始收尾"},
                            "before_sync": {"text": "末尾引导"},
                            "sync_end": {"text": "当轮补充"},
                        },
                    },
                }
            ],
        }
        values = validate({**DEFAULTS, "guide_entries": json.dumps(guide, ensure_ascii=False)})
        self.assertEqual(json.loads(values["guide_entries"])["profiles"][0]["entries"]["_sections"], [])

        for bad_fixed in (
            "invalid",
            {"unknown": {"text": "x"}},
            {"startup": {"text": 123}},
            {"startup": {"text": "x", "enabled": "yes"}},
            {"startup": {"text": "x", "extra": 1}},
            {"startup": {"text": "{{bad}}"}},
        ):
            bad_guide = {**guide, "profiles": [{**guide["profiles"][0], "entries": {"_fixed": bad_fixed}}]}
            with self.subTest(bad_fixed=bad_fixed), self.assertRaises(ValueError):
                validate({**DEFAULTS, "guide_entries": json.dumps(bad_guide, ensure_ascii=False)})

    def test_preview_i6_bubbles_media_summary_and_safety(self):
        summary_250 = "摘" * 250
        output = (
            "<think_nya><game>绝不能发</game><summary>假</summary><comment>假</comment></think_nya>\n"
            "游离文本不能发\n"
            '<game emotion="happy">我放大看过了。</game>\n'
            "<game>船头有一颗星\n第二行保留</game>\n"
            f"<summary>{summary_250}</summary>\n"
            "<comment>第一眼看成折痕。</comment>\n"
            "<options>继续追问</options>\n"
            "<tool_summary>查看图像1。</tool_summary>\n"
            "<chapter>日常忽略</chapter>\n"
            "<media_notes>"
            '<media id="图像1"><recognition>旧</recognition><description>旧描述</description></media>'
            '<media id="图像1"><recognition>纸船</recognition><description>折角有星</description><impression>很小</impression></media>'
            '<media id="图像9"><description>未知编号</description></media>'
            '<media id="图像2"><recognition>缺描述</recognition></media>'
            "</media_notes>"
        )
        values = {**DEFAULTS, "structured": True, "history_clean": "轻度", "summaries": "可选"}
        res = preview(
            {
                "values": values,
                "messages": ["看看纸船"],
                "output": output,
                "has_tool_results": True,
                "media_ids": ["图像1", "图像2"],
            }
        )
        # Preserve all legacy keys
        for key in ("messages", "context_schema", "schema", "sizes", "choice", "stats", "active", "replay", "text", "summary", "structured"):
            self.assertIn(key, res)
        self.assertEqual([b["text"] for b in res["bubbles"]], ["我放大看过了", "船头有一颗星\n第二行保留"])
        self.assertEqual(res["bubbles"][0]["emotion"], "happy")
        self.assertNotIn("绝不能发", res["text"])
        self.assertNotIn("游离文本", res["text"])
        self.assertNotIn("日常忽略", res["text"])
        self.assertEqual(res["summary"], summary_250)
        self.assertEqual(len(res["summary"]), 250)
        self.assertTrue(res["has_closing_pair"])
        self.assertEqual(res["tool_summary"], "查看图像1。")
        self.assertEqual(res["media_notes"], [{"id": "图像1", "description": "折角有星", "recognition": "纸船", "impression": "很小"}])
        issue_codes = {i["code"] for i in res["issues"]}
        self.assertTrue({"chapter_ignored", "media_duplicate_id", "media_unknown_id", "media_missing_description"} <= issue_codes)
        self.assertIn(f"<summary>{summary_250}</summary>", res["cleaned_history"])
        self.assertIn("<options>继续追问</options>", res["cleaned_history"])
        self.assertNotIn("think_nya", res["cleaned_history"])
        self.assertTrue(res["positions"])

        # Standard and deep levels strip summary/options (and comment for deep)
        std = preview({"values": {**values, "history_clean": "标准"}, "messages": ["hi"], "output": output})
        self.assertNotIn("<summary>", std["cleaned_history"])
        self.assertNotIn("<options>", std["cleaned_history"])
        self.assertIn("<comment>", std["cleaned_history"])
        deep = preview({"values": {**values, "history_clean": "深度"}, "messages": ["hi"], "output": output})
        self.assertNotIn("<comment>", deep["cleaned_history"])
        self.assertNotIn("<summary>", deep["cleaned_history"])

        # Unclosed tag / no closing pair must never leak to QQ
        bad = preview({"values": values, "messages": ["hi"], "output": "<game>半截未闭合<summary>只有总结</summary>"})
        self.assertEqual(bad["bubbles"], [])
        self.assertEqual(bad["text"], "")
        self.assertFalse(bad["has_closing_pair"])

    def test_backend_strips_think_nya_and_keeps_250_summary(self):
        summary_250 = "总" * 250
        cleaned = clean(
            {
                "think_nya": "secret reasoning",
                "game_content": "<think_nya>hidden</think_nya><game>hi</game>",
                "note": "<thought>unclosed secret",
            }
        )
        self.assertEqual(cleaned["think_nya"], HIDDEN)
        self.assertNotIn("secret", json.dumps(cleaned, ensure_ascii=False))
        self.assertNotIn("hidden", json.dumps(cleaned, ensure_ascii=False))

        store = TraceStore()
        self.addCleanup(store.close)
        store.record_contact(
            {
                "turn_id": "t1",
                "at": 1.0,
                "origin": "demo:FriendMessage:1",
                "trigger": "test",
                "topic": "topic",
                "result": "生成中",
                "sent": 0,
            }
        )
        store.save(
            {
                "detail_id": "d1",
                "turn_id": "t1",
                "step": 1,
                "at": 1.0,
                "scope": "s1",
                "transport": "结构化回复",
                "proactive": True,
            },
            {
                "source": "gemini",
                "request": {"contents": []},
                "output": {
                    "calls": [{"name": "soliumbra_reply", "args": {"think_nya": "PRIVATE", "game_content": "<think_nya>NOPE</think_nya><game>ok</game>"}}],
                    "summary": summary_250,
                    "visible": "ok",
                },
            },
            initial=True,
        )
        saved = store.get("d1")
        self.assertNotIn("PRIVATE", json.dumps(saved, ensure_ascii=False))
        self.assertNotIn("NOPE", json.dumps(saved, ensure_ascii=False))
        (contact,) = store.contacts(True)
        self.assertEqual(len(contact["summary"]), 250)

    def test_cache_report_and_input_view_compat(self):
        base = {
            "source": "projected",
            "model": "m",
            "request": {
                "contexts": [
                    {
                        "role": "tool",
                        "name": "context",
                        "content": json.dumps({"context": "init_world", "guide_sections": ["旧正文"]}),
                    }
                ]
            },
        }
        updated = {
            "source": "projected",
            "model": "m",
            "request": {
                "contexts": [
                    {
                        "role": "tool",
                        "name": "context",
                        "content": json.dumps({"context": "init_world", "guide_sections": ["新正文"]}),
                    }
                ]
            },
        }
        report = compare(base, updated)
        self.assertFalse(report["checks"]["base"])
        self.assertEqual(report["first"], "自定义大类（历史前）")

        for tool_name in ("soliumbra_reply", "say"):
            view = describe(
                {
                    "contexts": [
                        {
                            "role": "tool",
                            "name": tool_name,
                            "content": json.dumps({"user_input": "你好", "sender": {"name": "小雨"}}),
                        }
                    ]
                }
            )
            self.assertEqual(view["question"], "你好")
            self.assertEqual(view["sender"], "小雨")

    def test_preview_single_annotations_v1_1_and_no_shim(self):
        only_summary = "<game>收到啦</game><summary>仅总结内容</summary>"
        only_comment = "<game>收到啦</game><comment>仅留言内容</comment>"

        # Single summary: minimal keeps (if summaries enabled), standard/deep omit, closing_pair False
        for level, summaries, expect_sum in (
            ("轻度", "可选", True),
            ("轻度", "关闭", False),
            ("标准", "可选", False),
            ("深度", "可选", False),
        ):
            res = preview(
                {
                    "values": {**DEFAULTS, "structured": True, "history_clean": level, "summaries": summaries},
                    "messages": ["hi"],
                    "output": only_summary,
                }
            )
            self.assertEqual(res["stubbed"], [])
            self.assertFalse(res["has_closing_pair"])
            self.assertEqual("<summary>仅总结内容</summary>" in res["cleaned_history"], expect_sum)
            self.assertEqual("summary" in res["replay"], expect_sum)
            self.assertNotIn("<comment>", res["cleaned_history"])

        # Single comment: minimal/standard keep, deep omits, closing_pair False
        for level, expect_cmt in (("轻度", True), ("标准", True), ("深度", False)):
            res = preview(
                {
                    "values": {**DEFAULTS, "structured": True, "history_clean": level},
                    "messages": ["hi"],
                    "output": only_comment,
                }
            )
            self.assertEqual(res["stubbed"], [])
            self.assertFalse(res["has_closing_pair"])
            self.assertEqual("<comment>仅留言内容</comment>" in res["cleaned_history"], expect_cmt)
            self.assertEqual("comment" in res["replay"], expect_cmt)
            self.assertNotIn("<summary>", res["cleaned_history"])
