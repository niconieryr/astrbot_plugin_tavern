"""Persistent inspection records, independent of the summary ledger."""

import asyncio
import json
import os
import re
import sqlite3
import threading
import zlib
from contextlib import contextmanager
from pathlib import Path

from .input_view import describe, input_steps, new_inputs
from .message_time import timing_fields, user_time
from .qq_context import valid_id

WAKE_INPUT = "【系统触发：安安主动联系，本轮无用户来信】"
WAKE_SENDER = "酒馆系统触发"
SUMMARY_STORE_LIMIT = 300
_HIDDEN_TAG = re.compile(
    r"<(think|thinking|think_nya|thought|reasoning|analysis)\b[^>]*>.*?(?:</\1\s*>|$)",
    re.IGNORECASE | re.DOTALL,
)
_PRIVATE_KEY = re.compile(r"^think_?nya$|^reasoning(?:_?content)?$|^analysis$", re.IGNORECASE)


def _strip_private(value, depth=0):
    """Defense-in-depth backend stripping before persisting trace payloads."""
    if depth > 36:
        return "〔层级过深〕"
    if isinstance(value, dict):
        if value.get("thought") is True or value.get("type") == "think":
            return "〔已隐藏〕"
        return {
            key: "〔已隐藏〕" if _PRIVATE_KEY.fullmatch(str(key)) else _strip_private(v, depth + 1)
            for key, v in value.items()
        }
    if isinstance(value, list):
        return [_strip_private(v, depth + 1) for v in value]
    if isinstance(value, str) and "<" in value:
        return _HIDDEN_TAG.sub("〔已隐藏〕", value)
    return value


def room_id(bot, group, sender, scope):
    target = group or sender
    if not valid_id(bot) or not valid_id(target):
        return "legacy:" + scope
    return f"{'group' if group else 'private'}:{bot}:{target}"


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def contact_actions(steps):
    """Only name observable actions. Never retain tool arguments or reasoning."""
    actions = []
    for step in steps:
        if step.get("speech"):
            actions.append("say")
        actions.extend(
            name
            for name in step.get("tools", [])
            if isinstance(name, str) and name != "soliumbra_reply"
        )
        if step.get("transport") in ("结构化回复", "纯文本"):
            actions.append("say")
    return [name[:64] for name in actions[:16]]


class TraceStore:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self._listeners = {}
        self.plugin_data = Path(path).parent.parent if path else None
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
          tools INTEGER, latest TEXT, revision INTEGER, finished INTEGER DEFAULT 0,
          room TEXT
        );
        CREATE INDEX IF NOT EXISTS changes ON conversations(revision);
        CREATE INDEX IF NOT EXISTS scope_sequence ON conversations(scope,seq);
        CREATE TABLE IF NOT EXISTS requests(
          detail_id TEXT PRIMARY KEY, turn_id TEXT, step INTEGER,
          meta BLOB, payload BLOB, UNIQUE(turn_id,step)
        );
        CREATE TABLE IF NOT EXISTS room_names(room TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE IF NOT EXISTS pictures(
          id TEXT PRIMARY KEY, width INTEGER, height INTEGER, preview BLOB, thumb BLOB
        );
        CREATE TABLE IF NOT EXISTS picture_links(
          detail_id TEXT, msg INTEGER, part INTEGER, kind TEXT, slot INTEGER,
          at INTEGER, picture TEXT, PRIMARY KEY(detail_id,msg,part)
        );
        CREATE INDEX IF NOT EXISTS links_picture ON picture_links(picture);
        """)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if "room" not in {
                r[1] for r in self.db.execute("PRAGMA table_info(conversations)")
            }:
                self.db.execute("ALTER TABLE conversations ADD COLUMN room TEXT")
                # Preserve original snapshots. Older versions kept only a short
                # scope on the turn, then added a full reference to step metadata.
                rows = self.db.execute("""
                    SELECT c.seq,c.scope,r.meta FROM conversations c
                    LEFT JOIN requests r ON r.turn_id=c.turn_id AND r.step=1
                """)
                refs = {}
                legacy = []
                for seq, short, meta in rows:
                    ref = json.loads(meta).get("scope_ref") if meta else None
                    if ref:
                        refs.setdefault(short, set()).add(ref)
                    legacy.append((seq, short, ref))
                for seq, short, ref in legacy:
                    matches = refs.get(short, set())
                    if not ref and len(matches) == 1:
                        ref = next(iter(matches))
                    self.db.execute(
                        "UPDATE conversations SET room=? WHERE seq=?",
                        ("legacy:" + (ref or short), seq),
                    )
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS room_sequence ON conversations(room,seq)"
            )
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS room_changes ON conversations(room,revision)"
            )
            self._init_contacts()

    def _init_contacts(self):
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='contacts'"
        ).fetchone():
            self.db.execute(
                "UPDATE contacts SET result='上次运行中断' WHERE result='生成中'"
            )
            return
        self.db.execute("""
            CREATE TABLE contacts(
                turn_id TEXT PRIMARY KEY, at REAL, origin TEXT, trigger TEXT,
                topic TEXT, result TEXT, sent INTEGER, summary TEXT, actions BLOB
            )
        """)
        self.db.execute("CREATE INDEX contact_time ON contacts(at DESC)")
        # Only pre-upgrade snapshots lack an explicit turn marker. The old
        # synthetic input has both a dedicated sender and an exact message.
        for uid, at, latest, meta in self.db.execute(
            """SELECT c.turn_id,c.at,c.latest,r.meta FROM conversations c
               JOIN requests r ON r.turn_id=c.turn_id AND r.step=1
               WHERE c.room LIKE 'private:%' AND c.sender=? AND c.question=?""",
            (WAKE_SENDER, WAKE_INPUT),
        ):
            actions = []
            try:
                at = user_time(json.loads(meta)) or at
                output = self.get(latest)["output"]
                summary = output.get("summary", "")
                actions = contact_actions(self.steps(latest))
            except (ValueError, TypeError, KeyError, AttributeError, zlib.error):
                summary = ""
            self.db.execute(
                """INSERT INTO contacts(turn_id,at,trigger,result,summary,actions)
                   VALUES(?,?,'历史记录','发送状态未知',?,?)""",
                (
                    uid,
                    at,
                    summary[:SUMMARY_STORE_LIMIT] if isinstance(summary, str) else "",
                    encode(actions),
                ),
            )

    def record_contact(self, entry):
        with self.lock, self.db:
            self.db.execute(
                """INSERT INTO contacts(turn_id,at,origin,trigger,topic,result,sent)
                   VALUES(:turn_id,:at,:origin,:trigger,:topic,:result,:sent)
                   ON CONFLICT(turn_id) DO UPDATE SET result=excluded.result,
                       sent=excluded.sent WHERE contacts.result='生成中'""",
                entry,
            )

    def contacts(self, inspect):
        # Read bounded previews, never decode full request bodies on a poll.
        with self.lock:
            if not inspect:
                return [
                    dict(r)
                    for r in self.db.execute("""
                        SELECT at,origin,trigger,result,sent FROM contacts
                        WHERE origin IS NOT NULL ORDER BY at DESC LIMIT 100
                    """)
                ]
            return [
                dict(r, actions=json.loads(r["actions"] or "[]"))
                for r in self.db.execute("""
                    SELECT h.at,h.origin,h.trigger,h.topic,h.result,h.sent,
                           c.turn_id,c.room,n.name,h.actions,h.summary,
                           CASE WHEN NOT coalesce(length(h.summary),0)
                                THEN substr(c.answer,1,120) END AS excerpt
                    FROM contacts h LEFT JOIN conversations c USING(turn_id)
                    LEFT JOIN room_names n ON n.room=c.room
                    ORDER BY h.at DESC LIMIT 100
                """)
            ]

    def bind_room(self, scope, room, name=""):
        """Link a verified AstrBot conversation to its QQ chat, never by nickname."""
        with self.lock, self.db:
            self._bind_room(scope, room, name)

    def _bind_room(self, scope, room, name):
        if room.startswith("legacy:"):
            return
        self.db.execute(
            "UPDATE conversations SET room=? WHERE room=?",
            (room, "legacy:" + scope),
        )
        if name:
            self.db.execute(
                "INSERT OR REPLACE INTO room_names VALUES(?,?)", (room, name)
            )

    def rooms(self):
        with self.lock:
            return [
                dict(r)
                for r in self.db.execute("""
                SELECT c.room AS id, coalesce(n.name,'') AS name, c.turns, latest_row.at AS at
                FROM (SELECT room, count(*) AS turns, max(seq) AS latest
                      FROM conversations GROUP BY room) c
                JOIN conversations latest_row ON latest_row.seq=c.latest
                LEFT JOIN room_names n ON c.room=n.room ORDER BY c.latest DESC
            """)
            ]

    @contextmanager
    def listen(self):
        """Keep only one pending wake-up per open view, never message data."""
        event = asyncio.Event()
        with self.lock:
            self._listeners[event] = asyncio.get_running_loop()
        try:
            yield event
        finally:
            with self.lock:
                self._listeners.pop(event, None)

    def notify(self):
        # SQLite writes, including image delivery, can run on a worker thread.
        with self.lock:
            for event, loop in tuple(self._listeners.items()):
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:
                    self._listeners.pop(event, None)

    def bump(self, uid):
        self.db.execute(
            "UPDATE conversations SET revision=(SELECT coalesce(max(revision),0)+1 FROM conversations) WHERE turn_id=?",
            (uid,),
        )
        self.notify()

    def has_picture(self, key):
        with self.lock:
            return bool(
                self.db.execute("SELECT 1 FROM pictures WHERE id=?", (key,)).fetchone()
            )

    def picture(self, room, key, full):
        # Media is never served by path, and a reference in this room is required.
        field = "preview" if full else "thumb"
        with self.lock:
            row = self.db.execute(
                f"""
                SELECT {field} FROM pictures WHERE id=? AND EXISTS (
                    SELECT 1 FROM picture_links JOIN requests USING(detail_id)
                    JOIN conversations USING(turn_id) WHERE room=? AND picture=?
                )""",
                (key, room, key),
            ).fetchone()
            return row[0] if row else None

    def _link(self, key, msg, part, kind, slot, at, picture, values):
        if values is not None:
            self.db.execute(
                "INSERT OR IGNORE INTO pictures VALUES(?,?,?,?,?)", (picture, *values)
            )
        self.db.execute(
            "INSERT OR IGNORE INTO picture_links VALUES(?,?,?,?,?,?,?)",
            (key, msg, part, kind, slot, at, picture),
        )

    def sent_picture(self, key, at, item):
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT turn_id FROM requests WHERE detail_id=?", (key,)
            ).fetchone()
            if not row:
                return
            existing = self.db.execute(
                """
                SELECT picture FROM picture_links JOIN requests USING(detail_id)
                WHERE turn_id=? AND msg=-1""",
                (row[0],),
            ).fetchall()
            if any(r[0] == item[0] for r in existing):
                return
            self._link(key, -1, len(existing), "sent", -1, at, *item)
            self.bump(row[0])

    def images(self, uid):
        with self.lock:
            return [
                dict(r)
                for r in self.db.execute(
                    """
                SELECT detail_id,step,msg,part,kind,slot,at,picture AS id,width,height
                FROM picture_links JOIN requests USING(detail_id)
                JOIN pictures ON picture=pictures.id WHERE turn_id=?
                ORDER BY step,msg,
                    CASE WHEN part<0 THEN (-part)/65536 ELSE part END,abs(part)""",
                    (uid,),
                )
            ]

    def save(self, step, data, *, initial=False, room=None, name="", pictures=()):
        data = _strip_private(data)
        raw = zlib.compress(encode(data), 1)
        key, uid, idx = step["detail_id"], step["turn_id"], step["step"]
        meta = encode(step)
        with self.lock, self.db:
            if initial:
                view = describe(data["request"])
                scope = step.get("scope_ref") or step["scope"]
                room = room or "legacy:" + scope
                if idx == 1:
                    self._bind_room(scope, room, name)
                self.db.execute(
                    """INSERT OR IGNORE INTO conversations
                (turn_id,at,scope,question,sender,steps,tools,room) VALUES(?,?,?,?,?,0,0,?)""",
                    (
                        uid,
                        step["at"],
                        step["scope"],
                        view.get("question", ""),
                        view.get("sender", ""),
                        room,
                    ),
                )
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO requests VALUES(?,?,?,?,?)",
                    (key, uid, idx, meta, raw),
                )
                if not cur.rowcount:
                    return
                if step.get("proactive"):
                    summary = data["output"].get("summary", "")
                    self.db.execute(
                        "UPDATE contacts SET summary=?,actions=? WHERE turn_id=?",
                        (
                            summary.strip()[:SUMMARY_STORE_LIMIT] if isinstance(summary, str) else "",
                            encode(contact_actions(self.steps(key))),
                            uid,
                        ),
                    )
                for record in pictures:
                    self._link(key, *record)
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

    def finish(self, step, media=None):
        if not step.get("detail_id"):
            return
        with self.lock, self.db:
            if media and (data := self.get(step["detail_id"])):
                data["media"] = media
                self.db.execute(
                    "UPDATE requests SET payload=? WHERE detail_id=?",
                    (zlib.compress(encode(data), 1), step["detail_id"]),
                )
            self.db.execute(
                "UPDATE requests SET meta=? WHERE detail_id=?",
                (encode(step), step["detail_id"]),
            )
            self.db.execute(
                "UPDATE conversations SET finished=1 WHERE turn_id=?",
                (step["turn_id"],),
            )
            self.bump(step["turn_id"])

    def feed(self, before=0, since=0, limit=20, *, room=None, focus=""):
        with self.lock:
            if room is None:
                rooms = self.rooms()
                room = rooms[0]["id"] if rooms else ""
            # Jump directly into an older page without walking or decompressing
            # every intervening request. Keep the normal live page when possible.
            historical = False
            if focus:
                newer = self.db.execute(
                    """SELECT seq FROM conversations WHERE room=? AND seq>(
                           SELECT seq FROM conversations WHERE room=? AND turn_id=?)
                       ORDER BY seq LIMIT ?""",
                    (room, room, focus, limit),
                ).fetchall()
                if len(newer) == limit:
                    before = newer[limit // 2][0]
                    historical = True
            # A backfill can make an old turn newer than the entire first page.
            # Establish the room cursor before reading the page under the same
            # writer lock. Incremental pages must still advance one batch at a time.
            cursor = since
            if not before and not since:
                cursor = self.db.execute(
                    "SELECT coalesce(max(revision),0) FROM conversations WHERE room=?",
                    (room,),
                ).fetchone()[0]
            if since:
                rows = self.db.execute(
                    """SELECT *, (SELECT count(*) FROM conversations prev
                    WHERE prev.room=c.room AND prev.seq<=c.seq) AS room_seq
                    FROM conversations c WHERE room=? AND revision>? ORDER BY revision LIMIT ?""",
                    (room, since, limit + 1),
                ).fetchall()
            else:
                rows = self.db.execute(
                    """SELECT *, (SELECT count(*) FROM conversations prev
                    WHERE prev.room=c.room AND prev.seq<=c.seq) AS room_seq
                    FROM conversations c WHERE room=? AND seq<? ORDER BY seq DESC LIMIT ?""",
                    (room, before or 2**63 - 1, limit + 1),
                ).fetchall()
            result = [dict(row) for row in rows[:limit]]
        # Derive the display from stored snapshots so old conversations benefit too.
        for row in result:
            row["followups"] = []
            row["speech"] = []
            # The last step can share the first step's input. Only its final
            # output supplies the notes, never a tool result or replayed input.
            latest = self.get(row["latest"])
            steps = self.steps(row["latest"])
            first = steps[0]
            row["proactive"] = bool(first.get("proactive"))
            if (
                not row["proactive"]
                and row["sender"] == WAKE_SENDER
                and row["question"] == WAKE_INPUT
            ):
                with self.lock:
                    row["proactive"] = bool(
                        self.db.execute(
                            "SELECT 1 FROM contacts WHERE turn_id=?", (row["turn_id"],)
                        ).fetchone()
                    )
            if first["step"] == 1:
                row.update(timing_fields(first))
                row["at"] = user_time(first) or row["at"]
            row["answer_at"] = steps[-1]["at"]
            for step in steps:
                if step.get("streamed"):
                    snap = (
                        latest
                        if step["detail_id"] == row["latest"]
                        else self.get(step["detail_id"])
                    )
                    sent = [
                        dict(
                            r,
                            at=r.get("sent_ms", r["received_ms"]) / 1000,
                            detail_id=step["detail_id"],
                            source=step.get("reply_tool") or "say",
                            intermediate=step["transport"] == "工具调用",
                        )
                        for r in snap["output"].get("deliveries", [])
                    ]
                    if sent and step == steps[-1] and not step.get("speech"):
                        last = sent[-1]
                        if last["status"] == "sent":
                            row["answer"] = last["text"]
                            row["answer_at"] = last["at"]
                            row["last_say"] = sent.pop()
                        else:
                            row["answer"] = ""
                            row["send_failed"] = True
                    row["speech"].extend(sent)
                    if step.get("interrupted"):
                        row["interrupted"] = True
                    continue
                if not step.get("speech"):
                    continue
                if step["speech"] == "native":
                    row["legacy_speech"] = True
                    continue
                snap = (
                    latest
                    if step["detail_id"] == row["latest"]
                    else self.get(step["detail_id"])
                )
                body = snap["output"].get("visible")
                if body:
                    row["speech"].append(
                        dict(
                            text=body,
                            step=step["step"],
                            at=step["at"],
                            detail_id=step["detail_id"],
                            source=step["speech"],
                            tools=[n for n in step["tools"] if n != "soliumbra_reply"],
                        )
                    )
            if steps[-1].get("speech"):
                row["answer"] = ""
            if row["transport"] != "工具调用":
                output = latest["output"]
                for key in ("summary", "comment"):
                    value = output.get(key)
                    if isinstance(value, str) and value.strip():
                        row[key] = value.strip()
            seen = 0
            row["blocked_chars"] = sum(s.get("blocked_chars", 0) for s in steps)
            for index, step in enumerate(input_steps(steps)):
                data = (
                    latest
                    if step["detail_id"] == row["latest"]
                    else self.get(step["detail_id"])
                )
                for k, view in enumerate(new_inputs(data, seen)):
                    if index == 0 and not k:
                        row.update(view)
                    elif view.get("steer"):
                        row["followups"].append(
                            dict(
                                view,
                                at=user_time(view) or step["at"],
                                step=step["step"],
                            )
                        )
                seen = max(seen, len(data.get("inputs", [])), 1)
            inputs = [row, *row["followups"]]
            for image in self.images(row["turn_id"]):
                if image["kind"] == "sent":
                    row.setdefault("sent_images", []).append(image)
                elif 0 <= image["slot"] < len(inputs):
                    target = inputs[image["slot"]]
                    pictures = target.setdefault("images", [])
                    # The same input usually appears in every subsequent tool step.
                    if not pictures or pictures[0]["step"] == image["step"]:
                        pictures.append(image)
        return dict(
            room=room,
            historical=historical,
            turns=result,
            more=len(rows) > limit,
            revision=max([cursor] + [r["revision"] for r in result]),
        )

    def get(self, key):
        with self.lock:
            row = self.db.execute(
                "SELECT payload FROM requests WHERE detail_id=?", (key,)
            ).fetchone()
        return json.loads(zlib.decompress(row[0])) if row else None

    def previous_start(self, key):
        # Compare first request to first request. The previous tool loop may
        # include large transient results unrelated to the next turn.
        with self.lock:
            row = self.db.execute(
                """
                SELECT first.detail_id, prev.at, prev.seq, first.meta
                  FROM conversations cur
                  JOIN conversations prev ON prev.room=cur.room AND prev.scope=cur.scope AND prev.seq<cur.seq
                  LEFT JOIN requests first ON first.turn_id=prev.turn_id AND first.step=1
                 WHERE cur.turn_id=(SELECT turn_id FROM requests WHERE detail_id=?)
                 ORDER BY prev.seq DESC LIMIT 1""",
                (key,),
            ).fetchone()
        if row and row[0]:
            return self.get(row[0]), row[1], row[2], json.loads(row[3]).get("scope_ref")
        return None, None, None, None

    def steps(self, key, room=None):
        with self.lock:
            return [
                {**json.loads(r[0]), "available": True}
                for r in self.db.execute(
                    """SELECT meta FROM requests WHERE turn_id=(
                        SELECT turn_id FROM requests JOIN conversations USING(turn_id)
                        WHERE detail_id=? AND (? IS NULL OR room=?)
                    ) ORDER BY step""",
                    (key, room, room),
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
            self.notify()
            self._listeners.clear()
            self.db.close()
