import asyncio
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.panel import Panel, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Turn, dumps
from astrbot_plugin_tavern.sillytavern import AssemblyError, read_only

ST = "astrbot_plugin_tavern.sillytavern.dry_run"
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
        with patch(ST, return_value=result(rows)) as native:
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
            native.assert_awaited_once_with("http://127.0.0.1:8000", "demo.png", rows)
            self.assertEqual(req["contexts"][-2:], batch)
            self.assertEqual(turn.stats["st_prompts"], 3)
            self.assertEqual(req["contexts"].count(batch[-1]), 1)

    async def test_isolated_stream_and_changed_input(self):
        async def generate(origin, card, rows):
            data = result(rows)
            data["messages"][0]["content"] = "角色" + card
            return data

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
            with patch(ST, side_effect=fail, return_value={"messages": [{"slot": 2}]}):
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
            patch(ST, return_value=result([0])),
            patch("astrbot_plugin_tavern.panel.request", req),
        ):
            body = json.loads((await panel.simulate()).body)
            self.assertEqual(body["stats"]["st_character"], "小岚")
            self.assertEqual(body["stats"]["st_preset"], "示例")
            self.assertIn("原生开头", dumps(body["messages"]))
            self.assertEqual(panel.plugin.config, DEFAULTS)
            self.assertFalse(self.provider.calls)
