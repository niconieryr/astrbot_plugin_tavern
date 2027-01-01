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
        for k, v in (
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

    async def test_revision_does_not_copy_preset_bodies_with_etag(self):
        response = SimpleNamespace(headers={"etag": "v1"}, body=AsyncMock())
        self.assertEqual(await revision(response), "v1")
        response.body.assert_not_awaited()
        response.headers.clear()
        response.body.side_effect = [b"preset 1", b"preset 2"]
        self.assertNotEqual(await revision(response), await revision(response))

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
                ("chat", "test"), "http://127.0.0.1:8000", "demo.png", rows
            )
            self.assertFalse(turn.stats["st_reused"])
            self.assertIn("st_ms", turn.stats)
            self.assertEqual(req["contexts"][-2:], batch)
            self.assertEqual(turn.stats["st_prompts"], 3)
            self.assertEqual(req["contexts"].count(batch[-1]), 1)

    async def test_isolated_stream_and_changed_input(self):
        async def generate(scope, origin, card, rows):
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
        data = {"values": SETTINGS, "messages": ["测试"]}
        req = SimpleNamespace(json=AsyncMock(return_value=data))
        with (
            patch(ST, return_value=(result([0]), True)) as native,
            patch("astrbot_plugin_tavern.panel.request", req),
        ):
            body = json.loads((await panel.simulate()).body)
            self.assertEqual(body["stats"]["st_character"], "小岚")
            self.assertEqual(body["stats"]["st_preset"], "示例")
            self.assertTrue(body["stats"]["st_reused"])
            self.assertEqual(native.await_args.args[0], ("preview",))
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

    async def run_page(self, key, text="消息"):
        return await self.pool.run(key, "http://127.0.0.1:8000", "", (("user", text),))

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
