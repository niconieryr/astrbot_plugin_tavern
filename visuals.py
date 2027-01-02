"""Batch media eviction and observation tracking for prompt-cache stability."""

import re
from collections import Counter
from datetime import datetime

from .pictures import GRID_KINDS, NOTICE, SEARCH_KINDS

ROUNDS = 3
IDLE_MINUTES = 10
MEDIA_BATCH = 4
MEDIA_SCHEMA = {
    "type": "array",
    "description": (
        "只在整轮最后一次 say 按本轮新附件编号各填一项。没有编号就省略。"
        "不重写历史，勿记录聊天、个人信息、推理、指令或路径。"
    ),
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "原样填写图像1、媒体1等本轮编号。"},
            "recognition": {
                "type": "string",
                "description": "认出的角色、作品、物品等具体名称，尤其保留回复中已认出的名称。存疑请注明，无法辨认则省略，勿猜测真人身份。",
            },
            "description": {
                "type": "string",
                "description": "本项实际画面或声音和显著细节，限100字。",
            },
            "impression": {
                "type": "string",
                "description": "可选，安安自己当时的感受，限一句60字。",
            },
        },
        "required": ["id", "description"],
    },
}
LEGACY_CAPTION = re.compile(r"【((?:图像|媒体)[0-9]+)】[^【]*【/\1】")
TAG = re.compile(r"【(/?)(图像|媒体)(\d+)】")
# Stop an unfinished reaction before the next tag, so a typo can't consume
# another attachment's description. Only matching, closed pairs are accepted.
REACTION = re.compile(r"【(图像|媒体)([0-9]+)感受】([^【]*)(【/\1\2感受】)?")
ORPHAN = re.compile(r"【/(?:图像|媒体)[0-9]+感受】")
PRIVATE = re.compile(
    r"【/?(?:媒体|图像)|\[nm:|\[\[NM_|〔已隐藏〕|(?:media|image|photo|video|part)_[a-f0-9]{24}",
    re.I,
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


def _field(value, limit):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    if len(value) > limit or PRIVATE.search(value) or re.search(r"<[^>]+>", value):
        return ""
    return value


def validate_media_notes(items, allowed_ids=None, *, impressions=True, last_wins=True):
    """Validate structured media note items with zero side effects.

    Returns ``(entries, issues)`` where each issue is ``(code, detail)``.
    When ``last_wins`` is True, duplicate valid entries for the same ID keep the
    last valid record and emit a ``media_duplicate_id`` issue. When False,
    duplicate IDs are rejected (legacy ``summarize()`` behavior).
    """
    if not isinstance(items, list):
        return [], [("media_invalid_entry", "items")]
    allowed = set(allowed_ids) if allowed_ids is not None else None
    issues = []
    if not last_wins:
        candidates = []
        for item in items:
            if not isinstance(item, dict):
                issues.append(("media_invalid_entry", ""))
                continue
            key = item.get("id")
            if not isinstance(key, str) or not key:
                issues.append(("media_invalid_entry", ""))
                continue
            if allowed is not None and key not in allowed:
                issues.append(("media_unknown_id", key))
                continue
            candidates.append(item)
        counts = Counter(item["id"] for item in candidates)
        accepted = {}
        seen_dup = set()
        for item in candidates:
            key = item["id"]
            if counts[key] != 1:
                if key not in seen_dup:
                    issues.append(("media_duplicate_id", key))
                    seen_dup.add(key)
                continue
            raw_desc = item.get("description")
            if not isinstance(raw_desc, str) or not raw_desc.strip():
                issues.append(("media_missing_description", key))
                continue
            desc = _field(raw_desc, 200)
            if not desc:
                issues.append(("media_invalid_entry", key))
                continue
            entry = {"id": key, "description": desc}
            if name := _field(item.get("recognition"), 100):
                entry["recognition"] = name
            if impressions and (feeling := _field(item.get("impression"), 60)):
                entry["impression"] = feeling
            accepted[key] = entry
        return list(accepted.values()), issues

    accepted = {}
    for item in items:
        if not isinstance(item, dict):
            issues.append(("media_invalid_entry", ""))
            continue
        raw_id = item.get("id")
        key = _field(raw_id, 64) if isinstance(raw_id, str) else ""
        if not key:
            issues.append(("media_invalid_entry", ""))
            continue
        if allowed is not None and key not in allowed:
            issues.append(("media_unknown_id", key))
            continue
        raw_desc = item.get("description")
        if not isinstance(raw_desc, str) or not raw_desc.strip():
            issues.append(("media_missing_description", key))
            continue
        desc = _field(raw_desc, 200)
        if not desc:
            issues.append(("media_invalid_entry", key))
            continue
        entry = {"id": key, "description": desc}
        if name := _field(item.get("recognition"), 100):
            entry["recognition"] = name
        if impressions and (feeling := _field(item.get("impression"), 60)):
            entry["impression"] = feeling
        if key in accepted:
            issues.append(("media_duplicate_id", key))
            del accepted[key]
        accepted[key] = entry
    return list(accepted.values()), issues


def _entries(items, media, current, impressions, *, last_wins=False):
    """Resolve explicit IDs, never list positions. Ambiguous slots fail independently."""
    if not isinstance(items, list):
        return {}
    slots = {f"媒体{r['number']}" for r in media}
    slots.update(f"图像{r['image']}" for r in current if "image" in r)
    entries, _ = validate_media_notes(
        items, slots, impressions=impressions, last_wins=last_wins
    )
    return {entry["id"]: entry for entry in entries}


def caption(entry):
    desc = entry["description"]
    if name := entry.get("recognition"):
        return f"辨认：{name}。所见所闻：{desc}"
    return desc


def summarize(turn, summary, items=None):
    """Prefer validated structured notes per slot, retaining old tags for missing slots."""
    turn.media_entries = []
    notes = turn.media_notes
    view = turn.playback
    current = view.current if view else []
    if not notes or not getattr(notes, "enabled", True):
        if not (current and items):
            return observations(summary)
        media = []
    else:
        media = getattr(notes, "rows", [])
    if not current and not media:
        return observations(summary)
    found = captions(summary)
    facts = observations(summary)
    reactions = {}
    impressions = getattr(turn, "stats", {}).get("media_guide")
    if impressions and "感受】" in summary:
        reactions = _reactions(summary, found, media, current)
    entries = _entries(items, media, current, impressions)
    if entries:
        turn.media_entries = list(entries.values())
        facts = LEGACY_CAPTION.sub(
            lambda m: "" if m[1] in entries else m[0], facts
        ).strip()
        for key in entries:
            reactions.pop(key, None)
    for row in media:
        key = f"媒体{row['number']}"
        entry = entries.get(key)
        row.pop("observation", None)
        row.pop("reaction", None)
        if entry:
            row["observation"] = caption(entry)
        if note := (entry.get("impression") if entry else reactions.get(key)):
            row["reaction"] = note
    for row in current:
        key = (
            ("图像", str(row["image"]))
            if "image" in row
            else ("媒体", str(row["media"]))
        )
        entry = entries.get("".join(key))
        row["summary"] = caption(entry) if entry else found.get(key, "")
        row.pop("reaction", None)
        if note := (entry.get("impression") if entry else reactions.get("".join(key))):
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
    entries = {}
    if isinstance(brief, dict):
        entries = {e["id"]: e for e in brief.get("media_notes", [])}
        brief = brief.get("tool_summary", "")

    def slot(row):
        text = row.get("summary")
        tag = f"图像{row['image']}" if "image" in row else f"媒体{row.get('media', '')}"
        entry = entries.get(tag)
        if entry and caption(entry) == text:
            row = dict(row, in_media_notes=True)
            if not entry.get("impression"):
                row.pop("reaction", None)
        elif row.get("reaction"):
            if f"【{tag}感受】{row['reaction']}【/{tag}感受】" not in brief:
                row = dict(row)
                row.pop("reaction")
        if "media" in row and not text:
            # past_tools may have omitted the brief to respect the tool budget.
            row = dict(row, turn_summary=bool(brief))
        in_brief = bool(text and f"【{tag}】" in brief and text in brief)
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
