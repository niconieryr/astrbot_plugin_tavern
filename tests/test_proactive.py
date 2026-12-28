"""Offline private triggers. No platform, model or sleep until a deadline needed."""

import asyncio
import json
import unittest
from dataclasses import asdict
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot.api import ToolSet
from astrbot.api.event import MessageChain
from astrbot.api.provider import ProviderRequest
from astrbot_plugin_tavern.inspection import chat_identity
from astrbot_plugin_tavern.panel import Panel, validate
from astrbot_plugin_tavern.preset import DEFAULTS, SCHEMA
from astrbot_plugin_tavern.proactive import STORE, ListedPrivate, Plan, Proactive

DM = "demo:FriendMessage:12345"
OTHER = "demo:FriendMessage:23456"


def event_for(origin=DM):
    extra = {}
    return SimpleNamespace(
        unified_msg_origin=origin,
        get_platform_name=lambda: "aiocqhttp",
        get_self_id=lambda: "88",
        get_sender_id=lambda: origin.split(":")[-1],
        get_group_id=lambda: "",
        is_private_chat=lambda: True,
        get_messages=lambda: ["消息"],
        message_obj=SimpleNamespace(self_id="astrbot"),
        send=AsyncMock(),
        stop_event=Mock(),
        get_extra=extra.get,
        set_extra=extra.__setitem__,
    )


class ProactiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = {}
        self.config = dict(DEFAULTS, mode="开启", active_chats=DM, active_quiet="")
        self.host = {"timezone": "UTC"}
        self.manager = SimpleNamespace(
            get_curr_conversation_id=AsyncMock(return_value="cid")
        )
        self.client = SimpleNamespace(
            get_login_info=AsyncMock(return_value={"user_id": 88})
        )
        self.platform = SimpleNamespace(
            meta=lambda: SimpleNamespace(name="aiocqhttp"),
            get_client=lambda: self.client,
        )
        self.agent = SimpleNamespace(run_turn=AsyncMock(side_effect=self.turn))
        self.plugin = SimpleNamespace(
            get_kv_data=AsyncMock(side_effect=self.store.get),
            put_kv_data=AsyncMock(side_effect=self.store.__setitem__),
            config=self.config,
            context=SimpleNamespace(
                get_config=lambda **_: self.host,
                conversation_manager=self.manager,
                agent=self.agent,
                get_platform_inst=lambda _: self.platform,
            ),
        )
        self.s = Proactive(self.plugin)
        await self.s.start()
        self.addAsyncCleanup(self.s.close)
        self.e = event_for()
        self.received = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.cancel = AsyncMock()

    async def turn(self, **options):
        self.assertEqual(options["umo"], DM)
        self.assertEqual(options["conversation_id"], "cid")
        self.wake = event_for()
        self.wake.set_extra("agent_metadata", options["metadata"])
        self.output = self.wake.send
        await self.s.admit(self.wake)
        self.assertEqual(self.wake.message_obj.self_id, "88")
        self.projected = {}
        self.assertTrue(
            self.s.prepare(self.wake, "cid", self.projected, ProviderRequest())
        )
        self.s.active[DM]["ready"] = True

        async def result():
            self.received.set()
            await self.release.wait()
            await self.wake.send(MessageChain().message("第一句"))
            await self.wake.send(MessageChain().message("第二句"))

        return SimpleNamespace(result=result, done=False, cancel=self.cancel)

    async def trigger(self):
        await self.s.control(DM, "send")
        await asyncio.wait_for(self.s.tasks[DM], 2)

    def test_defaults_and_bounds(self):
        self.assertEqual(DEFAULTS["active_chats"], [])
        self.assertEqual(SCHEMA["active_chats"]["_special"], "umo")
        self.assertEqual(SCHEMA["active_chats"]["type"], "list")
        for values in [
            {"active_chats": [DM, "demo:GroupMessage:12345"]},
            {"active_chats": [DM, DM]},
            {"active_chats": [12345]},
            {"active_chats": [DM + "\n" + OTHER]},
            {"active_chats": "demo:GroupMessage:12345"},
            {"active_chats": DM + "\n" + DM},
            {"active_chats": "demo:FriendMessage:bad"},
            {"active_quiet": "25-6"},
            {"active_quiet": "8-8"},
            {"active_limit": -1},
            {"active_min": 601},
            {"active_max": 0},
            {"active_wait": 0},
            {"active_limit": True},
        ]:
            with self.subTest(values), self.assertRaises(ValueError):
                validate({**DEFAULTS, **values})
        validate(dict(DEFAULTS, active_quiet="23-7,12-14", active_limit=0))

    async def test_native_selection_keeps_valid_private_timers_only(self):
        await self.s.incoming(self.e)
        due = self.s.plans[DM].due
        self.host.update(platform=[{"id": "web", "type": "webchat"}])
        self.config.update(
            active_chats=[DM, "demo:GroupMessage:23456", "web:FriendMessage:123", OTHER]
        )
        await self.s.configure()
        self.assertEqual(set(self.s.plans), {DM, OTHER})
        self.assertEqual(self.s.plans[DM].due, due)
        self.config.update(active_chats=[OTHER])
        await self.s.configure()
        self.assertEqual(self.s.targets, {OTHER})
        self.assertNotIn(DM, self.s.tasks)
        self.agent.run_turn.assert_not_called()

    def test_room_is_the_same(self):
        turn = SimpleNamespace(
            bot_id="88", group_id="", scope="scope", sender={"id": "12345"}
        )
        room = chat_identity(turn)[0]
        turn.sender = {"name": "系统", "recipient_id": "12345"}
        self.assertEqual(chat_identity(turn), (room, ""))

    async def test_whitelist_ignores_self_groups_and_unrelated_events(self):
        check = ListedPrivate()
        self.assertTrue(check.filter(self.e, None))
        self.assertFalse(check.filter(event_for(OTHER), None))
        for change in (
            {"source": "plugin"},
            {"get_group_id": lambda: "12"},
            {"is_private_chat": lambda: False},
            {"get_messages": list},
            {"get_self_id": lambda: "12345"},
            {"get_platform_name": lambda: "test"},
        ):
            e = event_for()
            vars(e).update(change)
            self.assertFalse(check.filter(e, None))
            await self.s.incoming(e)
        self.assertFalse(self.s.tasks)
        with self.assertRaises(ValueError):
            await self.s.control(OTHER, "send")

    async def test_scoped_tool_and_stale_reservation(self):
        await self.s.incoming(self.e)
        initial = self.s.plans[DM]
        self.assertTrue(time() + 1798 <= initial.due <= time() + 36000)
        shared = ToolSet()
        req = ProviderRequest(func_tool=shared)
        await self.s.offer(self.e, req, "cid")
        tool = req.func_tool.get_tool("tavern_follow_up")
        self.assertTrue(shared.empty())
        for delay in (-1, 1.2, True, 10081):
            await tool.handler(self.e, delay, "吃饭")
            self.assertIs(self.s.plans[DM], initial)
        await tool.handler(self.e, 40, "吃饭")
        self.assertEqual(self.s.plans[DM].kind, "预约")
        self.assertAlmostEqual(self.s.plans[DM].due, time() + 2400, delta=2)
        await self.s.incoming(event_for())
        self.assertIn("失效", await tool.handler(self.e, 2, "旧预约"))
        self.assertEqual(self.s.plans[DM].kind, "随机")
        self.assertEqual(self.s.plans[DM].topic, "")
        self.assertEqual(self.s.plans[DM].count, 0)

    async def test_count_once_per_turn_limit_and_reply(self):
        self.config["active_limit"] = 1
        await self.s.configure()
        await self.s.incoming(self.e)
        await self.s.reserve(self.e, 40, "晚饭")
        await self.trigger()
        self.assertIn("晚饭", self.projected["director"])
        self.assertEqual(self.output.await_count, 2)
        self.assertEqual(self.s.plans[DM].count, 1)
        self.assertFalse(self.s.tasks)
        with self.assertRaises(ValueError):
            await self.s.control(DM, "send")
        await self.s.incoming(event_for())
        self.assertEqual(self.s.plans[DM].count, 0)
        self.assertIn(DM, self.s.tasks)

    async def test_reply_cancels_in_flight_and_stops_late_delivery(self):
        self.release.clear()
        await self.s.control(DM, "send")
        task = self.s.tasks[DM]
        await asyncio.wait_for(self.received.wait(), 2)
        await self.s.incoming(self.e)
        await asyncio.gather(task, return_exceptions=True)
        self.cancel.assert_awaited_once()
        with self.assertRaises(RuntimeError):
            await self.wake.send(MessageChain().message("过期"))
        self.output.assert_not_awaited()
        self.assertEqual(self.s.plans[DM].count, 0)

    async def test_change_conversation_or_bot(self):
        await self.s.incoming(self.e)
        self.manager.get_curr_conversation_id.return_value = "new"
        await self.trigger()
        self.assertIn("已切换", self.s.status()[0]["note"])
        await self.s.incoming(event_for())
        self.client.get_login_info.return_value = {"user_id": 99}
        await self.trigger()
        self.assertIn("账号", self.s.status()[0]["note"])
        self.agent.run_turn.assert_not_called()

    async def test_disabled_tavern(self):
        self.config["mode"] = "关闭"
        await self.trigger()
        self.agent.run_turn.assert_not_called()
        self.assertIn("未开启", self.s.status()[0]["note"])

    async def test_mode_change_drops_old_appointment(self):
        await self.s.incoming(self.e)
        await self.s.reserve(self.e, 5, "晚饭")
        self.config["routes"] = "私:12345=关闭"
        await self.s.mode_changed()
        self.assertFalse(self.s.tasks)
        self.assertFalse(self.store[STORE][DM]["topic"])
        await self.s.incoming(event_for())
        self.assertFalse(self.s.tasks)
        self.config["routes"] = ""
        await self.s.mode_changed()
        self.assertFalse(self.s.tasks)
        await self.s.incoming(event_for())
        self.assertIn(DM, self.s.tasks)

    async def test_account_changed_during_generation(self):
        self.release.clear()
        await self.s.control(DM, "send")
        task = self.s.tasks[DM]
        await asyncio.wait_for(self.received.wait(), 2)
        self.client.get_login_info.return_value = {"user_id": 99}
        self.release.set()
        await task
        self.output.assert_not_awaited()
        self.assertEqual(self.s.plans[DM].count, 0)

    async def test_quiet_hours_and_retry(self):
        self.config.update(active_quiet="23-7、12-14")
        await self.s.configure()
        self.assertEqual(self.s.hours, {23, 0, 1, 2, 3, 4, 5, 6, 12, 13})
        with patch.object(self.s, "quiet", return_value=True):
            with self.assertRaises(ValueError):
                await self.s.control(DM, "send")
            self.s.replace(DM, Plan(due=time(), kind="预约"))
            await self.s.tasks[DM]
        self.assertGreater(self.s.plans[DM].due, time())
        self.agent.run_turn.assert_not_called()

    async def test_reload_valid_only_and_auto_boot(self):
        await self.s.incoming(self.e)
        await self.s.reserve(self.e, 60, "继续")
        due = self.s.plans[DM].due
        await self.s.close()
        self.store[STORE][OTHER] = asdict(Plan(due=time() - 75, kind="随机"))
        self.config.update(active_chats=DM + "\n" + OTHER)
        restored = Proactive(self.plugin)
        self.addAsyncCleanup(restored.close)
        await restored.start()
        self.assertEqual(restored.plans[DM].due, due)
        self.assertEqual(restored.plans[DM].topic, "继续")
        self.assertFalse(restored.plans[OTHER].due)
        self.config.update(active_boot=True)
        await restored.configure()
        self.assertEqual(restored.plans[OTHER].kind, "等待")
        self.assertAlmostEqual(restored.plans[OTHER].due, time() + 300, delta=2)
        await restored.incoming(event_for(OTHER))
        self.assertEqual(restored.plans[OTHER].kind, "随机")
        self.assertEqual(restored.plans[DM].due, due)

    async def test_control_and_remove(self):
        await self.s.control(DM, "pause")
        await self.s.incoming(self.e)
        self.assertFalse(self.s.tasks)
        self.assertTrue(self.store[STORE][DM]["paused"])
        await self.s.control(DM, "resume")
        self.assertIn(DM, self.s.tasks)
        self.config.update(active_chats="")
        await self.s.configure()
        self.assertFalse(self.s.tasks)
        self.assertEqual(self.store[STORE], {})
        self.assertEqual(self.s.status(), [])

    async def test_api_revision(self):
        self.plugin.proactive = self.s
        panel = Panel(self.plugin)
        body = {"revision": "stale", "action": "pause", "origin": DM}
        with patch(
            "astrbot_plugin_tavern.panel.request",
            SimpleNamespace(json=AsyncMock(return_value=body)),
        ):
            self.assertEqual(
                json.loads((await panel.control()).body)["status"], "error"
            )
            self.assertFalse(self.s.plans[DM].paused)
            body["revision"] = panel.snapshot()["revision"]
            self.assertTrue(
                json.loads((await panel.control()).body)["tasks"][0]["paused"]
            )

    async def test_failure_retries_without_increment(self):
        self.agent.run_turn.side_effect = RuntimeError("offline")
        await self.trigger()
        self.assertEqual(self.s.plans[DM].count, 0)
        self.assertEqual(self.s.plans[DM].kind, "随机")
        self.assertFalse(self.s.active)
        self.assertGreater(self.s.plans[DM].due, time())
