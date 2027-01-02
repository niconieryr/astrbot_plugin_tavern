"""Structural comparison of filtered requests. Never expose the reference body."""

import json

from .guides import AFTER_CHAT, SLOTS

FIELDS = {
    "system_extra": "系统补充",
    "startup": "启动消息",
    "opening": "开场引导",
    "summon": "召唤术",
    "instructions": "初始设定",
    "bridge": "衔接",
    "first_input": "初始行动",
    "continuation": "继续对话引导",
    "guide_history": "聊天记录之前",
    "guide_sections": "自定义大类（历史前）",
    "init_end": "初始收尾",
    **{f"guide_{slot}": SLOTS[slot] for slot in AFTER_CHAT},
    "guide_rules": "猫神引导对白",
    "archived_chapters": "历史归档",
    "user_input": "用户正文",
    "sender": "发言人",
    "time": "时间",
    "group": "群信息",
    "prior_inputs": "连续发言",
    "messages": "逐条发言",
    "quoted_messages": "引用",
    "game_content": "历史回复",
    "tool_summary": "工具摘要",
    "summary": "小总结",
    "chapter": "阶段总结",
    "before_sync": "末尾引导",
    "memory_briefing": "临时记忆",
    "current_time": "当前时间",
    "live_d0_directives": "当轮提醒",
    "chapter_request": "归档指令（旧）",
    "director_note": "当轮指令",
    "live_rules": "实时规则",
    "live_world_state": "实时背景",
    "plugin_context": "插件资料",
    "memory_clues": "记忆线索",
    "bot_mentions": "提及",
    "sync_end": "当轮补充",
}


def unpack(data):
    if isinstance(data, str) and data.lstrip().startswith("{"):
        try:
            return json.loads(data)
        except (ValueError, RecursionError):
            pass
    return data


def classify(msg):
    """Return the visible payload and its semantic section, for both transports."""
    parts = msg.get("parts") or []
    if not parts and msg.get("tool_calls"):
        parts = [{"functionCall": c.get("function", {})} for c in msg["tool_calls"]]
    if msg.get("role") == "tool":
        parts = [
            {
                "functionResponse": dict(
                    name=msg.get("name"), response=msg.get("content")
                )
            }
        ]
    for part in parts:
        if not isinstance(part, dict):
            continue
        call = part.get("functionCall")
        fr = part.get("functionResponse")
        fn = call or fr
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        v = fn.get("args", fn.get("arguments")) if call else fn.get("response")
        if fr and isinstance(v, dict):
            v = v.get("content", v)
        value = unpack(v)
        obj = value if isinstance(value, dict) else {}
        if name == "context":
            return (
                "同步区"
                if obj.get("query", obj.get("context")) == "sync"
                else "初始设定"
            ), obj
        if name in ("say", "soliumbra_reply"):
            return ("历史回复" if call else "用户输入"), obj
        return ("真实工具调用" if call else "真实工具返回"), {}
    if msg.get("role") == "system":
        return "系统指令", {}
    return "文本或媒体", {}


def compare(previous, current):
    if previous is None:
        return {"status": "missing"}
    if previous.get("source") != current.get("source") or current.get("source") not in (
        "gemini",
        "openai",
        "projected",
    ):
        return {"status": "unavailable"}
    old, new = previous["request"], current["request"]
    key = {"gemini": "contents", "openai": "messages"}.get(
        current["source"], "contexts"
    )
    if not all(isinstance(r.get(key), list) for r in (old, new)):
        return {"status": "unavailable"}
    a, b = old[key], new[key]
    match = next(
        (i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))
    )
    checks = {
        "model": previous.get("model") == current.get("model"),
        "tools": old.get("tools") == new.get("tools"),
        "choice": all(old.get(k) == new.get(k) for k in ("tool_choice", "toolConfig")),
        "system": old.get("systemInstruction") == new.get("systemInstruction"),
        "generation": all(
            old.get(k) == new.get(k) for k in ("generationConfig", "safetySettings")
        ),
    }
    rows_a = [classify(m) for m in a]
    rows_b = [classify(m) for m in b]

    def extract(rows, kind):
        return [p for k, p in rows if k == kind]

    if key in ("contexts", "messages"):
        checks["system"] = [x for x in a if x.get("role") == "system"] == [
            x for x in b if x.get("role") == "system"
        ]
    bases = [extract(rows, "初始设定") for rows in (rows_a, rows_b)]
    if any(bases):
        checks["base"] = [
            (
                p.get("summon"),
                p.get("instructions"),
                p.get("bridge"),
                p.get("continuation"),
                p.get("guide_rules"),
                p.get("guide_history"),
                p.get("guide_sections"),
                p.get("init_end"),
            )
            for p in bases[0]
        ] == [
            (
                p.get("summon"),
                p.get("instructions"),
                p.get("bridge"),
                p.get("continuation"),
                p.get("guide_rules"),
                p.get("guide_history"),
                p.get("guide_sections"),
                p.get("init_end"),
            )
            for p in bases[1]
        ]
        checks["archive"] = [p.get("archived_chapters") for p in bases[0]] == [
            p.get("archived_chapters") for p in bases[1]
        ]
    hist = extract(rows_a, "历史回复")
    nxt = extract(rows_b, "历史回复")
    equal = sum(i < len(nxt) and h == nxt[i] for i, h in enumerate(hist))
    summaries = [
        i
        for i, h in enumerate(hist)
        if h.get("tool_summary") or (i < len(nxt) and nxt[i].get("tool_summary"))
    ]
    same = sum(
        i < len(nxt) and hist[i].get("tool_summary") == nxt[i].get("tool_summary")
        for i in summaries
    )
    data = dict(
        source=current["source"],
        checks=checks,
        matched=match,
        total=len(a),
        replies=[equal, len(hist)],
        briefs=[same, len(summaries)],
    )
    for k, label in (
        ("model", "模型"),
        ("tools", "工具定义或顺序"),
        ("choice", "工具选择"),
        ("system", "系统指令"),
    ):
        if not checks[k]:
            return dict(data, status="changed", first=label)
    if not checks["generation"] and a == b:
        return dict(data, status="changed", first="生成参数或安全设置")
    if match == len(a):
        return dict(data, status="same" if a == b else "append")
    if match == len(b):
        return dict(data, status="shorter", index=match + 1)
    kind, left = rows_a[match]
    other, right = rows_b[match]
    if kind == "同步区" and other == "历史回复":
        return dict(data, status="roll", index=match + 1)
    field = next((name for name in FIELDS if left.get(name) != right.get(name)), None)
    desc = FIELDS.get(field, kind)
    if kind == "同步区" and other == kind and field:
        desc = "同步区 · " + desc
    if not field and any(
        k.startswith(("activated_", "deactivated_"))
        for k in left.keys() | right.keys()
        if left.get(k) != right.get(k)
    ):
        desc = "话题规则变化"
    return dict(data, status="changed", first=desc, index=match + 1)
