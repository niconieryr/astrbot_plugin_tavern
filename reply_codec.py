"""Pure, side-effect-free parser and formatter for soliumbra_reply (I2)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .clean import SUMMARY_LIMIT, normalize_clean_level, strip_final_period, visible
from .visuals import PRIVATE as MEDIA_PRIVATE
from .visuals import validate_media_notes

REPLY_TOOL = "soliumbra_reply"
LEGACY_SAY_TOOL = "say"

SUMMARY_MAX_LEN = SUMMARY_LIMIT
COMMENT_MAX_LEN = 2000
OPTIONS_MAX_LEN = 2000
TOOL_SUMMARY_MAX_LEN = 2000
MEDIA_DESC_MAX_LEN = 200
MEDIA_RECOGNITION_MAX_LEN = 100
MEDIA_IMPRESSION_MAX_LEN = 60

_PUBLIC_TAG = "game"
_ANNOTATION_TAGS = frozenset({"summary", "comment", "options", "tool_summary", "media_notes"})
_IGNORED_TAGS = frozenset({"chapter"})
_HIDDEN_TAGS = frozenset(
    {
        "think_nya",
        "report_nya",
        "think",
        "thought",
        "thinking",
        "os",
        "background",
        "updatevariable",
        "variableupdate",
        "update_variable",
        "statusblock",
        "memory_briefing",
        "analysis",
        "reasoning",
        "details",
        "cot",
        "reflection",
        "thoughts",
        "update_analysis",
        "json_patch",
        "jsonpatch",
        "status_current_variable",
        "bbi_image",
        "status",
        "state",
        "status_bar",
        "choices",
        "memory",
        "variables",
        "script",
        "style",
        "statusplaceholderimpl",
        "update",
    }
)
_KNOWN_TAGS = _ANNOTATION_TAGS | _IGNORED_TAGS | _HIDDEN_TAGS | {_PUBLIC_TAG, "media"}

_TAG_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_~-]*")
_ATTR_RE = re.compile(r"""([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")
_NOTE_MARKER_RE = re.compile(r"\[\[NM_[0-9a-f]+\]\].*$", re.DOTALL)


@dataclass
class Bubble:
    text: str
    emotion: str = ""
    index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "emotion": self.emotion, "index": self.index}


@dataclass
class Issue:
    code: str
    detail: str = ""
    tag: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail, "tag": self.tag}


@dataclass
class ReplyParts:
    bubbles: list[Bubble] = field(default_factory=list)
    summary: str = ""
    comment: str = ""
    options: str = ""
    tool_summary: str = ""
    media_notes: list[dict[str, str]] = field(default_factory=list)
    has_closing_pair: bool = False
    issues: list[Issue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bubbles": [b.to_dict() for b in self.bubbles],
            "summary": self.summary,
            "comment": self.comment,
            "options": self.options,
            "tool_summary": self.tool_summary,
            "media_notes": [dict(n) for n in self.media_notes],
            "has_closing_pair": self.has_closing_pair,
            "issues": [i.to_dict() for i in self.issues],
        }


def _norm_tag(name: str) -> str:
    return name.lower().rstrip("~")


def _parse_attrs(raw: str) -> tuple[dict[str, str], bool]:
    """Parse XML-like attributes; reject unclosed quotes or dangling text."""
    attrs: dict[str, str] = {}
    pos = 0
    length = len(raw)
    while pos < length:
        while pos < length and raw[pos].isspace():
            pos += 1
        if pos >= length:
            break
        m = _ATTR_RE.match(raw, pos)
        if not m:
            return attrs, False
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
        attrs[key] = val.strip()
        pos = m.end()
    return attrs, True


def _scan_tag_end(text: str, start: int) -> int:
    """Return index of closing '>' respecting quoted attribute values, or -1."""
    quote = ""
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        else:
            if ch in ('"', "'"):
                quote = ch
            elif ch == ">":
                return i
            elif ch == "<":
                return -1
        i += 1
    return -1


def _strip_hidden_inline(text: str) -> str:
    """Remove any nested hidden/comment blocks inside a single trusted tag body."""
    if "<" not in text and "[[NM_" not in text:
        return text
    text = _NOTE_MARKER_RE.sub("", text)
    out: list[str] = []
    stack: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("<!--", i):
            close = text.find("-->", i + 4)
            if close == -1:
                break
            i = close + 3
            continue
        if text[i] != "<":
            if not stack:
                out.append(text[i])
            i += 1
            continue
        pos = i + 1
        while pos < n and text[pos].isspace():
            pos += 1
        closing = pos < n and text[pos] == "/"
        if closing:
            pos += 1
            while pos < n and text[pos].isspace():
                pos += 1
        m = _TAG_NAME_RE.match(text, pos)
        if not m:
            if not stack:
                out.append(text[i])
            i += 1
            continue
        tag = _norm_tag(m.group(0))
        if tag not in _KNOWN_TAGS:
            if not stack:
                out.append(text[i])
            i += 1
            continue
        gt = _scan_tag_end(text, m.end())
        if gt == -1:
            break
        raw_attrs = text[m.end() : gt].strip()
        self_closing = not closing and raw_attrs.endswith("/")
        if closing:
            if raw_attrs:
                i = gt + 1
                continue
            if stack and stack[-1] == tag:
                stack.pop()
            elif tag in stack:
                while stack and stack[-1] != tag:
                    stack.pop()
                if stack:
                    stack.pop()
        elif not self_closing and (
            stack or tag in _HIDDEN_TAGS or tag in _ANNOTATION_TAGS or tag in _IGNORED_TAGS
        ):
            stack.append(tag)
        i = gt + 1
    return "".join(out)


def _clean_emotion(value: str) -> str:
    if not value:
        return ""
    cleaned = " ".join(value.split())
    if len(cleaned) > 40 or "<" in cleaned or ">" in cleaned or MEDIA_PRIVATE.search(cleaned):
        return ""
    return cleaned


def _parse_media_notes_xml(
    body: str,
    *,
    allowed_media_ids: Iterable[str] | None,
    impressions: bool,
    issues: list[Issue],
) -> list[dict[str, str]]:
    """Extract <media id="..."><recognition/description/impression></media> items."""
    raw_items: list[dict[str, str]] = []
    i = 0
    n = len(body)
    while i < n:
        if body.startswith("<!--", i):
            close = body.find("-->", i + 4)
            if close == -1:
                issues.append(Issue("malformed_tag", "unclosed comment in media_notes", "media_notes"))
                break
            i = close + 3
            continue
        lt = body.find("<", i)
        if lt == -1:
            break
        pos = lt + 1
        while pos < n and body[pos].isspace():
            pos += 1
        closing = pos < n and body[pos] == "/"
        if closing:
            pos += 1
            while pos < n and body[pos].isspace():
                pos += 1
        m = _TAG_NAME_RE.match(body, pos)
        if not m:
            i = lt + 1
            continue
        tag = _norm_tag(m.group(0))
        gt = _scan_tag_end(body, m.end())
        if gt == -1:
            issues.append(Issue("malformed_tag", "unclosed media tag", tag))
            break
        if closing or tag != "media":
            i = gt + 1
            continue
        attr_str = body[m.end() : gt].strip()
        if attr_str.endswith("/"):
            issues.append(Issue("media_missing_description", "self-closing media", "media"))
            i = gt + 1
            continue
        attrs, ok = _parse_attrs(attr_str)
        if not ok:
            issues.append(Issue("malformed_tag", "invalid media attributes", "media"))
            i = gt + 1
            continue
        close_match = re.search(r"<\s*/\s*media\s*>", body[gt + 1 :], re.IGNORECASE)
        if not close_match:
            issues.append(Issue("unclosed_tag", "unclosed media element", "media"))
            break
        inner = body[gt + 1 : gt + 1 + close_match.start()]
        i = gt + 1 + close_match.end()
        item: dict[str, str] = {}
        if "id" in attrs:
            item["id"] = attrs["id"]
        for field_name in ("recognition", "description", "impression"):
            fm = re.search(
                rf"<\s*{field_name}\s*>(.*?)<\s*/\s*{field_name}\s*>",
                inner,
                re.IGNORECASE | re.DOTALL,
            )
            if fm:
                val = _strip_hidden_inline(fm.group(1)).strip()
                if val:
                    item[field_name] = val
        raw_items.append(item)

    if not raw_items:
        return []
    entries, media_issues = validate_media_notes(
        raw_items,
        allowed_media_ids,
        impressions=impressions,
        last_wins=True,
    )
    for code, detail in media_issues:
        issues.append(Issue(code, detail, "media"))
    return entries


def _clean_annotation(raw: str, limit: int) -> str:
    cleaned = _strip_hidden_inline(raw).strip()
    if not cleaned:
        return ""
    if MEDIA_PRIVATE.search(cleaned):
        return ""
    return cleaned[:limit]


def parse_game_content(
    game_content: str,
    *,
    allowed_media_ids: Iterable[str] | None = None,
    has_tool_results: bool = True,
    impressions: bool = True,
    strip_period: bool = True,
) -> ReplyParts:
    """Strictly parse soliumbra_reply.game_content into ReplyParts with zero side effects."""
    parts = ReplyParts()
    if not isinstance(game_content, str):
        parts.issues.append(Issue("invalid_args", "game_content is not a string"))
        return parts
    if not game_content.strip():
        return parts

    text = game_content.encode("utf-8", "replace").decode("utf-8")
    n = len(text)
    i = 0

    stack: list[tuple[str, int, dict[str, str], bool, bool]] = []
    # Each frame: (tag, content_start, attrs, has_nested_hidden, malformed)
    bubble_chunks: list[str] = []
    active_bubble_start: int | None = None

    summary_ok = False
    comment_ok = False
    saw_summary = False
    saw_comment = False

    def _flush_stray(start: int, end: int) -> None:
        segment = text[start:end]
        if segment.strip():
            parts.issues.append(Issue("stray_text_ignored", "text outside top-level tags"))

    stray_start = 0

    while i < n:
        if text.startswith("<!--", i):
            close = text.find("-->", i + 4)
            if close == -1:
                parts.issues.append(Issue("malformed_tag", "unclosed html comment"))
                if not stack:
                    _flush_stray(stray_start, i)
                stray_start = n
                break
            if not stack:
                _flush_stray(stray_start, i)
                stray_start = close + 3
            elif len(stack) == 1 and stack[0][0] == _PUBLIC_TAG and active_bubble_start is not None:
                bubble_chunks.append(text[active_bubble_start:i])
                active_bubble_start = close + 3
            i = close + 3
            continue

        if text[i] != "<":
            i += 1
            continue

        pos = i + 1
        while pos < n and text[pos].isspace():
            pos += 1
        closing = pos < n and text[pos] == "/"
        if closing:
            pos += 1
            while pos < n and text[pos].isspace():
                pos += 1
        m = _TAG_NAME_RE.match(text, pos)
        if not m:
            # Literal '<' like "a < b" is allowed inside a block.
            i += 1
            continue

        raw_name = m.group(0)
        tag = _norm_tag(raw_name)
        if tag not in _KNOWN_TAGS:
            i += 1
            continue

        gt = _scan_tag_end(text, m.end())
        if gt == -1:
            parts.issues.append(Issue("malformed_tag", "unclosed tag bracket", tag))
            if not stack:
                _flush_stray(stray_start, i)
            stray_start = n
            break

        raw_attrs = text[m.end() : gt]
        stripped_attrs = raw_attrs.strip()
        self_closing = not closing and stripped_attrs.endswith("/")
        if self_closing:
            stripped_attrs = stripped_attrs[:-1].rstrip()

        if closing:
            if stripped_attrs:
                parts.issues.append(
                    Issue("malformed_tag", f"invalid closing tag </{raw_name}>", tag)
                )
                i = gt + 1
                continue
            if not stack:
                parts.issues.append(Issue("mismatched_tag", "orphan closing tag", tag))
                _flush_stray(stray_start, i)
                stray_start = gt + 1
                i = gt + 1
                continue
            top_tag, start_idx, attrs, _, is_malformed = stack[-1]
            if top_tag != tag:
                parts.issues.append(
                    Issue("mismatched_tag", f"expected </{top_tag}> got </{tag}>", tag)
                )
                i = gt + 1
                continue
            stack.pop()
            inner = text[start_idx:i]
            if not stack:
                stray_start = gt + 1
                if is_malformed:
                    if tag == _PUBLIC_TAG:
                        bubble_chunks.clear()
                        active_bubble_start = None
                    elif tag == "summary":
                        saw_summary = True
                    elif tag == "comment":
                        saw_comment = True
                    i = gt + 1
                    continue
                if tag == _PUBLIC_TAG:
                    if active_bubble_start is not None:
                        bubble_chunks.append(text[active_bubble_start:i])
                    raw_body = "".join(bubble_chunks)
                    bubble_chunks.clear()
                    active_bubble_start = None
                    raw_body = _NOTE_MARKER_RE.sub("", raw_body).strip()
                    if strip_period:
                        raw_body = strip_final_period(raw_body)
                    if raw_body:
                        emotion = _clean_emotion(attrs.get("emotion", ""))
                        parts.bubbles.append(
                            Bubble(text=raw_body, emotion=emotion, index=len(parts.bubbles))
                        )
                    else:
                        parts.issues.append(Issue("empty_game_ignored", "empty game block", "game"))
                elif tag == "summary":
                    saw_summary = True
                    raw_clean = _strip_hidden_inline(inner).strip()
                    if raw_clean and not MEDIA_PRIVATE.search(raw_clean):
                        if len(raw_clean) > SUMMARY_MAX_LEN:
                            parts.issues.append(
                                Issue("summary_truncated", f"exceeded {SUMMARY_MAX_LEN}", "summary")
                            )
                            raw_clean = raw_clean[:SUMMARY_MAX_LEN]
                        if parts.summary:
                            parts.issues.append(Issue("duplicate_summary", "kept last valid", "summary"))
                        parts.summary = raw_clean
                        summary_ok = True
                elif tag == "comment":
                    saw_comment = True
                    cleaned = _clean_annotation(inner, COMMENT_MAX_LEN)
                    if cleaned:
                        if parts.comment:
                            parts.issues.append(Issue("duplicate_comment", "kept last valid", "comment"))
                        parts.comment = cleaned
                        comment_ok = True
                elif tag == "options":
                    cleaned = _clean_annotation(inner, OPTIONS_MAX_LEN)
                    if cleaned:
                        if parts.options:
                            parts.issues.append(Issue("duplicate_options", "kept last valid", "options"))
                        parts.options = cleaned
                elif tag == "tool_summary":
                    if not has_tool_results:
                        parts.issues.append(
                            Issue("tool_summary_without_result", "no real tool result", "tool_summary")
                        )
                    else:
                        cleaned = _clean_annotation(inner, TOOL_SUMMARY_MAX_LEN)
                        if cleaned:
                            if parts.tool_summary:
                                parts.issues.append(
                                    Issue("duplicate_tool_summary", "kept last valid", "tool_summary")
                                )
                            parts.tool_summary = cleaned
                elif tag == "media_notes":
                    notes = _parse_media_notes_xml(
                        inner,
                        allowed_media_ids=allowed_media_ids,
                        impressions=impressions,
                        issues=parts.issues,
                    )
                    if notes:
                        merged: dict[str, dict[str, str]] = {
                            item["id"]: item for item in parts.media_notes
                        }
                        for item in notes:
                            if item["id"] in merged:
                                parts.issues.append(
                                    Issue("media_duplicate_id", item["id"], "media")
                                )
                                del merged[item["id"]]
                            merged[item["id"]] = item
                        parts.media_notes = list(merged.values())
                elif tag == "chapter":
                    parts.issues.append(Issue("chapter_ignored", "ignored in daily reply", "chapter"))
            else:
                # Exiting a nested tag inside a top-level <game> resumes capturing text.
                if len(stack) == 1 and stack[0][0] == _PUBLIC_TAG and tag != _PUBLIC_TAG:
                    active_bubble_start = gt + 1
            i = gt + 1
            continue

        # Opening or self-closing tag.
        attrs, attrs_ok = _parse_attrs(stripped_attrs)
        is_malformed = not attrs_ok
        if is_malformed:
            parts.issues.append(Issue("malformed_tag", "invalid attributes", tag))

        if self_closing:
            if not stack:
                _flush_stray(stray_start, i)
                stray_start = gt + 1
                if tag == _PUBLIC_TAG:
                    parts.issues.append(Issue("empty_game_ignored", "self-closing game", "game"))
                elif tag == "chapter":
                    parts.issues.append(Issue("chapter_ignored", "ignored in daily reply", "chapter"))
                elif tag == "summary":
                    saw_summary = True
                elif tag == "comment":
                    saw_comment = True
            elif tag == _PUBLIC_TAG:
                parts.issues.append(Issue("nested_game_ignored", "self-closing nested game", "game"))
            i = gt + 1
            continue

        if not stack:
            _flush_stray(stray_start, i)
            if tag == "media":
                parts.issues.append(Issue("media_outside_notes", "top-level media ignored", "media"))
            stack.append((tag, gt + 1, attrs if attrs_ok else {}, False, is_malformed))
            if tag == _PUBLIC_TAG:
                bubble_chunks.clear()
                active_bubble_start = (gt + 1) if not is_malformed else None
            stray_start = gt + 1
        else:
            if tag == _PUBLIC_TAG:
                parts.issues.append(Issue("nested_game_ignored", "game inside another block", "game"))
            if len(stack) == 1 and stack[0][0] == _PUBLIC_TAG and active_bubble_start is not None:
                bubble_chunks.append(text[active_bubble_start:i])
                active_bubble_start = None
            stack.append((tag, gt + 1, attrs if attrs_ok else {}, True, is_malformed))
        i = gt + 1

    if not stack:
        _flush_stray(stray_start, n)
    else:
        for unclosed_tag, _, _, _, _ in reversed(stack):
            parts.issues.append(Issue("unclosed_tag", f"unclosed <{unclosed_tag}>", unclosed_tag))
            if unclosed_tag == "summary" and len(stack) == 1:
                saw_summary = True
            if unclosed_tag == "comment" and len(stack) == 1:
                saw_comment = True

    parts.has_closing_pair = bool(summary_ok and comment_ok and parts.summary and parts.comment)
    if not parts.has_closing_pair and (saw_summary or saw_comment):
        parts.issues.append(
            Issue("incomplete_closing_pair", "requires both non-empty closed summary and comment")
        )
    return parts


def parse_reply_call(
    args: Any,
    *,
    tool_name: str = REPLY_TOOL,
    allowed_media_ids: Iterable[str] | None = None,
    has_tool_results: bool = True,
    impressions: bool = True,
    strip_period: bool = True,
) -> ReplyParts:
    """Strictly parse a complete soliumbra_reply tool call without side effects."""
    if tool_name != REPLY_TOOL:
        return ReplyParts(issues=[Issue("unsupported_tool", str(tool_name))])

    obj: dict[str, Any] | None = None
    if isinstance(args, dict):
        obj = args
    elif isinstance(args, str):
        raw = args.strip()
        if not raw:
            return ReplyParts(issues=[Issue("invalid_args", "empty arguments")])
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            code = "truncated_args" if raw.startswith("{") else "invalid_args"
            return ReplyParts(issues=[Issue(code, "incomplete or invalid JSON")])
        if not isinstance(parsed, dict):
            return ReplyParts(issues=[Issue("invalid_args", "arguments must be an object")])
        obj = parsed
    else:
        return ReplyParts(issues=[Issue("invalid_args", "unsupported arguments type")])

    # think_nya is strictly isolated and never read into public or stored outputs.
    game_content = obj.get("game_content")
    if not isinstance(game_content, str):
        return ReplyParts(issues=[Issue("invalid_args", "missing string game_content")])

    parts = parse_game_content(
        game_content,
        allowed_media_ids=allowed_media_ids,
        has_tool_results=has_tool_results,
        impressions=impressions,
        strip_period=strip_period,
    )

    # Compatibility: accept structured Native Media array if supplied on args
    # (and not superseded by <media_notes> XML inside game_content).
    if "media_notes" in obj and obj["media_notes"] is not None:
        raw_notes = obj["media_notes"]
        if isinstance(raw_notes, list):
            entries, media_issues = validate_media_notes(
                raw_notes,
                allowed_media_ids,
                impressions=impressions,
                last_wins=True,
            )
            for code, detail in media_issues:
                parts.issues.append(Issue(code, detail, "media"))
            if entries:
                merged: dict[str, dict[str, str]] = {item["id"]: item for item in parts.media_notes}
                for item in entries:
                    if item["id"] in merged:
                        parts.issues.append(Issue("media_duplicate_id", item["id"], "media"))
                        del merged[item["id"]]
                    merged[item["id"]] = item
                parts.media_notes = list(merged.values())
        else:
            parts.issues.append(Issue("media_invalid_entry", "media_notes must be a list", "media"))

    return parts


def parse_legacy_say(args: Any, *, replay: bool = False) -> ReplyParts:
    """Read-only compatibility converter for historical say(text) calls."""
    obj: dict[str, Any] = {}
    if isinstance(args, dict):
        obj = args
    elif isinstance(args, str):
        try:
            parsed = json.loads(args)
            if isinstance(parsed, dict):
                obj = parsed
        except (ValueError, RecursionError):
            return ReplyParts(issues=[Issue("invalid_args", "invalid legacy say JSON")])
    else:
        return ReplyParts(issues=[Issue("invalid_args", "unsupported legacy say args")])

    raw = obj.get("text")
    if not isinstance(raw, str):
        return ReplyParts(issues=[Issue("invalid_args", "legacy say missing text")])

    raw = re.sub(
        r"【((?:媒体|图像)\d+(?:感受)?)】.*?(?:【/\1】|$)|【/(?:媒体|图像)\d+(?:感受)?】",
        "",
        raw,
        flags=re.DOTALL,
    )
    text, note = visible(raw)
    text = text.strip()
    if not replay:
        text = strip_final_period(text)
    parts = ReplyParts()
    if text:
        parts.bubbles.append(Bubble(text=text, emotion="", index=0))
    raw_summary = obj.get("summary")
    if isinstance(raw_summary, str) and raw_summary.strip():
        parts.summary = visible(raw_summary)[0].strip()[:SUMMARY_MAX_LEN]
    elif note:
        parts.summary = note[:SUMMARY_MAX_LEN]
    raw_comment = obj.get("comment")
    if isinstance(raw_comment, str) and raw_comment.strip():
        parts.comment = visible(raw_comment)[0].strip()[:COMMENT_MAX_LEN]
    raw_options = obj.get("options")
    if isinstance(raw_options, list) and all(isinstance(x, str) for x in raw_options):
        parts.options = "\n".join(raw_options).strip()[:OPTIONS_MAX_LEN]
    elif isinstance(raw_options, str) and raw_options.strip():
        parts.options = raw_options.strip()[:OPTIONS_MAX_LEN]
    parts.has_closing_pair = bool(parts.summary and parts.comment)
    return parts


def format_replay_content(
    bubbles: Iterable[Bubble | dict[str, Any] | str],
    *,
    summary: str = "",
    comment: str = "",
    options: str = "",
    level: str = "standard",
    summaries_enabled: bool = True,
) -> str:
    """Render confirmed bubbles and allowed annotations for historical replay.

    Cleaning tiers:
      - minimal / 轻度: bubbles + comment + summary (if enabled) + options
      - standard / 标准 (default): bubbles + comment
      - deep / 深度: bubbles only
    """
    canonical = normalize_clean_level(level)
    blocks: list[str] = []
    for item in bubbles:
        if isinstance(item, Bubble):
            text, emotion = item.text, item.emotion
        elif isinstance(item, dict):
            text = str(item.get("text", ""))
            emotion = str(item.get("emotion", ""))
        else:
            text, emotion = str(item), ""
        text = text.strip()
        if not text:
            continue
        emotion = _clean_emotion(emotion)
        if emotion:
            blocks.append(f'<game emotion="{emotion}">{text}</game>')
        else:
            blocks.append(f"<game>{text}</game>")

    if canonical in ("minimal", "standard") and isinstance(comment, str):
        c = comment.strip()
        if c:
            blocks.append(f"<comment>{c[:COMMENT_MAX_LEN]}</comment>")

    if canonical == "minimal" and summaries_enabled and isinstance(summary, str):
        s = summary.strip()
        if s:
            blocks.append(f"<summary>{s[:SUMMARY_MAX_LEN]}</summary>")

    if canonical == "minimal" and isinstance(options, str):
        o = options.strip()
        if o:
            blocks.append(f"<options>{o[:OPTIONS_MAX_LEN]}</options>")

    return "\n".join(blocks)
