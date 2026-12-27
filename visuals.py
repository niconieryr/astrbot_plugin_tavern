"""Three logical turns, including the one where the model saw the item."""

import re

from .pictures import NOTICE

ROUNDS = 3
TAG = re.compile(r"【(/?)(图像|媒体)(\d+)】")
LABEL = re.compile(r"^\[图片 \d+ · (?:引用图|用户来图)\]$")


def age_map(replies, active, notes, briefs):
    # Adjacent inputs, merged follow-ups and tool results don't advance time.
    age = 1
    ages = {}
    sources = {}
    for i in reversed(range(active)):
        if replies[i][0]:
            age += 1
        ages[i] = age
        note = notes[i] or {}
        if note.get("visuals"):
            start = max(0, i - note.get("steers", 0))
            sources[start] = (note["visuals"], briefs.get(i) or "")
    return ages, sources


def live_images(groups):
    result = []
    for group in groups:
        for i, msg in enumerate(group):
            parts = msg.get("content")
            if msg["role"] != "user" or not isinstance(parts, list):
                continue
            labels = [m[1] for p in parts if (m := NOTICE.fullmatch(p.get("text", "")))]
            for n, p in enumerate(
                part for part in parts if part.get("type") == "image_url"
            ):
                result.append(
                    "tool"
                    if i
                    else "quote"
                    if n < len(labels) and labels[n]
                    else "input"
                )
    return result


def captions(summary):
    result = {}
    opened = None
    seen = set()
    for tag in TAG.finditer(summary):
        key = tag[2], tag[3]
        if not tag[1]:
            if opened or key in seen:
                return {}
            opened = tag
            seen.add(key)
        elif not opened or (opened[2], opened[3]) != key:
            return {}
        else:
            text = " ".join(summary[opened.end() : tag.start()].split())
            if (
                text
                and len(text) <= 350
                and not re.search(
                    r"\[nm:|\[\[NM_|〔已隐藏〕|(?:media|image)_[a-f0-9]{24}", text
                )
            ):
                result[key] = text
            opened = None
    return {} if opened else result


def summarize(turn, summary):
    view = turn.playback
    if not view or not view.current or not turn.media_notes.enabled:
        return
    found = captions(summary)
    for row in view.current:
        key = (
            ("图像", str(row["image"]))
            if "image" in row
            else ("媒体", str(row["media"]))
        )
        row["summary"] = found.get(key, "")
        row.pop("turn_summary", None)
        if "media" in row and not row["summary"] and summary:
            # The whole tool record can include unrelated searches. Reference
            # it in this turn only, never use its text as a clip description.
            row["turn_summary"] = True


def replace(turn, parts, source, age, short):
    """Keep image captions/positions while live, never replay historical tool calls."""
    view = turn.playback
    rows, brief = source or ([], "")

    def slot(row):
        text = row.get("summary")
        if "media" in row and not text:
            # past_tools may have omitted the brief to respect the tool budget.
            row = dict(row, turn_summary=bool(brief))
        return view.placeholder(row, age, bool(text and text in brief))

    direct = iter(r for r in rows if r["kind"] in ("input", "quote"))
    result = []
    for part in parts:
        text = part.get("text", "")
        if age > ROUNDS and (NOTICE.fullmatch(text) or LABEL.fullmatch(text)):
            continue
        if part.get("type") != "image_url":
            result.append(part)
            continue
        item = next(direct, None)
        if item and view:
            result.append(slot(item))
        elif age <= ROUNDS:
            result.append(part)
        else:
            # Pre-upgrade chats have no per-image notes; never invent a caption.
            result.append(
                dict(
                    type="text",
                    text="[历史图片 · "
                    + ("当轮小结：" + short if short else "暂无画面描述")
                    + "]",
                )
            )
            turn.legacy_images.append(
                dict(kind="input", status="legacy", age=age, summary=short)
            )
    if view:
        for row in direct:
            result.append(slot(row))
        for row in rows:
            if row["kind"] not in ("input", "quote"):
                result.append(slot(row))
    return result


def report(turn):
    view = turn.playback
    items = turn.legacy_images.copy()
    if view:
        items.extend(view.history)
        items.extend(dict(row, age=1, status="original") for row in view.current)
    return [
        {k: v for k, v in r.items() if k not in ("ref", "mime", "fps")} for r in items
    ]
