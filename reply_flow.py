"""Turn-level state machine for structured streaming replies (I3).

Pure Python module with zero top-level AstrBot, storage, or network imports.
Uses ``reply_codec`` (I2) when available in the integrated tree; falls back to
a minimal v1.0 stub matching Checkpoint 1 (#9) during Stage 1 parallel work.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import re

REPLY_TOOL = "soliumbra_reply"
LEGACY_SAY_TOOL = "say"
TOOL_COMPAT = {
    LEGACY_SAY_TOOL: REPLY_TOOL,
    "soliumbra_say": REPLY_TOOL,
}
SUMMARY_MAX_LEN = 300
DELIVERY_STATES = frozenset(
    {"queued", "sending", "sent", "failed", "cancelled", "unconfirmed"}
)

try:
    from .reply_codec import (
        Bubble as _CodecBubble,
        Issue as _CodecIssue,
        ReplyParts as _CodecReplyParts,
        SUMMARY_MAX_LEN as _CODEC_SUMMARY_MAX_LEN,
        parse_legacy_say as _parse_legacy_say,
        parse_reply_call as _parse_reply_call,
    )

    USING_CODEC_STUB = False
    SUMMARY_MAX_LEN = _CODEC_SUMMARY_MAX_LEN
except ImportError:
    USING_CODEC_STUB = True

    _HIDDEN_STUB = (
        r"think_nya~?|report_nya~?|think|thought|thinking|os|background|"
        r"updatevariable|variableupdate|update_variable|statusblock|"
        r"memory_briefing|analysis|reasoning|details|cot|reflection|thoughts|"
        r"update_analysis|json_patch|jsonpatch|status_current_variable|"
        r"bbi_image|status|state|status_bar|choices|memory|variables|script|style"
    )
    _STRUCT_TAG_RE = re.compile(
        rf"<\s*(/?)(game|summary|comment|options|tool_summary|media_notes|chapter|{_HIDDEN_STUB})(?=[\s/>])([^>]*)>",
        re.I | re.S,
    )
    _EMOTION_RE = re.compile(r'\bemotion\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.I)
    _MEDIA_BLOCK_RE = re.compile(
        r'<\s*media\b([^>]*)>(.*?)</\s*media\s*>', re.I | re.S
    )
    _MEDIA_ID_RE = re.compile(r'\bid\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.I)
    _MEDIA_FIELD_RE = re.compile(
        r"<\s*(recognition|description|impression)\s*>(.*?)</\s*\1\s*>",
        re.I | re.S,
    )

    @dataclass
    class _CodecBubble:
        text: str
        emotion: str = ""
        index: int = 0

        def to_dict(self) -> dict:
            return asdict(self)

    @dataclass
    class _CodecIssue:
        code: str
        detail: str = ""
        tag: str = ""

        def to_dict(self) -> dict:
            return asdict(self)

    @dataclass
    class _CodecReplyParts:
        bubbles: list[_CodecBubble] = field(default_factory=list)
        summary: str = ""
        comment: str = ""
        options: str = ""
        tool_summary: str = ""
        media_notes: list[dict[str, str]] = field(default_factory=list)
        has_closing_pair: bool = False
        issues: list[_CodecIssue] = field(default_factory=list)

        def to_dict(self) -> dict:
            return {
                "bubbles": [b.to_dict() for b in self.bubbles],
                "summary": self.summary,
                "comment": self.comment,
                "options": self.options,
                "tool_summary": self.tool_summary,
                "media_notes": [dict(m) for m in self.media_notes],
                "has_closing_pair": self.has_closing_pair,
                "issues": [i.to_dict() for i in self.issues],
            }

    def _strip_period_stub(text: str) -> str:
        return re.sub(r"(?:[。．]+|(?<!\.)\.)\Z", "", text).rstrip()

    def _decode_strict_args(value) -> tuple[dict | None, str]:
        if isinstance(value, dict):
            return value, ""
        if not isinstance(value, str):
            return None, "invalid_args"
        raw = value.strip()
        if not raw:
            return None, "invalid_args"
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):
            if raw.startswith("{"):
                return None, "truncated_args"
            return None, "invalid_args"
        if not isinstance(obj, dict):
            return None, "invalid_args"
        return obj, ""

    def _parse_media_notes_stub(
        raw: str,
        *,
        allowed_media_ids: set[str] | frozenset[str] | None,
        impressions: bool,
        issues: list[_CodecIssue],
    ) -> list[dict[str, str]]:
        by_id: dict[str, dict[str, str]] = {}
        order: list[str] = []
        for match in _MEDIA_BLOCK_RE.finditer(raw):
            attrs, body = match.group(1), match.group(2)
            id_match = _MEDIA_ID_RE.search(attrs)
            mid = ((id_match.group(1) or id_match.group(2)) if id_match else "").strip()
            if not mid:
                issues.append(_CodecIssue("media_invalid_entry", tag="media"))
                continue
            if allowed_media_ids is not None and mid not in allowed_media_ids:
                issues.append(_CodecIssue("media_unknown_id", detail=mid, tag="media"))
                continue
            fields: dict[str, str] = {}
            for fm in _MEDIA_FIELD_RE.finditer(body):
                fields[fm.group(1).lower()] = " ".join(fm.group(2).split())
            desc = fields.get("description", "")
            if not desc:
                issues.append(
                    _CodecIssue("media_missing_description", detail=mid, tag="media")
                )
                continue
            entry: dict[str, str] = {"id": mid, "description": desc[:200]}
            if rec := fields.get("recognition", ""):
                entry["recognition"] = rec[:100]
            if impressions and (imp := fields.get("impression", "")):
                entry["impression"] = imp[:60]
            if mid in by_id:
                issues.append(
                    _CodecIssue("media_duplicate_id", detail=mid, tag="media")
                )
            else:
                order.append(mid)
            by_id[mid] = entry
        return [by_id[mid] for mid in order]

    def _parse_reply_call(
        args,
        *,
        tool_name: str = REPLY_TOOL,
        allowed_media_ids=None,
        has_tool_results: bool = True,
        impressions: bool = True,
        strip_period: bool = True,
    ) -> _CodecReplyParts:
        parts = _CodecReplyParts()
        if tool_name != REPLY_TOOL:
            parts.issues.append(_CodecIssue("unsupported_tool", detail=str(tool_name)))
            return parts
        obj, err = _decode_strict_args(args)
        if obj is None:
            parts.issues.append(_CodecIssue(err or "invalid_args"))
            return parts
        gc = obj.get("game_content")
        if not isinstance(gc, str):
            parts.issues.append(_CodecIssue("invalid_args", detail="game_content"))
            return parts
        allowed = (
            None
            if allowed_media_ids is None
            else {str(x).strip() for x in allowed_media_ids if str(x).strip()}
        )
        stack: list[tuple[str, int, str]] = []
        top_blocks: list[tuple[str, str, str]] = []
        pos = 0
        for m in _STRUCT_TAG_RE.finditer(gc):
            closing = bool(m.group(1))
            tag = m.group(2).lower().rstrip("~")
            attrs = m.group(3)
            if not stack and gc[pos : m.start()].strip():
                parts.issues.append(_CodecIssue("stray_text_ignored"))
            if closing:
                if not stack:
                    parts.issues.append(_CodecIssue("mismatched_tag", tag=tag))
                elif stack[-1][0] != tag:
                    parts.issues.append(_CodecIssue("mismatched_tag", tag=tag))
                    stack.pop()
                else:
                    open_tag, open_end, open_attrs = stack.pop()
                    if not stack:
                        top_blocks.append((open_tag, open_attrs, gc[open_end : m.start()]))
            else:
                if tag == "game" and stack:
                    parts.issues.append(_CodecIssue("nested_game_ignored", tag=tag))
                stack.append((tag, m.end(), attrs))
            pos = m.end()
        if not stack and gc[pos:].strip():
            parts.issues.append(_CodecIssue("stray_text_ignored"))
        for unclosed_tag, _, _ in stack:
            parts.issues.append(_CodecIssue("unclosed_tag", tag=unclosed_tag))

        has_summary = False
        has_comment = False
        for tag, attrs, body in top_blocks:
            if tag == "game":
                text = body.strip()
                if strip_period:
                    text = _strip_period_stub(text)
                if not text:
                    parts.issues.append(_CodecIssue("empty_game_ignored", tag="game"))
                    continue
                em = _EMOTION_RE.search(attrs)
                emotion = ((em.group(1) or em.group(2)) if em else "").strip()
                parts.bubbles.append(
                    _CodecBubble(text=text, emotion=emotion, index=len(parts.bubbles))
                )
            elif tag == "summary":
                val = body.strip()
                if len(val) > SUMMARY_MAX_LEN:
                    val = val[:SUMMARY_MAX_LEN]
                    parts.issues.append(_CodecIssue("summary_truncated", tag="summary"))
                if val:
                    if has_summary:
                        parts.issues.append(_CodecIssue("duplicate_summary", tag="summary"))
                    parts.summary = val
                    has_summary = True
            elif tag == "comment":
                val = body.strip()
                if val:
                    if has_comment:
                        parts.issues.append(_CodecIssue("duplicate_comment", tag="comment"))
                    parts.comment = val
                    has_comment = True
            elif tag == "options":
                val = body.strip()
                if val:
                    if parts.options:
                        parts.issues.append(_CodecIssue("duplicate_options", tag="options"))
                    parts.options = val
            elif tag == "tool_summary":
                val = body.strip()
                if val:
                    if not has_tool_results:
                        parts.issues.append(
                            _CodecIssue("tool_summary_without_result", tag="tool_summary")
                        )
                    else:
                        if parts.tool_summary:
                            parts.issues.append(
                                _CodecIssue("duplicate_tool_summary", tag="tool_summary")
                            )
                        parts.tool_summary = val
            elif tag == "media_notes":
                parts.media_notes.extend(
                    _parse_media_notes_stub(
                        body,
                        allowed_media_ids=allowed,
                        impressions=impressions,
                        issues=parts.issues,
                    )
                )
            elif tag == "chapter":
                parts.issues.append(_CodecIssue("chapter_ignored", tag="chapter"))

        parts.has_closing_pair = has_summary and has_comment
        if (has_summary or has_comment) and not parts.has_closing_pair:
            parts.issues.append(_CodecIssue("incomplete_closing_pair"))
        return parts

    def _parse_legacy_say(args, *, replay: bool = False) -> _CodecReplyParts:
        parts = _CodecReplyParts()
        obj, err = _decode_strict_args(args)
        if obj is None:
            parts.issues.append(_CodecIssue(err or "invalid_args"))
            return parts
        raw = obj.get("text")
        if not isinstance(raw, str):
            parts.issues.append(_CodecIssue("invalid_args", detail="text"))
            return parts
        text = raw.strip() if replay else _strip_period_stub(raw.strip())
        if text:
            parts.bubbles.append(
                _CodecBubble(text=text, emotion=str(obj.get("emotion") or ""), index=0)
            )
        summary = obj.get("summary")
        if isinstance(summary, str) and summary.strip():
            s = summary.strip()
            if len(s) > SUMMARY_MAX_LEN:
                s = s[:SUMMARY_MAX_LEN]
                parts.issues.append(_CodecIssue("summary_truncated", tag="summary"))
            parts.summary = s
        comment = obj.get("comment")
        if isinstance(comment, str) and comment.strip():
            parts.comment = comment.strip()
        tool_summary = obj.get("tool_summary")
        if isinstance(tool_summary, str) and tool_summary.strip():
            parts.tool_summary = tool_summary.strip()
        return parts


parse_reply_call = _parse_reply_call
parse_legacy_say = _parse_legacy_say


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
        self.real_tool_pending = False
        self.interrupted = False
        self.cancelled = False
        return req_id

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
            )
            row = rec.to_dict()
            self.bubbles.append(row)
            new_rows.append(row)

        # Any new public body revokes an earlier closing pair.
        if new_rows and self.has_closing_pair:
            self.has_closing_pair = False
            self.closing_source_call = None
            self.summary = ""
            self.comment = ""

        # Closing pair is accepted only when BOTH non-empty closed top-level
        # <summary> and <comment> appear in the same complete call and no real
        # tool call has already taken priority in this request.
        if parsed.has_closing_pair and not self.real_tool_pending:
            self.has_closing_pair = True
            self.closing_source_call = key
            self.summary = parsed.summary
            self.comment = parsed.comment

        if parsed.options:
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
        if self.has_closing_pair:
            self.has_closing_pair = False
            self.closing_source_call = None
            self.summary = ""
            self.comment = ""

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
        if any(r.get("status") == "failed" for r in self.bubbles):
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
        valid_close = self.has_closing_pair and not self.interrupted
        return TurnResult(
            deliveries=[dict(r) for r in self.bubbles],
            replay_text="\n".join(sent_texts),
            summary=self.summary if valid_close else "",
            comment=self.comment if valid_close else "",
            options=self.options,
            tool_summary=self.tool_summary,
            media_notes=[dict(self.media_notes[mid]) for mid in self.media_order],
            has_closing_pair=valid_close,
            interrupted=self.interrupted,
            cancelled=self.cancelled,
            delivery_failed=self.delivery_failed,
            status_counts=self.status_counts(),
            issues=[dict(i) for i in self.issues],
        )
