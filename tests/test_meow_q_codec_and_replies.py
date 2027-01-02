"""Task Q independent black-box acceptance tests: T05-T07 (I2 ReplyParts codec & media/tool edge cases)."""

import json
import unittest
from pathlib import Path

from astrbot_plugin_tavern import clean

FIXTURES = Path(__file__).parent / "fixtures" / "meow_q"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _import_reply_codec():
    from astrbot_plugin_tavern import reply_codec

    return reply_codec


class TestMeowQCodecAndReplies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_fixture("t05_t07_replies.json")

    # T05: Canonical I2 paper-boat example, multi-block, newline preservation, per-bubble emotion
    def test_t05_paper_boat_i2_canonical(self):
        codec = _import_reply_codec()
        case = self.data["paper_boat_i2"]
        expected = case["expected"]

        parts = codec.parse_reply_call(
            case["arguments"],
            tool_name=case["tool_name"],
            allowed_media_ids=case["valid_media_ids"],
            has_tool_results=case["has_real_tool_result"],
            impressions=True,
            strip_period=True,
        )
        self.assertEqual(len(parts.bubbles), len(expected["bubbles"]))
        for actual, exp in zip(parts.bubbles, expected["bubbles"]):
            self.assertEqual(actual.index, exp["index"])
            self.assertEqual(actual.text, exp["text"])
            self.assertEqual(actual.emotion, exp["emotion"])
        self.assertEqual(parts.summary, expected["summary"])
        self.assertEqual(parts.comment, expected["comment"])
        self.assertEqual(parts.options, expected["options"])
        self.assertEqual(parts.tool_summary, expected["tool_summary"])
        self.assertEqual(parts.media_notes, expected["media_notes"])
        self.assertTrue(parts.has_closing_pair)

        public_joined = "\n".join(b.text for b in parts.bubbles)
        for leak in expected["forbidden_leaks"]:
            self.assertNotIn(leak, public_joined)

    def test_t05_multiline_emotions_options_and_chapter_ignored(self):
        codec = _import_reply_codec()
        case = self.data["multiline_and_emotions"]
        parts = codec.parse_game_content(case["game_content"], strip_period=True)

        self.assertEqual(
            [{"text": b.text, "emotion": b.emotion} for b in parts.bubbles],
            case["expected_bubbles"],
        )
        self.assertEqual(parts.options, case["expected_options"])
        self.assertEqual(parts.has_closing_pair, case["expected_has_closing_pair"])
        public_joined = "\n".join(b.text for b in parts.bubbles)
        for hidden in case["must_not_send"]:
            self.assertNotIn(hidden, public_joined)

    # T06: Strict anti-spoofing (nested game, unclosed tags, truncated JSON, bare text)
    def test_t06_anti_spoofing_and_malformed_inputs(self):
        codec = _import_reply_codec()
        for case in self.data["anti_spoofing_cases"]:
            with self.subTest(case=case["name"]):
                if "raw_args" in case:
                    parts = codec.parse_reply_call(case["raw_args"], tool_name="soliumbra_reply")
                elif case.get("source") == "user_message":
                    # User message must never be accepted as soliumbra_reply
                    parts = codec.parse_reply_call(
                        {"game_content": case["text"]}, tool_name="user_message"
                    )
                else:
                    parts = codec.parse_game_content(case["game_content"])
                self.assertEqual([b.text for b in parts.bubbles], case["expected_bubbles"])
                self.assertEqual(parts.has_closing_pair, case["expected_has_closing_pair"])

    # T07: Media dedupe (last wins), unknown id, missing description, tool_summary gate, 250-char summary
    def test_t07_media_notes_validation_and_tool_summary_gate(self):
        codec = _import_reply_codec()
        case = self.data["media_and_tool_edge_cases"]
        parts = codec.parse_game_content(
            case["game_content"],
            allowed_media_ids=case["valid_media_ids"],
            has_tool_results=case["has_real_tool_result"],
        )
        self.assertEqual(parts.media_notes, case["expected_media_notes"])
        self.assertEqual(parts.tool_summary, case["expected_tool_summary_when_no_real_tool"])

    def test_t07_summary_250_chars_preserved_without_truncation(self):
        base = self.data["summary_250_chars"]
        # Build exact 250-character fictional summary
        summary_250 = (base * 10)[:250]
        self.assertEqual(len(summary_250), 250)

        # Check clean.history_extras does NOT truncate at 200 chars (v1.0 cap >= 300)
        extras = clean.history_extras(
            {"history_clean": "轻度", "summaries": "必填"}, summary_250, {}
        )
        self.assertEqual(extras.get("summary"), summary_250)
        self.assertEqual(len(extras.get("summary", "")), 250)

        codec = _import_reply_codec()
        parts = codec.parse_game_content(
            f"<summary>{summary_250}</summary><comment>完结留言。</comment>"
        )
        self.assertEqual(parts.bubbles, [])
        self.assertEqual(parts.summary, summary_250)
        self.assertTrue(parts.has_closing_pair)
        self.assertNotIn("summary_truncated", [i.code for i in parts.issues])


if __name__ == "__main__":
    unittest.main()
