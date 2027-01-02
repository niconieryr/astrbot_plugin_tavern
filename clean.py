"""Extract visible chat text without interpreting user input or running scripts."""

import json
import re

_HIDDEN = (
    r"think_nya~?|report_nya~?|think|thought|thinking|os|background|options|"
    r"summary|tool_summary|media_notes|comment|updatevariable|variableupdate|update_variable|statusblock|"
    r"memory_briefing|analysis|reasoning|details|cot|reflection|thoughts|"
    r"update_analysis|json_patch|jsonpatch|status_current_variable|bbi_image|"
    r"status|state|status_bar|choices|memory|variables|script|style|chapter"
)
_TAG = re.compile(rf"<\s*(/?)({_HIDDEN})(?=[\s/>])[^>]*>", re.I)
_BODY = re.compile(
    r"<(game|game_content|reply|final)\b[^>]*>(.*?)(?:</\1\s*>|$)", re.I | re.S
)
_GUIDE = re.compile(
    r"^\s*(?:\|\s*(?:小猫之神|猫神|友人|SoliUmbra)\s*\||(?:小猫之神|猫神|友人|SoliUmbra)[：:])",
    re.I,
)
_SELF = re.compile(r"^\s*(?:\|\s*夏目安安\s*\||夏目安安[：:])\s*")
_NOTE = re.compile(r"\[\[NM_[0-9a-f]+\]\].*$", re.S)

SUMMARY_LIMIT = 300
HISTORY_LEVEL_MAP = {
    "轻度": "minimal",
    "minimal": "minimal",
    "标准": "standard",
    "standard": "standard",
    "深度": "deep",
    "deep": "deep",
}


def normalize_clean_level(value) -> str:
    """Map localized or English replay cleaning level names to canonical keys."""
    if isinstance(value, str):
        return HISTORY_LEVEL_MAP.get(value.strip().lower(), HISTORY_LEVEL_MAP.get(value.strip(), "standard"))
    return "standard"


def strip_final_period(text: str) -> str:
    """Trim a chat bubble's ending without eating ASCII ellipses."""
    return re.sub(r"(?:[。．]+|(?<!\.)\.)\Z", "", text).rstrip()


_FIELDS = ("game_content", "game", "story_body")
_PRIVATE = {
    "think_nya",
    "report_nya",
    "summary",
    "tool_summary",
    "media_notes",
    "json_patch",
    "chapter",
    "options",
    "comment",
    "analysis",
}
_ENVELOPE = re.compile(
    r'^\s*\{\s*"(?:game_content|game|story_body|soliumbra_reply|reply|think_nya|summary|comment|tool_summary|media_notes|json_patch|chapter|report_nya|analysis)"\s*:'
)


def decode_args(value):
    """Recover only top-level string values. Never mine nested private fields."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return {}
    raw = value.strip()
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        if not _ENVELOPE.match(raw):
            return {}
        # Truncated final string or missing object terminators.
        for suffix in ("}", '"}', "}}", '"}}'):
            try:
                obj = json.loads(raw + suffix)
                break
            except (ValueError, RecursionError):
                continue
        else:
            return {}
    return obj if isinstance(obj, dict) else {}


def collect_extras(target, fields):
    """Only explicit, plain annotations can survive outside the QQ reply."""
    if target is None:
        return
    for key in ("comment", "options"):
        value = fields.get(key)
        if (
            key == "options"
            and isinstance(value, list)
            and all(isinstance(x, str) for x in value)
        ):
            value = "\n".join(value)
        if not isinstance(value, str):
            continue
        value = value.strip()
        if (
            value
            and len(value) <= 2000
            and not value.startswith(("{", "[", "```"))
            and "<" not in value
            and visible(value)[0] == value
        ):
            target.setdefault(key, value)


def history_extras(config, summary, extras):
    """Select non-spoken fields for model replay, independently of display."""
    level = normalize_clean_level(config.get("history_clean", "标准"))
    result = {}
    if level == "minimal" and summary and config.get("summaries") != "关闭":
        result["summary"] = summary[:SUMMARY_LIMIT]
    if level == "minimal" and extras.get("options"):
        result["options"] = extras["options"]
    if level in ("standard", "minimal") and extras.get("comment"):
        result["comment"] = extras["comment"]
    return result


def visible(text: str, depth=0, *, tool_notes=None, extras=None) -> tuple[str, str]:
    if depth > 4:
        return "", ""
    raw = text.strip().encode("utf-8", "replace").decode()
    if raw.startswith(("{", "```json")):
        candidate = raw.removeprefix("```json").removesuffix("```").strip()
        item = decode_args(candidate)
        for name in ("soliumbra_reply", "reply"):
            if name in item and isinstance(item[name], (dict, str)):
                item = decode_args(item[name])
                break
        if (
            any(k in item for k in _FIELDS)
            or _PRIVATE.intersection(item)
            or _ENVELOPE.match(candidate)
        ):
            body = next((item[k] for k in _FIELDS if isinstance(item.get(k), str)), "")
            collect_extras(extras, item)
            out, short = visible(body, depth + 1, extras=extras)
            note = item.get("summary")
            if tool_notes is not None and isinstance(item.get("tool_summary"), str):
                tool_notes.append(visible(item["tool_summary"], depth + 1)[0])
            if isinstance(note, str):
                short = visible(note, depth + 1)[0][:SUMMARY_LIMIT] or short
            return out, short
    raw = re.sub(
        r"<StatusPlaceHolderImpl\b[^>]*>(?:.*?</StatusPlaceHolderImpl>)?|</?update\s*>",
        "",
        raw,
        flags=re.I | re.S,
    )
    raw = re.sub(r"<!--.*?(?:-->|$)", "", raw, flags=re.S)
    raw = _NOTE.sub("", raw)
    # A stack also suppresses nested or interrupted private blocks.
    stack, pieces, summary = [], [], ""
    end = 0
    start_summary = None
    for m in _TAG.finditer(raw):
        if not stack:
            pieces.append(raw[end : m.start()])
        tag = m[2].lower().rstrip("~")
        if m[1]:
            if stack and stack[-1] == tag:
                if (
                    len(stack) == 1
                    and tag in ("summary", "tool_summary", "comment", "options")
                    and start_summary == end
                    and "<" not in raw[end : m.start()]
                ):
                    value = raw[end : m.start()].strip()
                    if tag == "summary" and not summary:
                        summary = value[:SUMMARY_LIMIT]
                    if tag == "tool_summary" and tool_notes is not None:
                        tool_notes.append(value)
                    if tag in ("comment", "options"):
                        collect_extras(extras, {tag: value})
                stack.pop()
        elif not m[0].endswith("/>"):
            if not stack and tag in ("summary", "tool_summary", "comment", "options"):
                start_summary = m.end()
            stack.append(tag)
        end = m.end()
    if not stack:
        pieces.append(raw[end:])
    text = "".join(pieces)
    bodies = [m[2] for m in _BODY.finditer(text)]
    if bodies:
        text = "\n".join(bodies)
    out = []
    guide = False
    for line in text.splitlines():
        if _GUIDE.match(line):
            guide = True
            continue
        if _SELF.match(line):
            guide = False
            line = _SELF.sub("", line)
        if not guide and "<<<|catgodml|" not in line:
            out.append(line)
    body = "\n".join(out).strip()
    if body != raw and _ENVELOPE.match(body):
        body, note = visible(body, depth + 1, extras=extras)
        summary = summary or note
    return body, summary
