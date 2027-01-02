"""Configuration and isolated previews for the authenticated AstrBot view."""

import asyncio
import base64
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
    active_guide(values["guide_entries"], validate_all=True)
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
    extras = {}
    tools = []
    text, summary = visible(output, extras=extras, tool_notes=tools)
    if turn.structured:
        text = strip_final_period(text)
    replay = {"text": text, **history_extras(config, summary, extras)}
    if tools and body.get("demo") is True:
        replay["tool_summary"] = "\n".join(dict.fromkeys(tools))
    return {
        "messages": clean(messages),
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
            "revision": digest(values, SLOTS, INJECTIONS, "guide-sections-v1"),
            "injections": INJECTIONS,
            "slots": SLOTS,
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
