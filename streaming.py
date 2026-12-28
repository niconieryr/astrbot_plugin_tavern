"""Observe complete Gemini function calls before the host reduces the stream."""

import asyncio
import re
from contextlib import aclosing
from contextvars import ContextVar
from functools import wraps
from time import monotonic, time
from weakref import WeakValueDictionary

from astrbot.api import logger
from astrbot.api.event import MessageChain

from .dialogue import SPEAKING
from .dialogue_card import mood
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
        async with self.room.lock:
            while (delay := self.room.last + self.interval - monotonic()) > 0:
                await asyncio.sleep(delay)
            if self.stopped:
                row["status"] = "cancelled"
                return
            row["start_ms"] = round(time() * 1000)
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
        self.rows = []
        self.started = monotonic()
        self.received_ms = None
        self.comments = 0
        self.interrupted = False
        self.seen = set()
        self.owner = asyncio.current_task()

    def receive(self, fc):
        if (
            fc.name != SAY
            or getattr(fc, "partial_args", None)
            or getattr(fc, "will_continue", False)
        ):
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
        # Preserve order, IDs and per-part signatures, including non-say tools.
        chunk = None
        parts = []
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
                        if fc and (
                            p.thought
                            or getattr(fc, "partial_args", None)
                            or getattr(fc, "will_continue", False)
                        ):
                            continue
                        if fc:
                            self.receive(fc)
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
                        # A provider can switch clients after opening the request.
                        # Still queue any completed calls we did not observe live.
                        for name, args in zip(
                            item.tools_call_name, item.tools_call_args
                        ):
                            if name == SAY:
                                self.accept(args)
                        if not self.turn.config.get("intermediate_reply", True):
                            if all(n == SAY for n in item.tools_call_name):
                                for row in self.rows:
                                    self.delivery.enqueue(row)
                            else:
                                self.rows.clear()
                        await self.delivery.drain()
                        return item
            raise RuntimeError("Gemini 流未返回完整结果")
        except asyncio.CancelledError:
            # The runner can cancel one request on a follow-up, then reuse the turn.
            self.delivery.cancel(stop=False)
            for row in self.rows:
                if row["status"] == "queued":
                    row["status"] = "cancelled"
            raise
        except Exception:
            if not self.rows or not self.turn.config.get("intermediate_reply", True):
                raise
            # Never reissue a request or run tools after a partial send.
            await self.delivery.drain()
            self.interrupted = True
            from astrbot.api.provider import LLMResponse

            return LLMResponse(
                "tool",
                tools_call_name=[SAY] * len(self.rows),
                tools_call_args=[dict(text=r["text"]) for r in self.rows],
                tools_call_ids=[f"partial_{i}" for i in range(len(self.rows))],
            )
        finally:
            _CURRENT.reset(token)


def adapt_media_note(contents):
    """Translate only the Native Media instruction immediately after its attachment."""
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
                part.text = text.replace(
                    "最终提交 soliumbra_reply 时，在 tool_summary",
                    "最后一次调用 say 时，在 tool_summary",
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
                adapt_media_note(kwargs.get("contents"))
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
