"""Read-only chat projections of already filtered inspection snapshots."""

import json
import re

STEER = "This is a steer for the current turn"
QUOTED = re.compile(
    r"\n\n<Quoted Message>\s*\(([^()\n]+)\): (.*?)\n</Quoted Message>\s*$", re.S
)
MEDIA = ("inlineData", "inline_data", "fileData", "file_data")


def input_steps(steps):
    """A tool round may have many requests for the same user input."""
    previous = None
    for step in steps:
        stats = step.get("stats", {})
        point = (
            sum(stats.get(k, 0) for k in ("recent", "archived", "budget_dropped")),
            step.get("followup_count", 0),
        )
        if point != previous:
            yield step
        previous = point


def continuations(messages):
    """Read native 4.30 follow-ups before Gemini merges adjacent user parts."""
    for msg in messages:
        if msg.get("role") != "user" or not msg.get("_turn_continuation"):
            continue
        parts = parts_of(msg)
        if not any(
            isinstance(p, dict) and p.get("_no_save") and STEER in (p.get("text") or "")
            for p in parts
        ):
            continue
        text = "".join(
            p.get("text") or ""
            for p in parts
            if isinstance(p, dict) and p.get("type") == "text" and not p.get("_no_save")
        )
        if text.strip():
            yield present({"user_input": text, "notices": [STEER]}, [])


def parts_of(message):
    parts = message.get("parts") or message.get("content") or []
    return parts if isinstance(parts, list) else [parts]


def envelope(part):
    if isinstance(part, dict):
        result = part.get("functionResponse") or part.get("function_response")
        if result:
            if not isinstance(result, dict):
                return
            if result.get("name") != "soliumbra_reply" and not (
                result.get("name") == "context"
                and result.get("id") == "call_sync_final"
            ):
                return
            part = result.get("response")
            if isinstance(part, dict):
                part = part.get("content", part)
        else:
            part = part.get("text")
    if isinstance(part, str) and part.lstrip().startswith("{"):
        try:
            part = json.loads(part)
        except (ValueError, RecursionError):
            return
    if isinstance(part, dict) and isinstance(part.get("user_input"), str):
        return part


def present(value, extras):
    text = value["user_input"]
    # The chat bubble represents only the event that triggered this request.
    prior = value.get("prior_inputs")
    if isinstance(prior, list):
        for item in prior:
            n = item.get("chars") if isinstance(item, dict) else None
            if not isinstance(n, int) or n < 0 or text[n : n + 2] != "\n\n":
                break
            text = text[n + 2 :]
    sender = value.get("sender")
    name = sender.get("name", "") if isinstance(sender, dict) else ""
    quoted = value.get("quoted_messages")
    quotes = [
        {"name": str(q.get("name") or ""), "text": q["text"]}
        for q in (quoted if isinstance(quoted, list) else [])
        if isinstance(q, dict) and isinstance(q.get("text"), str)
    ]
    notices = value.get("notices")
    steer = isinstance(notices, list) and any(str(s).startswith(STEER) for s in notices)
    if steer:
        # AstrBot embeds follow-up quotes in the text and can reuse the turn owner.
        name = ""
        if match := QUOTED.search(text):
            quotes.append({"name": match[1], "text": match[2]})
            text = text[: match.start()]

    mentions = []
    media = 0
    for part in extras:
        if not isinstance(part, dict):
            continue
        if part.get("functionResponse") or part.get("function_response"):
            break
        if any(k in part for k in MEDIA) or part.get("type") in (
            "image_url",
            "audio_url",
            "video_url",
        ):
            media += 1
        extra = part.get("text")
        if isinstance(extra, str) and extra.strip().startswith("@"):
            mentions.append(extra.strip())
    if quotes or media or mentions:
        if text == "<attachment>":
            text = ""
        elif text.startswith("<attachment>\n@"):
            text = text.split("\n", 1)[1]
    if mentions:
        text = "\n".join([s for s in (text, *mentions) if s])
    return dict(
        question=text, sender=str(name or ""), quotes=quotes, media=media, steer=steer
    )


def describe(body):
    messages = body.get("contents") or body.get("contexts") or []
    for i in reversed(range(len(messages))):
        msg = messages[i]
        if not isinstance(msg, dict) or msg.get("role") not in ("user", "tool"):
            continue
        tool = msg["role"] == "tool"
        if (
            tool
            and msg.get("name") != "soliumbra_reply"
            and not (
                msg.get("name") == "context"
                and msg.get("tool_call_id") == "call_sync_final"
            )
        ):
            continue
        parts = parts_of(msg)
        # Gemini can merge the replayed input and a new steer into one user message.
        for j in reversed(range(len(parts))):
            value = envelope(parts[j])
            if value is None:
                continue
            extras = parts[j + 1 :]
            if tool and i + 1 < len(messages):
                following = messages[i + 1]
                if isinstance(following, dict) and following.get("role") == "user":
                    extras += parts_of(following)
            return present(value, extras)
    return {}
