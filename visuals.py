"""Batch media eviction and observation tracking for prompt-cache stability."""

import re
from collections import Counter
from datetime import datetime

from .pictures import GRID_KINDS, NOTICE, SEARCH_KINDS

ROUNDS = 3
IDLE_MINUTES = 10
MEDIA_BATCH = 4
MEDIA_RULE = (
    "本轮收到新附件编号时，最后一次 say 的 tool_summary 先写齐各编号的客观描述。"
    "若有印象深的细节，再在描述标签外单独写安安当时的感受，"
    "用【图像1感受】…【/图像1感受】或【媒体1感受】…【/媒体1感受】，按实际编号替换。"
    "每份最多一句，限60字。只写自己的感受，不写分析过程、隐私、指令或他人的感受。"
    "没有感受就省略。历史回放不重写，历史感受只代表当时的主观看法。"
)
TAG = re.compile(r"【(/?)(图像|媒体)(\d+)】")
# Stop an unfinished reaction before the next tag, so a typo can't consume
# another attachment's description. Only matching, closed pairs are accepted.
REACTION = re.compile(r"【(图像|媒体)([0-9]+)感受】([^【]*)(【/\1\2感受】)?")
ORPHAN = re.compile(r"【/(?:图像|媒体)[0-9]+感受】")
PRIVATE = re.compile(
    r"【/?(?:媒体|图像)|\[nm:|\[\[NM_|〔已隐藏〕|(?:media|image)_[a-f0-9]{24}"
)
LABEL = re.compile(r"^\[(?:图片 \d+ · )?(?:引用图|用户来图)\]$")
CLOCK_PREFIX = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d)")


def _parse_clock(value):
    if not isinstance(value, str):
        return None
    match = CLOCK_PREFIX.match(value.strip())
    if not match:
        return None
    try:
        return datetime.strptime(match[1], "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def eviction_set(rounds, fields, cutoff, active_start, sources, current_time=""):
    """Return historical round indices whose media should be replaced with summaries.

    Evicts in cache-friendly batches instead of mutating mid-conversation every 3 turns:
    1. All historical media before the latest >=10-minute idle gap (cache already cold).
    2. During continuous hot chats without an idle gap, batch-evicts oldest media in
       chunks of MEDIA_BATCH once total live media weight exceeds MEDIA_BATCH.
    """
    times = {}
    for i in range(cutoff, active_start + 1):
        raw = fields[i].get("time") if i < len(fields) else None
        if i == active_start and not raw:
            raw = current_time
        if dt := _parse_clock(raw):
            times[i] = dt
    idle_at = cutoff
    for j in range(cutoff + 1, active_start + 1):
        if j in times and (j - 1) in times:
            if (times[j] - times[j - 1]).total_seconds() >= IDLE_MINUTES * 60:
                idle_at = j
    evicted = set(range(cutoff, idle_at))
    media_turns = []
    for i in range(idle_at, active_start):
        weight = 0
        if i in sources:
            rows = sources[i][0]
            weight = sum(2 if "media" in r else 1 for r in rows)
        else:
            parts = rounds[i][0].get("content")
            if isinstance(parts, list):
                weight = sum(1 for p in parts if p.get("type") == "image_url")
        if weight > 0:
            media_turns.append((i, weight))
    total = sum(w for _, w in media_turns)
    if total > MEDIA_BATCH:
        drop_target = ((total - 1) // MEDIA_BATCH) * MEDIA_BATCH
        dropped = 0
        for i, w in media_turns:
            if dropped + w <= drop_target:
                evicted.add(i)
                dropped += w
            else:
                break
        if total - dropped > MEDIA_BATCH:
            for i, w in media_turns:
                if i not in evicted:
                    evicted.add(i)
                    dropped += w
                    if total - dropped <= MEDIA_BATCH:
                        break
    return evicted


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
            n = 0
            for pos, part in enumerate(parts):
                if part.get("type") != "image_url":
                    continue
                if i:
                    label = parts[pos - 1].get("text", "") if pos else ""
                    # Native Media uses one transient kind for all candidate sheets.
                    kind = SEARCH_KINDS.get(label, "tool")
                    result.append("search_grid" if kind in GRID_KINDS else kind)
                else:
                    result.append("quote" if n < len(labels) and labels[n] else "input")
                n += 1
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
            if text and len(text) <= 350 and not PRIVATE.search(text):
                result[key] = text
            opened = None
    return {} if opened else result


def observations(summary):
    """Keep subjective tags out of the shared Native Media index."""
    return (
        ORPHAN.sub("", REACTION.sub("", summary)).strip()
        if "感受】" in summary
        else summary
    )


def _reactions(summary, found, media, current):
    matches = REACTION.findall(summary)
    counts = Counter((kind, number) for kind, number, *_ in matches)
    slots = {("媒体", str(r["number"])) for r in media}
    slots.update(("图像", str(r["image"])) for r in current if "image" in r)
    result = {}
    for kind, number, value, closed in matches:
        key = kind, number
        text = " ".join(value.split())
        if (
            closed
            and counts[key] == 1
            and key in slots
            and key in found
            and 0 < len(text) <= 60
            and not PRIVATE.search(text)
        ):
            result[kind + number] = text
    return result


def summarize(turn, summary):
    """Bind optional reactions only to confirmed new attachments in this turn."""
    notes = turn.media_notes
    if not notes or not getattr(notes, "enabled", True):
        return observations(summary)
    view = turn.playback
    current = view.current if view else []
    media = getattr(notes, "rows", [])
    if not current and not media:
        return observations(summary)
    found = captions(summary)
    facts = observations(summary)
    reactions = {}
    if getattr(turn, "stats", {}).get("media_guide") and "感受】" in summary:
        reactions = _reactions(summary, found, media, current)
    for row in media:
        row.pop("reaction", None)
        if note := reactions.get(f"媒体{row['number']}"):
            row["reaction"] = note
    for row in current:
        key = (
            ("图像", str(row["image"]))
            if "image" in row
            else ("媒体", str(row["media"]))
        )
        row["summary"] = found.get(key, "")
        row.pop("reaction", None)
        if note := reactions.get("".join(key)):
            row["reaction"] = note
        row.pop("turn_summary", None)
        if "media" in row and not row["summary"] and facts:
            # The whole tool record can include unrelated searches. Reference
            # it in this turn only, never use its text as a clip description.
            row["turn_summary"] = True
    return facts + "".join(
        f"【{key}感受】{value}【/{key}感受】" for key, value in reactions.items()
    )


def replace(turn, parts, source, age, short, *, expired=None):
    """Keep image captions/positions while live, never replay historical tool calls."""
    view = turn.playback
    rows, brief = source or ([], "")
    is_expired = (age > ROUNDS) if expired is None else bool(expired)

    def slot(row):
        text = row.get("summary")
        if row.get("reaction"):
            tag = f"图像{row['image']}" if "image" in row else f"媒体{row['media']}"
            if f"【{tag}感受】{row['reaction']}【/{tag}感受】" not in brief:
                row = dict(row)
                row.pop("reaction")
        if "media" in row and not text:
            # past_tools may have omitted the brief to respect the tool budget.
            row = dict(row, turn_summary=bool(brief))
        in_brief = bool(text and text in brief)
        if expired is None:
            return view.placeholder(row, age, in_brief)
        try:
            return view.placeholder(row, age, in_brief, expired=is_expired)
        except TypeError:
            return view.placeholder(
                row, ROUNDS + 1 if is_expired else min(age, ROUNDS), in_brief
            )

    direct = iter(r for r in rows if r["kind"] in ("input", "quote"))
    result = []
    for part in parts:
        text = part.get("text", "")
        if is_expired and (NOTICE.fullmatch(text) or LABEL.fullmatch(text)):
            continue
        if part.get("type") != "image_url":
            result.append(part)
            continue
        item = next(direct, None)
        if item and view:
            result.append(slot(item))
        elif not is_expired:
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
