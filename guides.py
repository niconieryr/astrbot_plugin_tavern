"""User-written guide entries. Data boundaries never become editable prompts."""

import json
import re

SLOTS = {
    "summon": "召唤术",
    "bridge": "衔接",
    "role": "角色控制",
    "intimacy": "涩涩要求",
    "style": "文风要求",
    "extra": "额外设定",
    "format": "格式要求",
}
SINGLE = ("summon", "bridge")
AFTER_CHAT = tuple(slot for slot in SLOTS if slot not in SINGLE)
INJECTIONS = {
    "persona": {
        "after": "summon",
        "title": "安安人设注入",
        "items": ["AstrBot 当前人设", "人设示例", "常驻背景"],
    },
    "memory": {
        "after": "bridge",
        "title": "记忆注入",
        "items": [
            "群背景与群友资料",
            "LivingMemory 自动召回",
            "记忆归属线索",
            "阶段总结或归档摘录",
        ],
    },
    "history": {
        "after": "bridge",
        "title": "聊天记录注入",
        "items": [
            "近期对话与引用",
            "工具摘要与媒体回放",
            "当前用户消息",
            "本轮状态与提醒",
        ],
    },
}


def active_guide(raw, *, validate_all=False):
    """Read 1.58 entries without rewriting them. Only the selected guide is injected."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("猫神引导记录无法解析，请检查插件配置。") from None
    if not isinstance(data, dict) or "profiles" not in data:
        _validate_entries(data)
        return {"id": "profile_default", "name": "默认配置", "entries": data}
    if set(data) != {"active", "profiles"} or not isinstance(data["profiles"], list):
        raise ValueError("猫神引导配置列表无效。")
    ids, names = set(), set()
    selected = None
    for profile in data["profiles"]:
        if not isinstance(profile, dict) or set(profile) != {"id", "name", "entries"}:
            raise ValueError("猫神引导配置字段不完整或包含未知字段。")
        key, name = profile["id"], profile["name"]
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"profile_[a-z0-9_]{1,48}", key)
            or key in ids
        ):
            raise ValueError("猫神引导配置标识无效或重复。")
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 40
            or name != name.strip()
            or re.search(r"[\x00-\x1f\x7f]", name)
            or name in names
        ):
            raise ValueError(
                "引导配置名称需为 1 至 40 字，不能重复或包含首尾空格、换行。"
            )
        ids.add(key)
        names.add(name)
        if key == data["active"]:
            selected = profile
        if validate_all or key == data["active"]:
            try:
                _validate_entries(profile["entries"])
            except ValueError as exc:
                raise ValueError(f"引导配置「{name}」中，{exc}") from exc
    if selected is None:
        raise ValueError("请指定一套已有的猫神引导配置。")
    return selected


def _layout(layout):
    """Read the four-section layout without dropping or merging user entries."""
    if not layout.keys() & {"opening", "memory", "history"}:
        return layout
    if layout.keys() - {"opening", "memory", "history", "format"} or not all(
        isinstance(ids, list) for ids in layout.values()
    ):
        raise ValueError("旧版引导的插入位置无效。")
    opening, memory = layout.get("opening", []), layout.get("memory", [])
    return {
        "summon": opening[:1],
        "bridge": memory[:1],
        "role": opening[1:] + memory[1:] + layout.get("history", []),
        "format": layout.get("format", []),
    }


def _section_labels(edits):
    # Only missing metadata denotes the original layout. An empty list is final.
    if "_sections" not in edits:
        return SLOTS
    sections = edits["_sections"]
    if not isinstance(sections, list):
        raise ValueError("聊天记录后的大类必须是有序列表。")
    labels = {key: SLOTS[key] for key in SINGLE}
    names = set(labels.values())
    for item in sections:
        if not isinstance(item, dict) or set(item) != {"id", "name"}:
            raise ValueError("请检查大类标识和名称。")
        key, name = item["id"], item["name"]
        if (
            not isinstance(key, str)
            or (
                key not in AFTER_CHAT
                and not re.fullmatch(r"section_[a-z0-9_]{1,48}", key)
            )
            or key in labels
        ):
            raise ValueError("大类标识无效或重复。")
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 40
            or name.strip() != name
            or re.search(r"[\x00-\x1f\x7f]", name)
            or name in names
        ):
            raise ValueError("大类名称需为 1 至 40 字，不能重复或包含首尾空格、换行。")
        labels[key] = name
        names.add(name)
    return labels


def _validate_entries(edits):
    if not isinstance(edits, dict) or not isinstance(edits.get("_layout", {}), dict):
        raise ValueError("猫神引导词条或排版记录无效。")  # noqa: TRY004 - panel validation
    labels = _section_labels(edits)
    if "_layout" in edits:
        edits["_layout"] = _layout(edits["_layout"])
    bases = edits.get("_bases", {})
    if not isinstance(bases, dict) or any(
        slot in SINGLE or slot not in labels for slot in bases
    ):
        raise ValueError("只有聊天记录之后的大类可以填写基础正文。")
    for slot, base in bases.items():
        if (
            not isinstance(base, dict)
            or set(base) - {"text", "enabled"}
            or not isinstance(base.get("text"), str)
            or type(base.get("enabled", True)) is not bool
        ):
            raise ValueError(f"请检查「{labels[slot]}」的基础正文和开关。")
        if "{{" in base["text"] or "}}" in base["text"]:
            raise ValueError(f"「{labels[slot]}」的基础正文不接受模板变量。")
    titles = set()
    pending = set(edits) - {"_layout", "_bases", "_sections"}
    for key in pending:
        entry = edits[key]
        if (
            not re.fullmatch(r"custom_[a-z0-9_]{1,48}", key)
            or not isinstance(entry, dict)
            or set(entry) - {"title", "text", "enabled"}
            or type(entry.get("enabled", True)) is not bool
        ):
            raise ValueError("请检查猫神引导的词条和开关。")
        title = entry.get("title")
        if (
            not isinstance(title, str)
            or not 1 <= len(title) <= 40
            or title != title.strip()
            or re.search(r"[【】{}\x00-\x1f\x7f]", title)
        ):
            raise ValueError(
                "标题需为 1 至 40 字，不能有首尾空格、换行、【】或花括号。"
            )
        if title in titles:
            raise ValueError(f"词条标题「{title}」已存在，请换一个标题。")
        titles.add(title)
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"「{title}」正文不能为空。")
        if "{{" in text or "}}" in text:
            raise ValueError(f"「{title}」不接受模板变量，资料和历史由插件自动插入。")
    for slot, keys in edits.get("_layout", {}).items():
        if slot not in labels or not isinstance(keys, list):
            raise ValueError("猫神引导的插入位置无效。")
        if slot in SINGLE and len(keys) > 1:
            raise ValueError(f"「{SLOTS[slot]}」只能放一个词条。")
        for key in keys:
            if not isinstance(key, str) or key not in pending:
                raise ValueError("排版中有重复或不存在的词条。")
            pending.remove(key)
    if pending:
        raise ValueError("请为所有词条选择插入位置。")


def assemble(config, stats=None):
    profile = active_guide(config.get("guide_entries", "{}"))
    if stats is not None:
        stats["guide_profile"] = profile["name"]
        stats["guide_profile_id"] = profile["id"]
        stats.pop("guide_sections", None)
    edits = profile["entries"]
    slots = {}
    skipped = {}
    labels = _section_labels(edits)
    for slot in labels:
        parts = []
        # A section's optional base is independent of its ordered supplements.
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
            # Entry names belong to the editor, never the model request.
            parts.append(entry["text"].strip())
        slots[slot] = "\n\n".join(parts)
    if stats is not None and "_sections" in edits:
        # Keep the labels in the local trace so renames cannot relabel past calls.
        stats["guide_sections"] = [
            labels[key] for key, text in slots.items() if key not in SINGLE and text
        ]
    return slots, skipped


def media_reactions(config):
    """Keep the old opt-out for media replay without restoring any dialogue."""
    try:
        old = json.loads(config.get("b_edits", "{}"))
        return old.get("media_guide", {}).get("enabled") is not False
    except (AttributeError, TypeError, ValueError, RecursionError):
        return True
