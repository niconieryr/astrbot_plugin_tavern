"""Extract visible chat text without interpreting user input or running scripts."""

import json
import re

_HIDDEN = (
    r"think_nya~?|report_nya~?|think|thought|thinking|os|background|options|"
    r"summary|comment|updatevariable|variableupdate|update_variable|statusblock|"
    r"memory_briefing|analysis|reasoning"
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


def visible(text: str) -> tuple[str, str]:
    raw = text.strip()
    if raw.startswith(("{", "```json")):
        try:
            item = json.loads(raw.removeprefix("```json").removesuffix("```").strip())
            if isinstance(item, dict) and "soliumbra_reply" in item:
                item = item["soliumbra_reply"]
            if isinstance(item, dict) and isinstance(item.get("game_content"), str):
                raw = item["game_content"]
        except (ValueError, RecursionError):
            pass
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
                    stack == ["summary"]
                    and start_summary == end
                    and "<" not in raw[end : m.start()]
                    and not summary
                ):
                    summary = raw[end : m.start()].strip()[:200]
                stack.pop()
        elif not m[0].endswith("/>"):
            if not stack and tag == "summary":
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
    return "\n".join(out).strip(), summary
