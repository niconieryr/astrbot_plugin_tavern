"""Read pre-chapter-store inspection traces without modifying their contents."""

import json
import re
import sqlite3
import zlib
from contextlib import closing

from .archive_plan import CHAPTER_MAX_CHARS
from .preset import digest


def reader(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def scopes(path):
    """Find candidate rooms. The caller must also verify bot, UMO and CID."""
    with reader(path) as db:
        return dict(
            db.execute("""
            SELECT DISTINCT json_extract(CAST(r.meta AS TEXT),'$.scope_ref'),c.room
            FROM conversations c JOIN requests r USING(turn_id)
            WHERE r.step=1 AND c.room NOT LIKE 'legacy:%'
            AND json_valid(CAST(r.meta AS TEXT))
            AND (json_extract(CAST(r.meta AS TEXT),'$.stats.archived')>0
                 OR json_extract(CAST(r.meta AS TEXT),'$.stats.recent')>=5)
        """)
        )


def original_rows(request, count):
    """Read only synthetic history between init and sync, including old reply names."""
    pairs = []
    started = False
    for message in request.get("contents", []):
        for part in message.get("parts", []):
            if not isinstance(part, dict):
                continue
            call = part.get("functionCall", {})
            if pairs and call.get("name") in (
                "say",
                "soliumbra_reply",
                "soliumbra_say",
            ):
                args = call["args"]
                pairs[-1][1].append(args.get("text", args.get("game_content")))
            response = part.get("functionResponse", {})
            if response.get("name") not in ("context", "say", "soliumbra_reply"):
                continue
            content = response["response"].get("content")
            if not content:
                continue
            data = json.loads(content) if isinstance(content, str) else content
            if response["name"] == "context":
                if data.get("context") == "sync":
                    if (
                        started
                        and len(pairs) >= count
                        and re.search(
                            rf"最早的\s*{count}\s*轮", data.get("chapter_request", "")
                        )
                    ):
                        return pairs[:count]
                    return
                started = data.get("context") == "init_world"
            if not started:
                continue
            for item in data.get("messages", [data]):
                text = item["user_input"]
                for previous in item.get("prior_inputs", []):
                    boundary = previous["chars"]
                    if boundary < 0 or text[boundary : boundary + 2] != "\n\n":
                        return
                    pairs.append((text[:boundary], []))
                    text = text[boundary + 2 :]
                pairs.append((text, []))


def original_key(scope, rows, pairs):
    # A reset can reuse the same scope and positions. Verify every user turn.
    # If the replies were edited afterwards, retain the original version under
    # its own key. Never assign its chapter to the edited transcript.
    keys = []
    for row, (text, spoken) in zip(rows, pairs, strict=True):
        if text not in (row["raw"], row["alternate"], *row["inputs"]):
            return
        body = "\n".join(spoken)
        if body == row["final"] or body.replace("\n\n", "\n") == row["reply"].replace(
            "\n\n", "\n"
        ):
            body = row["final"]
        keys.append(digest(scope, row["raw"], body))
    return digest(keys)


def recover(path, scope, gaps):
    """Match a recorded successful output to its own verified source request."""
    wanted = {start: rows for start, rows in gaps.values()}
    restored = {}
    if not wanted:
        return restored
    with reader(path) as db:
        records = db.execute(
            """
            SELECT c.turn_id, CAST(r.meta AS TEXT) FROM conversations c
            JOIN requests r USING(turn_id)
            WHERE r.step=1 AND json_valid(CAST(r.meta AS TEXT))
            AND json_extract(CAST(r.meta AS TEXT),'$.scope_ref')=?
            ORDER BY c.seq DESC
        """,
            (scope,),
        )
        for turn_id, meta in records:
            try:
                stats = json.loads(meta)["stats"]
                start = stats["archived"]
                rows = wanted.get(start)
                if not rows or stats.get("recent", 0) < len(rows):
                    continue
                first, last = db.execute(
                    """
                    SELECT (SELECT payload FROM requests WHERE turn_id=? AND step=1),
                           payload FROM requests WHERE turn_id=? ORDER BY step DESC LIMIT 1
                """,
                    (turn_id, turn_id),
                ).fetchone()
                output = json.loads(zlib.decompress(last))["output"]
                text = output.get("chapter")
                if not isinstance(text, str) or not text.strip():
                    continue
                wire = json.loads(zlib.decompress(first))["request"]
                pairs = original_rows(wire, len(rows))
                if pairs and (key := original_key(scope, rows, pairs)):
                    restored.setdefault(key, text.strip()[:CHAPTER_MAX_CHARS])
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                zlib.error,
                RecursionError,
            ):
                # An incomplete, redacted or unsupported trace is not proof.
                continue
    return restored
