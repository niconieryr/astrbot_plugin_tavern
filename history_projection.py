"""Provider-bound projection helpers for Meow guide I1/I2/I4/I5 integration.

No AstrBot, storage, or network initialization happens on import.
Stage 1 adapters fall back cleanly when companion modules (guide_plan,
reply_codec, archive_plan) are not yet present in the working tree.
"""

import hashlib
import json
import re

from .clean import visible
from .guides import SINGLE, assemble

REPLY_TOOL = "soliumbra_reply"
LEGACY_SAY_TOOL = "say"
LEGACY_SOLIUMBRA_SAY = "soliumbra_say"
SUMMARY_LIMIT = 300
CHAPTER_LIMIT = 1200
DEFAULT_CHAPTER_STEP = 16
LEGACY_CHAPTER_STEP = 12

FIXED_SLOTS = (
    "system_extra",
    "startup",
    "opening",
    "continuation",
    "init_end",
    "before_sync",
    "sync_end",
)

CLEAN_LEVELS = {
    "轻度": "minimal",
    "minimal": "minimal",
    "标准": "standard",
    "standard": "standard",
    "深度": "deep",
    "deep": "deep",
}

_SPEAKER_LINE = re.compile(
    r"^\s*\|\s*(小猫之神|猫神|用户|友人|模型|夏目安安|SoliUmbra|User|Assistant)\s*\|\s*(.*)$",
    re.I,
)
_SPEAKER_NAMES = {
    "小猫之神": "小猫之神",
    "猫神": "小猫之神",
    "soliumbra": "小猫之神",
    "用户": "用户",
    "user": "用户",
    "友人": "友人",
    "模型": "模型",
    "assistant": "模型",
    "夏目安安": "夏目安安",
}

try:
    from . import reply_codec as _reply_codec
except ImportError:
    _reply_codec = None

try:
    from . import guide_plan as _guide_plan
except ImportError:
    _guide_plan = None

try:
    from . import archive_plan as _archive_plan
except ImportError:
    _archive_plan = None


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _digest(*parts):
    return hashlib.sha256(_dumps(parts).encode("utf-8")).hexdigest()


def normalize_clean_level(level):
    if _reply_codec is not None and hasattr(_reply_codec, "normalize_clean_level"):
        return _reply_codec.normalize_clean_level(level)
    return CLEAN_LEVELS.get(str(level or "").strip().lower(), "standard")


def _clean_tag_text(text):
    if not isinstance(text, str):
        return ""
    return visible(text)[0].strip()


def _escape_tag_value(text):
    return text.replace("\r\n", "\n").strip()


def format_dialogue_markers(text):
    """Convert vertical-bar speaker markers inside guide text only.

    Must run after concatenating a section's enabled base and supplements so
    speaker attribution carries across entry boundaries.
    """
    if not text or "|" not in text:
        return text
    lines = text.splitlines()
    blocks = []
    current_speaker = None
    current_lines = []

    def flush():
        if not current_lines:
            return
        body = "\n".join(current_lines).strip()
        if not body:
            current_lines.clear()
            return
        if current_speaker:
            blocks.append(f"[{current_speaker}]\n{body}")
        else:
            blocks.append(body)
        current_lines.clear()

    saw_marker = False
    for line in lines:
        match = _SPEAKER_LINE.match(line)
        if match:
            saw_marker = True
            flush()
            raw_role = match.group(1)
            current_speaker = _SPEAKER_NAMES.get(raw_role.lower(), raw_role)
            rest = match.group(2)
            if rest:
                current_lines.append(rest)
        else:
            current_lines.append(line)
    if not saw_marker:
        return text
    flush()
    return "\n\n".join(blocks)


def _extract_fixed_slots(config):
    """Read optional _fixed slots from active guide profile without mutation."""
    raw = config.get("guide_entries", "{}")
    fixed = {slot: "" for slot in FIXED_SLOTS}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError, RecursionError):
        return fixed
    if not isinstance(data, dict):
        return fixed
    edits = data
    if "profiles" in data and isinstance(data.get("profiles"), list):
        active = data.get("active")
        profile = next(
            (p for p in data["profiles"] if isinstance(p, dict) and p.get("id") == active),
            None,
        )
        edits = profile.get("entries", {}) if profile else {}
    raw_fixed = edits.get("_fixed") if isinstance(edits, dict) else None
    if not isinstance(raw_fixed, dict):
        return fixed
    for slot in FIXED_SLOTS:
        item = raw_fixed.get(slot)
        if isinstance(item, dict) and item.get("enabled", True) is not False:
            text = item.get("text", "")
            if isinstance(text, str) and text.strip():
                fixed[slot] = text.strip()
    return fixed


def _strip_fixed_for_legacy_validate(config):
    """Pass a copy without _fixed to legacy guides.assemble during Stage 1."""
    raw = config.get("guide_entries", "{}")
    if not isinstance(raw, str) or '"_fixed"' not in raw:
        return config
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return config
    if not isinstance(data, dict):
        return config
    cleaned = dict(data)
    if "profiles" in cleaned and isinstance(cleaned.get("profiles"), list):
        cleaned["profiles"] = [
            {
                **p,
                "entries": {
                    k: v for k, v in p["entries"].items() if k != "_fixed"
                },
            }
            if isinstance(p, dict) and isinstance(p.get("entries"), dict)
            else p
            for p in cleaned["profiles"]
        ]
    else:
        cleaned.pop("_fixed", None)
    return {**config, "guide_entries": _dumps(cleaned)}


def build_guide_plan(config, stats=None):
    """Return ordered, model-visible guide segments and local metadata.

    Management names, section names, entry titles, and IDs never enter
    summon/bridge/sections/fixed.
    """
    if _guide_plan is not None and hasattr(_guide_plan, "build_guide_plan"):
        plan = _guide_plan.build_guide_plan(config, stats=stats)
        if isinstance(plan, dict):
            return plan
        if hasattr(plan, "model_view"):
            view = plan.model_view()
            return {
                "summon": view.get("summon", ""),
                "bridge": view.get("bridge", ""),
                "sections": list(view.get("sections", ())),
                "fixed": dict(view.get("fixed", {})),
                "skipped": dict(getattr(plan, "skipped", {})),
            }
        return {
            "summon": getattr(plan, "summon", ""),
            "bridge": getattr(plan, "bridge", ""),
            "sections": list(getattr(plan, "sections", ())),
            "fixed": dict(getattr(plan, "fixed", {})),
            "skipped": dict(getattr(plan, "skipped", {})),
        }

    # Stage 1 fallback adapter wrapping guides.assemble + _fixed + |speaker|.
    fixed = _extract_fixed_slots(config)
    safe_cfg = _strip_fixed_for_legacy_validate(config)
    slots, skipped = assemble(safe_cfg, stats)
    summon = format_dialogue_markers(slots.get("summon", ""))
    bridge = format_dialogue_markers(slots.get("bridge", ""))
    sections = [
        format_dialogue_markers(text)
        for key, text in slots.items()
        if key not in SINGLE and text
    ]
    return {
        "summon": summon,
        "bridge": bridge,
        "sections": sections,
        "fixed": fixed,
        "skipped": skipped,
    }


def split_confirmed_bubbles(body, saved=None):
    """Recover confirmed bubble boundaries without guessing splits on newlines."""
    if saved and isinstance(saved.get("bubbles"), list):
        items = []
        for entry in saved["bubbles"]:
            text = entry.get("text") if isinstance(entry, dict) else entry
            if isinstance(text, str) and text.strip():
                items.append(text.strip())
        if items:
            return items
    lengths = (saved or {}).get("say_lengths") or []
    if (
        body
        and len(lengths) > 1
        and all(type(n) is int and n > 0 for n in lengths)
    ):
        pos = 0
        pieces = []
        for n in lengths:
            pieces.append(body[pos : pos + n])
            pos += n + 1
        if pos == len(body) + 1 and "\n".join(pieces) == body:
            return pieces
    return [body] if body else []


def format_replay_game_content(
    bubbles,
    *,
    summary="",
    comment="",
    options="",
    level="standard",
    summaries_enabled=True,
):
    """Render cleaned history reply as soliumbra_reply.game_content."""
    clean_level = normalize_clean_level(level)
    if _reply_codec is not None and hasattr(_reply_codec, "format_replay_content"):
        return _reply_codec.format_replay_content(
            bubbles,
            summary=(summary or "")[:SUMMARY_LIMIT],
            comment=comment or "",
            options=options or "",
            level=clean_level,
            summaries_enabled=summaries_enabled,
        )

    parts = []
    for item in bubbles or ():
        if isinstance(item, dict):
            raw_text = item.get("text", "")
            emotion = item.get("emotion", "")
        else:
            raw_text = str(item)
            emotion = ""
        text = _clean_tag_text(raw_text)
        if not text:
            continue
        if emotion:
            parts.append(f'<game emotion="{emotion}">{text}</game>')
        else:
            parts.append(f"<game>{text}</game>")
    if clean_level in ("standard", "minimal") and comment:
        cleaned_comment = _clean_tag_text(comment)
        if cleaned_comment:
            parts.append(f"<comment>{_escape_tag_value(cleaned_comment)}</comment>")
    if clean_level == "minimal" and summaries_enabled and summary:
        cleaned_summary = _clean_tag_text(summary)[:SUMMARY_LIMIT]
        if cleaned_summary:
            parts.append(f"<summary>{_escape_tag_value(cleaned_summary)}</summary>")
    if clean_level == "minimal" and options:
        cleaned_options = _clean_tag_text(options)
        if cleaned_options:
            parts.append(f"<options>{_escape_tag_value(cleaned_options)}</options>")
    return "\n".join(parts)


def build_replay_call_args(
    bubbles,
    *,
    summary="",
    extras=None,
    level="standard",
    summaries_enabled=True,
    brief=None,
    labels=None,
):
    """Build soliumbra_reply call arguments for replay.

    tool_summary, media_notes, and images remain separate sibling fields under
    their own budget and are never duplicated inside game_content.
    """
    extras = extras or {}
    game_content = format_replay_game_content(
        bubbles,
        summary=summary,
        comment=extras.get("comment", ""),
        options=extras.get("options", ""),
        level=level,
        summaries_enabled=summaries_enabled,
    )
    args = {"game_content": game_content}
    if labels:
        args["images"] = labels
    if brief:
        args.update(brief)
    return args


def chapter_threshold(config):
    """Return configured chapter batch size (12/16/24), defaulting to 16."""
    raw = config.get("chapter_step", DEFAULT_CHAPTER_STEP)
    if type(raw) is int and raw in (12, 16, 24):
        return raw
    return DEFAULT_CHAPTER_STEP


def plan_archive_coverage(
    keys,
    archive_end,
    chapters,
    *,
    scope="",
    level="高",
    step=DEFAULT_CHAPTER_STEP,
    legacy_step=LEGACY_CHAPTER_STEP,
    cleared_batches=(),
):
    """Compute covered chapter ranges and earliest uncovered full batch.

    Compatible with legacy digest(keys[start:start+legacy_step]) chapters (such
    as 1-12) without re-merging them. Never crosses covered or cleared gaps.
    Short uncovered runs stay as excerpts and do not block later full runs.
    """
    if archive_end <= 0:
        return [], []
    if _archive_plan is not None and hasattr(_archive_plan, "plan_archive"):
        plan_obj = _archive_plan.plan_archive(
            scope,
            keys,
            level=level,
            chapters=chapters,
            skipped=cleared_batches,
            threshold=step,
            archive_end=archive_end,
            completed=len(keys),
            enabled=True,
        )
        covered_ranges = [
            (s.start, s.end, s.batch, s.chapter) for s in plan_obj.covered
        ]
        pending_batches = [
            (b.batch, b.start, b.end) for b in plan_obj.batches
        ]
        return covered_ranges, pending_batches

    cleared = set(cleared_batches or ())
    covered_indices = set()
    covered_ranges = []
    candidate_steps = []
    for s in (legacy_step, step):
        if type(s) is int and s > 0 and s not in candidate_steps:
            candidate_steps.append(s)

    # First match existing stored chapters (legacy step first so 1-12 hits stay).
    for start in range(archive_end):
        if start in covered_indices:
            continue
        for s in candidate_steps:
            end = start + s
            if end > archive_end:
                continue
            if any(idx in covered_indices for idx in range(start, end)):
                continue
            batch_key = _digest(keys[start:end])
            if batch_key in chapters and chapters[batch_key]:
                covered_ranges.append((start, end, batch_key, chapters[batch_key]))
                covered_indices.update(range(start, end))
                break

    covered_ranges.sort(key=lambda item: item[0])

    # Mark indices belonging to explicitly cleared batches so they never revive.
    blocked = set(covered_indices)
    if cleared:
        for start in range(archive_end):
            for s in candidate_steps:
                end = start + s
                if end > archive_end:
                    continue
                if _digest(keys[start:end]) in cleared:
                    blocked.update(range(start, end))

    # Find earliest contiguous uncovered, unblocked runs of length >= step.
    pending_batches = []
    pos = 0
    while pos < archive_end:
        if pos in blocked:
            pos += 1
            continue
        run_start = pos
        while pos < archive_end and pos not in blocked:
            pos += 1
        run_end = pos
        cursor = run_start
        while cursor + step <= run_end:
            batch_key = _digest(keys[cursor : cursor + step])
            if batch_key not in chapters and batch_key not in cleared:
                pending_batches.append((batch_key, cursor, cursor + step))
            cursor += step

    return covered_ranges, pending_batches


_REPLY_TOOL_NAMES = frozenset({REPLY_TOOL, LEGACY_SAY_TOOL, LEGACY_SOLIUMBRA_SAY})


def normalize_history_reply_calls(messages):
    """Convert pure reply-tool assistant history turns on a read-only copy.

    Supports ``soliumbra_reply``, legacy ``say``, and ``soliumbra_say`` when
    an assistant history entry has ``tool_calls`` and no plain ``content``.
    Skips immediately following empty tool receipts for those converted call
    IDs. Leaves mixed real-tool turns and the original input completely intact.
    """
    result = []
    skip_ids = set()
    for raw in messages:
        if not isinstance(raw, dict):
            result.append(raw)
            continue
        role = raw.get("role")
        if role == "tool" and skip_ids:
            tid = raw.get("tool_call_id")
            if tid and tid in skip_ids:
                skip_ids.discard(tid)
                content = raw.get("content")
                if not content or (isinstance(content, str) and not content.strip()):
                    continue
        if role != "assistant":
            result.append(raw.copy())
            continue
        calls = raw.get("tool_calls")
        if not calls or not isinstance(calls, list):
            result.append(raw.copy())
            continue
        names = [
            ((c.get("function") or {}).get("name") or "") if isinstance(c, dict) else ""
            for c in calls
        ]
        if not names or not all(n in _REPLY_TOOL_NAMES for n in names):
            result.append(raw.copy())
            continue
        bubbles = []
        summary = ""
        comment = ""
        options = ""
        converted_ids = set()
        for call in calls:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            args = fn.get("arguments")
            if _reply_codec is not None:
                if name == REPLY_TOOL:
                    parsed = _reply_codec.parse_reply_call(
                        args, tool_name=name, has_tool_results=False, strip_period=False
                    )
                else:
                    parsed = _reply_codec.parse_legacy_say(args)
                for b in parsed.bubbles:
                    if b.text:
                        bubbles.append(b.text)
                if parsed.summary:
                    summary = parsed.summary
                if parsed.comment:
                    comment = parsed.comment
                if parsed.options:
                    options = parsed.options
            else:
                # Minimal fallback if reply_codec unavailable
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except (ValueError, RecursionError):
                        args = {}
                if isinstance(args, dict):
                    raw_text = args.get("game_content") or args.get("text") or ""
                    cleaned = _clean_tag_text(raw_text)
                    if cleaned:
                        bubbles.append(cleaned)
            if cid := call.get("id"):
                converted_ids.add(cid)
        if not (bubbles or summary or comment or options):
            result.append(raw.copy())
            continue
        pieces = [f"<game>{b}</game>" for b in bubbles]
        if comment:
            pieces.append(f"<comment>{comment}</comment>")
        if summary:
            pieces.append(f"<summary>{summary}</summary>")
        if options:
            pieces.append(f"<options>{options}</options>")
        item = raw.copy()
        item.pop("tool_calls", None)
        item["content"] = "\n".join(pieces)
        result.append(item)
        skip_ids.update(converted_ids)
    return result
