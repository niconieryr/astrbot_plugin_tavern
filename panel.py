"""Configuration and isolated previews for the authenticated AstrBot view."""

import asyncio
import base64
import json
import re

from astrbot.api import logger
from astrbot.api.web import error_response, json_response, request, stream_response

from .guides import INJECTIONS, SLOTS, active_guide
from .dialogue_card import MOODS
from .clean import visible, history_extras
from .qq_context import GROUP_FIELDS, group_rows, valid_id
from .inspection import chat_identity, clean
from .url_targets import Targets
from .input_view import describe, live_inputs
from .context_policy import LIMITS
from .bridge import CONTEXT, reply_tool
from .sillytavern import CHAT, AssemblyError, connection, keep_chats
from .st_preset import read_preset
from .speech import SayTool, strip_final_period
from .metrics import metrics
from .message_time import user_time
from .preset import DEFAULTS, SCHEMA, Preset, Turn, digest, entries, normalize_switches
from .proactive import ORIGIN, PLATFORMS, chat_list, settings as proactive_settings

FIXED_SLOTS = {
    "system_extra": "系统补充",
    "startup": "启动消息",
    "opening": "开场引导",
    "continuation": "继续对话引导",
    "init_end": "初始收尾",
    "before_sync": "末尾引导",
    "sync_end": "当轮补充",
}
ORDER_STEPS = [
    {
        "step": "01",
        "slot": "system_extra",
        "role": "system",
        "label": "系统协议与补充",
        "source": "插件协议 + 可编辑 system_extra",
    },
    {
        "step": "02",
        "slot": "startup",
        "role": "user",
        "label": "启动消息",
        "source": "可编辑 startup",
    },
    {
        "step": "03",
        "slot": "opening",
        "role": "assistant",
        "label": "开场引导",
        "source": "可编辑 opening",
    },
    {
        "step": "04",
        "slot": "summon",
        "role": "init_world",
        "label": "召唤术",
        "source": "固定位置 summon（最多一条）",
    },
    {
        "step": "05",
        "slot": "persona",
        "role": "init_world",
        "label": "人设与常驻背景",
        "source": "自动注入（人设、示例、常驻背景）",
    },
    {
        "step": "06",
        "slot": "bridge",
        "role": "init_world",
        "label": "衔接",
        "source": "固定位置 bridge（最多一条）",
    },
    {
        "step": "07",
        "slot": "archive",
        "role": "init_world",
        "label": "群资料、初始行动与归档",
        "source": "自动注入（群背景、群友、阶段总结/归档摘录）",
    },
    {
        "step": "08",
        "slot": "continuation",
        "role": "init_world",
        "label": "继续对话引导",
        "source": "可编辑 continuation",
    },
    {
        "step": "09",
        "slot": "sections",
        "role": "init_world",
        "label": "自定义大类",
        "source": "按自定义顺序输出启用正文与补充词条（位于历史前）",
    },
    {
        "step": "10",
        "slot": "init_end",
        "role": "init_world",
        "label": "初始收尾",
        "source": "可编辑 init_end",
    },
    {
        "step": "11",
        "slot": "history",
        "role": "history",
        "label": "近期历史与下一条输入",
        "source": "自动注入（清洗后历史 + 说话人/引用/提及/媒体/工具摘要）",
    },
    {
        "step": "12",
        "slot": "before_sync",
        "role": "assistant",
        "label": "末尾引导",
        "source": "可编辑 before_sync",
    },
    {
        "step": "13",
        "slot": "sync",
        "role": "sync",
        "label": "同步区",
        "source": "自动注入（时间、动态群状态、自动记忆与线索、临时提醒）",
    },
    {
        "step": "14",
        "slot": "sync_end",
        "role": "sync",
        "label": "当轮补充",
        "source": "可编辑 sync_end",
    },
    {
        "step": "15",
        "slot": "current",
        "role": "current",
        "label": "当前交互",
        "source": "真实工具调用、结果、追加消息与回复",
    },
]
SUMMARY_LIMIT = 300
_CLEAN_LEVEL = {
    "轻度": "minimal",
    "minimal": "minimal",
    "标准": "standard",
    "standard": "standard",
    "深度": "deep",
    "deep": "deep",
}
_HIDDEN_BLOCK = re.compile(
    r"<(think|thinking|think_nya|thought|reasoning|analysis|details|status|state)\b[^>]*>.*?(?:</\1\s*>|$)",
    re.I | re.S,
)
_TOP_TAG = re.compile(
    r"<(/?)(game|summary|comment|options|tool_summary|media_notes|chapter)\b([^>]*)>",
    re.I | re.S,
)
_EMOTION_ATTR = re.compile(r'\bemotion\s*=\s*"([^"]*)"', re.I)
_MEDIA_BLOCK = re.compile(r'<media\b[^>]*\bid\s*=\s*"([^"]+)"[^>]*>(.*?)</media\s*>', re.I | re.S)
_MEDIA_FIELD = lambda name: re.compile(rf"<{name}\s*>(.*?)</{name}\s*>", re.I | re.S)


def _validate_fixed(fixed):
    if not isinstance(fixed, dict):
        raise ValueError("固定槽位记录无效。")
    for slot, item in fixed.items():
        if slot not in FIXED_SLOTS:
            raise ValueError(f"未知的固定槽位：{slot}")
        if (
            not isinstance(item, dict)
            or set(item) - {"text", "enabled"}
            or not isinstance(item.get("text"), str)
            or type(item.get("enabled", True)) is not bool
        ):
            raise ValueError(f"请检查「{FIXED_SLOTS[slot]}」的正文和开关。")
        if "{{" in item["text"] or "}}" in item["text"]:
            raise ValueError(f"「{FIXED_SLOTS[slot]}」不接受模板变量。")


def _validate_guide_entries(raw):
    """Validate guide_entries including optional _fixed slots (Stage 1 compatible)."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("猫神引导记录无法解析，请检查插件配置。") from None
    has_fixed = False
    if isinstance(data, dict) and "profiles" in data and isinstance(data["profiles"], list):
        for profile in data["profiles"]:
            if isinstance(profile, dict) and isinstance(profile.get("entries"), dict) and "_fixed" in profile["entries"]:
                _validate_fixed(profile["entries"]["_fixed"])
                has_fixed = True
    elif isinstance(data, dict) and "_fixed" in data:
        _validate_fixed(data["_fixed"])
        has_fixed = True
    if not has_fixed:
        active_guide(raw, validate_all=True)
        return
    try:
        active_guide(raw, validate_all=True)
    except ValueError as exc:
        # Stage 1 fallback: strip _fixed only on a temporary copy for legacy guides.py
        if "_fixed" not in str(exc) and "请检查猫神引导的词条和开关" not in str(exc):
            raise
        stripped = json.loads(raw)
        if "profiles" in stripped and isinstance(stripped["profiles"], list):
            for profile in stripped["profiles"]:
                if isinstance(profile, dict) and isinstance(profile.get("entries"), dict):
                    profile["entries"].pop("_fixed", None)
        else:
            stripped.pop("_fixed", None)
        active_guide(json.dumps(stripped, ensure_ascii=False), validate_all=True)


def _shim_parse_game_content(text, *, has_tool_results=True, allowed_media_ids=None, impressions=True, strip_period=True):
    """Stage 1 I2-aligned parser shim (used only when reply_codec is absent)."""
    issues = []
    bubbles = []
    summary = ""
    comment = ""
    options = ""
    tool_summary = ""
    media_notes = []
    if not isinstance(text, str):
        return {
            "bubbles": [],
            "summary": "",
            "comment": "",
            "options": "",
            "tool_summary": "",
            "media_notes": [],
            "has_closing_pair": False,
            "issues": [{"code": "invalid_args", "detail": "game_content must be str", "tag": ""}],
        }
    scrubbed = _HIDDEN_BLOCK.sub("", text)
    pos = 0
    seen_tags = set()
    while pos < len(scrubbed):
        match = _TOP_TAG.search(scrubbed, pos)
        if not match:
            break
        closing, tag, attrs = match.group(1), match.group(2).lower(), match.group(3)
        if closing:
            issues.append({"code": "malformed_tag", "detail": f"unexpected </{tag}>", "tag": tag})
            pos = match.end()
            continue
        close_re = re.compile(rf"</{tag}\s*>", re.I)
        end_match = close_re.search(scrubbed, match.end())
        if not end_match:
            issues.append({"code": "unclosed_tag", "detail": f"unclosed <{tag}>", "tag": tag})
            break
        inner = scrubbed[match.end() : end_match.start()]
        pos = end_match.end()
        if tag == "game":
            body = inner.strip()
            if not body:
                issues.append({"code": "empty_game_ignored", "detail": "", "tag": "game"})
                continue
            if strip_period:
                body = strip_final_period(body)
            emo_m = _EMOTION_ATTR.search(attrs or "")
            bubbles.append(
                {
                    "text": body,
                    "emotion": emo_m.group(1).strip() if emo_m else "",
                    "index": len(bubbles),
                }
            )
        elif tag == "summary":
            val = inner.strip()
            if "summary" in seen_tags:
                issues.append({"code": "duplicate_summary", "detail": "", "tag": "summary"})
            seen_tags.add("summary")
            if len(val) > SUMMARY_LIMIT:
                issues.append({"code": "summary_truncated", "detail": str(len(val)), "tag": "summary"})
                val = val[:SUMMARY_LIMIT]
            summary = val
        elif tag == "comment":
            val = inner.strip()
            if "comment" in seen_tags:
                issues.append({"code": "duplicate_comment", "detail": "", "tag": "comment"})
            seen_tags.add("comment")
            comment = val
        elif tag == "options":
            if "options" in seen_tags:
                issues.append({"code": "duplicate_options", "detail": "", "tag": "options"})
            seen_tags.add("options")
            options = inner.strip()
        elif tag == "tool_summary":
            if not has_tool_results:
                issues.append({"code": "tool_summary_without_result", "detail": "", "tag": "tool_summary"})
                continue
            if "tool_summary" in seen_tags:
                issues.append({"code": "duplicate_tool_summary", "detail": "", "tag": "tool_summary"})
            seen_tags.add("tool_summary")
            tool_summary = inner.strip()
        elif tag == "chapter":
            issues.append({"code": "chapter_ignored", "detail": "", "tag": "chapter"})
        elif tag == "media_notes":
            allowed = set(allowed_media_ids) if allowed_media_ids is not None else None
            seen_ids = {}
            for m_item in _MEDIA_BLOCK.finditer(inner):
                mid = m_item.group(1).strip()
                mbody = m_item.group(2)
                if allowed is not None and mid not in allowed:
                    issues.append({"code": "media_unknown_id", "detail": mid, "tag": "media"})
                    continue
                desc_m = _MEDIA_FIELD("description").search(mbody)
                desc = desc_m.group(1).strip() if desc_m else ""
                if not desc:
                    issues.append({"code": "media_missing_description", "detail": mid, "tag": "media"})
                    continue
                rec_m = _MEDIA_FIELD("recognition").search(mbody)
                imp_m = _MEDIA_FIELD("impression").search(mbody)
                note = {"id": mid, "description": desc[:200]}
                if rec_m and rec_m.group(1).strip():
                    note["recognition"] = rec_m.group(1).strip()[:100]
                if impressions and imp_m and imp_m.group(1).strip():
                    note["impression"] = imp_m.group(1).strip()[:60]
                if mid in seen_ids:
                    issues.append({"code": "media_duplicate_id", "detail": mid, "tag": "media"})
                seen_ids[mid] = note
            media_notes = list(seen_ids.values())
    has_closing = bool(summary and comment)
    if (summary or comment) and not has_closing:
        issues.append({"code": "incomplete_closing_pair", "detail": "", "tag": "summary/comment"})
    return {
        "bubbles": bubbles,
        "summary": summary,
        "comment": comment,
        "options": options,
        "tool_summary": tool_summary,
        "media_notes": media_notes,
        "has_closing_pair": has_closing,
        "issues": issues,
    }


def _parse_preview_output(output, structured, *, has_tool_results=False, allowed_media_ids=None, impressions=True):
    """Parse preview output with I2 reply_codec when merged, else Stage 1 shim."""
    stubbed = []
    if not structured:
        extras = {}
        tools = []
        text, summary = visible(output, extras=extras, tool_notes=tools)
        summary = summary[:SUMMARY_LIMIT] if isinstance(summary, str) else ""
        return (
            {
                "bubbles": [{"text": text, "emotion": "", "index": 0}] if text else [],
                "summary": summary,
                "comment": str(extras.get("comment") or ""),
                "options": str(extras.get("options") or ""),
                "tool_summary": "\n".join(dict.fromkeys(tools)),
                "media_notes": [],
                "has_closing_pair": bool(summary and extras.get("comment")),
                "issues": [],
            },
            stubbed,
        )
    try:
        from .reply_codec import parse_game_content

        parsed = parse_game_content(
            output,
            allowed_media_ids=allowed_media_ids,
            has_tool_results=has_tool_results,
            impressions=impressions,
            strip_period=True,
        ).to_dict()
        return parsed, stubbed
    except ImportError:
        stubbed.append("reply_codec")
        return (
            _shim_parse_game_content(
                output,
                has_tool_results=has_tool_results,
                allowed_media_ids=allowed_media_ids,
                impressions=impressions,
                strip_period=True,
            ),
            stubbed,
        )


def _format_cleaned_history(parsed, config):
    level = _CLEAN_LEVEL.get(config.get("history_clean", "标准"), "standard")
    summaries_on = config.get("summaries", "可选") != "关闭"
    parts = [f"<game>{b['text']}</game>" for b in parsed["bubbles"]]
    if level == "minimal":
        if summaries_on and parsed["summary"]:
            parts.append(f"<summary>{parsed['summary']}</summary>")
        if parsed["options"]:
            parts.append(f"<options>{parsed['options']}</options>")
        if parsed["comment"]:
            parts.append(f"<comment>{parsed['comment']}</comment>")
    elif level == "standard":
        if parsed["comment"]:
            parts.append(f"<comment>{parsed['comment']}</comment>")
    return "\n".join(parts)


def _preview_positions(messages):
    """Map projected messages to their I1 01-15 step labels and sources."""
    rows = []
    for index, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", "")
        step = "11"
        label = "近期历史"
        source = role
        next_calls = (
            messages[index + 1].get("tool_calls") or []
            if index + 1 < len(messages) and isinstance(messages[index + 1], dict)
            else []
        )
        next_id = next_calls[0].get("id") if next_calls and isinstance(next_calls[0], dict) else ""
        if role == "system":
            step, label, source = "01", "系统协议与补充", "system"
        elif role == "assistant" and next_id == "call_init_context_00":
            step, label, source = "03", "开场引导", "_fixed.opening"
        elif role == "assistant" and next_id == "call_sync_final":
            step, label, source = "12", "末尾引导", "_fixed.before_sync"
        elif role == "tool" and msg.get("name") == "context":
            if msg.get("tool_call_id") == "call_sync_final":
                step, label, source = "13～14", "同步区", "context(sync)"
            else:
                step, label, source = "04～10", "初始设定与自定义大类", "context(init_world)"
        elif msg.get("tool_calls"):
            fn = msg["tool_calls"][0].get("function", {}) if isinstance(msg["tool_calls"][0], dict) else {}
            if fn.get("name") == "context":
                try:
                    q = json.loads(fn.get("arguments", "{}")).get("query")
                except (TypeError, ValueError):
                    q = ""
                if q == "sync":
                    step, label, source = "13", "同步调用", "context(sync)"
                else:
                    step, label, source = "04", "初始调用", "context(init_world)"
            else:
                step, label, source = "11", f"历史回复 · {fn.get('name', '')}", "history"
        elif role == "tool" and msg.get("name") in ("say", "soliumbra_reply"):
            step, label, source = "11", "下一条用户输入", msg.get("name")
        elif role == "user" and index == 1 and next_id == "call_init_context_00":
            step, label, source = "02", "启动消息", "_fixed.startup"
        elif role == "user" and index == len(messages) - 1:
            step, label, source = "15", "当前交互", "user"
        rows.append(
            {
                "index": index,
                "step": step,
                "role": role,
                "label": label,
                "source": source,
                "text": clean(msg.get("content") if "content" in msg else msg.get("tool_calls")),
            }
        )
    return rows


async def session_choices(context, groups=False):
    """Read QQ session metadata only. Never infer a DM from a group member."""
    pattern = CHAT if groups else ORIGIN
    bots = {
        meta.id
        for platform in context.platform_manager.get_insts()
        if (meta := platform.meta()).name in PLATFORMS
    }
    if not bots:
        return []
    db = context.get_db()
    sessions = {}
    updated = {}

    def record(origin, row):
        if (
            not origin
            or not pattern.fullmatch(origin)
            or origin.partition(":")[0] not in bots
        ):
            return None
        updated[origin] = max(updated.get(origin, ""), row.updated_at.isoformat())
        return sessions.setdefault(origin, {"origin": origin, "alias": "", "name": ""})

    for alias in await db.get_umo_aliases():
        if item := record(alias.umo, alias):
            item.update(alias=alias.user_alias or "", name=alias.auto_name or "")

    size = 250
    offset = 0
    while True:
        senders = await db.get_umo_senders(
            search=":FriendMessage:", limit=size, offset=offset
        )
        for sender, _ in senders:
            if item := record(sender.umo, sender):
                if ":FriendMessage:" in sender.umo:
                    item["name"] = item["name"] or sender.sender_name or ""
        if len(senders) < size:
            break
        offset += size

    page = 1
    while True:
        rows, total = await db.get_filtered_conversations(
            page=page,
            page_size=size,
            platform_ids=sorted(bots),
            message_types=["FriendMessage", "GroupMessage"]
            if groups
            else ["FriendMessage"],
            include_history=False,
            sort_by="updated_at",
        )
        for row in rows:
            record(row.user_id, row)
        if not rows or page * size >= total:
            break
        page += 1
    return [sessions[key] for key in sorted(sessions, key=updated.get, reverse=True)]


def validate(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("配置字段不完整，请重新载入。")
    values = {**values, "active_chats": chat_list(values["active_chats"])}
    for key, default in DEFAULTS.items():
        val = values[key]
        spec = SCHEMA[key]
        if type(val) is not type(default) or (
            "options" in spec and val not in spec["options"]
        ):
            raise ValueError(f"请检查「{spec['description']}」的取值。")
        if key != "guide_entries" and isinstance(val, str) and len(val) > 32000:
            raise ValueError(f"「{spec['description']}」不能超过 32000 字。")
    connection(values)
    keep_chats(values["st_keep_chats"])
    proactive_settings(values)
    chats = values["dialogue_chats"]
    if (
        any(not isinstance(v, str) or not ORIGIN.fullmatch(v) for v in chats)
        or len(set(chats)) != len(chats)
        or len("\n".join(chats)) > 32000
    ):
        raise ValueError("传话筒名单无效或重复，请重新选择 QQ 私聊。")
    if not 0 <= values["url_context_proxy_port"] <= 65535:
        raise ValueError("网页访问跳转代理端口应在 0 到 65535 之间。")
    if not 500 <= values["say_interval_ms"] <= 60000:
        raise ValueError("发送间隔应在 500 到 60000 毫秒之间。")
    if not 1 <= values["scan"] <= 12:
        raise ValueError("关键词回看范围为 1 到 12 轮。")
    for key in LIMITS:
        if not 0 <= values[key] <= 131072:
            raise ValueError(
                f"「{SCHEMA[key]['description']}」应为 0 到 131072 的整数。"
            )
    _validate_guide_entries(values["guide_entries"])
    for key in GROUP_FIELDS:
        list(group_rows(key, values[key]))
    values = {**values, **normalize_switches(values)}
    seen = set()
    for i, line in enumerate(values["routes"].splitlines(), 1):
        if not line.strip():
            continue
        target, _, mode = line.replace("：", ":").partition("=")
        target = target.strip()
        if not re.fullmatch(r"(群|私):[0-9]{1,20}", target) or mode.strip() not in (
            "开启",
            "关闭",
        ):
            raise ValueError(f"会话规则第 {i} 行无效，请检查对象、号码和开关。")
        if target in seen:
            raise ValueError(f"会话规则第 {i} 行重复指定同一个聊天。")
        seen.add(target)
    try:
        entries(values["entries"])
    except ValueError as exc:
        raise ValueError(f"话题注入格式有误，{exc}。") from exc
    return values


def preview_input(body):
    config = validate(body.get("values"))
    lines = body.get("messages")
    output = body.get("output", "")
    if not isinstance(lines, list) or not 1 <= len(lines) <= 65 or len(lines) % 2 == 0:
        raise ValueError("请填写当前消息，最多附带 32 轮历史对话。")
    if not all(
        isinstance(line, str) and line.strip() and len(line) <= 2000 for line in lines
    ):
        raise ValueError("每条消息需要填写 1 至 2000 个字。")
    if not isinstance(output, str) or len(output) > 4000:
        raise ValueError("待清洗文本最多 4000 字。")
    history = [
        {"role": "assistant" if i % 2 else "user", "content": line}
        for i, line in enumerate(lines)
    ]
    group_id = body.get("group_id", "")
    sender_id = body.get("sender_id", "") or "123"
    if (group_id != "" and not valid_id(group_id)) or not valid_id(sender_id):
        raise ValueError("模拟群号和 QQ 号需为 1 到 20 位正整数。")
    turn = Turn(
        config,
        "preview",
        {"name": "小雨", "id": sender_id, "chat": "模拟群聊"},
        [],
        None,
        None,
        group_id=group_id,
        simulate=True,
    )
    memory = body.get("memory", "")
    if not isinstance(memory, str) or len(memory) > 4000:
        raise ValueError("模拟记忆最多 4000 字。")
    if memory.strip():
        memory_part = {
            "type": "text",
            "_no_save": True,
            "text": "<RAG-Faiss-Memory>" + memory + "</RAG-Faiss-Memory>",
        }
        history[-1]["content"] = [{"type": "text", "text": lines[-1]}, memory_part]
        if body.get("repeat") is True:
            history[-1]["content"].append(memory_part)
    preset = Preset()
    if body.get("demo") is True:
        history = demo_history(history, preset, turn)
    if config.get("intermediate_reply", True):
        turn.say = SayTool()
    messages = preset.project(turn, history, True)
    return turn, messages


def preview(body):
    turn, messages = preview_input(body)
    if turn.use_st:
        raise ValueError("请通过组装预览连接本机 SillyTavern。")
    return preview_result(body, turn, messages)


def preview_result(body, turn, messages):
    config = turn.config
    output = body.get("output", "")
    tool = reply_tool(turn) if turn.structured else None
    has_tools = body.get("demo") is True or bool(body.get("has_tool_results"))
    allowed_media = body.get("media_ids") if isinstance(body.get("media_ids"), list) else None
    parsed, stubbed = _parse_preview_output(
        output,
        turn.structured,
        has_tool_results=has_tools,
        allowed_media_ids=allowed_media,
        impressions=body.get("impressions", True) is not False,
    )
    text = "\n".join(b["text"] for b in parsed["bubbles"])
    summary = parsed["summary"]
    extras = {}
    if parsed["comment"]:
        extras["comment"] = parsed["comment"]
    if parsed["options"]:
        extras["options"] = parsed["options"]
    replay = {"text": text, **history_extras(config, summary, extras)}
    if parsed["tool_summary"] and has_tools:
        replay["tool_summary"] = parsed["tool_summary"]
    cleaned_messages = clean(messages)
    cleaned_history = _format_cleaned_history(parsed, config) if turn.structured else clean(text)
    return {
        "messages": cleaned_messages,
        "context_schema": CONTEXT.parameters if turn.stats["context_tools"] else None,
        "schema": tool.parameters if tool else None,
        "sizes": metrics(turn),
        "choice": "强制"
        if turn.structured and config.get("force_reply")
        else "自动"
        if turn.structured
        else "纯文本",
        "stats": turn.stats,
        "active": [*turn.snapshot, *turn.group_state],
        "replay": clean(replay),
        "text": text,
        "summary": summary,
        "structured": turn.structured,
        # I6 Preview additions (additive; preserves all existing keys)
        "bubbles": parsed["bubbles"],
        "has_closing_pair": parsed["has_closing_pair"],
        "issues": parsed["issues"],
        "media_notes": parsed["media_notes"],
        "comment": clean(parsed["comment"]),
        "options": clean(parsed["options"]),
        "tool_summary": clean(parsed["tool_summary"]),
        "skipped": dict(turn.stats.get("b_skipped") or {}),
        "positions": _preview_positions(cleaned_messages),
        "cleaned_history": clean(cleaned_history),
        "stubbed": stubbed,
    }


def demo_history(history, preset, turn):
    """Synthetic examples and completed exchanges for the budget simulator."""
    examples = [
        {"role": "user", "content": "晚安啦", "_no_save": True},
        {"role": "assistant", "content": "好梦，明天见。", "_no_save": True},
    ]
    items = [
        {"type": "text", "text": "周五在哪排练？"},
        {
            "type": "text",
            "text": "<Quoted Message>\n(小林): 试试新排练室\n</Quoted Message>",
        },
        {
            "type": "text",
            "text": "<system_reminder>User ID: 123, Nickname: 小雨\nCurrent datetime: 2026-05-21 17:00 (CST), Weekday: Thursday</system_reminder>",
        },
    ]
    past = [{"role": "user", "content": items}]
    value = "周五晚七点在蓝莓琴房排练。" + "排练室的使用说明和交通路线。" * 100
    for i, text in enumerate((value, value, '{"count":0,"results":[]}')):
        call = {"id": str(i), "function": {"name": "demo_calendar", "arguments": "{}"}}
        past.extend(
            [
                {"role": "assistant", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": str(i), "content": text},
            ]
        )
    past.append({"role": "assistant", "content": "周五晚七点，蓝莓琴房。"})
    turn.cid = "preview"
    preset.project(turn, [past[0]], True)
    preset.remember(
        turn,
        past[-1]["content"],
        "确认排练时间地点",
        tool_summary="demo_calendar 查询三次，两次确认周五晚七点在蓝莓琴房排练，一次未返回记录。",
    )
    latest = history[-1].copy()
    if isinstance(latest["content"], str):
        latest["content"] = [{"type": "text", "text": latest["content"]}]
    if len(latest["content"]) == 1:
        latest["content"].append(
            {
                "type": "text",
                "_no_save": True,
                "text": "<RAG-Faiss-Memory>\n记忆 #1 · 小林喜欢鼓。\n记忆 #2 · 小雨负责吉他，小林负责鼓。\n</RAG-Faiss-Memory>",
            }
        )
    return examples + past + history[:-1] + [latest]


class Panel:
    def __init__(self, plugin):
        self.plugin = plugin
        self.closed = False
        self.targets = Targets()

    def register(self):
        for path, handler, method, title in (
            ("settings", self.settings, "GET", "读取酒馆设置"),
            ("dialogue", self.dialogue, "POST", "预览传话筒立绘对话"),
            ("private_sessions", self.private_sessions, "GET", "选择已记录的 QQ 私聊"),
            ("st_sessions", self.st_sessions, "GET", "选择酒馆常驻会话"),
            ("st_preset", self.st_preset, "GET", "查看酒馆当前预设条目"),
            ("proactive", self.proactive, "GET", "查看私聊主动消息任务"),
            ("control", self.control, "POST", "管理私聊主动消息任务"),
            ("traces", self.traces, "GET", "查看脱敏的上下文统计"),
            ("detail", self.detail, "POST", "查看单次模型请求和输出"),
            ("chat", self.chat, "POST", "按对话读取透视记录"),
            ("events", self.events, "GET", "订阅透视更新通知"),
            ("picture", self.picture, "POST", "查看本会话的图片预览"),
            ("save", self.save, "POST", "保存酒馆设置"),
            ("preview", self.simulate, "POST", "模拟上下文与清洗"),
        ):
            self.plugin.context.register_web_api(
                f"/astrbot_plugin_tavern/{path}", handler, [method], title
            )

    def snapshot(self):
        values = {k: self.plugin.config.get(k, v) for k, v in DEFAULTS.items()}
        values["active_chats"] = chat_list(values["active_chats"])
        values.update(normalize_switches(values))
        return {
            "values": values,
            "defaults": DEFAULTS,
            "revision": digest(values, SLOTS, FIXED_SLOTS, INJECTIONS, "guide-sections-v2"),
            "injections": INJECTIONS,
            "slots": SLOTS,
            "fixed_slots": FIXED_SLOTS,
            "order_steps": ORDER_STEPS,
        }

    async def traces(self):
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        return json_response(
            {
                "requests": [
                    {
                        **item,
                        "available": bool(
                            item.get("detail_id")
                            and self.plugin.config.get("inspect_body")
                        ),
                    }
                    for item in self.plugin.bridge.traces
                ]
            },
            headers={"Cache-Control": "no-store"},
        )

    async def detail(self):
        data = await request.json(default={})
        key = data.get("id") if isinstance(data, dict) else None
        room = data.get("room") if isinstance(data, dict) else None
        if (
            self.closed
            or not self.plugin.config.get("inspect_body")
            or not isinstance(key, str)
            or (room is not None and not isinstance(room, str))
        ):
            return error_response("未开启请求详情或插件已重载。", status_code=200)
        detail = await asyncio.to_thread(self.plugin.bridge.inspector.detail, key, room)
        if self.closed or not self.plugin.config.get("inspect_body"):
            return error_response("已暂停记录。", status_code=200)
        if detail is None:
            return error_response("找不到这条请求记录。", status_code=200)
        if data.get("url_targets_only") is True:
            trace = next(t for t in detail["timeline"] if t["detail_id"] == key)
            targets = await self.targets.resolve(
                trace["output"].get("calls", []),
                self.plugin.config.get("url_context_proxy_port", 0),
            )
            if self.closed or not self.plugin.config.get("inspect_body"):
                return error_response("已暂停记录。", status_code=200)
            return json_response(
                {k: clean(v) for k, v in targets.items()},
                headers={"Cache-Control": "no-store"},
            )
        return json_response(detail, headers={"Cache-Control": "no-store"})

    async def picture(self):
        data = await request.json(default={})
        if (
            self.closed
            or not self.plugin.config.get("inspect_body")
            or not isinstance(data, dict)
            or not isinstance(data.get("room"), str)
            or not isinstance(data.get("id"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", data["id"])
        ):
            return error_response("图片不可用。", status_code=200)
        raw = await asyncio.to_thread(
            self.plugin.bridge.inspector.store.picture,
            data["room"],
            data["id"],
            data.get("full") is True,
        )
        if not raw or self.closed or not self.plugin.config.get("inspect_body"):
            return error_response("图片不可用。", status_code=200)
        return json_response(
            {"jpeg": base64.b64encode(raw).decode("ascii")},
            headers={"Cache-Control": "no-store"},
        )

    async def events(self):
        """Authenticated view notifications. All content stays in scoped APIs."""

        async def changes():
            with self.plugin.bridge.inspector.store.listen() as pending:
                # Register before the initial snapshot to avoid losing an update.
                yield "data: ready\n\n"
                while not self.closed:
                    try:
                        await asyncio.wait_for(pending.wait(), timeout=20)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if self.closed:
                        break
                    # A single reply can update its text, images and summary.
                    await asyncio.sleep(0.06)
                    pending.clear()
                    if not self.closed:
                        yield "data: changed\n\n"

        return stream_response(
            changes(),
            headers={
                "Cache-Control": "no-store, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    async def chat(self):
        data = await request.json(default={})
        if self.closed:
            return error_response("插件已重载，请刷新。", status_code=200)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("room", ""), str)
            or not isinstance(data.get("focus", ""), str)
            or (
                data.get("focus")
                and (
                    not re.fullmatch("[0-9a-f]{32}", data["focus"])
                    or not data.get("room")
                    or data.get("before")
                    or data.get("since")
                )
            )
            or any(
                type(data.get(k, 0)) is not int or not 0 <= data.get(k, 0) < 2**63
                for k in ("before", "since")
            )
        ):
            return error_response("分页参数无效。", status_code=200)
        bridge = self.plugin.bridge
        if not self.plugin.config.get("inspect_body"):
            return json_response(
                {"disabled": True, "turns": []}, headers={"Cache-Control": "no-store"}
            )
        store = bridge.inspector.store
        rooms = {r["id"]: r for r in await asyncio.to_thread(store.rooms)}
        live = []
        for t in list(bridge.active.values()):
            if (
                not t.config.get("inspect_body")
                or t.cleared
                or not (t.user or t.capture)
            ):
                continue
            key, name = chat_identity(t)
            info = rooms.setdefault(key, dict(id=key, name=name, turns=0))
            info["active"] = True
            live.append((key, t))
        choices = sorted(rooms.values(), key=lambda r: not r.get("active"))
        room = data.get("room") or (choices[0]["id"] if choices else "")
        result = await asyncio.to_thread(
            store.feed,
            data.get("before", 0),
            data.get("since", 0),
            room=room,
            focus=data.get("focus", ""),
        )
        if self.closed or not self.plugin.config.get("inspect_body"):
            return json_response(
                {"disabled": True, "turns": []}, headers={"Cache-Control": "no-store"}
            )
        result["rooms"] = choices
        result["active"] = [
            {
                "turn_id": t.turn_id,
                "proactive": bool(t.sender.get("recipient_id")),
                **t.timing,
                "at": user_time(t.timing),
                "scope": t.scope[:8],
                "step": len(t.steps) + 1,
                "live_say": clean(
                    [dict(r) for r in t.batch.rows if r["step"] > len(t.steps)]
                )
                if t.batch
                else [],
                "question": clean(t.user) if t.user != "<attachment>" else "",
                "sender": clean(t.sender.get("name", "")),
                "sender_id": t.sender.get("id", ""),
                **(
                    clean(live_inputs(t)[0])
                    if len(t.inputs) > 1
                    else describe((t.capture or {}).get("body") or {})
                ),
                "followups": clean(
                    [dict(v, step=len(t.steps) + 1) for v in live_inputs(t)[1:]]
                ),
            }
            for key, t in live
            if key == room and not t.cleared
        ]
        return json_response(result, headers={"Cache-Control": "no-store"})

    async def settings(self):
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        return json_response(self.snapshot(), headers={"Cache-Control": "no-store"})

    async def private_sessions(self):
        return await self.list_sessions(groups=False)

    async def st_sessions(self):
        return await self.list_sessions(groups=True)

    async def st_preset(self):
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        try:
            preset = await read_preset(self.plugin.config)
        except AssemblyError as exc:
            return error_response(str(exc), status_code=200)
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        return json_response(preset, headers={"Cache-Control": "no-store"})

    async def list_sessions(self, groups):
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        try:
            items = await session_choices(self.plugin.context, groups)
        except Exception as exc:  # noqa: BLE001 - never expose database errors in the panel
            logger.warning("读取酒馆会话列表失败 (%s)", type(exc).__name__)
            return error_response("读取会话列表失败，请刷新重试。", status_code=200)
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        return json_response({"sessions": items}, headers={"Cache-Control": "no-store"})

    async def dialogue(self):
        data = await request.json(default={})
        if self.closed or not isinstance(data, dict):
            return error_response("请刷新后重试。", status_code=200)
        text, emotion = data.get("text"), data.get("emotion")
        if not isinstance(text, str) or not text.strip() or len(text) > 800:
            return error_response("请输入 1 至 800 个字。", status_code=200)
        if emotion not in (None, *MOODS):
            return error_response("请选择已有表情。", status_code=200)
        try:
            image = await self.plugin.dialogue.card(text, emotion)
        except Exception as exc:  # noqa: BLE001 - never expose server asset paths
            logger.warning("传话筒预览失败 (%s)", type(exc).__name__)
            return error_response("请检查服务器上的中文字体和立绘文件。", status_code=200)
        return json_response({"image": image}, headers={"Cache-Control": "no-store"})

    async def proactive(self):
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        inspect = bool(self.plugin.config.get("inspect_body"))
        contacts = await asyncio.to_thread(
            self.plugin.bridge.inspector.store.contacts, inspect
        )
        if self.closed:
            return error_response("插件已重载，请刷新页面。", status_code=200)
        if inspect and not self.plugin.config.get("inspect_body"):
            contacts = []
        return json_response(
            {"tasks": self.plugin.proactive.status(), "contacts": contacts},
            headers={"Cache-Control": "no-store"},
        )

    async def control(self):
        data = await request.json(default={})
        if (
            self.closed
            or not isinstance(data, dict)
            or data.get("revision") != self.snapshot()["revision"]
        ):
            return error_response("配置有变化，请重新载入。", status_code=200)
        try:
            action = data.get("action")
            plan_id = data.get("plan_id")
            if action == "send" and not isinstance(plan_id, str):
                raise ValueError("请刷新后重新确认要联系的私聊。")
            await self.plugin.proactive.control(
                data.get("origin"), action, plan_id=plan_id
            )
        except ValueError as exc:
            return error_response(str(exc), status_code=200)
        return await self.proactive()

    async def simulate(self):
        data = await request.json(default={})
        try:
            if self.closed or not isinstance(data, dict):
                raise ValueError("无法预览，请刷新页面。")
            turn, messages = preview_input(data)
            if turn.use_st:
                messages = await self.plugin.bridge.sillytavern.assemble(turn, messages)
            return json_response(
                preview_result(data, turn, messages),
                headers={"Cache-Control": "no-store"},
            )
        except ValueError as exc:
            return error_response(str(exc), status_code=200)

    async def save(self):
        data = await request.json(default={})
        try:
            if (
                self.closed
                or not isinstance(data, dict)
                or data.get("revision") != self.snapshot()["revision"]
            ):
                raise ValueError("配置已在其他页面更新，请重新载入后再编辑。")
            values = validate(data.get("values"))
        except ValueError as exc:
            return error_response(str(exc), status_code=200)
        config = self.plugin.config
        before = dict(config)
        try:
            # One short synchronous commit avoids serving an uncommitted draft.
            config.update(values)
            config.save_config()
        except Exception as exc:
            config.clear()
            config.update(before)
            logger.warning("酒馆配置保存失败 (%s)", type(exc).__name__)
            return error_response(
                "写入失败，已保留上次设置，请稍后再试。", status_code=200
            )
        page_fields = (
            "st_keep_chats", "st_port", "st_character", "st_extensions",
            "prompt_backend", "mode", "routes"
        )
        if (values["st_keep_chats"] or before.get("st_keep_chats")) and any(
            before.get(k, DEFAULTS[k]) != values[k] for k in page_fields
        ):
            pool = self.plugin.bridge.sillytavern.pool
            pool.targets = keep_chats(values["st_keep_chats"])
            self.plugin.preload()
        if getattr(self.plugin, "proactive", None):
            await self.plugin.proactive.configure()
            if any(before.get(k) != values[k] for k in ("mode", "routes")):
                await self.plugin.proactive.mode_changed()
        if before.get("inspect_body") and not values["inspect_body"]:
            for turn in self.plugin.bridge.active.values():
                turn.config["inspect_body"] = False
            self.plugin.bridge.inspector.pause()
        elif not before.get("inspect_body") and values["inspect_body"]:
            self.plugin.bridge.inspector.store.notify()
        return json_response(self.snapshot(), headers={"Cache-Control": "no-store"})
