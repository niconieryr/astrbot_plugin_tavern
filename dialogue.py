"""Render only the private OneBot transport copy and recover acknowledged replies."""

import asyncio
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from time import time

from astrbot.api import logger
from astrbot.api.event import filter
from astrbot.api.message_components import Plain, Reply
from astrbot.core.platform.astr_message_event import current_message_event

from .dialogue_card import render
from .preset import digest
from .proactive import ORIGIN, PLATFORMS

BOUND = "astrbot_plugin_tavern:dialogue"
SPEAKING = ContextVar("tavern_speaking", default=None)
AGE = 30 * 86400
LIMIT = 4000


def private_scope(event):
    origin = event.unified_msg_origin
    if (
        not isinstance(origin, str)
        or not ORIGIN.fullmatch(origin)
        or event.get_platform_name() not in PLATFORMS
        or not event.is_private_chat()
        or event.get_group_id()
    ):
        return None
    platform, _, peer = origin.split(":")
    bot = str(event.get_self_id())
    if (
        platform == event.get_platform_id()
        and bot.isdigit()
        and peer != bot
        and peer == str(event.get_sender_id())
    ):
        return platform, bot, peer
    return None


def listed(event, config):
    targets = config.get("dialogue_chats")
    return (
        isinstance(targets, list)
        and event.unified_msg_origin in targets
        and private_scope(event)
    )


class Receipts:
    """In-memory lookups run before media preprocessing, disk work stays off-loop."""

    def __init__(self, path):
        self.path = path
        self.rows = {}
        self.lock = asyncio.Lock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.execute(
            "CREATE TABLE IF NOT EXISTS cards (key TEXT PRIMARY KEY, created REAL, body TEXT)"
        )
        return db

    def load(self):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM cards WHERE created < ?", (time() - AGE,))
            return {
                key: (stamp, body)
                for key, stamp, body in db.execute(
                    "SELECT key, created, body FROM cards ORDER BY created"
                )
            }

    def write(self, key, stamp, body):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO cards VALUES(?,?,?)", (key, stamp, body))
            db.execute(
                "DELETE FROM cards WHERE created < ? OR rowid IN "
                "(SELECT rowid FROM cards ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                (stamp - AGE, LIMIT),
            )

    async def save(self, scope, mid, body):
        key = digest(*scope, str(mid))
        stamp = time()
        self.rows.pop(key, None)
        self.rows[key] = (stamp, body)
        while len(self.rows) > LIMIT:
            del self.rows[next(iter(self.rows))]
        async with self.lock:
            await asyncio.to_thread(self.write, key, stamp, body)

    def find(self, scope, mid):
        stamp, body = self.rows.get(digest(*scope, str(mid)), (0, None))
        if stamp >= time() - AGE:
            return body
        return None


class RestoreQuotes(filter.CustomFilter):
    """Run before preprocessing, without waking the agent or claiming the event."""

    owner = None

    def filter(self, event, cfg):
        owner = type(self).owner
        if owner and owner.receipts.rows:
            owner.restore(event)
        return False


class Dialogue:
    def __init__(self, plugin, root):
        self.plugin = plugin
        self.assets = root / "dialogue"
        self.receipts = Receipts(root / "dialogue.sqlite3")
        self.bound = {}
        self.slots = asyncio.Semaphore(2)
        self.closed = False

    async def start(self):
        try:
            self.receipts.rows = await asyncio.to_thread(self.receipts.load)
        except sqlite3.Error as exc:
            self.closed = True
            logger.warning("传话筒回执库不可用，保留文字 (%s)", type(exc).__name__)
            return
        RestoreQuotes.owner = self
        self.bind_platforms()

    def bind_platforms(self):
        if self.receipts.rows:
            for platform in self.plugin.context.platform_manager.get_insts():
                meta = platform.meta()
                if meta.name in PLATFORMS:
                    self.install(meta.id, platform.get_client())

    def close(self):
        self.closed = True
        if RestoreQuotes.owner is self:
            RestoreQuotes.owner = None
        for api, original, wrapper in self.bound.values():
            if api.call_action is wrapper:
                api.call_action = original
        self.bound.clear()

    def enable(self, event):
        scope = listed(event, self.plugin.config)
        if self.closed or not scope:
            return
        bot = getattr(event, "bot", None)
        if bot is None:
            platform = self.plugin.context.get_platform_inst(scope[0])
            if not platform or platform.meta().name not in PLATFORMS:
                return
            bot = platform.get_client()
        if self.install(scope[0], bot):
            expressions = {}
            event.set_extra(BOUND, (scope, expressions))
            return expressions

    def restore(self, event):
        scope = private_scope(event)
        if not scope:
            return
        for reply in event.get_messages():
            if not isinstance(reply, Reply) or str(reply.sender_id or "") not in (
                "",
                "0",
                scope[1],
            ):
                continue
            text = self.receipts.find(scope, reply.id)
            if not text:
                continue
            self.install(scope[0], getattr(event, "bot", None))
            reply.chain = [Plain(text)]
            reply.message_str = reply.text = text
            reply.sender_id = scope[1]

    def install(self, platform, bot):
        api = getattr(bot, "api", None)
        if self.closed or not callable(getattr(api, "call_action", None)):
            return False
        if id(api) in self.bound:
            return True
        original = api.call_action

        async def wrapper(action, **params):
            if self.closed:
                return await original(action, **params)
            if action in ("send_private_msg", "send_msg"):
                return await self.deliver(platform, original, action, params)
            result = await original(action, **params)
            if self.receipts.rows and action in ("get_msg", "get_friend_msg_history"):
                try:
                    return self.readback(platform, action, params, result)
                except (AttributeError, ValueError, TypeError):
                    logger.warning("传话筒未能解析 QQ 回查，保留原消息。")
            return result

        try:
            api.call_action = wrapper
        except (AttributeError, TypeError):
            return False
        self.bound[id(api)] = api, original, wrapper
        return True

    async def card(self, text, emotion=None, *, segments=None):
        async with self.slots:
            return await asyncio.to_thread(
                render, self.assets, text, emotion, segments=segments
            )

    async def deliver(self, platform, original, action, params):
        # Direct say calls and final decorated results share this transport.
        # No changes to the response, event result, memory or inspection chain.
        speaking = SPEAKING.get()
        event = speaking[0] if speaking else current_message_event.get()
        binding = event.get_extra(BOUND) if event else None
        if not binding:
            return await original(action, **params)
        scope, expressions = binding
        parts = params.get("message")
        if (
            platform != scope[0]
            or params.get("group_id")
            or params.get("message_type", "private") != "private"
            or str(params.get("user_id")) != scope[2]
            or str(params.get("self_id", scope[1])) != scope[1]
            or not isinstance(parts, list)
            or not all(
                isinstance(p, dict) and p.get("type") in ("text", "reply")
                for p in parts
            )
            or listed(event, self.plugin.config) != scope
        ):
            return await original(action, **params)
        pieces = [p.get("data", {}).get("text") for p in parts if p["type"] == "text"]
        if not pieces or not all(isinstance(piece, str) for piece in pieces):
            return await original(action, **params)
        text = "".join(pieces)
        result = event.get_result()
        if speaking:
            eligible = text == speaking[1]
        else:
            bodies = (
                [c.text for c in result.chain if isinstance(c, Plain)] if result else []
            )
            eligible = (
                result
                and result.is_llm_result()
                and (text in bodies or text == "".join(bodies))
            )
        if not eligible or not text.strip():
            return await original(action, **params)
        try:
            if speaking:
                encoded = await self.card(text, speaking[2])
            elif len(expressions) > 1 and text == "\n".join(expressions):
                encoded = await self.card(text, segments=expressions.copy())
            else:
                encoded = await self.card(text, expressions.get(text))
        except Exception as exc:  # noqa: BLE001 - optional art must not swallow a reply
            logger.warning("传话筒渲染失败，保留文字 (%s)", type(exc).__name__)
            encoded = None
        if not encoded or self.closed or listed(event, self.plugin.config) != scope:
            return await original(action, **params)
        wire = [part for part in parts if part["type"] == "reply"]
        wire.append({"type": "image", "data": {"file": "base64://" + encoded}})
        # Never retry an ambiguous send. A duplicate is worse than a missing receipt.
        ack = await original(action, **{**params, "message": wire})
        data = ack.get("data", ack) if isinstance(ack, dict) else None
        mid = data.get("message_id") if isinstance(data, dict) else None
        if mid and ack.get("status") != "failed" and ack.get("retcode", 0) == 0:
            try:
                await self.receipts.save(scope, mid, text)
            except sqlite3.Error as exc:
                logger.warning("传话筒回执仅本次运行有效 (%s)", type(exc).__name__)
        else:
            logger.warning("传话筒未获得有效消息回执，无法还原本条引用。")
        return ack

    def readback(self, platform, action, params, payload):
        if not isinstance(payload, dict):
            return payload
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            return payload
        event = current_message_event.get()
        current = private_scope(event) if event else None
        history = action == "get_friend_msg_history"
        peer = str(params.get("user_id") or "") if history else ""
        requested = params.get("message_id", params.get("id"))
        if (history and not peer) or (event and not current):
            return payload

        def rewrite(row):
            if (
                not isinstance(row, dict)
                or row.get("group_id")
                or row.get("message_type", "private") != "private"
            ):
                return row
            mid = row.get("message_id", requested)
            if not history and str(requested) != str(mid):
                return row
            sender = str((row.get("sender") or {}).get("user_id") or "")
            bot = str(
                row.get("self_id")
                or params.get("self_id")
                or (current and current[1])
                or sender
            )
            if not sender:
                sender = str(row.get("user_id") or "")
            if (
                not sender
                and current
                and not history
                and any(
                    isinstance(c, Reply)
                    and str(c.id) == str(mid)
                    and str(c.sender_id) == bot
                    for c in event.get_messages()
                )
            ):
                # Some fallback get_msg payloads omit sender metadata.
                sender = bot
            target = str(
                row.get("target_id")
                or row.get("peer_id")
                or peer
                or (current and current[2])
                or ""
            )
            scope = (platform, bot, target)
            if not target or sender != bot or (peer and peer != target):
                return row
            if params.get("self_id") and str(params["self_id"]) != bot:
                return row
            if event and current != scope:
                return row
            text = self.receipts.find(scope, mid)
            if not text:
                return row
            parts = [{"type": "text", "data": {"text": text}}]
            return {**row, "message": parts, "raw_message": text}

        if history:
            rows = data.get("messages")
            if not isinstance(rows, list):
                return payload
            updated = {**data, "messages": [rewrite(row) for row in rows]}
        else:
            updated = rewrite(data)
        return updated if data is payload else {**payload, "data": updated}
