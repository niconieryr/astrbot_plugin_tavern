import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot_plugin_tavern.main import Tavern
from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, normalize_switches
from astrbot_plugin_tavern.trace_store import TraceStore


class Config(dict):
    def save_config(self):
        self.saved = dict(self)


class PanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_upgrade_preserves_custom_cat_guide_and_disabled_routes(self):
        self.assertNotIn("guide_a", DEFAULTS)
        self.assertNotIn("b_modules", DEFAULTS)
        self.assertNotIn("guide_b", DEFAULTS)
        config = self.config
        config.update(
            mode="B 猫神引导",
            routes="群:11=A\r\n私:22=B 猫神引导\r\n群:33=关闭",
            b_edits='{"tools":{"enabled":false}}',
        )
        plugin = SimpleNamespace(config=config, panel=Mock())
        await Tavern.initialize(plugin)
        self.assertEqual(config.saved["mode"], "开启")
        self.assertEqual(
            config.saved["routes"], "群:11=开启\r\n私:22=开启\r\n群:33=关闭"
        )
        self.assertEqual(config.saved["b_edits"], '{"tools":{"enabled":false}}')
        self.assertFalse(normalize_switches(config))
        values = validate(self.panel.snapshot()["values"])
        self.assertNotIn("b_edits", values)
        self.assertEqual(values["guide_entries"], "{}")
        self.assertEqual(values, {k: v for k, v in config.items() if k != "b_edits"})
        self.assertNotIn("guide_a", self.panel.snapshot()["values"])
        self.assertFalse(normalize_switches({"mode": "关闭", "routes": "群:11=关闭"}))
        self.assertEqual(normalize_switches({"mode": "A 友人引导"}), {"mode": "开启"})

    async def test_session_commands_override_routes_then_follow_again(self):
        config = {"mode": "开启", "routes": "群:123=关闭"}
        store = {}
        plugin = SimpleNamespace(
            config=config,
            stats={},
            get_kv_data=AsyncMock(side_effect=store.get),
            put_kv_data=AsyncMock(side_effect=store.__setitem__),
            delete_kv_data=AsyncMock(side_effect=store.pop),
        )
        event = SimpleNamespace(
            get_self_id=lambda: "999",
            unified_msg_origin="demo",
            get_group_id=lambda: "123",
            get_sender_id=lambda: "456",
            plain_result=str,
        )
        plugin.current = lambda e: Tavern.current(plugin, e)
        for option in ("ST", "状态"):
            reply = [msg async for msg in Tavern.choose(plugin, event, option)]
            self.assertIn("SillyTavern · 已开启", reply[0])
        self.assertNotIn("prompt_backend", config)
        event.unified_msg_origin = "other"
        self.assertEqual(await plugin.current(event), ("关闭", "跟随后台", "猫神引导"))
        event.unified_msg_origin = "demo"
        reply = [msg async for msg in Tavern.choose(plugin, event, "跟随")]
        self.assertIn("猫神引导 · 已关闭", reply[0])
        for option, expected in (
            ("状态", "关闭"),
            ("开启", "开启"),
            ("跟随", "关闭"),
            ("关闭", "关闭"),
        ):
            reply = [msg async for msg in Tavern.choose(plugin, event, option)]
            self.assertIn("已" + expected, reply[0])
            self.assertNotIn("友人", reply[0])
        for legacy in ("A", "B"):
            store[next(iter(store))] = legacy
            self.assertEqual(
                await plugin.current(event), ("开启", "会话指定", "猫神引导")
            )
        store.clear()
        self.assertEqual(await plugin.current(event), ("关闭", "跟随后台", "猫神引导"))
        event.get_group_id = lambda: ""
        self.assertEqual(await plugin.current(event), ("开启", "跟随后台", "猫神引导"))

    async def test_stream_waits_for_updates_and_unsubscribes(self):
        store = TraceStore()
        self.addCleanup(store.close)
        self.panel.plugin.bridge = SimpleNamespace(
            inspector=SimpleNamespace(store=store)
        )
        res = await self.panel.events()
        self.assertEqual(res.media_type, "text/event-stream")
        self.assertEqual(res.headers["X-Accel-Buffering"], "no")
        events = res.body_iterator
        self.assertEqual(await anext(events), "data: ready\n\n")
        next_event = asyncio.create_task(anext(events))
        await asyncio.sleep(0.1)
        self.assertFalse(next_event.done())
        await asyncio.to_thread(store.notify)
        store.notify()
        self.assertEqual(await asyncio.wait_for(next_event, 1), "data: changed\n\n")
        self.panel.closed = True
        store.notify()
        with self.assertRaises(StopAsyncIteration):
            await anext(events)
        self.assertFalse(store._listeners)

    async def test_stream_disconnect_and_idle_heartbeat(self):
        store = TraceStore()
        self.addCleanup(store.close)
        self.panel.plugin.bridge = SimpleNamespace(
            inspector=SimpleNamespace(store=store)
        )
        events = (await self.panel.events()).body_iterator
        await anext(events)

        async def timeout(waiter, timeout):
            waiter.close()
            raise TimeoutError

        with patch("astrbot_plugin_tavern.panel.asyncio.wait_for", timeout):
            self.assertEqual(await anext(events), ": keep-alive\n\n")
        await events.aclose()
        self.assertFalse(store._listeners)

    def setUp(self):
        self.config = Config(DEFAULTS)
        self.panel = Panel(SimpleNamespace(config=self.config))

    async def save(self, body):
        with patch(
            "astrbot_plugin_tavern.panel.request",
            SimpleNamespace(json=AsyncMock(return_value=body)),
        ):
            return json.loads((await self.panel.save()).body)

    def test_fields(self):
        for change in [
            {"mode": "invalid"},
            {"extra": None},
            {"scan": True},
            {"scan": 0},
            {"scan": 13},
            {"structured": "true"},
            {"private": "x"},
            {"routes": "私:123=B\n私:123=A"},
            {"routes": "群:123=C"},
            {"entries": "背景|||"},
            {"guide_b": "旧版引导"},
            {"b_modules": False},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate({**DEFAULTS, **change})
        validate(
            {
                **DEFAULTS,
                "entries": "规则|测试|*|示例",
                "routes": "群:123=B\n私:123=关闭",
            }
        )

    async def test_only_guide_edits_can_exceed_the_string_limit(self):
        body = self.panel.snapshot()
        edits = '{"_layout":{"opening":["custom_0"]},"custom_0":{"title":"条目0","text":"长文"}}'.replace(
            "长文", "长" * 32001
        )
        body["values"]["guide_entries"] = edits
        result = await self.save(body)
        self.assertEqual(result["values"]["guide_entries"], edits)
        self.assertEqual(self.config.saved["guide_entries"], edits)
        with self.assertRaisesRegex(ValueError, "32000"):
            validate({**DEFAULTS, "world": "长" * 32001})

    async def test_save_conflict(self):
        body = self.panel.snapshot()
        edits = '{"_layout":{"opening":["custom_0"]},"custom_0":{"title":"条目0","text":"自定义"}}'
        body["values"].update(mode="开启", guide_entries=edits)
        result = await self.save(body)
        self.assertNotEqual(result["revision"], body["revision"])
        self.assertEqual(self.config.saved["guide_entries"], edits)
        body["values"]["guide_entries"] = (
            '{"_layout":{"opening":["custom_0"]},"custom_0":{"title":"条目0","text":"过期的编辑"}}'
        )
        self.assertEqual((await self.save(body))["status"], "error")
        self.assertEqual(self.config["guide_entries"], edits)
        self.panel.closed = True
        self.assertEqual((await self.save(result))["status"], "error")

    async def test_guide_profile_save_reload_switch_and_stale_page(self):
        old = {
            "_layout": {"memory": ["custom_0"]},
            "custom_0": {"title": "示例", "text": "原版内容"},
        }
        self.config["guide_entries"] = json.dumps(old)
        stale = self.panel.snapshot()
        body = self.panel.snapshot()
        group = {
            "active": "profile_default",
            "profiles": [
                {"id": "profile_default", "name": "原版", "entries": old},
                {"id": "profile_copy", "name": "副本", "entries": {}},
            ],
        }
        body["values"]["guide_entries"] = json.dumps(group)
        saved = await self.save(body)
        self.assertEqual((await self.save(stale))["status"], "error")
        self.assertEqual(self.panel.snapshot(), saved)
        group["active"] = "profile_copy"
        saved["values"]["guide_entries"] = json.dumps(group)
        result = await self.save(saved)
        self.assertEqual(
            result, Panel(SimpleNamespace(config=self.config.saved)).snapshot()
        )
        self.assertEqual(json.loads(self.config.saved["guide_entries"]), group)
        projected = preview({"values": result["values"], "messages": ["测试"]})
        self.assertEqual(projected["stats"]["guide_profile"], "副本")
        self.assertNotIn("原版内容", str(projected["messages"]))

    async def test_failed_save(self):
        body = self.panel.snapshot()
        body["values"]["guide_entries"] = (
            '{"_layout":{"opening":["custom_0"]},"custom_0":{"title":"条目0","text":"草稿"}}'
        )
        with patch.object(self.config, "save_config", side_effect=OSError):
            self.assertEqual((await self.save(body))["status"], "error")
        self.assertEqual(self.config, DEFAULTS)

    def test_isolated_preview(self):
        values = {
            **DEFAULTS,
            "entries": "背景|排练|吉他|周五见",
            "guide_entries": '{"_layout":{"opening":["custom_0"],"format":["custom_1"]},"custom_0":{"title":"条目0","text":"自定义开场"},"custom_1":{"title":"条目1","text":"结束"}}',
        }
        result = preview(
            {
                "messages": ["早上好", "早呀", "吉他在哪"],
                "values": values,
                "output": "<game>桌上。</game><summary>找到吉他。</summary>",
            }
        )
        self.assertEqual(result["active"], ["排练"])
        self.assertEqual(result["text"], "桌上")
        self.assertEqual(result["replay"]["text"], "桌上")
        self.assertEqual(result["summary"], "找到吉他。")
        init = next(
            json.loads(m["content"])
            for m in result["messages"]
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertEqual(init["context"], "init_world")
        self.assertIn("自定义开场", json.dumps(init, ensure_ascii=False))
        # v1.0 15-step order: custom guide sections live in init_world before history
        self.assertIn("结束", json.dumps(init, ensure_ascii=False))
        self.assertEqual(self.config, DEFAULTS)
        for messages in [[], [""], ["a", "b"], ["a"] * 67]:
            with self.assertRaises(ValueError):
                preview({"messages": messages, "values": values})
