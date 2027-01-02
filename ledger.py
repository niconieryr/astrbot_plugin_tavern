"""Durable chapters and bounded snapshots. No transcripts or model signatures."""

import json
import sqlite3
import time
from contextlib import closing

from .archive_plan import sanitize_chapter_text, sanitize_summary_text


class Ledger:
    def __init__(self, path):
        self.path = path

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute(
            "CREATE TABLE IF NOT EXISTS notes(scope TEXT, fingerprint TEXT, updated INTEGER, note TEXT, PRIMARY KEY(scope,fingerprint))"
        )
        db.execute("CREATE INDEX IF NOT EXISTS expiry ON notes(updated)")
        db.execute("""CREATE TABLE IF NOT EXISTS chapters(
            scope TEXT, batch TEXT, chapter TEXT NOT NULL, source TEXT NOT NULL,
            created INTEGER, PRIMARY KEY(scope,batch))""")
        db.execute("""CREATE TABLE IF NOT EXISTS chapter_imports(
            scope TEXT PRIMARY KEY)""")
        db.execute("""CREATE TABLE IF NOT EXISTS chapter_skips(
            scope TEXT, batch TEXT, PRIMARY KEY(scope,batch))""")
        return db

    def migrate(self):
        """Rescue legacy summaries before any expired snapshots can be pruned."""
        with closing(self.connect()) as db, db:
            db.execute("""INSERT OR IGNORE INTO chapters
                SELECT scope,json_extract(note,'$.batch'),json_extract(note,'$.chapter'),
                       'legacy',updated FROM notes
                WHERE json_valid(note) AND length(json_extract(note,'$.batch'))=64
                    AND length(trim(json_extract(note,'$.chapter')))>0
                ORDER BY updated DESC""")
            return db.total_changes

    def chapters(self, scope):
        with closing(self.connect()) as db:
            return dict(
                db.execute("SELECT batch,chapter FROM chapters WHERE scope=?", (scope,))
            )

    def skips(self, scope):
        with closing(self.connect()) as db:
            return {
                row[0]
                for row in db.execute(
                    "SELECT batch FROM chapter_skips WHERE scope=?", (scope,)
                )
            }

    def load(self, scope):
        return self.read(scope), self.chapters(scope)

    def missing(self, scope, batch):
        with closing(self.connect()) as db:
            return not db.execute(
                """SELECT 1 FROM chapters WHERE scope=? AND batch=?
                   UNION ALL SELECT 1 FROM chapter_skips WHERE scope=? AND batch=?""",
                (scope, batch, scope, batch),
            ).fetchone()

    def imported(self, scope):
        with closing(self.connect()) as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM chapter_imports WHERE scope=?", (scope,)
                ).fetchone()
            )

    def restore(self, scope, chapters):
        with closing(self.connect()) as db, db:
            if not db.execute(
                "INSERT OR IGNORE INTO chapter_imports VALUES (?)", (scope,)
            ).rowcount:
                return 0
            rows = [
                (scope, batch, clean_text, "inspection", int(time.time()))
                for batch, text in chapters.items()
                if (clean_text := sanitize_chapter_text(text))
            ]
            db.executemany(
                "INSERT OR IGNORE INTO chapters VALUES (?,?,?,?,?)",
                rows,
            )
            return db.total_changes - 1

    def fill(self, scope, batch, chapter):
        clean_text = sanitize_chapter_text(chapter)
        if not clean_text:
            return 0
        with closing(self.connect()) as db, db:
            return db.execute(
                "INSERT OR IGNORE INTO chapters VALUES (?,?,?,?,?)",
                (scope, batch, clean_text, "generated", int(time.time())),
            ).rowcount

    def read(self, scope):
        with closing(self.connect()) as db:
            records = {}
            for k, raw in db.execute(
                "SELECT fingerprint,note FROM notes WHERE scope=? AND updated>=? ORDER BY updated DESC LIMIT 128",
                (scope, int(time.time()) - 30 * 86400),
            ):
                item = json.loads(raw)
                item["state"] = {
                    name: tuple(pair) for name, pair in item["state"].items()
                }
                records[k] = item
            return records

    def save(self, scope, key, note):
        now = int(time.time())
        with closing(self.connect()) as db, db:
            note = dict(note)
            batch, chapter = note.pop("batch", ""), note.pop("chapter", "")
            clean_chapter = sanitize_chapter_text(chapter)
            if batch and clean_chapter:
                db.execute(
                    """INSERT INTO chapters VALUES (?,?,?,?,?)
                    ON CONFLICT(scope,batch) DO UPDATE SET chapter=excluded.chapter,
                        source=excluded.source,created=excluded.created""",
                    (scope, batch, clean_chapter, "reply", now),
                )
            if isinstance(note.get("summary"), str):
                note["summary"] = sanitize_summary_text(note["summary"])
            db.execute("DELETE FROM notes WHERE updated<?", (now - 30 * 86400,))
            db.execute(
                "INSERT OR REPLACE INTO notes VALUES (?,?,?,?)",
                (scope, key, now, json.dumps(note, ensure_ascii=False)),
            )
            for clause, args, limit in (
                ("WHERE scope=?", (scope,), 128),
                ("", (), 2048),
            ):
                db.execute(
                    f"DELETE FROM notes WHERE rowid IN (SELECT rowid FROM notes {clause} ORDER BY updated DESC,rowid DESC LIMIT -1 OFFSET {limit})",
                    args,
                )

    def rebuild(self, scope):
        with closing(self.connect()) as db, db:
            rows = db.execute(
                "SELECT fingerprint,note FROM notes WHERE scope=?", (scope,)
            ).fetchall()
            for key, raw in rows:
                item = json.loads(raw)
                item.pop("fields", None)
                item.pop("base_key", None)
                db.execute(
                    "UPDATE notes SET note=? WHERE scope=? AND fingerprint=?",
                    (json.dumps(item, ensure_ascii=False), scope, key),
                )

    def clear(self, scope, pending=()):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM notes WHERE scope=?", (scope,))
            # Keep only irreversible batch fingerprints so a later reload or
            # chat does not silently re-generate deliberately deleted chapters.
            db.execute(
                "INSERT OR IGNORE INTO chapter_skips SELECT scope,batch FROM chapters WHERE scope=?",
                (scope,),
            )
            db.executemany(
                "INSERT OR IGNORE INTO chapter_skips VALUES (?,?)",
                [(scope, batch) for batch in pending],
            )
            db.execute("DELETE FROM chapters WHERE scope=?", (scope,))
            db.execute("INSERT OR IGNORE INTO chapter_imports VALUES (?)", (scope,))
