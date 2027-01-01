import asyncio
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.panel import Panel, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Turn, dumps
from astrbot_plugin_tavern.sillytavern import (
    AssemblyError,
    PagePool,
    Session,
    read_only,
    revision,
)

ST = "astrbot_plugin_tavern.sillytavern.PagePool.run"
SETTINGS = dict(DEFAULTS, prompt_backend="SillyTavern")


def result(rows):
    return {
        "character": "小岚",
        "preset": "示例",
        "messages": [
            {"role": "system", "content": "原生开头"},
            {"role": "assistant", "content": "示例对白"},
            *({"slot": i} for i in range(len(rows))),
            {"role": "system", "content": "原生结尾"},
        ],
    }


class Provider:
    def __init__(self):
        self.provider_config = {"type": "googlegenai_chat_completion"}
        self.calls = []

    async def _prepare_conversation(self, payloads):
        return payloads

    async def text_chat(self, contexts, extra_user_content_parts, **kwargs):
        self.calls.append((contexts, kwargs))
        return LLMResponse(
            "tool",
            tools_call_name=["say"],
            tools_call_args=[{"text": "收到"}],
            tools_call_ids=["t"],
        )

    async def text_chat_stream(self, contexts, extra_user_content_parts, **kwargs):
        self.calls.append((contexts, kwargs))
        yield LLMResponse("assistant", completion_text="收到")


class STTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bridge = Bridge()
        self.addCleanup(self.bridge.close)
        self.provider = Provider()

    def start(self, **config):
        turn = Turn(
            dict(SETTINGS, **config), "test", {"name": "小雨"}, [], "cid", self.provider
        )
        self.assertTrue(self.bridge.start(turn))
        return turn, {"extra_user_content_parts": turn.parts, "conversation_id": "cid"}

    def test_settings(self):
        self.assertEqual(DEFAULTS["prompt_backend"], "猫神引导")
        self.assertFalse(DEFAULTS["st_extensions"])
        for k, v in (
            ("st_extensions", "true"),
            ("st_keep_chats", ["demo:GroupMessage:1"] * 2),
            ("st_keep_chats", ["demo:FriendMessage:1_1"]),
            ("st_keep_chats", ["demo:GroupMessage:"]),
            ("st_keep_chats", ["demo:Stranger:1"]),
            ("st_keep_chats", [None]),
            ("st_port", 0),
            ("st_port", 65536),
            ("st_port", True),
            ("st_character", "a\nb"),
            ("prompt_backend", "unknown"),
        ):
            with self.subTest(k=k, v=v), self.assertRaises(ValueError):
                validate({**SETTINGS, k: v})

    async def test_read_only(self):
        origin = "http://127.0.0.1:8000"
        for verb, path in [
            ("POST", "/api/backends/chat-completions/generate"),
            ("POST", "/api/chats/get"),
            ("POST", "/api/chats/save"),
            ("POST", "/api/settings/save"),
            ("POST", "/api/secrets/read"),
            ("POST", "/api/tokenizers/remote/kobold/count"),
            ("GET", "/api/plugins/example"),
            ("GET", "http://example.invalid/script.js"),
        ]:
            with self.subTest(path=path):
                route = AsyncMock()
                route.request = SimpleNamespace(
                    url=origin + path if path.startswith("/") else path, method=verb
                )
                await read_only(route, origin)
                route.continue_.assert_not_awaited()
                route.fetch.assert_not_awaited()

    async def test_character_list_goes_directly_to_browser(self):
        origin = "http://127.0.0.1:8000"
        route = AsyncMock()
        route.request = SimpleNamespace(
            url=origin + "/api/characters/all", method="POST"
        )
        await read_only(route, origin, {})
        route.continue_.assert_awaited_once_with()
        route.fetch.assert_not_awaited()
        route.fulfill.assert_not_awaited()

    async def test_settings_are_still_filtered(self):
        origin = "http://127.0.0.1:8000"
        route = AsyncMock()
        path = "/api/settings/get"
        route.request = SimpleNamespace(url=origin + path, method="POST")
        response = route.fetch.return_value
        response.status = 200
        response.headers = {"etag": "fresh"}
        response.json.return_value = {
            "enable_extensions": True,
            "settings": json.dumps(
                {"active_character": "小岚", "extension_settings": {"extra": 1}}
            ),
        }
        snapshots = {}
        await read_only(route, origin, snapshots)
        self.assertEqual(snapshots, {path: "fresh"})
        route.continue_.assert_not_awaited()
        response.dispose.assert_awaited_once()
        body = json.loads(route.fulfill.await_args.kwargs["body"])
        self.assertFalse(body["enable_extensions"])
        settings = json.loads(body["settings"])
        self.assertEqual(settings["active_character"], "小岚")
        self.assertEqual(settings["extension_settings"], {})
        self.assertFalse(settings["power_user"]["auto_load_chat"])

    async def test_revision_does_not_copy_preset_bodies_with_etag(self):
        response = SimpleNamespace(headers={"etag": "v1"}, body=AsyncMock())
        self.assertEqual(await revision(response), "v1")
        response.body.assert_not_awaited()
        response.headers.clear()
        response.body.side_effect = [b"preset 1", b"preset 2"]
        self.assertNotEqual(await revision(response), await revision(response))

    async def test_extensions_follow_native_settings_without_background_connections(
        self,
    ):
        origin = "http://127.0.0.1:8000"
        route = AsyncMock()
        route.request = SimpleNamespace(url=origin + "/api/settings/get", method="POST")
        response = route.fetch.return_value
        response.status = 200
        settings = {
            "disabledExtensions": ["third-party/off"],
            "demo": {"template": "sample"},
            "autoConnect": True,
            "apiKey": "example",
        }
        for enabled in (True, False):
            response.json.return_value = {
                "enable_extensions": enabled,
                "enable_extensions_auto_update": True,
                "settings": json.dumps({"extension_settings": settings}),
            }
            await read_only(route, origin, extensions=True)
            data = json.loads(route.fulfill.await_args.kwargs["body"])
            self.assertEqual(data["enable_extensions"], enabled)
            self.assertFalse(data["enable_extensions_auto_update"])
            saved = json.loads(data["settings"])
            self.assertFalse(saved["power_user"]["auto_load_chat"])
            self.assertEqual(
                saved["extension_settings"],
                dict(settings, autoConnect=False, notifyUpdates=False, apiKey="")
                if enabled
                else {},
            )

    async def test_extension_catalog_is_versioned_and_writes_stay_blocked(self):
        origin = "http://127.0.0.1:8000"
        for path in (
            "/api/extensions/discover",
            "/scripts/extensions/third-party/demo/manifest.json",
        ):
            route = AsyncMock()
            route.request = SimpleNamespace(url=origin + path, method="GET")
            await read_only(route, origin)
            route.abort.assert_awaited_once()
            route.fetch.assert_not_awaited()
            response = route.fetch.return_value
            response.status = 200
            response.headers = {"etag": "v1"}
            snapshots = {}
            await read_only(route, origin, snapshots, extensions=True)
            self.assertEqual(snapshots, {path: "v1"})
            route.fulfill.assert_awaited_once_with(response=response)
            response.dispose.assert_awaited_once()
        for path in (
            "extensions/install",
            "extensions/update",
            "settings/save",
            "chats/get",
            "chats/save",
            "backends/chat-completions/generate",
        ):
            route = AsyncMock()
            route.request = SimpleNamespace(url=origin + "/api/" + path, method="POST")
            await read_only(route, origin, extensions=True)
            route.fetch.assert_not_awaited()
            route.continue_.assert_not_awaited()

    async def test_chat_replaces_persona_preserves_messages_and_real_tool_batch(self):
        turn, kw = self.start(st_character="demo.png")
        image = {"type": "image_url", "image_url": {"url": "file:///example.png"}}
        messages = [
            {
                "role": "system",
                "content": "保留系统<persona_instructions>旧人设</persona_instructions>",
            },
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "早上好"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看图"},
                    image,
                    {
                        "type": "text",
                        "_no_save": True,
                        "text": "<RAG-Faiss-Memory>独立记忆</RAG-Faiss-Memory>",
                    },
                ],
            },
        ]
        before = deepcopy(messages)
        rows = (("user", "你好"), ("assistant", "早上好"), ("user", "看图"))
        with patch(ST, return_value=(result(rows), False)) as native:
            answer = await self.provider.text_chat(contexts=messages, **kw)
            self.assertEqual(answer.completion_text, "收到")
            self.assertEqual(before, messages)
            sent, opts = self.provider.calls[0]
            self.assertIn("原生开头", sent[0]["content"])
            self.assertIn("保留系统", sent[0]["content"])
            self.assertIn("原生结尾", sent[-1]["content"])
            self.assertIn("独立记忆", dumps(sent))
            self.assertIn(image, sent[-2]["content"])
            self.assertNotIn("旧人设", dumps(sent))
            self.assertNotIn("猫神 ·", dumps(sent))
            self.assertEqual(dumps(sent).count("看图"), 1)
            self.assertTrue(opts["func_tool"].get_tool("say"))
            self.assertFalse(opts["func_tool"].get_tool("context"))
            batch = [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "t1",
                            "type": "function",
                            "function": {"name": "search", "arguments": "{}"},
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "t1",
                    "name": "search",
                    "content": "工具结果",
                },
            ]
            _, req = await self.bridge.prepare_request(
                self.provider, dict(kw, contexts=messages + batch)
            )
            native.assert_awaited_once_with(
                ("chat", "test"),
                "http://127.0.0.1:8000",
                "demo.png",
                rows,
                chat="",
                extensions=False,
            )
            self.assertFalse(turn.stats["st_reused"])
            self.assertIn("st_ms", turn.stats)
            self.assertEqual(req["contexts"][-2:], batch)
            self.assertEqual(turn.stats["st_prompts"], 3)
            self.assertEqual(req["contexts"].count(batch[-1]), 1)

    async def test_isolated_stream_and_changed_input(self):
        async def generate(scope, origin, card, rows, *, chat, extensions):
            data = result(rows)
            data["messages"][0]["content"] = "角色" + card
            return data, True

        async def stream(kw, text):
            return [
                part
                async for part in self.provider.text_chat_stream(
                    contexts=[{"role": "user", "content": text}], **kw
                )
            ]

        first, a = self.start(structured=False, st_character="甲")
        second, b = self.start(structured=False, st_character="乙")
        with patch(ST, side_effect=generate) as native:
            await asyncio.gather(stream(a, "消息一"), stream(b, "消息二"))
            await stream(a, "消息三")
            self.assertEqual(native.await_count, 3)
            for sent, _ in self.provider.calls:
                self.assertIn(
                    "角色乙" if "消息二" in dumps(sent) else "角色甲",
                    sent[0]["content"],
                )
            self.assertNotEqual(first.st_cache, second.st_cache)

    async def test_failure_stops_before_provider(self):
        for fail in (
            TimeoutError(),
            OSError("sensitive"),
            AssemblyError("测试失败"),
            None,
        ):
            turn, kw = self.start(structured=False)
            with patch(
                ST, side_effect=fail, return_value=({"messages": [{"slot": 2}]}, False)
            ):
                answer = await self.provider.text_chat(
                    contexts=[{"role": "user", "content": "测试"}], **kw
                )
                self.assertFalse(answer.completion_text)
                self.assertNotIn("sensitive", turn.stats["st_error"])
                self.assertFalse(self.provider.calls)
                self.bridge.finish(turn)

    async def test_draft_preview(self):
        panel = Panel(SimpleNamespace(bridge=self.bridge, config=dict(DEFAULTS)))
        data = {"values": dict(SETTINGS, st_extensions=True), "messages": ["测试"]}
        req = SimpleNamespace(json=AsyncMock(return_value=data))
        with (
            patch(
                ST, return_value=(dict(result([0]), loaded=["demo"]), True)
            ) as native,
            patch("astrbot_plugin_tavern.panel.request", req),
        ):
            body = json.loads((await panel.simulate()).body)
            self.assertEqual(body["stats"]["st_character"], "小岚")
            self.assertEqual(body["stats"]["st_preset"], "示例")
            self.assertTrue(body["stats"]["st_reused"])
            self.assertEqual(body["stats"]["st_extensions"], ["demo"])
            self.assertTrue(native.await_args.kwargs["extensions"])
            self.assertEqual(native.await_args.args[0], ("preview",))
            self.assertEqual(native.await_args.kwargs["chat"], "")
            self.assertIn("原生开头", dumps(body["messages"]))
            self.assertEqual(panel.plugin.config, DEFAULTS)
            self.assertFalse(self.provider.calls)


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pool = PagePool()
        self.browser = Mock(close=AsyncMock())
        self.pool.browser = self.browser
        self.addAsyncCleanup(self.pool.close)
        self.open = self.enterContext(patch.object(Session, "open"))
        self.close = self.enterContext(patch.object(Session, "close"))
        self.matches = self.enterContext(
            patch.object(Session, "matches", return_value=True)
        )
        self.generate = self.enterContext(
            patch.object(Session, "generate", return_value=result([0]))
        )

    async def run_page(self, key, text="消息", chat=""):
        return await self.pool.run(
            key, "http://127.0.0.1:8000", "", (("user", text),), chat=chat
        )

    async def test_preload_never_generates_and_survives_eviction_and_expiry(self):
        chat = "demo:GroupMessage:123"
        self.pool.targets = {chat}
        await self.pool.run("room", "http://127.0.0.1:8000", "", None, chat=chat)
        self.generate.assert_not_awaited()
        original = self.pool.idle["room"]
        original.used -= self.pool.IDLE * 2
        for key in "abcdef":
            await self.run_page(key)
        self.assertEqual(len(self.pool.idle), self.pool.LIMIT + 1)
        self.assertTrue((await self.run_page("room", chat=chat))[1])
        self.assertIs(original, self.pool.idle["room"])
        original.used -= self.pool.IDLE * 2
        self.pool.targets = set()
        await self.pool.prune()
        self.assertNotIn("room", self.pool.idle)
        self.assertFalse(self.pool.owners)

    async def test_extensions_switch_replaces_resident_page(self):
        chat = "demo:GroupMessage:123"
        self.pool.targets = {chat}
        args = ("room", "http://127.0.0.1:8000", "", None)
        for enabled, reused in [
            (False, False),
            (True, False),
            (True, True),
            (False, False),
        ]:
            _, hit = await self.pool.run(*args, chat=chat, extensions=enabled)
            self.assertEqual(hit, reused)
            self.assertEqual(self.pool.idle["room"].extensions, enabled)
            self.assertEqual(self.pool.pinned(), {"room"})
        self.assertEqual(self.close.await_count, 2)
        self.generate.assert_not_awaited()

    async def test_residency_tracks_only_latest_cid_per_origin(self):
        group, dm = "demo:GroupMessage:123", "demo:FriendMessage:123"
        self.pool.targets = {group, dm}
        await self.run_page("old", chat=group)
        await self.run_page("new", chat=group)
        await self.run_page("direct", chat=dm)
        await self.run_page("preview")
        self.assertEqual(self.pool.pinned(), {"new", "direct"})
        for page in self.pool.idle.values():
            page.used -= self.pool.IDLE * 2
        self.pool.unpin(dm)
        await self.pool.prune()
        self.assertEqual(list(self.pool.idle), ["new"])
        self.assertEqual(self.pool.owners, {"new": group})

    async def test_preload_uses_selected_cid_and_respects_disabled_modes(self):
        from astrbot_plugin_tavern.main import Tavern
        from astrbot_plugin_tavern.preset import digest

        group = "demo:GroupMessage:123"
        self.pool.targets = {group, "demo:FriendMessage:456", "demo:FriendMessage:789"}
        manager = SimpleNamespace(
            get_curr_conversation_id=AsyncMock(return_value="cid")
        )
        plugin = SimpleNamespace(
            config=dict(SETTINGS, mode="开启", routes="私:456=关闭"),
            warm_pending=True,
            proactive=SimpleNamespace(account=AsyncMock(return_value="88")),
            context=SimpleNamespace(conversation_manager=manager),
            panel=SimpleNamespace(closed=False),
            bridge=SimpleNamespace(sillytavern=SimpleNamespace(pool=self.pool)),
            get_kv_data=AsyncMock(side_effect=["", "关闭", ""]),
        )
        await Tavern.warm_pages(plugin)
        manager.get_curr_conversation_id.assert_awaited_once_with(group)
        key = ("chat", digest("mode_" + digest("88", group), "cid"))
        self.assertEqual(self.pool.pinned(), {key})
        self.generate.assert_not_awaited()
        self.assertTrue((await self.run_page(key, chat=group))[1])

    async def test_lru_and_changed_settings(self):
        self.assertFalse((await self.run_page("a"))[1])
        first = self.pool.idle["a"]
        for key in "bcd":
            await self.run_page(key)
        self.assertTrue((await self.run_page("a", "下一轮"))[1])
        self.assertIs(self.pool.idle["a"], first)
        await self.run_page("e")
        self.assertEqual(list(self.pool.idle), list("cdae"))
        self.close.assert_awaited_once()
        self.matches.return_value = False
        self.assertFalse((await self.run_page("a"))[1])
        self.assertIsNot(self.pool.idle["a"], first)
        self.assertEqual(self.close.await_count, 2)
        self.assertEqual(self.generate.await_count, 7)

    async def test_stale_session_failure_and_shutdown(self):
        await self.run_page("a")
        self.pool.idle["a"].used -= self.pool.IDLE
        self.assertFalse((await self.run_page("a"))[1])
        self.matches.assert_not_awaited()
        self.generate.side_effect = OSError("page lost")
        with self.assertRaises(OSError):
            await self.run_page("a")
        self.assertFalse(self.pool.idle or self.pool.busy)
        self.assertEqual(self.close.await_count, 2)
        await self.pool.close()
        self.browser.close.assert_awaited_once()
        self.assertIsNone(self.pool.reaper)
        with self.assertRaises(AssemblyError):
            await self.run_page("a")

    async def test_idle_reaper_stops_browser_without_new_requests(self):
        self.pool.INTERVAL = 0.01
        await self.run_page("a")
        self.pool.idle["a"].used -= self.pool.IDLE
        await asyncio.wait_for(self.pool.reaper, timeout=2)
        self.close.assert_awaited_once()
        self.browser.close.assert_awaited_once()
        self.assertFalse(self.pool.idle or self.pool.browser or self.pool.reaper)

    async def test_cancel_while_releasing_does_not_strand_key(self):
        waiting = asyncio.Event()
        release = self.pool.release

        async def blocked(*args):
            waiting.set()
            await release(*args)

        async with asyncio.timeout(2):
            with patch.object(self.pool, "release", blocked):
                await self.run_page("a")
                waiting.clear()
                started = asyncio.Event()
                generating = asyncio.Event()

                async def generate(rows):
                    started.set()
                    await generating.wait()
                    return result(rows)

                self.generate.side_effect = generate
                job = asyncio.create_task(self.run_page("a"))
                await started.wait()
                async with self.pool.gate:
                    generating.set()
                    await waiting.wait()
                    job.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await job
                self.assertTrue((await self.run_page("a"))[1])

    async def test_serializes_same_scope_and_never_evicts_busy(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        async def generate(rows):
            if rows[0][1] == "等待":
                entered.set()
                await release.wait()
            return result(rows)

        self.generate.side_effect = generate
        async with asyncio.timeout(2):
            first = asyncio.create_task(self.run_page("a", "等待"))
            await entered.wait()
            second = asyncio.create_task(self.run_page("a"))
            for key in "bcdef":
                await self.run_page(key)
            self.assertFalse(second.done())
            self.assertEqual(len(self.pool.idle), 3)
            release.set()
            self.assertFalse((await first)[1])
            self.assertTrue((await second)[1])
            self.assertEqual(len(self.pool.idle), 4)

    async def test_cancel_discards_page_and_wakes_waiter(self):
        entered = asyncio.Event()

        async def generate(rows):
            if not entered.is_set():
                entered.set()
                await asyncio.Event().wait()
            return result(rows)

        self.generate.side_effect = generate
        async with asyncio.timeout(2):
            first = asyncio.create_task(self.run_page("a"))
            await entered.wait()
            second = asyncio.create_task(self.run_page("a"))
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertFalse((await second)[1])
            self.close.assert_awaited_once()
