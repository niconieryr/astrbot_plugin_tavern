"""Provider-bound projection helpers for Meow guide I1/I2/I4/I5 integration.

No AstrBot, storage, or network initialization happens on import.
Explicitly imports the real guide_plan, reply_codec, and archive_plan modules.
"""

from . import archive_plan as _archive_plan
from . import guide_plan as _guide_plan
from . import reply_codec as _reply_codec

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


def normalize_clean_level(level):
    return _reply_codec.normalize_clean_level(level)


def build_guide_plan(config, stats=None):
    """Return ordered, model-visible guide segments and local metadata.

    Management names, section names, entry titles, and IDs never enter
    summon/bridge/sections/fixed.
    """
    plan = _guide_plan.build_guide_plan(config, stats=stats)
    if isinstance(plan, dict):
        return plan
    view = plan.model_view()
    return {
        "summon": view.get("summon", ""),
        "bridge": view.get("bridge", ""),
        "sections": list(view.get("sections", ())),
        "fixed": dict(view.get("fixed", {})),
        "skipped": dict(getattr(plan, "skipped", {})),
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
    return _reply_codec.format_replay_content(
        bubbles,
        summary=(summary or "")[:SUMMARY_LIMIT],
        comment=comment or "",
        options=options or "",
        level=clean_level,
        summaries_enabled=summaries_enabled,
    )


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
