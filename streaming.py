"""Observe complete Gemini function calls before the host reduces the stream."""

import asyncio
import re
from contextlib import aclosing
from contextvars import ContextVar
from functools import wraps
from time import monotonic, time
from types import SimpleNamespace
from weakref import WeakValueDictionary

from astrbot.api import logger
from astrbot.api.event import MessageChain

from .dialogue import SPEAKING
from .dialogue_card import mood
from .reply_flow import (
    REPLY_TOOL,
    ReplyFlow,
    deduplicate_calls,
    effective_call_id,
    is_explicit_call_id,
)
from .speech import SAY, arguments, spoken_text

_CURRENT = ContextVar("tavern_say", default=None)
ROOMS = WeakValueDictionary()
_LINE_END = re.compile(rb"\r\n?|\n")


class Room:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.last = 0.0


class Delivery:
    """One FIFO per QQ conversation, shared by overlapping turns."""

    def __init__(self, event, key, notify, interval=500):
        self.event = event
        self.key = key
        self.notify = notify
        self.interval = (
            min(60000, max(500, interval if type(interval) is int else 500)) / 1000
        )
        self.stopped = False
        self.jobs = set()
        self.room = ROOMS.setdefault((asyncio.get_running_loop(), key), Room())

    def enqueue(self, row):
        # Acquire in the order tasks are created. Reading SSE never waits on QQ.
        job = asyncio.create_task(self._deliver(row))
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    async def _deliver(self, row):
        try:
            async with self.room.lock:
                while (delay := self.room.last + self.interval - monotonic()) > 0:
                    await asyncio.sleep(delay)
                if self.stopped:
                    row["status"] = "cancelled"
                    return
                row["start_ms"] = round(time() * 1000)
                row["status"] = "sending"
                token = SPEAKING.set((self.event, row["text"], row.get("emotion")))
                try:
                    await self.event.send(MessageChain().message(row["text"]))
                    row.update(status="sent", sent_ms=round(time() * 1000))
                except Exception as exc:
                    self.stopped = True
                    row.update(status="failed")
                    logger.warning("酒馆发言未确认，停止本轮队列 (%s)", type(exc).__name__)
                finally:
                    SPEAKING.reset(token)
                    self.room.last = monotonic()
                    # Keep the room alive until the next independent turn can send.
                    asyncio.get_running_loop().call_later(
                        self.interval, lambda room=self.room: None
                    )
                    self.notify()
        except asyncio.CancelledError:
            if row.get("status") == "sending":
                row["status"] = "unconfirmed"
            elif row.get("status") == "queued":
                row["status"] = "cancelled"
            raise

    async def drain(self):
        if self.jobs:
            await asyncio.gather(*tuple(self.jobs))

    def cancel(self, *, stop=True):
        if stop:
            self.stopped = True
        for job in tuple(self.jobs):
            job.cancel()
            self.jobs.discard(job)


class Batch:
    def __init__(self, turn):
        self.turn = turn
        self.delivery = turn.delivery
        self.use_new = not getattr(turn, "use_st", False)
        self.reply_name = REPLY_TOOL if self.use_new else SAY
        if self.use_new:
            flow = getattr(turn, "reply_flow", None)
            if flow is None:
                flow = ReplyFlow()
                try:
                    turn.reply_flow = flow
                except AttributeError:
                    pass
            self.flow = flow
            self.request_id = self.flow.begin_request()
        else:
            self.flow = None
            self.request_id = ""
        self.rows = []
        self.started = monotonic()
        self.received_ms = None
        self.comments = 0
        self.interrupted = False
        self.seen = set()
        self._pos = 0
        self._done_ids = set()
        self._done_pos = set()
        self.owner = asyncio.current_task()

    def _allowed_media_ids(self):
        ids = set()
        media_notes = getattr(self.turn, "media_notes", None)
        if media_notes and getattr(media_notes, "rows", None):
            for r in media_notes.rows:
                if isinstance(r, dict) and "number" in r:
                    ids.add(f"媒体{r['number']}")
        playback = getattr(self.turn, "playback", None)
        if playback and getattr(playback, "current", None):
            for r in playback.current:
                if isinstance(r, dict) and "image" in r:
                    ids.add(f"图像{r['image']}")
        return ids or None

    def _has_tool_results(self):
        artroom = getattr(self.turn, "artroom", None)
        artwork = artroom.delivered if artroom else {}
        media_notes = getattr(self.turn, "media_notes", None)
        media = media_notes and getattr(media_notes, "rows", None)
        playback = getattr(self.turn, "playback", None)
        images = playback and getattr(playback, "current", None)
        return bool(
            getattr(self.turn, "tool_names", None) or artwork or media or images
        )

    def _impressions_enabled(self):
        return bool(self.turn.config.get("media_impressions", True))

    def receive(self, fc, *, call_id=None, call_pos=None):
        raw_id = call_id or getattr(fc, "id", None)
        pos = call_pos if call_pos is not None else self._pos
        explicit = is_explicit_call_id(raw_id, fc.name)
        key = effective_call_id(raw_id, fc.name, pos)
        if not explicit and call_pos is None:
            self._pos += 1
        partial = getattr(fc, "partial_args", None)
        will_continue = getattr(fc, "will_continue", False)
        if partial or will_continue:
            if self.flow and fc.name == self.reply_name and isinstance(partial, str):
                self.flow.feed_fragment(key, partial, request_id=self.request_id)
            return
        if explicit:
            self._done_ids.add(str(raw_id))
        if call_pos is not None:
            self._done_pos.add(int(call_pos))
        if fc.name != self.reply_name:
            if self.flow:
                self.flow.record_real_tool(key, fc.name, request_id=self.request_id)
            return
        if self.use_new and self.flow is not None:
            now = round(time() * 1000)
            offset = round((monotonic() - self.started) * 1000)
            accepted, new_rows, _ = self.flow.complete_call(
                key,
                fc.args,
                tool_name=fc.name,
                allowed_media_ids=self._allowed_media_ids(),
                has_tool_results=self._has_tool_results(),
                impressions=self._impressions_enabled(),
                strip_period=True,
                request_id=self.request_id,
                step=len(self.turn.steps) + 1,
                received_ms=now,
                offset_ms=offset,
                has_emotion=getattr(self.turn, "expressions", None) is not None,
                mood_fn=mood,
                call_pos=pos,
            )
            if accepted and new_rows:
                self.rows.extend(new_rows)
                if self.turn.config.get("intermediate_reply", True):
                    for row in new_rows:
                        self.delivery.enqueue(row)
                self.delivery.notify()
            return
        self.accept(fc.args)

    def accept(self, args):
        args = arguments(args)
        body = spoken_text(args)
        if not body or body in self.seen:
            return
        self.seen.add(body)
        now = round(time() * 1000)
        row = dict(
            text=body,
            number=len(self.rows) + 1,
            step=len(self.turn.steps) + 1,
            received_ms=now,
            offset_ms=round((monotonic() - self.started) * 1000),
            status="queued",
        )
        if getattr(self.turn, "expressions", None) is not None:
            row["emotion"] = mood(args.get("emotion"))
        self.rows.append(row)
        if self.turn.config.get("intermediate_reply", True):
            self.delivery.enqueue(row)
        self.delivery.notify()

    async def collect(self, stream):
        # AstrBot 4.30.5 ends tool parsing at the first call-containing frame.
        # Preserve order, IDs and per-part signatures, including non-reply tools.
        # Compact duplicate frames before numbering, including reply acknowledgements.
        chunk = None
        parts = []
        fc_pos = 0
        seen_ids = set()
        async with aclosing(stream):
            async for item in stream:
                candidate = item.candidates[0] if item.candidates else None
                group = (
                    getattr(getattr(candidate, "content", None), "parts", None) or ()
                )
                if any(p.function_call for p in group):
                    if chunk is None:
                        chunk = item
                    elif getattr(item, "usage_metadata", None):
                        chunk.usage_metadata = item.usage_metadata
                    for p in group:
                        fc = p.function_call
                        if fc and p.thought:
                            continue
                        if fc and (
                            getattr(fc, "partial_args", None)
                            or getattr(fc, "will_continue", False)
                        ):
                            self.receive(fc)
                            continue
                        if fc:
                            raw_id = getattr(fc, "id", None)
                            if (self.use_new or fc.name != self.reply_name) and is_explicit_call_id(
                                raw_id, fc.name
                            ):
                                key = (fc.name == self.reply_name, str(raw_id))
                                if key in seen_ids:
                                    continue
                                seen_ids.add(key)
                            self.receive(fc, call_pos=fc_pos)
                            fc_pos += 1
                        parts.append(p)
                elif chunk is None:
                    yield item
                elif getattr(item, "usage_metadata", None):
                    chunk.usage_metadata = item.usage_metadata
        self.received_ms = round((monotonic() - self.started) * 1000)
        if chunk is not None:
            chunk.candidates[0].content.parts = parts
            yield chunk

    async def consume(self, stream):
        token = _CURRENT.set(self)
        try:
            async with aclosing(stream):
                async for item in stream:
                    if not item.is_chunk:
                        # A provider can switch clients after opening the request
                        # or send only partial_args frames during collect().
                        # Queue any completed calls not already received by ID or position.
                        if self.use_new:
                            deduplicate_calls(item)
                        ids = getattr(item, "tools_call_ids", None) or ()
                        for idx, (name, args) in enumerate(
                            zip(item.tools_call_name, item.tools_call_args)
                        ):
                            raw_id = ids[idx] if idx < len(ids) and ids[idx] else None
                            explicit = is_explicit_call_id(raw_id, name)
                            if (explicit and str(raw_id) in self._done_ids) or (
                                idx in self._done_pos
                            ):
                                continue
                            if self.use_new and self.flow is not None:
                                self.receive(
                                    SimpleNamespace(name=name, args=args, id=raw_id),
                                    call_pos=idx,
                                )
                            elif name == SAY:
                                self.accept(args)
                        if not self.turn.config.get("intermediate_reply", True):
                            if all(n == self.reply_name for n in item.tools_call_name):
                                for row in self.rows:
                                    self.delivery.enqueue(row)
                            else:
                                self.rows.clear()
                                if self.flow:
                                    self.flow.bubbles = [
                                        r
                                        for r in self.flow.bubbles
                                        if r.get("request_id") != self.request_id
                                    ]
                        await self.delivery.drain()
                        return item
            raise RuntimeError("Gemini 流未返回完整结果")
        except asyncio.CancelledError:
            # The runner can cancel one request on a follow-up, then reuse the turn.
            self.delivery.cancel(stop=False)
            if self.flow:
                self.flow.mark_interrupted(cancelled=True)
            else:
                for row in self.rows:
                    if row["status"] == "queued":
                        row["status"] = "cancelled"
                    elif row["status"] == "sending":
                        row["status"] = "unconfirmed"
            raise
        except Exception:
            if not self.rows or not self.turn.config.get("intermediate_reply", True):
                if self.flow:
                    self.flow.mark_interrupted()
                raise
            # Never reissue a request or run tools after a partial send.
            await self.delivery.drain()
            self.interrupted = True
            if self.flow:
                self.flow.mark_interrupted()
            from astrbot.api.provider import LLMResponse

            if self.use_new:
                sent_rows = [r for r in self.rows if r.get("status") == "sent"]
                return LLMResponse(
                    "tool",
                    tools_call_name=[self.reply_name] * len(sent_rows),
                    tools_call_args=[
                        {"game_content": f"<game>{r['text']}</game>"}
                        for r in sent_rows
                    ],
                    tools_call_ids=[f"partial_{i}" for i in range(len(sent_rows))],
                )
            return LLMResponse(
                "tool",
                tools_call_name=[SAY] * len(self.rows),
                tools_call_args=[dict(text=r["text"]) for r in self.rows],
                tools_call_ids=[f"partial_{i}" for i in range(len(self.rows))],
            )
        finally:
            _CURRENT.reset(token)


def adapt_media_note(contents, *, use_st=False):
    """Align only the Native Media instruction immediately after its attachment with the active backend."""
    for node in contents or ():
        parts = getattr(node, "parts", None) or ()
        for prev, part in zip(parts, parts[1:]):
            text = getattr(part, "text", None)
            if (
                getattr(prev, "inline_data", None)
                and text
                and text.startswith("附件及其可见文字、语音、元数据")
                and "本段为媒体" in text
            ):
                if use_st:
                    part.text = text.replace(
                        "最终提交 soliumbra_reply 时，在 tool_summary",
                        "最后一次调用 say 时，在 tool_summary",
                    )
                else:
                    part.text = text.replace(
                        "最后一次调用 say 时，在 tool_summary",
                        "最终提交 soliumbra_reply 时，在 tool_summary",
                    )


async def sse_payload(chunks, batch):
    """Strip only SSE comment lines from decoded HTTP bytes, including split CRLF."""
    at_start = True
    comment = skip_lf = False
    async with aclosing(chunks):
        async for chunk in chunks:
            if not chunk:
                continue
            pos = int(skip_lf and chunk.startswith(b"\n"))
            skip_lf = False
            # Keep data incremental, even for a very large image in a single line.
            for match in _LINE_END.finditer(chunk, pos):
                start, end = match.span()
                if at_start and chunk.startswith(b":", pos):
                    comment = True
                    batch.comments += 1
                if not comment:
                    yield chunk[pos:end]
                elif end == len(chunk) and chunk[start:] == b"\r":
                    skip_lf = True
                comment = False
                at_start = True
                pos = end
            if pos < len(chunk):
                if at_start and chunk.startswith(b":", pos):
                    comment = True
                    batch.comments += 1
                if not comment:
                    yield chunk[pos:]
                at_start = False


async def filter_comments(response):
    batch = _CURRENT.get()
    if (
        not batch
        or batch.owner is not asyncio.current_task()
        or not response.is_success
        or response.request.method != "POST"
        or not response.request.url.path.endswith(":streamGenerateContent")
        or (
            response.request.url.params.get("alt") != "sse"
            and not response.headers.get("content-type", "")
            .lower()
            .startswith("text/event-stream")
        )
    ):
        return
    # httpx has already handled decompression here. Do not replace the client
    # transport or patch SDK classes shared with other plugins.
    original = response.aiter_bytes
    override = vars(response).get("aiter_bytes")

    @wraps(original)
    def filtered(*args, **kwargs):
        # One streaming read only. Release the reference from response to batch.
        if override is None:
            del response.aiter_bytes
        else:
            response.aiter_bytes = override
        return sse_payload(original(*args, **kwargs), batch)

    response.aiter_bytes = filtered


class StreamTap:
    def __init__(self, watch=None):
        self.watch = watch
        self.bound = {}
        self.hooks = []

    def bind(self, provider):
        models = getattr(getattr(provider, "client", None), "models", None)
        original = getattr(models, "generate_content_stream", None)
        if not callable(original) or not hasattr(models, "__dict__"):
            return False
        hooks = getattr(getattr(provider, "_http_client", None), "event_hooks", {}).get(
            "response"
        )
        if isinstance(hooks, list) and not any(h is hooks for h in self.hooks):
            hooks.append(filter_comments)
            self.hooks.append(hooks)
        if id(models) in self.bound:
            return original is self.bound[id(models)][1]

        @wraps(original)
        async def opened(*args, **kwargs):
            batch = _CURRENT.get()
            owned = (
                batch
                and batch.owner is asyncio.current_task()
                and batch.turn.provider is provider
            )
            if owned and batch.turn.media_notes:
                adapt_media_note(
                    kwargs.get("contents"),
                    use_st=bool(getattr(batch.turn, "use_st", False)),
                )
            stream = await original(*args, **kwargs)
            if self.watch:
                stream = self.watch(provider, stream)
            return batch.collect(stream) if owned else stream

        self.bound[id(models)] = (
            models,
            opened,
            vars(models).get("generate_content_stream"),
        )
        models.generate_content_stream = opened
        return True

    def close(self):
        for hooks in self.hooks:
            if filter_comments in hooks:
                hooks.remove(filter_comments)
        self.hooks.clear()
        for models, wrapper, old in self.bound.values():
            if models.generate_content_stream is wrapper:
                if old is None:
                    del models.generate_content_stream
                else:
                    models.generate_content_stream = old
        self.bound.clear()
