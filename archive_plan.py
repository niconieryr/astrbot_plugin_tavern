"""Pure archive window and chapter batch planning (I4).

No imports from preset.py, AstrBot, storage, or network are allowed here so
that chapters.py, preset.py, and tests can share one deterministic planner
without circular dependencies.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

LEVELS: dict[str, tuple[int, int]] = {
    "短": (2, 4),
    "标准": (4, 8),
    "高": (8, 12),
    "超高": (12, 16),
}

CHAPTER_THRESHOLD_CHOICES: tuple[int, ...] = (12, 16, 24)
DEFAULT_CHAPTER_THRESHOLD: int = 16
LEGACY_CHAPTER_SIZES: tuple[int, ...] = (4, 8, 12, 16, 24)

CHAPTER_MAX_CHARS: int = 1200
SUMMARY_MAX_CHARS: int = 300


def dumps(value: object) -> str:
    """Compact deterministic JSON matching preset.dumps."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(*parts: object) -> str:
    """SHA-256 hex digest matching preset.digest."""
    return hashlib.sha256(dumps(parts).encode()).hexdigest()


def batch_digest(keys: Sequence[str], start: int, end: int) -> str:
    """Compute the legacy-compatible batch key for keys[start:end]."""
    return digest(list(keys[start:end]))


def archive_count(completed: int, level: str) -> int:
    """Return how many earliest completed turns belong in the archive window."""
    if level not in LEVELS or completed <= 0:
        return 0
    keep, step = LEVELS[level]
    return max(0, (completed - keep) // step) * step


def chapter_threshold(value: object = None) -> int:
    """Normalize the configured chapter batch threshold to 12, 16, or 24."""
    if value is None or value == "":
        return DEFAULT_CHAPTER_THRESHOLD
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return DEFAULT_CHAPTER_THRESHOLD
    if parsed in CHAPTER_THRESHOLD_CHOICES:
        return parsed
    return DEFAULT_CHAPTER_THRESHOLD


def _candidate_sizes(threshold: int, level: str) -> tuple[int, ...]:
    """Return unique chapter span sizes to match against stored/skipped keys."""
    sizes: list[int] = [threshold]
    if level in LEVELS:
        sizes.append(LEVELS[level][1])
    for size in LEGACY_CHAPTER_SIZES:
        if size not in sizes:
            sizes.append(size)
    # Match larger spans first when two valid keys start at the same offset.
    return tuple(sorted(set(sizes), reverse=True))


def _match_spans(
    keys: Sequence[str],
    limit: int,
    lookup: Mapping[str, str] | set[str],
    sizes: Sequence[int],
    threshold: int,
    *,
    blocked: Sequence[tuple[int, int]] = (),
    require_text: bool = False,
) -> list[ChapterSpan]:
    """Find non-overlapping spans inside [0, limit) matching lookup keys."""
    if not lookup or limit <= 0:
        return []

    is_map = isinstance(lookup, Mapping)
    used = [False] * limit
    for start, end in blocked:
        for idx in range(max(0, start), min(limit, end)):
            used[idx] = True

    spans: list[ChapterSpan] = []
    pos = 0
    while pos < limit:
        if used[pos]:
            pos += 1
            continue
        matched: ChapterSpan | None = None
        for size in sizes:
            end = pos + size
            if end > limit:
                continue
            if any(used[pos:end]):
                continue
            key = batch_digest(keys, pos, end)
            if is_map:
                text = lookup.get(key)
                if not isinstance(text, str):
                    continue
                if require_text and not text.strip():
                    continue
                chapter_text = text.strip()[:CHAPTER_MAX_CHARS]
            else:
                if key not in lookup:
                    continue
                chapter_text = ""
            matched = ChapterSpan(
                batch=key,
                start=pos,
                end=end,
                chapter=chapter_text,
                legacy=(size != threshold),
            )
            break
        if matched is not None:
            spans.append(matched)
            for idx in range(matched.start, matched.end):
                used[idx] = True
            pos = matched.end
        else:
            pos += 1
    return spans


def _complement_ranges(
    limit: int, intervals: Sequence[tuple[int, int]]
) -> tuple[tuple[int, int], ...]:
    """Return sorted disjoint uncovered sub-intervals of [0, limit)."""
    if limit <= 0:
        return ()
    ordered = sorted(
        (max(0, s), min(limit, e)) for s, e in intervals if max(0, s) < min(limit, e)
    )
    out: list[tuple[int, int]] = []
    cursor = 0
    for start, end in ordered:
        if start > cursor:
            out.append((cursor, start))
        if end > cursor:
            cursor = end
    if cursor < limit:
        out.append((cursor, limit))
    return tuple(out)


@dataclass(frozen=True)
class ChapterSpan:
    """A stored chapter or skipped range matched inside the archive window."""

    batch: str
    start: int
    end: int
    chapter: str = ""
    legacy: bool = False

    @property
    def turns(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class BatchCandidate:
    """A contiguous, available, uncovered batch eligible for chapter generation."""

    batch: str
    start: int
    end: int

    @property
    def turns(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class ArchiveItem:
    """One ordered entry (chapter or excerpt range) partitioning [0, archive_end)."""

    kind: str  # "chapter" | "excerpt"
    start: int
    end: int
    batch: str = ""
    chapter: str = ""
    legacy: bool = False

    @property
    def turns(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class ArchivePlan:
    """Deterministic I4 plan for archive coverage and background chapter batches."""

    scope: str
    completed: int
    level: str
    archive_end: int
    recent_start: int
    threshold: int
    covered: tuple[ChapterSpan, ...] = ()
    skipped: tuple[ChapterSpan, ...] = ()
    uncovered: tuple[tuple[int, int], ...] = ()
    available_runs: tuple[tuple[int, int], ...] = ()
    batches: tuple[BatchCandidate, ...] = ()
    items: tuple[ArchiveItem, ...] = ()

    @property
    def next_batch(self) -> BatchCandidate | None:
        return self.batches[0] if self.batches else None


def plan_archive(
    scope: str,
    keys: Sequence[str],
    level: str = "高",
    chapters: Mapping[str, str] | None = None,
    skipped: Iterable[str] | None = None,
    *,
    threshold: object = None,
    archive_end: int | None = None,
    completed: int | None = None,
    enabled: bool = True,
) -> ArchivePlan:
    """Compute archive coverage and pending chapter batches without side effects.

    Args:
        scope: Conversation scope identifier.
        keys: Ordered per-turn history fingerprint keys (oldest first).
        level: Archive window level (短 / 标准 / 高 / 超高 / 关闭).
        chapters: Stored batch_key -> chapter text mapping.
        skipped: Batch keys intentionally cleared/skipped (must not resurrect).
        threshold: Chapter batch size (12, 16, or 24; defaults to 16).
        archive_end: Optional explicit archive boundary override.
        completed: Optional completed turn count (defaults to len(keys)).
        enabled: When False, no new chapter batches are emitted (existing
            chapters are still excluded from nothing / not injected by caller).
    """
    total_completed = len(keys) if completed is None else max(0, int(completed))
    boundary = (
        archive_count(total_completed, level)
        if archive_end is None
        else max(0, min(len(keys), int(archive_end)))
    )
    boundary = min(boundary, len(keys))
    size_threshold = chapter_threshold(threshold)
    sizes = _candidate_sizes(size_threshold, level)

    chapter_map = dict(chapters) if chapters else {}
    skip_set = set(skipped) if skipped else set()

    covered_spans = _match_spans(
        keys,
        boundary,
        chapter_map,
        sizes,
        size_threshold,
        require_text=True,
    )
    covered_ranges = [(s.start, s.end) for s in covered_spans]

    skipped_spans = _match_spans(
        keys,
        boundary,
        skip_set,
        sizes,
        size_threshold,
        blocked=covered_ranges,
        require_text=False,
    )
    skipped_ranges = [(s.start, s.end) for s in skipped_spans]

    uncovered_ranges = _complement_ranges(boundary, covered_ranges)
    available_runs = _complement_ranges(boundary, [*covered_ranges, *skipped_ranges])

    batches: list[BatchCandidate] = []
    if enabled and boundary > 0:
        for run_start, run_end in available_runs:
            pos = run_start
            while pos + size_threshold <= run_end:
                end = pos + size_threshold
                batches.append(
                    BatchCandidate(
                        batch=batch_digest(keys, pos, end),
                        start=pos,
                        end=end,
                    )
                )
                pos = end

    # Build a clean chronological partition of [0, boundary).
    items: list[ArchiveItem] = []
    cursor = 0
    for span in covered_spans:
        if span.start > cursor:
            items.append(ArchiveItem(kind="excerpt", start=cursor, end=span.start))
        items.append(
            ArchiveItem(
                kind="chapter",
                start=span.start,
                end=span.end,
                batch=span.batch,
                chapter=span.chapter,
                legacy=span.legacy,
            )
        )
        cursor = span.end
    if cursor < boundary:
        items.append(ArchiveItem(kind="excerpt", start=cursor, end=boundary))

    return ArchivePlan(
        scope=scope,
        completed=total_completed,
        level=level,
        archive_end=boundary,
        recent_start=boundary,
        threshold=size_threshold,
        covered=tuple(covered_spans),
        skipped=tuple(skipped_spans),
        uncovered=uncovered_ranges,
        available_runs=available_runs,
        batches=tuple(batches),
        items=tuple(items),
    )


def build_gaps(
    plan: ArchivePlan,
    rows_for_range: Callable[[int, int], list[dict]],
    *,
    max_batches: int | None = None,
) -> dict[str, tuple[int, list[dict]]]:
    """Convert ArchivePlan batches into the legacy turn.gaps mapping."""
    selected = plan.batches if max_batches is None else plan.batches[:max_batches]
    gaps: dict[str, tuple[int, list[dict]]] = {}
    for candidate in selected:
        rows = rows_for_range(candidate.start, candidate.end)
        if len(rows) == candidate.turns:
            gaps[candidate.batch] = (candidate.start, rows)
    return gaps


def sanitize_chapter_text(text: str, *, max_chars: int = CHAPTER_MAX_CHARS) -> str:
    """Trim and bound a generated/imported chapter body without truncating 900 chars."""
    if not isinstance(text, str):
        return ""
    cleaned = text.strip()
    if not cleaned or cleaned in ('""', "null", "{}", "[]"):
        return ""
    return cleaned[:max_chars]


def sanitize_summary_text(text: str, *, max_chars: int = SUMMARY_MAX_CHARS) -> str:
    """Trim and bound a per-turn summary without truncating 250 chars."""
    if not isinstance(text, str):
        return ""
    return text.strip()[:max_chars]
