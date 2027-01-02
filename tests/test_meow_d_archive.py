"""Task D (I4) tests: archive window, chapter planning, persistence, and background jobs."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot_plugin_tavern import archive_plan, chapter_import, chapters as chapters_mod
from astrbot_plugin_tavern.archive_plan import (
    CHAPTER_MAX_CHARS,
    DEFAULT_CHAPTER_THRESHOLD,
    LEVELS,
    SUMMARY_MAX_CHARS,
    archive_count,
    batch_digest,
    build_gaps,
    chapter_threshold,
    digest,
    plan_archive,
    sanitize_chapter_text,
    sanitize_summary_text,
)
from astrbot_plugin_tavern.chapters import Chapters, SYSTEM, outstanding, prompt
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import dumps


def make_keys(count: int, scope: str = "demo-scope") -> list[str]:
    return [digest(scope, f"turn-{i}") for i in range(count)]


class ArchivePlanTests(unittest.TestCase):
    def test_no_reverse_import_of_preset_or_astrbot(self):
        plugin_parent = str(Path(__file__).resolve().parents[2])
        script = (
            "import sys; "
            f"sys.path.insert(0, {plugin_parent!r}); "
            "import astrbot_plugin_tavern.archive_plan as ap; "
            "assert 'astrbot_plugin_tavern.preset' not in sys.modules; "
            "assert 'astrbot' not in sys.modules; "
            "assert ap.DEFAULT_CHAPTER_THRESHOLD == 16"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_archive_window_table_high_and_other_levels(self):
        # T15: High level (keep=8, step=12)
        expected_high = {19: 0, 20: 12, 31: 12, 32: 24, 33: 24, 44: 36}
        for completed, expected_end in expected_high.items():
            self.assertEqual(archive_count(completed, "高"), expected_end)

        self.assertEqual(archive_count(100, "关闭"), 0)
        self.assertEqual(archive_count(0, "高"), 0)
        self.assertEqual(archive_count(-3, "高"), 0)
        self.assertEqual(archive_count(5, "短"), 0)
        self.assertEqual(archive_count(6, "短"), 4)
        self.assertEqual(archive_count(11, "标准"), 0)
        self.assertEqual(archive_count(12, "标准"), 8)
        self.assertEqual(archive_count(27, "超高"), 0)
        self.assertEqual(archive_count(28, "超高"), 16)

    def test_chapter_threshold_choices_and_fallback(self):
        self.assertEqual(chapter_threshold(None), DEFAULT_CHAPTER_THRESHOLD)
        self.assertEqual(chapter_threshold(""), DEFAULT_CHAPTER_THRESHOLD)
        self.assertEqual(chapter_threshold(99), DEFAULT_CHAPTER_THRESHOLD)
        self.assertEqual(chapter_threshold("invalid"), DEFAULT_CHAPTER_THRESHOLD)
        for choice in (12, 16, 24):
            self.assertEqual(chapter_threshold(choice), choice)
            self.assertEqual(chapter_threshold(str(choice)), choice)

    def test_fixture_without_legacy_chapters_full_table(self):
        # T15: identical keys, starting empty with threshold=16
        keys = make_keys(44)

        p19 = plan_archive("s", keys[:19], "高", {}, threshold=16)
        self.assertEqual(p19.archive_end, 0)
        self.assertEqual(p19.covered, ())
        self.assertEqual(p19.batches, ())
        self.assertEqual(p19.items, ())

        p20 = plan_archive("s", keys[:20], "高", {}, threshold=16)
        self.assertEqual(p20.archive_end, 12)
        self.assertEqual(p20.uncovered, ((0, 12),))
        self.assertEqual(p20.batches, ())
        self.assertEqual([(i.kind, i.start, i.end) for i in p20.items], [("excerpt", 0, 12)])

        p31 = plan_archive("s", keys[:31], "高", {}, threshold=16)
        self.assertEqual(p31.archive_end, 12)
        self.assertEqual(p31.batches, ())

        p32 = plan_archive("s", keys[:32], "高", {}, threshold=16)
        self.assertEqual(p32.archive_end, 24)
        self.assertEqual(p32.uncovered, ((0, 24),))
        self.assertEqual(len(p32.batches), 1)
        self.assertEqual((p32.batches[0].start, p32.batches[0].end), (0, 16))
        self.assertEqual(p32.batches[0].batch, batch_digest(keys, 0, 16))

        stored = {batch_digest(keys, 0, 16): "第一章：1到16"}
        p33 = plan_archive("s", keys[:33], "高", stored, threshold=16)
        self.assertEqual(p33.archive_end, 24)
        self.assertEqual([(c.start, c.end, c.legacy) for c in p33.covered], [(0, 16, False)])
        self.assertEqual(p33.uncovered, ((16, 24),))
        self.assertEqual(p33.batches, ())
        self.assertEqual(
            [(i.kind, i.start, i.end) for i in p33.items],
            [("chapter", 0, 16), ("excerpt", 16, 24)],
        )

        p44 = plan_archive("s", keys[:44], "高", stored, threshold=16)
        self.assertEqual(p44.archive_end, 36)
        self.assertEqual([(c.start, c.end) for c in p44.covered], [(0, 16)])
        self.assertEqual(p44.uncovered, ((16, 36),))
        self.assertEqual(len(p44.batches), 1)
        self.assertEqual((p44.batches[0].start, p44.batches[0].end), (16, 32))
        self.assertEqual(p44.next_batch.batch, batch_digest(keys, 16, 32))

    def test_fixture_with_legacy_1_to_12_chapter_same_keys(self):
        # T16: same keys as above, legacy chapter covers 1..12 (digest(keys[0:12]))
        keys = make_keys(44)
        legacy_key = batch_digest(keys, 0, 12)
        stored = {legacy_key: "旧第一章：1到12"}

        p20 = plan_archive("s", keys[:20], "高", stored, threshold=16)
        self.assertEqual(p20.archive_end, 12)
        self.assertEqual([(c.start, c.end, c.legacy) for c in p20.covered], [(0, 12, True)])
        self.assertEqual(p20.uncovered, ())
        self.assertEqual(p20.batches, ())

        p32 = plan_archive("s", keys[:32], "高", stored, threshold=16)
        self.assertEqual(p32.archive_end, 24)
        self.assertEqual([(c.start, c.end, c.legacy) for c in p32.covered], [(0, 12, True)])
        self.assertEqual(p32.uncovered, ((12, 24),))
        self.assertEqual(p32.batches, ())

        p44 = plan_archive("s", keys[:44], "高", stored, threshold=16)
        self.assertEqual(p44.archive_end, 36)
        self.assertEqual([(c.start, c.end, c.legacy) for c in p44.covered], [(0, 12, True)])
        self.assertEqual(p44.uncovered, ((12, 36),))
        self.assertEqual(len(p44.batches), 1)
        self.assertEqual((p44.batches[0].start, p44.batches[0].end), (12, 28))
        self.assertEqual(p44.batches[0].batch, batch_digest(keys, 12, 28))

    def test_short_gap_does_not_block_later_full_run_and_never_crosses_chapter(self):
        # T16: legacy chapter at [8..20) leaves short [0..8) before it and full [20..40) after it.
        keys = make_keys(50)
        mid_key = batch_digest(keys, 8, 20)
        plan = plan_archive(
            "s",
            keys,
            "高",
            {mid_key: "中间旧章"},
            threshold=16,
            archive_end=40,
        )
        self.assertEqual([(c.start, c.end, c.legacy) for c in plan.covered], [(8, 20, True)])
        self.assertEqual(plan.uncovered, ((0, 8), (20, 40)))
        self.assertEqual(len(plan.batches), 1)
        self.assertEqual((plan.batches[0].start, plan.batches[0].end), (20, 36))
        self.assertEqual(
            [(i.kind, i.start, i.end) for i in plan.items],
            [("excerpt", 0, 8), ("chapter", 8, 20), ("excerpt", 20, 40)],
        )

    def test_chapter_skips_blocks_legacy_cleared_range_from_resurrecting(self):
        # T16/T17: cleared legacy 1..12 must not be re-batched into 1..16
        keys = make_keys(44)
        cleared_legacy = {batch_digest(keys, 0, 12)}

        p32 = plan_archive("s", keys[:32], "高", {}, cleared_legacy, threshold=16)
        self.assertEqual([(s.start, s.end, s.legacy) for s in p32.skipped], [(0, 12, True)])
        self.assertEqual(p32.available_runs, ((12, 24),))
        self.assertEqual(p32.batches, ())

        p44 = plan_archive("s", keys[:44], "高", {}, cleared_legacy, threshold=16)
        self.assertEqual([(s.start, s.end, s.legacy) for s in p44.skipped], [(0, 12, True)])
        self.assertEqual(p44.available_runs, ((12, 36),))
        self.assertEqual([(b.start, b.end) for b in p44.batches], [(12, 28)])

    def test_edited_keys_do_not_match_old_chapter(self):
        # T16: modifying any turn inside the batch breaks the digest match
        keys = make_keys(32)
        old_key = batch_digest(keys, 0, 12)
        edited = list(keys)
        edited[5] = digest("s", "edited-turn-5")
        plan = plan_archive("s", edited, "高", {old_key: "旧章"}, threshold=16)
        self.assertEqual(plan.covered, ())
        self.assertEqual([(b.start, b.end) for b in plan.batches], [(0, 16)])

    def test_disabled_plan_emits_no_batches(self):
        keys = make_keys(44)
        plan = plan_archive("s", keys, "高", {}, threshold=16, enabled=False)
        self.assertEqual(plan.batches, ())
        self.assertIsNone(plan.next_batch)

    def test_threshold_12_and_24_behavior(self):
        keys = make_keys(32)
        p12_20 = plan_archive("s", keys[:20], "高", {}, threshold=12)
        self.assertEqual([(b.start, b.end) for b in p12_20.batches], [(0, 12)])

        p24_32 = plan_archive("s", keys[:32], "高", {}, threshold=24)
        self.assertEqual([(b.start, b.end) for b in p24_32.batches], [(0, 24)])

    def test_threshold_switching_with_cleared_legacy_12(self):
        # T16/T17: switching between 12/16/24 keeps cleared 1..12 permanently skipped.
        keys = make_keys(44)
        cleared_legacy = {batch_digest(keys, 0, 12)}

        # threshold=12: 32 turns (archive 24) -> 13..24; 44 turns (archive 36) -> 13..24, 25..36
        p12_32 = plan_archive("s", keys[:32], "高", {}, cleared_legacy, threshold=12)
        self.assertEqual([(b.start, b.end) for b in p12_32.batches], [(12, 24)])
        p12_44 = plan_archive("s", keys[:44], "高", {}, cleared_legacy, threshold=12)
        self.assertEqual([(b.start, b.end) for b in p12_44.batches], [(12, 24), (24, 36)])

        # threshold=16: 32 turns (archive 24) -> empty; 44 turns (archive 36) -> 13..28
        p16_32 = plan_archive("s", keys[:32], "高", {}, cleared_legacy, threshold=16)
        self.assertEqual(p16_32.batches, ())
        p16_44 = plan_archive("s", keys[:44], "高", {}, cleared_legacy, threshold=16)
        self.assertEqual([(b.start, b.end) for b in p16_44.batches], [(12, 28)])

        # threshold=24: 32 turns (archive 24) -> empty; 44 turns (archive 36) -> 13..36
        p24_32 = plan_archive("s", keys[:32], "高", {}, cleared_legacy, threshold=24)
        self.assertEqual(p24_32.batches, ())
        p24_44 = plan_archive("s", keys[:44], "高", {}, cleared_legacy, threshold=24)
        self.assertEqual([(b.start, b.end) for b in p24_44.batches], [(12, 36)])

    def test_build_gaps_keeps_mapping_contract(self):
        keys = make_keys(32)
        plan = plan_archive("s", keys, "高", {}, threshold=16)
        gaps = build_gaps(
            plan,
            lambda s, e: [{"sender": f"u{i}", "inputs": [f"in{i}"], "reply": f"re{i}"} for i in range(s, e)],
        )
        self.assertEqual(list(gaps), [plan.batches[0].batch])
        start, rows = gaps[plan.batches[0].batch]
        self.assertEqual(start, 0)
        self.assertEqual(len(rows), 16)

    def test_length_limits_for_chapters_and_summaries(self):
        text_900 = "中" * 900
        text_1500 = "章" * 1500
        self.assertEqual(len(sanitize_chapter_text(text_900)), 900)
        self.assertEqual(len(sanitize_chapter_text(text_1500)), CHAPTER_MAX_CHARS)
        self.assertEqual(sanitize_chapter_text("   "), "")
        self.assertEqual(sanitize_chapter_text("null"), "")

        summary_250 = "摘" * 250
        summary_400 = "要" * 400
        self.assertEqual(len(sanitize_summary_text(summary_250)), 250)
        self.assertEqual(len(sanitize_summary_text(summary_400)), SUMMARY_MAX_CHARS)


class PersistenceAndBackgroundTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Ledger(Path(temp.name) / "notes.sqlite3")
        self.cfg = {"mode": "开启", "archive": "高", "ledger": True, "chapters": True}
        self.ai = AsyncMock(
            return_value=SimpleNamespace(role="assistant", completion_text="中" * 900)
        )
        self.plugin = SimpleNamespace(
            config=self.cfg,
            ledger=self.db,
            lock=asyncio.Lock(),
            get_kv_data=AsyncMock(return_value=None),
            context=SimpleNamespace(
                llm_generate=self.ai,
                get_current_chat_provider_id=AsyncMock(return_value="offline"),
            ),
        )
        self.manager = Chapters(self.plugin)
        self.addAsyncCleanup(self.manager.close)

    def test_system_prompt_targets_450_to_900_chars(self):
        self.assertIn("450", SYSTEM)
        self.assertIn("900", SYSTEM)
        self.assertNotIn("最多四百字", SYSTEM)

    def test_ledger_preserves_900_char_chapter_and_250_char_summary(self):
        scope = "scope-len"
        chap_900 = "夏" * 900
        chap_1400 = "冬" * 1400
        sum_250 = "记" * 250
        sum_350 = "录" * 350

        self.assertEqual(self.db.fill(scope, "b1", chap_900), 1)
        self.assertEqual(self.db.fill(scope, "b2", chap_1400), 1)
        self.assertEqual(self.db.fill(scope, "b_empty", "   "), 0)

        self.db.save(
            scope,
            "k1",
            {"state": {}, "summary": sum_250, "batch": "b3", "chapter": chap_900},
        )
        self.db.save(scope, "k2", {"state": {}, "summary": sum_350})

        records, stored_chapters = self.db.load(scope)
        self.assertEqual(len(stored_chapters["b1"]), 900)
        self.assertEqual(len(stored_chapters["b2"]), CHAPTER_MAX_CHARS)
        self.assertEqual(len(stored_chapters["b3"]), 900)
        self.assertNotIn("b_empty", stored_chapters)
        self.assertEqual(len(records["k1"]["summary"]), 250)
        self.assertEqual(len(records["k2"]["summary"]), SUMMARY_MAX_CHARS)

    def test_ledger_skips_and_clear_semantics(self):
        scope = "scope-clear"
        self.db.fill(scope, "old12", "旧第一章")
        self.db.clear(scope, pending=("pending16",))
        self.assertEqual(self.db.chapters(scope), {})
        self.assertEqual(self.db.skips(scope), {"old12", "pending16"})
        self.assertFalse(self.db.missing(scope, "old12"))
        self.assertFalse(self.db.missing(scope, "pending16"))
        self.assertTrue(self.db.missing(scope, "fresh16"))

    def test_prompt_excludes_hidden_fields_and_private_media(self):
        rows = [
            {
                "sender": "小北",
                "inputs": ["paper boat?"],
                "reply": "有一颗星",
                "think_nya": "SECRET_THOUGHT",
                "raw_tool_args": {"token": "SECRET_TOKEN"},
                "media": ["private://image"],
            }
        ]
        rendered = prompt(rows)
        self.assertNotIn("SECRET_THOUGHT", rendered)
        self.assertNotIn("SECRET_TOKEN", rendered)
        self.assertNotIn("private://image", rendered)
        parsed = json.loads(rendered)
        self.assertEqual(set(parsed[0].keys()), {"sender", "inputs", "reply"})

    async def test_background_run_accepts_16_turn_batch_and_caps_at_1200(self):
        # T17: even when archive level is 高 (step=12), a 16-turn batch runs cleanly
        scope = "scope-16"
        rows = [
            {"sender": f"u{i}", "inputs": [f"in{i}"], "reply": f"re{i}"}
            for i in range(16)
        ]
        self.ai.return_value = SimpleNamespace(
            role="assistant", completion_text="文" * 1350
        )
        self.manager.submit(scope, "demo:FriendMessage:1", "bot1", {"b16": (0, rows)})
        await self.manager.jobs[scope]
        self.ai.assert_awaited_once()
        self.assertEqual(len(self.db.chapters(scope)["b16"]), CHAPTER_MAX_CHARS)

    async def test_background_run_skips_cleared_batch(self):
        scope = "scope-skip"
        rows = [
            {"sender": f"u{i}", "inputs": [f"in{i}"], "reply": f"re{i}"}
            for i in range(16)
        ]
        self.db.clear(scope, pending=("b16",))
        self.manager.submit(scope, "demo:FriendMessage:1", "bot1", {"b16": (0, rows)})
        await self.manager.jobs[scope]
        self.ai.assert_not_awaited()
        self.assertEqual(self.db.chapters(scope), {})

    def test_outstanding_sets_turn_skipped_before_project(self):
        seen = {}

        def fake_project(_self, turn, _messages, _allow_tool):
            seen["skipped"] = set(getattr(turn, "skipped", set()))
            turn.gaps.clear()

        history = [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
        ]
        with patch("astrbot_plugin_tavern.chapters.Preset.project", fake_project):
            outstanding(self.cfg, "scope-pass", json.dumps(history), {}, {}, {"legacy12"})

        self.assertEqual(seen.get("skipped"), {"legacy12"})

    async def test_restart_scan_passes_ledger_skips_to_outstanding(self):
        self.cfg["inspect_body"] = True
        origin = "demo:FriendMessage:12345"
        bot = "8888"
        scope = digest("mode_" + digest(bot, origin), "cid")
        self.db.clear(scope, pending=("legacy_skip_key",))
        conv = SimpleNamespace(
            user_id=origin,
            cid="cid",
            history=dumps(
                [
                    {"role": "user", "content": f"u{i}"}
                    if j == 0
                    else {"role": "assistant", "content": f"a{i}"}
                    for i in range(32)
                    for j in range(2)
                ]
            ),
        )
        self.plugin.context.conversation_manager = SimpleNamespace(
            get_filtered_conversations=AsyncMock(return_value=([conv], 1)),
            get_conversation=AsyncMock(return_value=conv),
        )
        captured = {}

        def fake_outstanding(cfg, s, hist, records, chaps, skipped=()):
            captured["scope"] = s
            captured["skipped"] = set(skipped)
            return {}

        with (
            patch(
                "astrbot_plugin_tavern.chapters.chapter_import.scopes",
                return_value={scope: f"private:{bot}:12345"},
            ),
            patch(
                "astrbot_plugin_tavern.chapters.outstanding",
                side_effect=fake_outstanding,
            ),
        ):
            await self.manager.scan()

        self.assertEqual(captured.get("scope"), scope)
        self.assertIn("legacy_skip_key", captured.get("skipped", set()))
        self.assertFalse(self.manager.jobs)


if __name__ == "__main__":
    unittest.main()
