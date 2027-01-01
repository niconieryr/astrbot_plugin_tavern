"""Private QQ follow-ups. Each enabled origin owns at most one durable timer."""

import asyncio
import random
import re
from contextvars import Context
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from secrets import token_hex
from time import time
from zoneinfo import ZoneInfo

from astrbot.api import FunctionTool, ToolSet, logger
from astrbot.api.agents import PlainInput
from astrbot.api.event import filter

from .inspection import clean
from .preset import DEFAULTS, digest, route, session_mode
from .trace_store import WAKE_INPUT

PLUGIN = "astrbot_plugin_tavern"
KEY = PLUGIN + ":proactive"
STORE = "proactive_v1"
ORIGIN = re.compile(r"[^:\s]+:FriendMessage:[1-9][0-9]{0,19}")
PLATFORMS = ("aiocqhttp", "onebot")


def chat_list(value):
    """Upgrade the original newline-separated field to AstrBot's UMO list."""
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    return value


def settings(config, *, strict=True):
    cfg = {k: config.get(k, v) for k, v in DEFAULTS.items() if k.startswith("active_")}
    cfg["active_chats"] = chat_list(cfg["active_chats"])
    for k, v in cfg.items():
        if type(v) is not type(DEFAULTS[k]):
            raise ValueError("主动消息配置类型有误。")
    if not 1 <= cfg["active_min"] <= cfg["active_max"] <= 2880:
        raise ValueError("随机间隔应在 1 到 2880 分钟之间，最短间隔不能超过最长间隔。")
    if not 0 <= cfg["active_limit"] <= 20 or not 1 <= cfg["active_wait"] <= 2880:
        raise ValueError("未回复上限应为 0 到 20，自动开始前等待应为 1 到 2880 分钟。")
    targets = set()
    for i, raw in enumerate(cfg["active_chats"], 1):
        origin = raw.strip() if isinstance(raw, str) else ""
        if not ORIGIN.fullmatch(origin) or origin in targets:
            if strict:
                raise ValueError(f"私聊名单第 {i} 项无效或重复，请重新选择 QQ 私聊。")
            # The host's general UMO picker also offers groups.
            logger.warning("已跳过私聊名单中无效或重复的第 %d 项。", i)
            continue
        targets.add(origin)
    if len("\n".join(targets)) > 32000:
        raise ValueError("私聊名单超过 32000 字，请减少会话数量。")
    hours = set()
    for interval in re.split("[,，、]", cfg["active_quiet"]):
        if not interval.strip():
            continue
        if not re.fullmatch(r"\s*[0-9]{1,2}\s*-\s*[0-9]{1,2}\s*", interval):
            raise ValueError("免打扰时段请用整点，如 23-7,12-14。留空可关闭。")
        start, end = map(int, interval.split("-"))
        if start >= 24 or end > 24 or start == end:
            raise ValueError("免打扰起止时间无效，请使用 0 到 24 的不同整点。")
        hours.update(h % 24 for h in range(start, end if end > start else end + 24))
    return cfg, targets, hours


class ListedPrivate(filter.CustomFilter):
    """Do not activate a message handler for any unlisted chat."""

    targets = frozenset()

    def filter(self, event, cfg):
        return (
            event.unified_msg_origin in self.targets
            and event.get_platform_name() in PLATFORMS
            and event.is_private_chat()
            and not event.get_group_id()
            and not getattr(event, "source", None)
            and event.get_sender_id() != str(event.get_self_id())
            and bool(event.get_messages())
        )


@dataclass
class Plan:
    bot: str = ""
    cid: str = ""
    due: float = 0
    kind: str = ""
    topic: str = ""
    count: int = 0
    paused: bool = False
    note: str = ""

    def __post_init__(self):
        # A confirmation only applies to this live plan, never its replacement.
        # Keep the identifier out of the persisted dataclass fields.
        self.plan_id = token_hex(12)


class Proactive:
    def __init__(self, plugin):
        self.plugin = plugin
        self.ctx = plugin.context
        self.plans = {}
        self.tasks = {}
        self.active = {}
        self.manual = {}
        self.workers = set()
        self.writers = asyncio.Lock()
        self.closed = False
        self.cfg, self.targets, self.hours = settings({})

    async def save(self):
        async with self.writers:
            await self.plugin.put_kv_data(
                STORE, {u: asdict(p) for u, p in self.plans.items()}
            )

    def next_plan(self, plan, note=""):
        if plan.paused or self.limited(plan):
            return Plan(plan.bot, plan.cid, count=plan.count, paused=plan.paused)
        wait = random.randint(self.cfg["active_min"] * 60, self.cfg["active_max"] * 60)
        return Plan(
            plan.bot, plan.cid, time() + wait, "随机", count=plan.count, note=note
        )

    def limited(self, plan):
        limit = self.cfg["active_limit"]
        return bool(limit and plan.count >= limit)

    def replace(self, origin, plan, *, manual=False):
        # Change ownership before yielding. An old runner can never re-arm itself.
        previous = self.tasks.pop(origin, None)
        if previous and previous is not asyncio.current_task():
            previous.cancel()
        state = self.active.pop(origin, {})
        if plan is None:
            self.plans.pop(origin, None)
            self.manual.pop(origin, None)
            return
        if manual:
            self.manual[origin] = {"at": time(), "result": "生成中"}
        elif self.manual.get(origin, {}).get("result") == "生成中":
            self.manual[origin]["result"] = (
                "已发出部分消息，后续已中止" if state.get("sent") else "已中止"
            )
        self.plans[origin] = plan
        if (manual or plan.due) and not self.closed:
            # Never inherit an administrator's event/permissions into a timer.
            task = asyncio.create_task(
                self.work(origin, plan, manual=manual), context=Context()
            )
            self.tasks[origin] = task
            self.workers.add(task)
            task.add_done_callback(self.workers.discard)

    async def start(self):
        try:
            saved = await self.plugin.get_kv_data(STORE, {})
            await self.configure(saved or {})
        except Exception as exc:  # noqa: BLE001 - isolate storage failures on startup
            logger.warning("主动消息启动失败，暂停调度 (%s)", type(exc).__name__)
            await self.close()

    async def configure(self, saved=None):
        config, targets, hours = settings(self.plugin.config, strict=False)
        # Native settings can include other platforms. Adapters may still be
        # starting, so use configured types and recheck the live account at send.
        if targets:
            excluded = {
                p.get("id")
                for p in self.ctx.get_config().get("platform", [])
                if p.get("type") not in PLATFORMS
            }
            targets = {u for u in targets if u.partition(":")[0] not in excluded}
        config["active_chats"] = sorted(targets)
        if self.closed:
            if self.plugin.panel.closed:
                return
            self.closed = False
            self.plans.clear()
            saved = {}
        if saved is None and config == self.cfg:
            return
        old = self.cfg
        self.cfg, self.targets, self.hours = config, targets, hours
        ListedPrivate.targets = targets
        for origin in self.plans.keys() - targets:
            self.replace(origin, None)
        for origin in targets:
            if saved is None:
                p = self.plans.get(origin, Plan())
            else:
                p = Plan(**saved.get(origin, {}))
            if p.paused or self.limited(p):
                p = self.next_plan(p)
            elif p.kind in ("生成中", "手动"):
                if saved is None:
                    continue
                p = self.next_plan(p, "上次任务已中断，重新计时")
            elif p.due and p.due <= time() - 60:
                p = Plan(p.bot, p.cid, count=p.count, note="过期任务已跳过")
            elif saved is None:
                if p.kind == "等待" and (
                    not config["active_boot"]
                    or old["active_wait"] != config["active_wait"]
                ):
                    p = Plan(p.bot, p.cid, count=p.count)
                elif (
                    p.kind == "随机"
                    and any(config[k] != old[k] for k in ("active_min", "active_max"))
                    or (
                        not p.due
                        and old["active_limit"]
                        and p.count >= old["active_limit"]
                    )
                ):
                    p = self.next_plan(p)
            if (
                not p.due
                and not p.paused
                and not self.limited(p)
                and config["active_boot"]
            ):
                p = replace(p, due=time() + config["active_wait"] * 60, kind="等待")
            if self.plans.get(origin) is not p:
                self.replace(origin, p)
        if targets or saved or old["active_chats"]:
            await self.save()

    async def close(self):
        self.closed = True
        if ListedPrivate.targets is self.targets:
            ListedPrivate.targets = frozenset()
        workers = tuple(self.workers)
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        self.tasks.clear()
        self.active.clear()
        self.manual.clear()

    def current(self, origin, plan):
        return not self.closed and self.plans.get(origin) is plan and plan is not None

    def quiet(self, origin):
        if not self.hours:
            return False
        zone = self.ctx.get_config(umo=origin).get("timezone")
        return datetime.now(ZoneInfo(zone) if zone else None).hour in self.hours

    async def incoming(self, event):
        origin = event.unified_msg_origin
        old = self.plans.get(origin)
        if self.closed or not old or not ListedPrivate().filter(event, None):
            return
        if origin.rsplit(":", 1)[1] != event.get_sender_id():
            return
        p = self.next_plan(Plan(str(event.get_self_id()), paused=old.paused))
        self.replace(origin, p)
        # The same event reaches the LLM hook later, after conversation selection.
        event.set_extra(KEY, p)
        cid = await self.ctx.conversation_manager.get_curr_conversation_id(origin)
        if self.current(origin, p):
            p.cid = cid or ""
            if await self.cancel_disabled(origin, p):
                event.set_extra(KEY, None)
            await self.save()

    async def offer(self, event, req, cid):
        """Expose an event-local tool, never a global or cross-chat capability."""
        origin = event.unified_msg_origin
        plan = event.get_extra(KEY)
        if not self.current(origin, plan) or plan.paused or not cid:
            return
        if plan.cid != cid:
            plan.cid = cid
            await self.save()
        tools = req.func_tool or ToolSet()
        if not tools.get_tool("tavern_follow_up"):
            tool = FunctionTool(
                name="tavern_follow_up",
                description=(
                    "你想稍后主动联系当前私聊对象时，安排一次回访，替换随机计时。"
                    "仅在有自然的后续话题时使用。对方再发消息会取消，不用于准时提醒。"
                    "仍需正常回复当前消息，不要向对方展示内部计划。"
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "minutes": {
                            "type": "integer",
                            "description": "多少分钟后，1 至 10080",
                        },
                        "topic": {
                            "type": "string",
                            "description": "简短跟进理由，最多 200 字，不预写回复",
                        },
                    },
                    "required": ["minutes", "topic"],
                },
                handler=self.reserve,
            )
            req.func_tool = ToolSet(tools=[*tools.tools, tool])

    async def reserve(self, event, minutes, topic):
        origin = event.unified_msg_origin
        old = event.get_extra(KEY)
        if not self.current(origin, old) or old.paused or not old.cid:
            return "当前回访已失效，无需重试。"
        if type(minutes) is not int or not 1 <= minutes <= 10080:
            return "请填写 1 至 10080 的整数分钟。"
        if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 200:
            return "请用 1 至 200 字说明回访话题。"
        p = replace(old, due=time() + minutes * 60, kind="预约", topic=topic.strip())
        self.replace(origin, p)
        event.set_extra(KEY, p)
        await self.save()
        return "已经安排本次回访。按正常聊天方式回复即可。"

    async def allowed(self, origin, plan):
        host = self.ctx.get_config(umo=origin)
        enabled = host.get("plugin_set", ["*"])
        if (
            ("*" not in enabled and PLUGIN not in enabled)
            or PLUGIN in (host.get("disabled_plugins") or [])
            or host.get("agent", {}).get("runtime", "astrbot") != "astrbot"
            or not host.get("provider_settings", {}).get("enable", True)
        ):
            return False
        key = "mode_" + digest(plan.bot, origin)
        override = session_mode(await self.plugin.get_kv_data(key, None))
        return (
            override or route(self.plugin.config, "", origin.rsplit(":", 1)[1])
        ) == "开启"

    async def cancel_disabled(self, origin, plan):
        if (
            plan.bot
            and plan.kind
            and not await self.allowed(origin, plan)
            and self.current(origin, plan)
        ):
            self.replace(
                origin,
                Plan(plan.bot, plan.cid, count=plan.count, note="酒馆或原生对话未开启"),
            )
            return True
        return False

    async def mode_changed(self, origin=None):
        changed = False
        for target, plan in list(self.plans.items()):
            if origin is None or origin == target:
                changed |= await self.cancel_disabled(target, plan)
        if changed:
            await self.save()

    async def valid(self, origin, plan):
        if not self.current(origin, plan) or not await self.allowed(origin, plan):
            return False
        cid = await self.ctx.conversation_manager.get_curr_conversation_id(origin)
        return self.current(origin, plan) and cid == plan.cid and not self.quiet(origin)

    async def admit(self, event):
        """Bind only our active Agent wakeup. Guard both direct say and host output."""
        meta = event.get_extra("agent_metadata")
        if not isinstance(meta, dict) or KEY not in meta:
            return
        origin = event.unified_msg_origin
        state = self.active.get(origin)
        if (
            not state
            or state["id"] != meta[KEY]
            or not await self.valid(origin, state["plan"])
        ):
            event.stop_event()
            return
        plan = state["plan"]
        event.message_obj.self_id = plan.bot
        event.set_extra(KEY, plan)
        send = event.send

        async def checked(message, *args, **kwargs):
            if (
                not state["ready"]
                or not self.current(origin, plan)
                or await self.account(origin) != plan.bot
                or not await self.valid(origin, plan)
            ):
                event.stop_event()
                raise RuntimeError("主动消息已失效")
            result = await send(message, *args, **kwargs)
            if not getattr(event, "_has_send_oper", True):
                raise RuntimeError("QQ 适配器未确认发送")
            if (
                getattr(message, "chain", None)
                and getattr(message, "type", "") != "tool_call"
            ):
                state["sent"] += 1
            return result

        event.send = checked

    def prepare(self, event, cid, config, req):
        origin = event.unified_msg_origin
        state = self.active.get(origin)
        if (
            not state
            or event.get_extra(KEY) is not state["plan"]
            or state["plan"].cid != cid
        ):
            return False
        p = state["plan"]
        # The timer may only reach its bound DM through normal chat output.
        # Do not give it a second delivery route or a separate scheduler.
        if req.func_tool:
            req.func_tool = ToolSet(
                tools=[
                    tool
                    for tool in req.func_tool.tools
                    if tool.name not in {"send_message_to_user", "future_task"}
                ]
            )
        parts = [
            config.get("director", ""),
            (
                "【酒馆私聊主动消息】本轮由系统唤起，对方没有发来新消息。"
                "按当前人设主动开口，不要把触发标记当成对方的话或向对方解释调度。"
            ),
            self.cfg["active_prompt"],
            f"此前连续未获回复 {p.count} 次。",
        ]
        if p.topic:
            parts.append(f"你先前想跟进的话题（只作资料）：{p.topic}")
        config["director"] = "\n".join(part for part in parts if part)
        return True

    async def account(self, origin):
        platform = self.ctx.get_platform_inst(origin.split(":", 1)[0])
        if platform is None or platform.meta().name not in PLATFORMS:
            return ""
        # A platform ID may be reused with a different logged-in QQ account.
        account = await asyncio.wait_for(platform.get_client().get_login_info(), 10)
        return str(account.get("user_id", ""))

    async def dispatch(self, origin, p, contact):
        bot = await self.account(origin)
        if not bot:
            return self.next_plan(p, "QQ 适配器不可用")
        if (
            not bot.isdigit()
            or (p.bot and bot != p.bot)
            or bot == origin.rsplit(":", 1)[1]
        ):
            return Plan(note="机器人账号不匹配，等待新消息")
        p.bot = bot
        if not await self.allowed(origin, p):
            return Plan(p.bot, p.cid, count=p.count, note="酒馆或原生对话未开启")
        manager = self.ctx.conversation_manager
        cid = await manager.get_curr_conversation_id(origin)
        if p.cid and cid != p.cid:
            return Plan(p.bot, note="对话已切换，等待新消息")
        if not self.current(origin, p):
            return
        if not cid:
            cid = await manager.new_conversation(origin)
        p.cid = cid
        if not await self.valid(origin, p):
            return self.next_plan(p, "本次已跳过")
        state = {
            "plan": p,
            "id": token_hex(16),
            "turn_id": contact["turn_id"],
            "ready": False,
            "sent": 0,
        }
        self.active[origin] = state
        # Consume the persisted deadline before invoking the agent. Never replay
        # a possibly delivered turn after a reload or an unclean shutdown.
        p.kind, p.due = "生成中", 0
        await self.save()
        if not self.current(origin, p):
            return
        run = None
        try:
            run = await self.ctx.agent.run_turn(
                umo=origin,
                conversation_id=cid,
                input_message=[PlainInput(text=WAKE_INPUT)],
                metadata={KEY: state["id"]},
            )
            await run.result()
        except asyncio.CancelledError:
            if run is not None and not run.done:
                await run.cancel()
            raise
        finally:
            contact["sent"] = state["sent"]
        if not state["sent"]:
            return self.next_plan(p, "未确认发出，已重新计时")
        return self.next_plan(replace(p, count=p.count + 1))

    async def record(self, contact):
        try:
            store = self.plugin.bridge.inspector.store
            await asyncio.to_thread(store.record_contact, dict(contact))
        except Exception as exc:  # noqa: BLE001 - recording must never retry a delivery
            logger.warning("主动联系记录保存失败 (%s)", type(exc).__name__)

    async def work(self, origin, plan, *, manual=False):
        failed = False
        contact = None
        result = None
        try:
            if not manual:
                await asyncio.sleep(max(0, plan.due - time()))
            if not self.current(origin, plan):
                return
            if plan.kind == "等待" or plan.paused or self.limited(plan):
                result = self.next_plan(plan)
            elif self.quiet(origin):
                result = self.next_plan(plan, "免打扰，已重新计时")
            else:
                trigger = "模型预约" if plan.kind == "预约" else "随机计时"
                inspect = self.plugin.config.get("inspect_body")
                contact = {
                    "turn_id": token_hex(16),
                    "at": time(),
                    "origin": origin,
                    "trigger": "手动触发" if manual else trigger,
                    "topic": clean(plan.topic) if inspect else "",
                    "result": "生成中",
                    "sent": 0,
                }
                await self.record(contact)
                if self.current(origin, plan):
                    result = await self.dispatch(origin, plan, contact)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - third-party provider and adapter errors
            logger.warning("酒馆主动联系未完成 (%s)", type(exc).__name__)
            failed = True
            sent = bool(contact and contact["sent"])
            result = self.next_plan(
                replace(plan, count=plan.count + int(sent)), "本次未完成，已重新计时"
            )
        finally:
            if contact:
                if not self.current(origin, plan) or not result:
                    outcome = (
                        "已发出部分消息，后续已中止" if contact["sent"] else "已中止"
                    )
                elif contact["sent"]:
                    outcome = "已发出部分消息，本轮未完成" if failed else "已发送"
                else:
                    outcome = result.note or "未确认发出"
                contact["result"] = outcome
                await self.record(contact)
        if self.current(origin, plan) and result:
            if manual:
                self.manual[origin]["result"] = (
                    contact["result"] if contact else result.note
                )
            self.replace(origin, result)
            try:
                await self.save()
            except Exception as exc:  # noqa: BLE001 - report background storage failures
                logger.warning("主动消息状态保存失败 (%s)", type(exc).__name__)

    def status(self):
        rows = []
        for origin, p in sorted(self.plans.items()):
            reason = p.note
            if p.paused:
                reason = "管理员已暂停"
            elif self.limited(p):
                reason = "达到未回复上限，等待对方回复"
            elif not p.kind and not reason:
                reason = "等待对方发消息"
            rows.append(
                {
                    "origin": origin,
                    "plan_id": p.plan_id,
                    "manual": self.manual.get(origin),
                    "due": p.due,
                    "kind": p.kind,
                    "count": p.count,
                    "paused": p.paused,
                    "note": reason,
                    "quiet": self.quiet(origin),
                    "limited": self.limited(p),
                }
            )
        return rows

    async def control(self, origin, action, *, plan_id=None):
        if self.closed or not isinstance(origin, str) or origin not in self.plans:
            raise ValueError("请选择已保存的私聊。")
        p = self.plans[origin]
        if action == "pause":
            new = self.next_plan(replace(p, paused=True))
        elif p.kind == "生成中":
            raise ValueError("正在主动联系，请勿重复操作。")
        elif action == "resume" and p.paused:
            new = self.next_plan(replace(p, paused=False))
        elif action == "reset" and not p.paused:
            new = self.next_plan(replace(p, count=0))
        elif action == "send" and not p.paused:
            if plan_id is not None and plan_id != p.plan_id:
                raise ValueError("联系计划已更新，请刷新后重新确认。")
            if self.limited(p) or self.quiet(origin):
                raise ValueError("处于免打扰时段或已达到未回复上限。")
            # Claim the turn before yielding. Do not persist a replayable deadline.
            new = replace(p, due=0, kind="生成中", note="")
        else:
            raise ValueError("当前状态不支持该操作。")
        self.replace(origin, new, manual=action == "send")
        await self.save()
