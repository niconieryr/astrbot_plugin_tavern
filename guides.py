"""User-written guide entries. Data boundaries never become editable prompts."""

import json
import re

SLOTS = {
    "opening": "人设之前",
    "memory": "记忆之前",
    "history": "聊天记录之前",
    "format": "格式要求",
}
INJECTIONS = {
    "opening": {
        "title": "安安人设注入",
        "items": ["AstrBot 当前人设", "人设示例", "常驻背景"],
    },
    "memory": {
        "title": "记忆注入",
        "items": [
            "群背景与群友资料",
            "LivingMemory 自动召回",
            "记忆归属线索",
            "阶段总结或归档摘录",
        ],
    },
    "history": {
        "title": "聊天记录注入",
        "items": [
            "近期对话与引用",
            "工具摘要与媒体回放",
            "当前用户消息",
            "本轮状态与提醒",
        ],
    },
}


def overrides(raw):
    try:
        edits = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("猫神引导记录无法解析，请检查插件配置。") from None
    if not isinstance(edits, dict) or not isinstance(edits.get("_layout", {}), dict):
        raise ValueError("猫神引导词条或排版记录无效。")  # noqa: TRY004 - panel validation
    titles = set()
    pending = set(edits) - {"_layout"}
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
        if slot not in SLOTS or not isinstance(keys, list):
            raise ValueError("猫神引导的插入位置无效。")
        for key in keys:
            if not isinstance(key, str) or key not in pending:
                raise ValueError("排版中有重复或不存在的词条。")
            pending.remove(key)
    if pending:
        raise ValueError("请为所有词条选择插入位置。")
    return edits


def assemble(config):
    edits = overrides(config.get("guide_entries", "{}"))
    slots = {}
    skipped = {}
    for slot in SLOTS:
        parts = []
        for key in edits.get("_layout", {}).get(slot, []):
            entry = edits[key]
            if not entry.get("enabled", True):
                skipped[key] = "手动关闭"
                continue
            parts.append(f"【猫神 · {entry['title']}】\n{entry['text'].strip()}")
        slots[slot] = "\n\n".join(parts)
    return slots, skipped


def media_reactions(config):
    """Keep the old opt-out for media replay without restoring any dialogue."""
    try:
        old = json.loads(config.get("b_edits", "{}"))
        return old.get("media_guide", {}).get("enabled") is not False
    except (AttributeError, TypeError, ValueError, RecursionError):
        return True
