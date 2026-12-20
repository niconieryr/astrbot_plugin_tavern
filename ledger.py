"""Bounded per-conversation auxiliary state. No transcripts or model signatures."""

import json
import sqlite3
import time
from contextlib import closing


class Ledger:
    def __init__(self, path):
        self.path = path

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute(
            "CREATE TABLE IF NOT EXISTS notes(scope TEXT, fingerprint TEXT, updated INTEGER, note TEXT, PRIMARY KEY(scope,fingerprint))"
        )
        db.execute("CREATE INDEX IF NOT EXISTS expiry ON notes(updated)")
        return db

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

    def clear(self, scope):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM notes WHERE scope=?", (scope,))
