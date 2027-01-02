"""Cat-guided conversation for AstrBot."""

import asyncio
import json
from collections import OrderedDict
from contextlib import suppress
from contextvars import Context as TaskContext
from time import time

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .bridge import Bridge
from .chapters import Chapters
from .dialogue import BOUND, Dialogue, RestoreQuotes, listed
from .streaming import Delivery
from .gallery import deliveries
from .context_policy import examples_from
from .panel import Panel
from .proactive import KEY, ListedPrivate, Proactive, chat_list
from .trace_store import WAKE_SENDER
from .pictures import SESSION
from .ledger import Ledger
from .message_time import event_timing, message_clock
from .guides import active_guide
from .followups import observe
from .qq_context import GROUP_FIELDS, group_rows, provenance
from .preset import Turn, digest, entries, normalize_switches, route, session_mode
from .sillytavern import CHAT, connection, keep_chats

TURN = "astrbot_plugin_tavern:turn"
ECHOES = "astrbot_plugin_tavern:delivered"
SENT = "astrbot_plugin_tavern:sent"
MEDIA_NOTES = "astrbot_plugin_native_media:tool_summary_v1"


def session(event):
    return "mode_" + digest(str(event.get_self_id()), event.unified_msg_origin)


async def selected_provider(context, event):
    selected = event.get_extra("selected_provider")
    if selected:
        return context.get_provider_by_id(selected)
    return await context.get_using_provider_async(event.unified_msg_origin)


def fallback_providers(context, host):
    """Bind only the candidates AstrBot configured for this conversation."""
    model = host
    for key in ("agent", "config", "model"):
        model = model.get(key)
        if not isinstance(model, dict):
            return
    ids = model.get("fallback_provider_ids", [])
    if isinstance(ids, list):
        for key in ids:
            if not isinstance(key, str) or not key:
                continue
            try:
                provider = context.get_provider_by_id(key)
            except Exception as exc:
                logger.warning("酒馆未找到备用供应商 (%s)", type(exc).__name__)
                continue
            if provider is not None:
                yield provider


class Tavern(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context, config)
        self.config = config or {}
        self.bridge = Bridge(
            StarTools.get_data_dir("astrbot_plugin_tavern") / "inspection.sqlite3"
        )
        try:
            self.bridge.sillytavern.pool.targets = keep_chats(
                self.config.get("st_keep_chats", [])
            )
        except ValueError as exc:
            logger.warning("酒馆页面常驻已暂停，%s", exc)
        self.preloader = None
        self.stats = OrderedDict()
        self.panel = Panel(self)
        self.dialogue = Dialogue(self, StarTools.get_data_dir("astrbot_plugin_tavern"))
        self.proactive = Proactive(self)
        self.ledger = Ledger(
            StarTools.get_data_dir("astrbot_plugin_tavern") / "notes.sqlite3"
        )
        self.lock = asyncio.Lock()
        self.chapters = Chapters(self)

    async def initialize(self):
        changes = normalize_switches(self.config)
        if isinstance(self.config.get("active_chats"), str):
            changes["active_chats"] = chat_list(self.config["active_chats"])
        if changes:
            self.config.update(changes)
            if hasattr(self.config, "save_config"):
                try:
                    self.config.save_config()
                except OSError as exc:
                    logger.warning(
                        "酒馆配置迁移仅在本次加载生效 (%s)", type(exc).__name__
                    )
        self.panel.register()
        if getattr(self, "chapters", None):
            await self.chapters.start()
        if getattr(self, "dialogue", None):
            await self.dialogue.start()
        if getattr(self, "proactive", None):
            await self.proactive.start()
        if self.config.get("st_keep_chats"):
            self.preload()
        try:
            entries(self.config.get("entries", ""))
        except ValueError as exc:
            logger.warning("安安酒馆已暂停话题注入，%s", exc)
        logger.info(
            "安安酒馆就绪，%s全局%s",
            self.config.get("prompt_backend", "猫神引导"),
            self.config.get("mode", "关闭"),
        )

    async def current(self, event):
        saved = await self.get_kv_data(session(event), None)
        backend = self.config.get("prompt_backend", "猫神引导")
        override = session_mode(saved)
        if override:
            return override, "会话指定", saved if saved == "SillyTavern" else backend
        mode = route(self.config, event.get_group_id(), event.get_sender_id())
        return mode, "跟随后台", backend

    def preload(self):
        """Schedule read-only startup for existing conversations without blocking saves."""
        if self.panel.closed:
            return
        self.warm_pending = True
        if not self.preloader or self.preloader.done():
            self.preloader = asyncio.create_task(
                self.warm_pages(), context=TaskContext()
            )

    async def warm_pages(self):
        pool = self.bridge.sillytavern.pool
        while self.warm_pending:
            self.warm_pending = False
            accounts = {}
            for chat in sorted(pool.targets):
                if self.warm_pending or self.panel.closed:
                    break
                try:
                    platform, kind, target = chat.split(":")
                    if platform not in accounts:
                        accounts[platform] = await self.proactive.account(chat)
                    bot = accounts[platform]
                    if not bot or not bot.isdigit():
                        continue
                    key = "mode_" + digest(bot, chat)
                    saved = await self.get_kv_data(key, None)
                    group = target.split("_")[-1] if kind == "GroupMessage" else ""
                    mode = session_mode(saved) or route(self.config, group, target)
                    if mode != "开启" or (
                        saved != "SillyTavern"
                        and self.config.get("prompt_backend") != "SillyTavern"
                    ):
                        pool.unpin(chat)
                        continue
                    manager = self.context.conversation_manager
                    cid = await manager.get_curr_conversation_id(chat)
                    if not cid or self.warm_pending or chat not in pool.targets:
                        continue
                    async with asyncio.timeout(25):
                        await pool.run(
                            ("chat", digest(key, cid)),
                            *connection(self.config),
                            None,
                            chat=chat,
                            extensions=self.config.get("st_extensions", False),
                        )
                except Exception as exc:
                    logger.warning(
                        "常驻页面预加载失败，下次使用时重试 (%s)", type(exc).__name__
                    )
            if not self.warm_pending:
                logger.info("酒馆页面常驻 %d/%d", len(pool.pinned()), len(pool.targets))

    def set_residency(self, origin, keep):
        previous = self.config.get("st_keep_chats", [])
        keep_chats(previous)
        updated = [item for item in previous if item != origin]
        if keep:
            updated.append(origin)
        targets = keep_chats(updated)
        if set(previous) != targets:
            self.config["st_keep_chats"] = updated
            try:
                self.config.save_config()
            except Exception:
                self.config["st_keep_chats"] = previous
                raise ValueError("未能保存常驻名单，已保留原设置。") from None
        self.bridge.sillytavern.pool.targets = targets

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("酒馆")
    async def choose(self, event: AstrMessageEvent, option: str = "状态"):
        """管理酒馆，可填 ST、常驻、取消常驻、开启、关闭、跟随、状态、重建账本、清除归档。"""
        key = session(event)
        option = option.strip()
        if option in ("清除归档", "重建账本"):
            conv = self.context.conversation_manager
            cid = await conv.get_curr_conversation_id(event.unified_msg_origin)
            if not cid:
                yield event.plain_result("当前没有可操作的会话。")
                return
            scope = digest(key, cid)
            if option == "重建账本":
                async with self.lock:
                    if any(t.scope == scope for t in self.bridge.active.values()):
                        notice = "本轮仍在生成，请在回复结束后重建。"
                    else:
                        await asyncio.to_thread(self.ledger.rebuild, scope)
                        self.bridge.preset.rebuild(scope)
                        notice = (
                            "下轮将按现有历史重建账本。原消息、摘要和透视记录保留。"
                        )
                yield event.plain_result(notice)
                return
            async with self.lock:
                pending = self.chapters.cancel(scope)
                await asyncio.to_thread(self.ledger.clear, scope, pending)
                self.bridge.preset.rebuild(scope)
                for active in list(self.bridge.active.values()):
                    if active.scope == scope:
                        active.cleared = True
                        active.records.clear()
                        active.chapters.clear()
                        active.gaps.clear()
                notes = self.bridge.preset.notes
                for k in list(notes):
                    if notes[k]["scope"] == scope:
                        notes.pop(k, None)
                self.stats.pop(key, None)
                self.bridge.inspector.store.notify()
            yield event.plain_result("已清除当前会话的酒馆摘要和快照，原聊天记录保留。")
            return
        origin = event.unified_msg_origin
        if option in ("常驻", "取消常驻"):
            if event.get_platform_name() not in (
                "aiocqhttp",
                "onebot",
            ) or not CHAT.fullmatch(origin):
                yield event.plain_result("只支持为 QQ 群聊或私聊设置常驻。")
                return
            try:
                self.set_residency(origin, option == "常驻")
            except ValueError as exc:
                yield event.plain_result(str(exc))
                return
        elif option == "跟随":
            await self.delete_kv_data(key)
        elif option.lower() in ("st", "sillytavern"):
            await self.put_kv_data(key, "SillyTavern")
        elif option in ("开启", "关闭"):
            await self.put_kv_data(key, option)
        elif option not in ("", "状态"):
            yield event.plain_result(
                "用法 /酒馆 ST、常驻、取消常驻、开启、关闭、跟随、状态、重建账本、清除归档"
            )
            return
        mode, source, backend = await self.current(event)
        if mode == "关闭" and event.unified_msg_origin in ListedPrivate.targets:
            await self.proactive.mode_changed(event.unified_msg_origin)
        status = f"{backend} · 已{mode}（{source}）"
        active = mode == "开启" and backend == "SillyTavern"
        if origin in self.config.get("st_keep_chats", []):
            if active:
                if option not in ("", "状态"):
                    self.preload()
                pool = self.bridge.sillytavern.pool
                ready = any(
                    pool.owners[k] == origin and k in pool.idle for k in pool.pinned()
                )
                status += " · 页面已常驻" if ready else " · 已设常驻"
            else:
                self.bridge.sillytavern.pool.unpin(origin)
                status += "\n已在常驻名单中，发送 /酒馆 ST 启用后生效。"
        if option in ("", "状态"):
            status += "\n" + self.stats.get(key, "暂未记录本次加载后的请求。")
            status += "\n/酒馆 开启、关闭或跟随后台设置。/酒馆 重建账本 可刷新当前会话的历史快照。"
        elif option == "常驻":
            if active:
                status += "\n有当前对话时自动预加载，空闲时也不会回收。"
        elif option == "取消常驻":
            status += "\n已恢复普通页面回收规则，组装方式不变。"
        else:
            self.stats.pop(key, None)
            status += "\n从下一条消息生效，原聊天记录保留。"
        yield event.plain_result(status)

    def record(self, key, info):
        self.stats[key] = info
        self.stats.move_to_end(key)
        if len(self.stats) > 256:
            self.stats.popitem(last=False)

    @filter.on_platform_loaded()
    async def dialogue_platforms(self):
        self.dialogue.bind_platforms()
        if self.config.get("st_keep_chats"):
            self.preload()

    @filter.custom_filter(RestoreQuotes, False, priority=1000000)
    async def dialogue_quotes(self, event: AstrMessageEvent):
        """The passive filter restores known quotations without activating a handler."""

    @filter.custom_filter(ListedPrivate, priority=999)
    async def private_message(self, event: AstrMessageEvent):
        """Cancel an outstanding follow-up on a real private message."""
        await self.proactive.incoming(event)

    @filter.on_waiting_llm_request(priority=10000)
    async def wake(self, event: AstrMessageEvent):
        await self.proactive.admit(event)

    @filter.on_waiting_llm_request(priority=-200)
    async def presentation(self, event: AstrMessageEvent):
        # Only the provider should stream. The QQ adapter otherwise re-splits
        # punctuation and sends our already delivered messages a second time.
        if event.get_platform_name() not in (
            "aiocqhttp",
            "onebot",
        ) or not (self.config.get("structured", True) or listed(event, self.config)):
            return
        if (await self.current(event))[0] == "关闭":
            return
        provider = await selected_provider(self.context, event)
        if (
            getattr(provider, "provider_config", {}).get("type")
            == "googlegenai_chat_completion"
        ):
            event.set_extra("enable_streaming", False)

    @filter.on_decorating_result(priority=10000)
    async def delivered(self, event: AstrMessageEvent):
        from astrbot.api.message_components import Plain

        echoes = event.get_extra(ECHOES)
        result = event.get_result()
        if result and result.is_llm_result() and event.get_extra(BOUND):
            result.use_t2i_ = False
        if not echoes or not result or not result.is_llm_result() or not result.chain:
            return
        if all(isinstance(c, Plain) for c in result.chain):
            body = "".join(c.text for c in result.chain)
            if body == "".join(echoes):
                echoes.clear()
                event.clear_result()
            elif body in echoes:
                echoes.remove(body)
                event.clear_result()

    @filter.on_llm_request(priority=-200)
    async def prepare(self, event: AstrMessageEvent, req: ProviderRequest):
        if event.get_platform_name() not in ("aiocqhttp", "onebot"):
            return
        meta = event.get_extra("agent_metadata")
        proactive = isinstance(meta, dict) and KEY in meta
        timing = event_timing(event.message_obj, int(time()))
        mode, _, backend = await self.current(event)
        if mode == "关闭" or backend != "SillyTavern":
            if event.unified_msg_origin in self.config.get("st_keep_chats", []):
                self.bridge.sillytavern.pool.unpin(event.unified_msg_origin)
        if mode == "关闭":
            if proactive:
                event.stop_event()
            return
        provider = await selected_provider(self.context, event)
        key = session(event)
        cid = getattr(req.conversation, "cid", None)
        config = dict(self.config, prompt_backend=backend)
        if proactive:
            if not self.proactive.prepare(event, cid, config, req):
                event.stop_event()
                return
        elif event.get_extra(KEY) and event.unified_msg_origin in ListedPrivate.targets:
            await self.proactive.offer(event, req, cid)
        for key_name, (title, _) in GROUP_FIELDS.items():
            try:
                list(group_rows(key_name, config.get(key_name, "")))
            except ValueError as exc:
                logger.warning("本轮暂停%s注入，%s", title, exc)
                config[key_name] = ""
        try:
            entries(config.get("entries", ""))
        except ValueError:
            config["entries"] = ""
        try:
            active_guide(config.get("guide_entries", "{}"))
        except ValueError as exc:
            logger.warning("猫神引导配置无效，本轮跳过自定义词条。%s", exc)
            config["guide_entries"] = "{}"
        sender = {
            "name": event.get_sender_name(),
            "id": str(event.get_sender_id()),
            "chat": "群聊" if event.get_group_id() else "私聊",
        }
        if proactive:
            sender = {
                "name": WAKE_SENDER,
                "id": "",
                "chat": "私聊",
                "recipient_id": event.get_sender_id(),
            }
        host = self.context.get_config(event.unified_msg_origin)
        qq = provenance(event.get_messages(), sender["id"])
        if host.get("provider_settings", {}).get("datetime_system_prompt", True):
            clock = message_clock(timing, host.get("timezone"))
            if clock:
                qq["time"] = clock
        turn = Turn(
            config,
            digest(key, cid),
            sender,
            req.extra_user_content_parts,
            cid,
            provider,
            request=req,
            bot_id=str(event.get_self_id() or ""),
            st_origin=event.unified_msg_origin,
            group_id=str(event.get_group_id() or ""),
            group_name=getattr(
                getattr(event.message_obj, "group", None), "group_name", ""
            )
            or "",
            qq=qq,
            timing=timing,
            examples=examples_from(req.contexts),
            artroom=event.get_extra(SESSION),
        )
        if proactive:
            turn.turn_id = self.proactive.active[event.unified_msg_origin]["turn_id"]
        original = getattr(req.conversation, "history", None)
        if isinstance(original, str) and original:
            try:
                data = json.loads(original)
                if isinstance(data, list):
                    turn.original = data[-256:]
            except (ValueError, RecursionError):
                pass
        if not self.bridge.start(turn, fallback_providers(self.context, host)):
            if proactive:
                event.stop_event()
                return
            self.record(key, "当前供应商不适用，已沿用原请求。")
            return
        if proactive:
            self.proactive.active[event.unified_msg_origin]["ready"] = True
        if config.get("dialogue_chats"):
            turn.expressions = self.dialogue.enable(event)
        if (
            turn.strict
            and not host.get("content_safety", {}).get("also_use_in_response")
            and getattr(event, "source", None) not in ("cron", "background_task")
            and event.get_extra("action_type") != "live"
            and callable(getattr(event, "send", None))
        ):

            def notify():
                if turn.config.get("inspect_body") and not turn.cleared:
                    self.bridge.inspector.store.notify()

            turn.delivery = Delivery(
                event, key, notify, config.get("say_interval_ms", 500)
            )
            event.set_extra(ECHOES, turn.echoes)
        notes = event.get_extra(MEDIA_NOTES)
        if turn.strict and getattr(notes, "claimed", None) is False:
            notes.claimed = True
            turn.media_notes = notes
            turn.playback = getattr(notes, "playback", None)
        if cid and config.get("ledger", True):
            try:
                async with self.lock:
                    turn.records, turn.chapters = await asyncio.to_thread(
                        self.ledger.load, turn.scope
                    )
                    turn.skipped = await asyncio.to_thread(
                        self.ledger.skips, turn.scope
                    )
            except Exception as exc:
                logger.warning(
                    "酒馆摘要读取失败，沿用可见历史 (%s)", type(exc).__name__
                )
        event.set_extra(TURN, turn)

    @filter.on_agent_begin()
    async def begin(self, event: AstrMessageEvent, run_context):
        turn = event.get_extra(TURN)
        if turn:
            observe(
                turn,
                event,
                run_context,
                self.context.get_config(event.unified_msg_origin),
            )
            if turn.config.get("inspect_body") and not turn.detach_send:
                self.observe_sends(event, turn)

    def observe_sends(self, event, turn):
        """Direct tool sends bypass the host's after_message_sent hook."""
        original = getattr(event, "send", None)
        if not callable(original) or not hasattr(event, "__dict__"):
            return
        existed = "send" in vars(event)

        async def observed(message, *args, **kwargs):
            result = await original(message, *args, **kwargs)
            if turn.steps and not turn.cleared and turn.config.get("inspect_body"):
                await self.sent(turn.steps[-1], chain=getattr(message, "chain", ()))
            return result

        def detach():
            if event.send is observed:
                if existed:
                    event.send = original
                else:
                    del event.send
            turn.detach_send = None

        try:
            event.send = observed
        except (AttributeError, TypeError):
            return
        turn.detach_send = detach

    async def sent(self, step, *, assets=(), chain=()):
        from astrbot.api.message_components import Image

        if not self.config.get("inspect_body") or self.panel.closed:
            return
        try:
            if assets or any(isinstance(c, Image) for c in chain or ()):
                await asyncio.to_thread(
                    deliveries,
                    self.bridge.inspector.store,
                    step.get("detail_id"),
                    int(time()),
                    assets=assets,
                    chain=chain,
                )
        except Exception as exc:
            logger.warning("透视回图未能保存 (%s)", type(exc).__name__)

    @filter.after_message_sent()
    async def after_send(self, event: AstrMessageEvent):
        step = event.get_extra(SENT)
        if step:
            await self.sent(step, chain=getattr(event.get_result(), "chain", ()))

    @filter.on_llm_tool_respond()
    async def tool_response(
        self, event: AstrMessageEvent, tool, tool_args, tool_result
    ):
        turn = event.get_extra(TURN)
        if turn and turn.steps and not turn.cleared and turn.config.get("inspect_body"):
            self.bridge.inspector.tool_result(
                turn.steps[-1], tool.name, tool_args, tool_result
            )

    @filter.on_agent_done()
    async def finish(self, event: AstrMessageEvent, run_context, llm_response):
        turn = event.get_extra(TURN)
        if turn:
            event.set_extra(TURN, None)
            last = turn.steps[-1] if turn.steps else {}
            if (
                last.get("detail_id")
                and turn.config.get("inspect_body")
                and not turn.cleared
            ):
                event.set_extra(SENT, last)
                if turn.artroom and turn.artroom.delivered:
                    # Command images can precede the very first model request.
                    assets = turn.artroom.delivered.get("ids", ())
                    await self.sent(
                        turn.steps[0]
                        if turn.artroom.delivered.get("command")
                        else last,
                        assets=assets,
                    )
            flow = getattr(turn, "reply_flow", None)
            if flow is not None:
                if llm_response is None or llm_response.role == "err":
                    if not getattr(flow, "interrupted", False):
                        flow.mark_interrupted()
                elif hasattr(flow, "sync_delivery_flags"):
                    flow.sync_delivery_flags()
                if last:
                    res = flow.result()
                    last["has_closing_pair"] = res.has_closing_pair
                    last["delivery_status"] = dict(res.status_counts)
                else:
                    res = flow.result()
                if (
                    (res.interrupted or res.delivery_failed)
                    and turn.pending
                    and len(turn.pending) > 1
                    and isinstance(turn.pending[1], dict)
                ):
                    note = turn.pending[1]
                    note["summary"] = ""
                    extras = note.get("extras")
                    if isinstance(extras, dict):
                        extras.pop("comment", None)
                        extras.pop("options", None)
                        if not extras:
                            note.pop("extras", None)
                    if last:
                        last["summary_chars"] = 0
            if last.get("storage") == "待写入":
                last["storage"] = "未写入"
            if (
                turn.pending
                and turn.config.get("ledger", True)
                and llm_response is not None
                and llm_response.role != "err"
            ):
                try:
                    async with self.lock:
                        if not turn.cleared:
                            await asyncio.to_thread(
                                self.ledger.save, turn.scope, *turn.pending
                            )
                            last["storage"] = "已写入"
                            self.chapters.submit(
                                turn.scope,
                                event.unified_msg_origin,
                                turn.bot_id,
                                turn.gaps,
                            )
                except Exception as exc:
                    last["storage"] = "写入失败"
                    logger.warning("酒馆摘要写入失败 (%s)", type(exc).__name__)
            # The shared notes survive Native Media's independent clip cleanup.
            # Do not depend on ledger or inspection being enabled.
            if turn.media_notes and turn.media_notes.rows:
                success = (
                    not turn.cleared
                    and llm_response is not None
                    and llm_response.role != "err"
                    and last.get("transport") == "结构化回复"
                )
                try:
                    await asyncio.to_thread(
                        turn.media_notes.finish, turn.media_summary, success
                    )
                except Exception as exc:
                    logger.warning("媒体摘要未能保存 (%s)", type(exc).__name__)
            self.bridge.finish(turn)
            s = turn.stats
            if s:
                info = f"最近请求 · 原文 {s['recent']} 轮 · 归档 {s['archived']} 轮 · 注入 {s['active']} 条"
                if s.get("st_error"):
                    info = "最近请求已暂停 · " + s["st_error"]
                elif "st_prompts" in s:
                    info += f" · SillyTavern {s['st_prompts']} 段"
                    info += f" · {'复用页面' if s['st_reused'] else '新建页面'} {s['st_ms']} ms"
                if s["media"]:
                    info += " · 原生媒体"
                if "summary_chars" in last:
                    info += f" · {last['transport']} · 小总结 {last['summary_chars']} 字 · 快照{last['storage']}"
                if llm_response is None or llm_response.role == "err":
                    info += " · 未正常完成"
            else:
                info = "最近请求未进入 Gemini 酒馆组装。"
                logger.warning("安安酒馆未匹配到本轮 Gemini 请求，未生成酒馆记录")
            self.record(session(event), info)

    async def terminate(self):
        self.panel.closed = True
        if self.preloader:
            self.preloader.cancel()
            with suppress(asyncio.CancelledError):
                await self.preloader
        await self.chapters.close()
        self.dialogue.close()
        await self.proactive.close()
        self.bridge.close()
        await self.bridge.sillytavern.close()
        self.stats.clear()
