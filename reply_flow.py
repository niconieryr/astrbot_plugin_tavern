"""Turn-level state machine for structured streaming replies (I3).

Pure Python module with zero top-level AstrBot, storage, or network imports.
Requires ``reply_codec`` (I2) directly with no silent fallback stubs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .reply_codec import SUMMARY_MAX_LEN, parse_legacy_say, parse_reply_call

__all__ = (
    "DELIVERY_STATES",
    "LEGACY_SAY_TOOL",
    "REPLY_TOOL",
    "SUMMARY_MAX_LEN",
    "TOOL_COMPAT",
    "USING_CODEC_STUB",
    "BubbleRecord",
    "ReplyFlow",
    "TurnResult",
    "deduplicate_calls",
    "effective_call_id",
    "is_explicit_call_id",
    "keep_calls",
    "parse_legacy_say",
    "parse_reply_call",
)

REPLY_TOOL = "soliumbra_reply"
LEGACY_SAY_TOOL = "say"
TOOL_COMPAT = {
    LEGACY_SAY_TOOL: REPLY_TOOL,
    "soliumbra_say": REPLY_TOOL,
}
DELIVERY_STATES = frozenset(
    {"queued", "sending", "sent", "failed", "cancelled", "unconfirmed"}
)
USING_CODEC_STUB = False


def is_explicit_call_id(raw_id, tool_name: str) -> bool:
    """Distinguish a real provider call ID from AstrBot Gemini's tool-name backfill."""
    return bool(raw_id) and str(raw_id) != str(tool_name)


def effective_call_id(raw_id, tool_name: str, call_pos: int) -> str:
    """Return a stable per-call internal key without merging backfilled tool names."""
    if is_explicit_call_id(raw_id, tool_name):
        return str(raw_id)
    return f"pos_{call_pos}"


def keep_calls(reply, keep):
    """Keep the host's parallel call lists and per-ID signatures aligned."""
    ids = reply.tools_call_ids or []
    reply.tools_call_name = [reply.tools_call_name[i] for i in keep]
    reply.tools_call_args = [reply.tools_call_args[i] for i in keep]
    reply.tools_call_ids = [ids[i] for i in keep if i < len(ids)]
    reply.tools_call_extra_content = {
        k: v
        for k, v in reply.tools_call_extra_content.items()
        if k in reply.tools_call_ids
    }


def deduplicate_calls(reply):
    """Drop repeated provider IDs before assigning positions or acknowledging calls."""
    ids = getattr(reply, "tools_call_ids", None)
    if not ids:
        return
    seen = set()
    keep = []
    for i, name in enumerate(reply.tools_call_name):
        raw_id = ids[i] if i < len(ids) else None
        if is_explicit_call_id(raw_id, name):
            # A reply must never shadow an executable tool.
            key = (name == REPLY_TOOL, str(raw_id))
            if key in seen:
                continue
            seen.add(key)
        keep.append(i)
    if len(keep) != len(reply.tools_call_name):
        keep_calls(reply, keep)


@dataclass
class BubbleRecord:
    bubble_id: str
    request_id: str
    call_id: str
    index: int
    number: int
    step: int
    text: str
    emotion: str = ""
    status: str = "queued"
    received_ms: int = 0
    offset_ms: int = 0
    start_ms: int | None = None
    sent_ms: int | None = None
    call_pos: int | None = None

    def to_dict(self) -> dict:
        data = {
            "bubble_id": self.bubble_id,
            "request_id": self.request_id,
            "call_id": self.call_id,
            "index": self.index,
            "number": self.number,
            "step": self.step,
            "text": self.text,
            "status": self.status,
            "received_ms": self.received_ms,
            "offset_ms": self.offset_ms,
        }
        if self.emotion:
            data["emotion"] = self.emotion
        if self.start_ms is not None:
            data["start_ms"] = self.start_ms
        if self.sent_ms is not None:
            data["sent_ms"] = self.sent_ms
        if self.call_pos is not None:
            data["call_pos"] = self.call_pos
        return data


@dataclass
class TurnResult:
    deliveries: list[dict] = field(default_factory=list)
    replay_text: str = ""
    summary: str = ""
    comment: str = ""
    options: str = ""
    tool_summary: str = ""
    media_notes: list[dict[str, str]] = field(default_factory=list)
    has_closing_pair: bool = False
    interrupted: bool = False
    cancelled: bool = False
    delivery_failed: bool = False
    status_counts: dict[str, int] = field(default_factory=dict)
    issues: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "deliveries": [dict(d) for d in self.deliveries],
            "replay_text": self.replay_text,
            "summary": self.summary,
            "comment": self.comment,
            "options": self.options,
            "tool_summary": self.tool_summary,
            "media_notes": [dict(m) for m in self.media_notes],
            "has_closing_pair": self.has_closing_pair,
            "interrupted": self.interrupted,
            "cancelled": self.cancelled,
            "delivery_failed": self.delivery_failed,
            "status_counts": dict(self.status_counts),
            "issues": [dict(i) for i in self.issues],
        }


class ReplyFlow:
    """Per-turn coordinator for streaming reply calls, closing state, and delivery facts."""

    def __init__(self):
        self.request_seq: int = 0
        self.active_request_id: str = ""
        self.seen_calls: set[tuple[str, str]] = set()
        self.seen_bubbles: set[tuple[str, str, int]] = set()
        self.partial_args: dict[tuple[str, str], str] = {}
        self.bubbles: list[dict] = []
        self.has_closing_pair: bool = False
        self.closing_source_call: tuple[str, str] | None = None
        self.summary: str = ""
        self.comment: str = ""
        self.options: str = ""
        self.tool_summary: str = ""
        self.media_notes: dict[str, dict[str, str]] = {}
        self.media_order: list[str] = []
        self.issues: list[dict[str, str]] = []
        self.real_tool_pending: bool = False
        self.real_tool_calls: list[tuple[str, str, str]] = []
        self.interrupted: bool = False
        self.cancelled: bool = False
        self.delivery_failed: bool = False
        self.finalized: bool = False

    def begin_request(self, request_id: str | None = None) -> str:
        self.request_seq += 1
        req_id = request_id or f"req_{self.request_seq}"
        self.active_request_id = req_id
        self._clear_closing()
        self.real_tool_pending = False
        self.interrupted = False
        self.cancelled = False
        return req_id

    def _clear_closing(self) -> None:
        """A superseded answer cannot supply even a single note to its successor."""
        self.has_closing_pair = False
        self.closing_source_call = None
        self.summary = ""
        self.comment = ""
        self.options = ""

    def feed_fragment(
        self, call_key: str, fragment: str, *, request_id: str | None = None
    ) -> None:
        """Accumulate incomplete streaming argument fragments without ever emitting."""
        req_id = request_id or self.active_request_id or "req_1"
        key = (req_id, str(call_key))
        if key in self.seen_calls:
            return
        if isinstance(fragment, str) and fragment:
            self.partial_args[key] = self.partial_args.get(key, "") + fragment

    def complete_call(
        self,
        call_key: str,
        args,
        *,
        tool_name: str = REPLY_TOOL,
        allowed_media_ids=None,
        has_tool_results: bool = True,
        impressions: bool = True,
        strip_period: bool = True,
        request_id: str | None = None,
        step: int = 1,
        received_ms: int = 0,
        offset_ms: int = 0,
        has_emotion: bool = False,
        mood_fn=None,
        call_pos: int | None = None,
    ) -> tuple[bool, list[dict], object]:
        req_id = request_id or self.active_request_id or "req_1"
        ck = str(call_key)
        key = (req_id, ck)
        if key in self.seen_calls:
            return False, [], None
        self.seen_calls.add(key)
        self.partial_args.pop(key, None)

        parsed = parse_reply_call(
            args,
            tool_name=tool_name,
            allowed_media_ids=allowed_media_ids,
            has_tool_results=has_tool_results,
            impressions=impressions,
            strip_period=strip_period,
        )
        for issue in parsed.issues:
            self.issues.append(
                {
                    "code": issue.code,
                    "tag": getattr(issue, "tag", ""),
                }
            )

        new_rows: list[dict] = []
        for bubble in parsed.bubbles:
            bkey = (req_id, ck, bubble.index)
            if bkey in self.seen_bubbles:
                continue
            self.seen_bubbles.add(bkey)
            emotion = ""
            if has_emotion:
                emotion = mood_fn(bubble.emotion) if callable(mood_fn) else bubble.emotion
            rec = BubbleRecord(
                bubble_id=f"{req_id}:{ck}:{bubble.index}",
                request_id=req_id,
                call_id=ck,
                index=bubble.index,
                number=len(self.bubbles) + 1,
                step=step,
                text=bubble.text,
                emotion=emotion,
                status="queued",
                received_ms=received_ms,
                offset_ms=offset_ms,
                call_pos=call_pos,
            )
            row = rec.to_dict()
            self.bubbles.append(row)
            new_rows.append(row)

        # Any new public body revokes an earlier closing pair.
        if new_rows:
            self._clear_closing()

        # Closing pair is atomic: a late single annotation must NOT half-overwrite
        # an already-established complete closing pair. Only a new body, real tool,
        # or another complete closing pair may change it.
        if parsed.has_closing_pair and not self.real_tool_pending:
            self.has_closing_pair = True
            self.closing_source_call = key
            self.summary = parsed.summary
            self.comment = parsed.comment
        elif not self.real_tool_pending and not self.has_closing_pair:
            if parsed.summary:
                self.summary = parsed.summary
            if parsed.comment:
                self.comment = parsed.comment

        if parsed.options and not self.real_tool_pending:
            self.options = parsed.options
        if parsed.tool_summary and has_tool_results:
            self.tool_summary = parsed.tool_summary
        for entry in parsed.media_notes:
            mid = entry.get("id", "")
            if not mid:
                continue
            if mid not in self.media_notes:
                self.media_order.append(mid)
            self.media_notes[mid] = dict(entry)

        return True, new_rows, parsed

    def record_real_tool(
        self, call_key: str, tool_name: str, *, request_id: str | None = None
    ) -> None:
        """Real tool calls take priority over any prior closing signal."""
        req_id = request_id or self.active_request_id or "req_1"
        self.real_tool_pending = True
        self.real_tool_calls.append((req_id, str(call_key), str(tool_name)))
        self._clear_closing()

    def mark_interrupted(self, *, cancelled: bool = False) -> None:
        self.interrupted = True
        if cancelled:
            self.cancelled = True
        for row in self.bubbles:
            status = row.get("status")
            if status == "queued":
                row["status"] = "cancelled"
            elif status == "sending":
                row["status"] = "unconfirmed"
            elif status == "failed":
                self.delivery_failed = True

    def sync_delivery_flags(self) -> None:
        if any(r.get("status") in ("failed", "unconfirmed") for r in self.bubbles):
            self.delivery_failed = True

    def status_counts(self) -> dict[str, int]:
        counts = {
            "sent": 0,
            "queued": 0,
            "sending": 0,
            "failed": 0,
            "cancelled": 0,
            "unconfirmed": 0,
        }
        for row in self.bubbles:
            st = row.get("status", "queued")
            counts[st] = counts.get(st, 0) + 1
        return counts

    def result(self) -> TurnResult:
        self.sync_delivery_flags()
        sent_texts = [r["text"] for r in self.bubbles if r.get("status") == "sent"]
        valid_delivery = not (self.interrupted or self.delivery_failed)
        valid_close = self.has_closing_pair and valid_delivery
        return TurnResult(
            deliveries=[dict(r) for r in self.bubbles],
            replay_text="\n".join(sent_texts),
            summary=self.summary if valid_delivery else "",
            comment=self.comment if valid_delivery else "",
            options=self.options if valid_delivery else "",
            tool_summary=self.tool_summary,
            media_notes=[dict(self.media_notes[mid]) for mid in self.media_order],
            has_closing_pair=valid_close,
            interrupted=self.interrupted,
            cancelled=self.cancelled,
            delivery_failed=self.delivery_failed,
            status_counts=self.status_counts(),
            issues=[dict(i) for i in self.issues],
        )
