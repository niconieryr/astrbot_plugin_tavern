import asyncio
import json
import sqlite3
import tempfile
import unittest
import zlib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot_plugin_tavern import chapter_import
from astrbot_plugin_tavern.chapters import Chapters, outstanding
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Preset, Turn, digest, dumps

ORIGIN = "demo:FriendMessage:12345"
BOT = "8888"
SCOPE = digest("mode_" + digest(BOT, ORIGIN), "cid")


def history(count):
    return [
        {"role": role, "content": f"{role}-{i}"}
        for i in range(count)
        for role in ("user", "assistant")
    ]


def trace(path, scope, rows, text):
    parts = []
    for i, (user, reply) in enumerate(zip(rows[::2], rows[1::2], strict=True)):
        data = {"user_input": user["content"]}
        if not i:
            data["context"] = "init_world"
        parts.append(
            {
                "functionResponse": {
                    "name": "soliumbra_reply" if i else "context",
                    "response": {"content": dumps(data)},
                }
            }
        )
        parts.append(
            {
                "functionCall": {
                    "name": "soliumbra_reply",
                    "args": {"game_content": reply["content"]},
                }
            }
        )
    parts.append(
        {
            "functionResponse": {
                "name": "context",
                "response": {
                    "content": dumps(
                        {"context": "sync", "chapter_request": f"最早的 {len(rows) // 2} 轮"}
                    )
                },
            }
        }
    )
    first = {"request": {"contents": [{"parts": parts}]}}
    last = {"output": {"chapter": text}}
    meta = {"scope_ref": scope, "stats": {"archived": 0, "recent": len(rows) // 2 + 1}}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS conversations(seq INTEGER PRIMARY KEY,turn_id TEXT, room TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS requests(turn_id TEXT,step INTEGER,meta BLOB,payload BLOB)"
        )
        db.execute(
            "INSERT INTO conversations(turn_id,room) VALUES(?,?)",
            (scope, "private:8888:12345"),
        )
        for step, body in enumerate([first, last], 1):
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,?)",
                (
                    scope,
                    step,
                    dumps(meta).encode(),
                    zlib.compress(dumps(body).encode()),
                ),
            )


class ChapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Ledger(Path(temp.name) / "notes.sqlite3")
        self.cfg = {"mode": "开启", "archive": "短", "ledger": True, "chapters": True}
        self.ai = AsyncMock(
            return_value=SimpleNamespace(role="assistant", completion_text="补写总结")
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

    def project(self, count, **cfg):
        records, chapters = self.db.load(SCOPE)
        t = Turn(
            {**self.cfg, **cfg},
            SCOPE,
            {},
            [],
            "cid",
            None,
            records=records,
            chapters=chapters,
        )
        Preset().project(t, history(count) + [{"role": "user", "content": "new"}], True)
        return t

    def test_survives_snapshot_expiry_reload_and_rebuild(self):
        # v1.0: 16-pair chapter threshold; archive="短" archives 16 pairs at >= 18 completed.
        t = self.project(18)
        self.assertEqual(len(t.gaps), 1)
        batch_key = next(iter(t.gaps))
        self.assertFalse(t.chapter_key)
        Preset().remember(t, "assistant-18", "小结", "")
        self.db.save(SCOPE, *t.pending)
        self.assertTrue(self.db.fill(SCOPE, batch_key, "第一章"))
        self.assertNotIn("第一章", dumps(self.db.read(SCOPE)))
        with patch("time.time", return_value=9999999999):
            self.db.save(SCOPE, "new", {"state": {}})
            self.db.rebuild(SCOPE)
            self.db = Ledger(self.db.path)
            self.assertEqual(len(self.db.read(SCOPE)), 1)
            self.assertEqual(self.project(140).stats["chapters"], 1)
            self.assertEqual(self.project(18).stats["archive_excerpts"], 0)
            self.assertFalse(self.project(18).chapter_key)
            self.assertEqual(self.db.chapters("other"), {})
            self.assertFalse(self.project(18, chapters=False).gaps)
            self.assertFalse(self.project(18, ledger=False).gaps)
            self.db.clear(SCOPE)
            self.assertFalse(self.db.chapters(SCOPE))
            self.assertFalse(self.db.missing(SCOPE, batch_key))
            self.assertEqual(self.db.restore(SCOPE, {batch_key: "旧章"}), 0)

    def test_legacy_migration_is_idempotent(self):
        # Legacy 4-pair batch saved in notes table must still migrate and be reused.
        keys = [digest(SCOPE, f"user-{i}", f"assistant-{i}") for i in range(4)]
        key = digest(keys)
        note = dumps({"state": {}, "batch": key, "chapter": "旧版"})
        with closing(self.db.connect()) as db, db:
            db.execute("INSERT INTO notes VALUES(?,?,?,?)", (SCOPE, "before", 1, note))
        self.assertEqual(self.db.migrate(), 1)
        self.assertEqual(self.db.migrate(), 0)
        self.assertEqual(self.project(6).stats["chapters"], 1)
        self.assertFalse(self.db.fill(SCOPE, key, "覆盖"))
        self.assertEqual(self.db.chapters(SCOPE)[key], "旧版")

    async def test_startup_restores_then_generates_only_missing_batches(self):
        self.cfg["inspect_body"] = True
        trace(self.manager.path, SCOPE, history(16), "找回第一章")
        trace(self.manager.path, digest("other"), history(16), "别人的")
        # 16 pairs restored from trace + 16 new pairs (16..32) => 1 background batch
        conv = SimpleNamespace(user_id=ORIGIN, cid="cid", history=dumps(history(34)))
        self.plugin.context.conversation_manager = SimpleNamespace(
            get_filtered_conversations=AsyncMock(return_value=([conv], 1)),
            get_conversation=AsyncMock(return_value=conv),
        )
        await self.manager.start()
        await self.manager.bootstrap
        await asyncio.gather(*self.manager.jobs.values())
        self.assertCountEqual(
            self.db.chapters(SCOPE).values(), ["找回第一章", "补写总结"]
        )
        self.ai.assert_awaited_once()
        args = self.ai.await_args.kwargs
        self.assertEqual(set(args), {"prompt", "system_prompt", "chat_provider_id"})
        self.assertEqual(
            [r["inputs"] for r in json.loads(args["prompt"])],
            [[f"user-{i}"] for i in range(16, 32)],
        )
        self.assertEqual(self.project(34).stats["archive_excerpts"], 0)
        await self.manager.scan()
        self.assertFalse(self.manager.jobs)

    def test_transcript_edits_do_not_reuse_stale_chapters(self):
        # Record a 16-pair chapter trace; editing reply still matches
        # user-key batch; editing user invalidates it.
        trace(self.manager.path, SCOPE, history(16), "只适用于原文")
        edited = history(22)
        edited[1]["content"] = "新回答"
        gaps = outstanding(self.cfg, SCOPE, dumps(edited), {}, {})
        restored = chapter_import.recover(self.manager.path, SCOPE, gaps)
        expected_key = digest([digest(SCOPE, f"user-{i}", f"assistant-{i}") for i in range(16)])
        self.assertIn(expected_key, restored)
        self.assertTrue(restored.keys().isdisjoint(gaps))
        edited[0]["content"] = "新输入"
        gaps = outstanding(self.cfg, SCOPE, dumps(edited), {}, {})
        self.assertFalse(chapter_import.recover(self.manager.path, SCOPE, gaps))

    async def test_empty_retries_and_concurrent_submissions_coalesce(self):
        t = self.project(18)
        batch_key = next(iter(t.gaps))
        self.ai.side_effect = [
            SimpleNamespace(role="assistant", completion_text=" "),
            SimpleNamespace(role="assistant", completion_text="有效"),
        ]
        with patch("astrbot_plugin_tavern.chapters.asyncio.sleep", new=AsyncMock()):
            for _ in range(2):
                self.manager.submit(SCOPE, ORIGIN, BOT, t.gaps)
            await self.manager.jobs[SCOPE]
        self.assertEqual(self.ai.await_count, 2)
        self.assertEqual(self.db.chapters(SCOPE), {batch_key: "有效"})
        self.manager.submit(SCOPE, ORIGIN, BOT, t.gaps)
        await self.manager.jobs[SCOPE]
        self.assertEqual(self.ai.await_count, 2)

    async def test_cancel_during_generation(self):
        entered = asyncio.Event()

        async def wait(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.ai.side_effect = wait
        self.manager.submit(SCOPE, ORIGIN, BOT, self.project(18).gaps)
        task = self.manager.jobs[SCOPE]
        await asyncio.wait_for(entered.wait(), 3)
        self.manager.cancel(SCOPE)
        self.db.clear(SCOPE)
        await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(self.db.chapters(SCOPE))
        self.assertFalse(self.manager.jobs)
