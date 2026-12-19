"""A pair of independently editable conversational guides for AstrBot."""

from collections import OrderedDict

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star

from .bridge import Bridge
from .panel import Panel
from .preset import MODES, Turn, digest, entries, mode_name, route

TURN = "astrbot_plugin_tavern:turn"


def session(event):
    return "mode_" + digest(str(event.get_self_id()), event.unified_msg_origin)


class Tavern(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context, config)
        self.config = config or {}
        self.bridge = Bridge()
        self.stats = OrderedDict()
        self.panel = Panel(self)

    async def initialize(self):
        self.panel.register()
        try:
            entries(self.config.get("entries", ""))
        except ValueError as exc:
            logger.warning("安安酒馆已暂停话题注入，%s", exc)
        logger.info("安安酒馆就绪，全局方案 %s", self.config.get("mode", "关闭"))

    async def current(self, event):
        override = await self.get_kv_data(session(event), None)
        if override in MODES:
            return override, "会话指定"
        return route(
            self.config, event.get_group_id(), event.get_sender_id()
        ), "跟随后台"

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("酒馆")
    async def choose(self, event: AstrMessageEvent, option: str = "状态"):
        """切换当前聊天的引导方案，可填 A、B、关闭、跟随、状态。"""
        key = session(event)
        option = option.strip()
        if option == "跟随":
            await self.delete_kv_data(key)
        elif name := mode_name(option):
            await self.put_kv_data(key, name)
        elif option not in ("", "状态"):
            yield event.plain_result("用法 /酒馆 A、B、关闭、跟随、状态")
            return
        mode, source = await self.current(event)
        status = f"安安酒馆 · {MODES[mode]}（{source}）"
        if option in ("", "状态"):
            status += "\n" + self.stats.get(key, "暂未记录本次加载后的请求。")
            status += "\n/酒馆 A 或 B 切换，关闭停用，跟随恢复后台设置。"
        else:
            self.stats.pop(key, None)
            status += "\n从下一条消息生效，原聊天记录保留。"
        yield event.plain_result(status)

    def record(self, key, info):
        self.stats[key] = info
        self.stats.move_to_end(key)
        if len(self.stats) > 256:
            self.stats.popitem(last=False)

    @filter.on_llm_request(priority=-200)
    async def prepare(self, event: AstrMessageEvent, req: ProviderRequest):
        if event.get_platform_name() not in ("aiocqhttp", "onebot"):
            return
        mode, _ = await self.current(event)
        if mode == "关闭":
            return
        selected = event.get_extra("selected_provider")
        provider = (
            self.context.get_provider_by_id(selected)
            if selected
            else await self.context.get_using_provider_async(event.unified_msg_origin)
        )
        key = session(event)
        cid = getattr(req.conversation, "cid", None)
        config = dict(self.config)
        try:
            entries(config.get("entries", ""))
        except ValueError:
            config["entries"] = ""
        sender = {
            "name": event.get_sender_name(),
            "id": str(event.get_sender_id()),
            "chat": "群聊" if event.get_group_id() else "私聊",
        }
        turn = Turn(
            config,
            mode,
            digest(key, cid),
            sender,
            req.extra_user_content_parts,
            cid,
            provider,
        )
        if not self.bridge.start(turn):
            self.record(key, "当前供应商不适用，已沿用原请求。")
            return
        event.set_extra(TURN, turn)

    @filter.on_agent_done()
    async def finish(self, event: AstrMessageEvent, run_context, llm_response):
        turn = event.get_extra(TURN)
        if turn:
            self.bridge.finish(turn)
            event.set_extra(TURN, None)
            s = turn.stats
            if s:
                info = f"最近请求 {turn.mode} · 原文 {s['recent']} 轮 · 归档 {s['archived']} 轮 · 注入 {s['active']} 条"
                if s["media"]:
                    info += " · 原生媒体"
                if llm_response is None or llm_response.role == "err":
                    info += " · 未正常完成"
            else:
                info = "最近请求未进入 Gemini 酒馆组装。"
            self.record(session(event), info)

    async def terminate(self):
        self.panel.closed = True
        self.bridge.close()
        self.stats.clear()
