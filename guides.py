"""B guide: immutable catalogue, per-install overrides and fixed insertion points."""

import json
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
        raise ValueError("B 模块修改记录无法解析，请检查插件配置。") from None
    if not isinstance(edits, dict) or set(edits) - INDEX.keys():
        raise ValueError("B 模块列表已变化，请检查插件版本和配置。")
    for key, patch in edits.items():
        module = INDEX[key]
        title = module["title"]
        fields = {"text", "before_tool"} & module.keys()
        if (
            not isinstance(patch, dict)
            or set(patch) - fields - {"enabled"}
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
    return edits


def assemble(turn, examples):
    """Never interpolate messages, memories or user data into guide dialogue."""
    config = turn.config
    if turn.mode != "B" or not config.get("b_modules"):
        return None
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
    # Children occur later, so an empty group drops its introductory question too.
    for m in reversed(MODULES):
        key = m["id"]
        if not edits.get(key, {}).get("enabled", True):
            skipped[key] = "手动关闭"
        elif not available.get(m.get("need"), True):
            skipped[key] = "本轮条件不满足"
        elif m.get("children") and all(k in skipped for k in m["children"]):
            skipped[key] = "组内无生效内容"
    slots = {key: [] for key in SLOTS}
    for m in MODULES:
        key = m["id"]
        if key in skipped:
            continue
        patch = edits.get(key, {})
        text = patch.get("text", m["text"]).strip()
        if "before_tool" in m and turn.say:
            text += "\n\n" + patch.get("before_tool", m["before_tool"]).strip()
        if m.get("need") == "structured":
            text = (
                text.replace("soliumbra_reply", "say")
                .replace("soliumbra_say", "say")
                .replace("game_content", "text")
            )
        if m["slot"] != "tail":
            text = f"【B · {m['title']}】\n{text}"
        slots[m["slot"]].append(text)
    return {k: "\n\n".join(v) for k, v in slots.items()}, skipped
