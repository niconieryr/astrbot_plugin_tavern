"""Pure guide orchestration and vertical-bar dialogue parsing (I1 GuidePlan).

This module has no side effects and never imports AstrBot, storage, or network
layers. Preview and live request assembly share ``build_guide_plan``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Ordered optional fixed slots matching the v1.0 15-step context layout.
FIXED_SLOTS: dict[str, str] = {
    "system_extra": "System 补充",
    "startup": "启动消息",
    "opening": "开场引导",
    "continuation": "继续对话引导",
    "init_end": "初始上下文收尾",
    "before_sync": "最终引导",
    "sync_end": "当轮补充指令",
}
FIXED_SLOT_IDS: tuple[str, ...] = tuple(FIXED_SLOTS)

# Compatibility for profiles predating the summon header. A custom header
# supplies its own vocabulary, including names unknown to this version.
DIALOGUE_ROLES: dict[str, str] = {
    "小猫之神": "soliumbra",
    "用户": "用户",
    "友人": "友人",
    "模型": "model",
    "model": "model",
}

GUIDE_STEPS: tuple[dict[str, str], ...] = (
    {
        "step": "01",
        "role": "system",
        "source": "protocol+system_extra",
        "fixed_slot": "system_extra",
        "label": "System 协议与补充",
    },
    {
        "step": "02",
        "role": "user",
        "source": "fixed",
        "fixed_slot": "startup",
        "label": "启动消息",
    },
    {
        "step": "03",
        "role": "assistant",
        "source": "fixed",
        "fixed_slot": "opening",
        "label": "开场引导",
    },
    {
        "step": "04",
        "role": "init_world",
        "source": "summon",
        "fixed_slot": "",
        "label": "召唤术",
    },
    {
        "step": "05",
        "role": "init_world",
        "source": "auto",
        "fixed_slot": "",
        "label": "人设、示例与常驻背景",
    },
    {
        "step": "06",
        "role": "init_world",
        "source": "bridge",
        "fixed_slot": "",
        "label": "衔接",
    },
    {
        "step": "07",
        "role": "init_world",
        "source": "auto",
        "fixed_slot": "",
        "label": "群背景与群友、初始行动、阶段总结或归档摘录",
    },
    {
        "step": "08",
        "role": "init_world",
        "source": "fixed",
        "fixed_slot": "continuation",
        "label": "继续对话引导",
    },
    {
        "step": "09",
        "role": "init_world",
        "source": "sections",
        "fixed_slot": "",
        "label": "自定义大类（基础正文与补充词条）",
    },
    {
        "step": "10",
        "role": "init_world",
        "source": "fixed",
        "fixed_slot": "init_end",
        "label": "初始上下文收尾",
    },
    {
        "step": "11",
        "role": "history",
        "source": "auto",
        "fixed_slot": "",
        "label": "近期历史与下一条用户输入",
    },
    {
        "step": "12",
        "role": "assistant",
        "source": "fixed",
        "fixed_slot": "before_sync",
        "label": "最终引导",
    },
    {
        "step": "13",
        "role": "sync",
        "source": "auto",
        "fixed_slot": "",
        "label": "时间、动态群状态、自动记忆与临时提醒",
    },
    {
        "step": "14",
        "role": "sync",
        "source": "fixed",
        "fixed_slot": "sync_end",
        "label": "当轮补充指令",
    },
    {
        "step": "15",
        "role": "turn",
        "source": "runtime",
        "fixed_slot": "",
        "label": "真实工具交互与回复",
    },
)

_DECLARATION = re.compile(r"\|([^|：:\r\n]+)[：:]([^|\r\n]+)\|")
_OLD_USER_HEADER = re.compile(r"\A\|用户[：:]([^|\r\n]+)\|[ \t]*(?:\r?\n|\Z)")


@dataclass(frozen=True)
class DialogueSegment:
    """One structured dialogue turn parsed from guide body text."""

    role: str | None
    text: str

    def to_dict(self) -> dict[str, str | None]:
        return {"role": self.role, "text": self.text}


@dataclass(frozen=True)
class GuideSection:
    """One ordered custom section placed in init_world before recent history.

    ``id`` and ``name`` are strictly local management metadata and must never be
    injected into model-visible text.
    """

    id: str
    name: str
    raw_text: str
    segments: tuple[DialogueSegment, ...]
    rendered: str
    has_dialogue: bool = False

    def dialogue_records(self) -> list[dict[str, str | None]]:
        return dialogue_records(self.segments)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "raw_text": self.raw_text,
            "rendered": self.rendered,
            "has_dialogue": self.has_dialogue,
            "segments": [seg.to_dict() for seg in self.segments],
        }


@dataclass(frozen=True)
class GuidePlan:
    """Complete immutable orchestration result for one guide configuration."""

    profile_id: str
    profile_name: str
    has_explicit_sections: bool
    summon: str
    summon_segments: tuple[DialogueSegment, ...]
    summon_rendered: str
    bridge: str
    bridge_segments: tuple[DialogueSegment, ...]
    bridge_rendered: str
    sections: tuple[GuideSection, ...]
    fixed: dict[str, str]
    skipped: dict[str, str]
    local_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def section_texts(self) -> list[str]:
        return [s.raw_text for s in self.sections if s.raw_text]

    @property
    def section_rendered(self) -> list[str]:
        return [s.rendered for s in self.sections if s.rendered]

    def active_fixed(self) -> dict[str, str]:
        return {k: v for k, v in self.fixed.items() if v}

    def model_view(self) -> dict[str, Any]:
        """Return only model-visible content, excluding all local names and IDs."""
        return {
            "fixed": self.active_fixed(),
            "summon": self.summon_rendered,
            "bridge": self.bridge_rendered,
            "sections": [s.rendered for s in self.sections if s.rendered],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "has_explicit_sections": self.has_explicit_sections,
            "summon": self.summon,
            "summon_rendered": self.summon_rendered,
            "summon_segments": [s.to_dict() for s in self.summon_segments],
            "bridge": self.bridge,
            "bridge_rendered": self.bridge_rendered,
            "bridge_segments": [s.to_dict() for s in self.bridge_segments],
            "sections": [s.to_dict() for s in self.sections],
            "fixed": dict(self.fixed),
            "skipped": dict(self.skipped),
            "local_meta": dict(self.local_meta),
        }


def _summon_header(text: str) -> tuple[dict[str, str], str]:
    """Consume only complete declaration lines before the first body line."""
    roles: dict[str, str] = {}
    offset = 0
    for line in text.splitlines(keepends=True):
        if stripped := line.strip():
            match = _DECLARATION.fullmatch(stripped)
            if not match:
                break
            label, role = (part.strip() for part in match.groups())
            if not label or not role:
                break
            roles[label] = role
        offset += len(line)
    # A lone user rename was the only directive in older summoning spells.
    if roles.keys() == {"用户"}:
        roles = {**DIALOGUE_ROLES, **roles}
    return roles, text[offset:]


def parse_dialogue(
    text: str, *, roles: Mapping[str, str] | None = None
) -> tuple[tuple[DialogueSegment, ...], bool]:
    """Parse vertical-bar role markers inside guide body text.

    A standalone call parses a summoning spell. Other blocks receive the
    active spell's mapping, never a mapping from another block or profile.
    """
    if not text:
        return (), False

    if roles is None:
        roles, text = _summon_header(text)
    elif old := _OLD_USER_HEADER.match(text):
        # Old profiles repeated this line in each block. Do not let it
        # override a profile-wide declaration, or leak it as dialogue.
        if not roles and (user := old[1].strip()):
            roles = {**DIALOGUE_ROLES, "用户": user}
        text = text[old.end():]

    roles = roles or DIALOGUE_ROLES
    labels = "|".join(map(re.escape, roles))
    parts = re.split(rf"\|({labels})\|", text)
    if len(parts) <= 1:
        cleaned = text.strip()
        return ((DialogueSegment(role=None, text=cleaned),) if cleaned else ()), False

    segments: list[DialogueSegment] = []
    leading = parts[0].strip()
    if leading:
        segments.append(DialogueSegment(role=None, text=leading))

    for i in range(1, len(parts), 2):
        raw_role = parts[i]
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if not body:
            continue
        segments.append(DialogueSegment(role=roles[raw_role], text=body))

    return tuple(segments), True


def dialogue_records(
    segments: Sequence[DialogueSegment],
) -> list[dict[str, str | None]]:
    """Return JSON-ready dialogue dicts without double-escaping."""
    return [
        {"role": seg.role, "content": seg.text} for seg in segments if seg.text
    ]


def render_dialogue(segments: Sequence[DialogueSegment]) -> str:
    """Render parsed dialogue segments as escaped text safe inside a tool return.

    Plain text without vertical-bar role tags is returned unchanged. Tagged
    turns are serialized line-by-line with JSON escaping so quotes, newlines,
    and backslashes remain unambiguous without creating real chat messages.
    """
    if not segments:
        return ""
    if not any(seg.role is not None for seg in segments):
        return "\n\n".join(seg.text for seg in segments if seg.text)
    lines: list[str] = []
    for seg in segments:
        if not seg.text:
            continue
        if seg.role is None:
            lines.append(seg.text)
        else:
            lines.append(
                json.dumps({"role": seg.role, "content": seg.text}, ensure_ascii=False)
            )
    return "\n".join(lines)


def _join_enabled_parts(
    slot: str,
    edits: Mapping[str, Any],
    skipped: dict[str, str],
) -> str:
    parts: list[str] = []
    base = edits.get("_bases", {}).get(slot)
    if base and base["text"].strip():
        if base.get("enabled", True):
            parts.append(base["text"].strip())
        else:
            skipped[slot] = "基础正文已关闭"
    for key in edits.get("_layout", {}).get(slot, []):
        entry = edits[key]
        if not entry.get("enabled", True):
            skipped[key] = "手动关闭"
            continue
        # Entry titles and IDs belong to the editor, never the model request.
        parts.append(entry["text"].strip())
    return "\n\n".join(parts)


def build_guide_plan(
    source: Mapping[str, Any] | str,
    *,
    stats: dict[str, Any] | None = None,
) -> GuidePlan:
    """Build an immutable ``GuidePlan`` from a config dict or raw JSON string.

    Uses the active profile only and never writes back to input or storage.
    """
    from .guides import SINGLE, _section_labels, active_guide

    raw = source if isinstance(source, str) else source.get("guide_entries", "{}")
    profile = active_guide(raw)
    edits = profile["entries"]
    has_explicit_sections = "_sections" in edits
    labels = _section_labels(edits)

    skipped: dict[str, str] = {}
    summon_raw = _join_enabled_parts("summon", edits, skipped)
    bridge_raw = _join_enabled_parts("bridge", edits, skipped)
    roles, summon_body = _summon_header(summon_raw)
    summon_segs, _ = parse_dialogue(summon_body, roles=roles)
    bridge_segs, _ = parse_dialogue(bridge_raw, roles=roles)

    sections: list[GuideSection] = []
    for slot_id, name in labels.items():
        if slot_id in SINGLE:
            continue
        raw_text = _join_enabled_parts(slot_id, edits, skipped)
        segs, has_dlg = parse_dialogue(raw_text, roles=roles)
        rendered = render_dialogue(segs)
        sections.append(
            GuideSection(
                id=slot_id,
                name=name,
                raw_text=raw_text,
                segments=segs,
                rendered=rendered,
                has_dialogue=has_dlg,
            )
        )

    raw_fixed = edits.get("_fixed", {})
    fixed: dict[str, str] = {}
    for slot_id in FIXED_SLOT_IDS:
        item = raw_fixed.get(slot_id)
        if not item:
            fixed[slot_id] = ""
            continue
        text = item.get("text", "").strip()
        if not text:
            fixed[slot_id] = ""
            continue
        if not item.get("enabled", True):
            fixed[slot_id] = ""
            skipped[f"fixed:{slot_id}"] = "固定槽位已关闭"
            continue
        fixed[slot_id] = text

    active_section_names = [s.name for s in sections if s.raw_text]
    if stats is not None:
        stats["guide_profile"] = profile["name"]
        stats["guide_profile_id"] = profile["id"]
        if has_explicit_sections:
            stats["guide_sections"] = active_section_names
        else:
            stats.pop("guide_sections", None)

    local_meta = {
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "section_labels": dict(labels),
        "active_section_names": active_section_names,
        "slot_order": ["summon", "bridge", *(s.id for s in sections)],
        "fixed_labels": dict(FIXED_SLOTS),
    }

    return GuidePlan(
        profile_id=profile["id"],
        profile_name=profile["name"],
        has_explicit_sections=has_explicit_sections,
        summon=summon_raw,
        summon_segments=summon_segs,
        summon_rendered=render_dialogue(summon_segs),
        bridge=bridge_raw,
        bridge_segments=bridge_segs,
        bridge_rendered=render_dialogue(bridge_segs),
        sections=tuple(sections),
        fixed=fixed,
        skipped=skipped,
        local_meta=local_meta,
    )
