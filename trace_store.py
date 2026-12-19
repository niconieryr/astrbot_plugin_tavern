"""Persistent inspection records, independent of the summary ledger."""

import json
import os
import sqlite3
import threading
import zlib
from pathlib import Path


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def question(body):
    for m in reversed(body.get("contents") or body.get("contexts") or []):
        if not isinstance(m, dict) or m.get("role") not in ("user", "tool"):
            continue
        parts = m.get("parts") or m.get("content") or []
        for p in reversed(parts if isinstance(parts, list) else [parts]):
            if isinstance(p, dict):
                f = p.get("functionResponse") or p.get("function_response")
                if f:
                    if f.get("name") != "soliumbra_reply":
                        continue
                    p = (f.get("response") or {}).get("content")
                else:
                    p = p.get("text")
            if isinstance(p, str) and p.lstrip().startswith("{"):
                try:
                    obj = json.loads(p)
                except (ValueError, RecursionError):
                    continue
                if isinstance(obj.get("user_input"), str):
                    sender = obj.get("sender") or {}
                    return obj["user_input"], str(
                        sender.get("name") or ""
                    ) if isinstance(sender, dict) else ""
    return "", ""


class TraceStore:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        if path:
            path = Path(path)
            path.touch(mode=0o600, exist_ok=True)
            if os.name == "posix":
                path.chmod(0o600)
        self.db = sqlite3.connect(
            path or ":memory:", timeout=2, check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS conversations(
          seq INTEGER PRIMARY KEY, turn_id TEXT UNIQUE, at INTEGER, scope TEXT,
          question TEXT, sender TEXT, answer TEXT, transport TEXT, steps INTEGER,
          tools INTEGER, latest TEXT, revision INTEGER, finished INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS changes ON conversations(revision);
        CREATE TABLE IF NOT EXISTS requests(
          detail_id TEXT PRIMARY KEY, turn_id TEXT, step INTEGER,
          meta BLOB, payload BLOB, UNIQUE(turn_id,step)
        );
        """)

    def bump(self, uid):
        self.db.execute(
            "UPDATE conversations SET revision=(SELECT coalesce(max(revision),0)+1 FROM conversations) WHERE turn_id=?",
            (uid,),
        )

    def save(self, step, data, *, initial=False):
        raw = zlib.compress(encode(data), 1)
        key, uid, idx = step["detail_id"], step["turn_id"], step["step"]
        meta = encode(step)
        with self.lock, self.db:
            if initial:
                q, sender = question(data["request"])
                self.db.execute(
                    """INSERT OR IGNORE INTO conversations
                (turn_id,at,scope,question,sender,steps,tools) VALUES(?,?,?,?,?,0,0)""",
                    (uid, step["at"], step["scope"], q, sender),
                )
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO requests VALUES(?,?,?,?,?)",
                    (key, uid, idx, meta, raw),
                )
                if not cur.rowcount:
                    return
                calls = sum(
                    not c.get("reply") and not c.get("blocked")
                    for c in data["output"].get("calls", [])
                )
                self.db.execute(
                    """UPDATE conversations SET tools=tools+? WHERE turn_id=?""",
                    (calls, uid),
                )
                self.db.execute(
                    """UPDATE conversations SET steps=?,latest=?,transport=?,answer=?
                   WHERE turn_id=? AND steps<?""",
                    (
                        idx,
                        key,
                        step["transport"],
                        data["output"].get("visible", ""),
                        uid,
                        idx,
                    ),
                )
            else:
                self.db.execute(
                    "UPDATE requests SET meta=?,payload=? WHERE detail_id=?",
                    (meta, raw, key),
                )
            self.bump(uid)

    def finish(self, step):
        if not step.get("detail_id"):
            return
        with self.lock, self.db:
            self.db.execute(
                "UPDATE requests SET meta=? WHERE detail_id=?",
                (encode(step), step["detail_id"]),
            )
            self.db.execute(
                "UPDATE conversations SET finished=1 WHERE turn_id=?",
                (step["turn_id"],),
            )
            self.bump(step["turn_id"])

    def feed(self, before=0, since=0, limit=20):
        with self.lock:
            if since:
                rows = self.db.execute(
                    "SELECT * FROM conversations WHERE revision>? ORDER BY revision LIMIT ?",
                    (since, limit + 1),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM conversations WHERE seq<? ORDER BY seq DESC LIMIT ?",
                    (before or 2**63 - 1, limit + 1),
                ).fetchall()
            result = [dict(row) for row in rows[:limit]]
            return dict(
                turns=result,
                more=len(rows) > limit,
                revision=max([since] + [r["revision"] for r in result]),
            )

    def get(self, key):
        with self.lock:
            row = self.db.execute(
                "SELECT payload FROM requests WHERE detail_id=?", (key,)
            ).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def steps(self, key):
        with self.lock:
            return [
                {**json.loads(r[0]), "available": True}
                for r in self.db.execute(
                    "SELECT meta FROM requests WHERE turn_id=(SELECT turn_id FROM requests WHERE detail_id=?) ORDER BY step",
                    (key,),
                )
            ]

    def import_previous(self, folder):
        items = []
        for file in folder.glob("*.json"):
            obj = json.loads(file.read_bytes())
            if file.stem != obj["step"]["detail_id"]:
                raise ValueError("invalid detail id")
            items.append(obj)
        last = {}
        for item in sorted(
            items, key=lambda item: (item["step"]["at"], item["step"]["step"])
        ):
            s = item["step"]
            self.save(s, item["data"], initial=True)
            last[s["turn_id"]] = s
        for s in last.values():
            self.finish(s)
        return len(items)

    def close(self):
        with self.lock:
            self.db.close()
