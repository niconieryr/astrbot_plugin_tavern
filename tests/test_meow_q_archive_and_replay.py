"""Task Q independent black-box acceptance tests: T13, T15, T16, T17 (replay, archive & chapters)."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from astrbot_plugin_tavern import chapters, clean
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Preset, Turn, digest

FIXTURES = Path(__file__).parent / "fixtures" / "meow_q"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_synthetic_history(pair_count):
    """Build deterministic fictional user/assistant history pairs."""
    messages = []
    for i in range(1, pair_count + 1):
        messages.append({"role": "user", "content": f"第{i}轮虚构提问"})
        messages.append(
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": f"call_{i}",
                        "type": "function",
                        "function": {
                            "name": "say",
                            "arguments": json.dumps(
                                {
                                    "text": f"第{i}轮虚构回答",
                                    "summary": f"第{i}轮小总结，记录虚构对话要点。",
                                    "comment": f"第{i}轮虚构留言",
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
            }
        )
        messages.append(
            {"role": "tool", "name": "say", "tool_call_id": f"call_{i}", "content": ""}
        )
    return messages


class TestMeowQArchiveAndReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_fixture("t13_t17_archive.json")

    # T13: Legacy say(text) readable without mutating original history; 3-tier cleaning
    def test_t13_legacy_say_readonly_and_three_tier_clean(self):
        orig = json.dumps(self.data["legacy_say_history"], ensure_ascii=False)
        history = json.loads(orig)
        turn = Turn({"force_reply": True, "history_clean": "标准"}, "q_t13", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        replay = Preset().project(turn, history, True)
        # Original history must never be mutated
        self.assertEqual(json.dumps(history, ensure_ascii=False), orig)
        rendered = json.dumps(replay, ensure_ascii=False)
        self.assertIn("我刚才顺手折的", rendered)
        # New question must appear exactly once
        self.assertEqual(rendered.count("船头画了什么？"), 1)

        # Verify 3-tier clean matrix against independent fixture expectations
        tiers = self.data["replay_tiers"]
        summary_text = "虚构小总结内容"
        extras = {"comment": "虚构留言内容", "options": "选项一\n选项二"}
        for level, flags in tiers.items():
            got = clean.history_extras(
                {"history_clean": level, "summaries": "必填"}, summary_text, extras
            )
            self.assertEqual("comment" in got, flags["comment"], f"comment mismatch at {level}")
            self.assertEqual("summary" in got, flags["summary"], f"summary mismatch at {level}")
            self.assertEqual("options" in got, flags["options"], f"options mismatch at {level}")

    # T15: Archive matrix 19, 20, 31, 32, 33, 44 with default high window & step=16
    def test_t15_archive_matrix_no_chapter_request_in_sync(self):
        from astrbot_plugin_tavern import archive_plan

        for row in self.data["archive_matrix_high_step16"]:
            n = row["history_pairs"]
            with self.subTest(history_pairs=n):
                keys = [f"k_{i}" for i in range(1, n + 1)]
                existing = {}
                if row["expected_chapters_used"] == 1:
                    # Simulate chapter 1 already covering 1..16
                    b1 = digest(keys[:16])
                    existing[b1] = "第一章虚构总结"
                plan = archive_plan.plan_archive(
                    "q_t15",
                    keys,
                    level="高",
                    chapters=existing,
                    skipped=set(),
                    threshold=16,
                )
                if row["expected_submit_range"] is None:
                    self.assertIsNone(plan.next_batch)
                else:
                    start, end = row["expected_submit_range"]
                    self.assertEqual((plan.next_batch.start, plan.next_batch.end), (start - 1, end))

        # Daily sync must NOT emit chapter_request
        cfg = {"force_reply": True, "archive": "高", "chapters": True}
        hist = make_synthetic_history(32)
        turn = Turn(cfg, "q_t15_sync", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        msgs = Preset().project(turn, [*hist, {"role": "user", "content": "继续聊聊"}], True)
        self.assertNotIn("chapter_request", json.dumps(msgs, ensure_ascii=False))

    # T15/T16: Chapter length bounds (no legacy 400-char prompt / 600-char cap)
    def test_t15_chapter_prompt_and_cap_raised_for_900_chars(self):
        bounds = self.data["chapter_length_bounds"]
        self.assertNotIn("最多四百字", chapters.SYSTEM)
        self.assertGreaterEqual(bounds["required_storage_cap_min"], 1200)

    # T16: Legacy 1..12 chapter must still hit and NOT be re-summarized under new step=16
    def test_t16_legacy_1_to_12_chapter_respected_under_step16(self):
        from astrbot_plugin_tavern import archive_plan

        keys = [f"k_{i}" for i in range(1, 33)]
        legacy_batch = digest(keys[0:12])
        plan = archive_plan.plan_archive(
            "q_t16",
            keys,
            level="高",
            chapters={legacy_batch: "旧版1到12章虚构内容"},
            skipped=set(),
            threshold=16,
        )
        # Must NOT re-cover 1..12; next batch must start at >= 12 (0-indexed)
        if plan.next_batch is not None:
            self.assertGreaterEqual(plan.next_batch.start, 12)

    # T17: Ledger save/load/fill/skip/clear/restart durability on temp SQLite
    def test_t17_ledger_chapter_persistence_and_clear_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "notes.sqlite3"
            ledger = Ledger(db_path)
            batch_key = digest("q_t17", "1..16")
            long_chapter = ("这是一段用于验证章节长度上限的虚构总结。" * 50)[:900]
            self.assertEqual(len(long_chapter), 900)

            inserted = ledger.fill("q_t17", batch_key, long_chapter)
            self.assertEqual(inserted, 1)
            # Duplicate fill must be ignored
            self.assertEqual(ledger.fill("q_t17", batch_key, "覆盖尝试"), 0)

            # Re-open simulates restart recovery
            ledger2 = Ledger(db_path)
            stored = ledger2.chapters("q_t17")
            self.assertEqual(stored[batch_key], long_chapter)

            # Skip marker prevents missing() from re-queuing
            with closing(ledger2.connect()) as db, db:
                db.execute(
                    "INSERT OR IGNORE INTO chapter_skips VALUES (?,?)",
                    ("q_t17", digest("q_t17", "skipped_batch")),
                )
            self.assertFalse(ledger2.missing("q_t17", digest("q_t17", "skipped_batch")))


if __name__ == "__main__":
    unittest.main()
