"""Cat guide with editable entries arranged around fixed context boundaries."""

import json
import re
from pathlib import Path

MODULES = json.loads(Path(__file__).with_name("guide_b.json").read_text("utf-8"))
INDEX = {m["id"]: m for m in MODULES}
SLOTS = {
    "opening": "人设之前",
    "persona": "人设之后",
    "examples": "示例之后",
    "world": "背景之后",
    "rules": "初始设定 · 归档之后",
    "tail": "历史回放之后 · 同步前",
}


def overrides(raw):
    try:
        edits = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("猫神引导修改记录无法解析，请检查插件配置。") from None
    if not isinstance(edits, dict) or not isinstance(edits.get("_layout", {}), dict):
        raise ValueError("猫神引导词条或排版记录无效。")  # noqa: TRY004 - panel validation
    titles = {m["title"] for m in MODULES}
    custom = set()
    for key, patch in edits.items():
        if key == "_layout":
            continue
        if key in INDEX:
            module = INDEX[key]
            title = module["title"]
            fields = {"text", "before_tool"} & module.keys()
            allowed = fields | {"enabled"}
        elif re.fullmatch(r"custom_[a-z0-9_]{1,48}", key):
            if not isinstance(patch, dict) or "text" not in patch:
                raise ValueError("自定义词条需要标题和正文。")
            title = patch.get("title")
            if (
                not isinstance(title, str)
                or not 1 <= len(title) <= 40
                or title != title.strip()
                or re.search(r"[【】{}\x00-\x1f\x7f]", title)
            ):
                raise ValueError(
                    "词条标题需为 1 至 40 字，不能有首尾空格、换行、【】或花括号。"
                )
            if title in titles:
                raise ValueError(f"词条标题「{title}」已存在，请换一个标题。")
            titles.add(title)
            custom.add(key)
            fields = {"text"}
            allowed = {"title", "text", "enabled"}
        else:
            raise ValueError("猫神引导模块列表已变化，请检查插件版本和配置。")
        if (
            not isinstance(patch, dict)
            or set(patch) - allowed
            or type(patch.get("enabled", True)) is not bool
        ):
            raise ValueError(f"请检查「{title}」的模块开关与字段。")
        for field in fields & patch.keys():
            text = patch[field]
            if not isinstance(text, str) or len(text) > 8000 or not text.strip():
                raise ValueError(f"「{title}」每段需要 1 至 8000 字，停用请关闭开关。")
            if "{{" in text or "}}" in text:
                raise ValueError(
                    f"「{title}」不接受模板变量，资料和历史由插件自动插入。"
                )
    placed = set()
    for slot, keys in edits.get("_layout", {}).items():
        if slot not in SLOTS or not isinstance(keys, list):
            raise ValueError("猫神引导的插入位置无效。")
        for key in keys:
            if (
                not isinstance(key, str)
                or key in placed
                or (key not in INDEX and key not in custom)
            ):
                raise ValueError("排版中有重复或不存在的词条。")
            placed.add(key)
    if custom - placed:
        raise ValueError("请为所有自定义词条选择插入位置。")
    return edits


def arranged(edits):
    layout = edits.get("_layout", {})
    placed = {key for keys in layout.values() for key in keys}
    for slot in SLOTS:
        for key in layout.get(slot, []):
            yield slot, key
        # A plugin update can add built-ins after the layout was saved.
        for m in MODULES:
            if m["slot"] == slot and m["id"] not in placed:
                yield slot, m["id"]


def assemble(turn, examples):
    """Never interpolate messages, memories or user data into guide dialogue."""
    config = turn.config
    edits = overrides(config.get("b_edits", "{}"))
    available = {
        "structured": turn.structured,
        "summary": turn.structured and config.get("summaries") != "关闭",
        "chapter": turn.structured
        and config.get("chapters", True)
        and config.get("archive") != "关闭",
        "examples": bool(examples),
        "group": turn.sender.get("chat") != "私聊",
    }
    skipped = {}
    # Resolve dependencies in the built-in order, independent of presentation.
    for m in reversed(MODULES):
        key = m["id"]
        if not edits.get(key, {}).get("enabled", True):
            skipped[key] = "手动关闭"
        elif not available.get(m.get("need"), True):
            skipped[key] = "本轮条件不满足"
        elif m.get("children") and all(k in skipped for k in m["children"]):
            skipped[key] = "组内无生效内容"
    slots = {key: [] for key in SLOTS}
    for slot, key in arranged(edits):
        if key in skipped:
            continue
        patch = edits.get(key, {})
        if key not in INDEX and not patch.get("enabled", True):
            skipped[key] = "手动关闭"
            continue
        m = INDEX.get(key, patch)
        text = patch.get("text", m["text"]).strip()
        if "before_tool" in m and turn.say:
            text += "\n\n" + patch.get("before_tool", m["before_tool"]).strip()
        if m.get("need") == "structured":
            text = (
                text.replace("soliumbra_reply", "say")
                .replace("soliumbra_say", "say")
                .replace("game_content", "text")
            )
        if slot != "tail":
            text = f"【猫神 · {m['title']}】\n{text}"
        slots[slot].append(text)
    return {k: "\n\n".join(v) for k, v in slots.items()}, skipped
