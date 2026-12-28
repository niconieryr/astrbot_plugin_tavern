"""Exercise the provider's SDK and the inspector against a local Gemini stub."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestServer
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.inspection import clean
from astrbot_plugin_tavern.native_search import TOOL, Searches
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.streaming import Delivery


def search(key="a"):
    return {
        "toolCall": {
            "toolType": "GOOGLE_SEARCH_WEB",
            "id": key,
            "args": {"queries": ["蓝莓花期", "授粉 token=NEVER"]},
        },
        "thoughtSignature": "c2ln",
    }


def result(key="a"):
    return {
        "toolResponse": {
            "toolType": "GOOGLE_SEARCH_WEB",
            "id": key,
            "response": {"search_suggestions": "<b>NEVER</b>"},
        }
    }


def candidate(parts):
    return {"candidates": [{"content": {"role": "model", "parts": parts}}]}


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def test_parallel_and_repeated_frames(self):
        trace = Searches()
        trace.observe(candidate([search(), search("b"), search(), result("b")]))
        trace.observe(candidate([result("other"), {"thought": True, **search("c")}]))
        trace.observe(
            {"candidates": [{"groundingMetadata": {"webSearchQueries": ["extra"]}}]}
        )
        trace.complete(SimpleNamespace(raw_completion=candidate([search()])))
        rows = list(trace.rows())
        self.assertEqual([r["status"] for r in rows], ["observed", "returned"])
        self.assertNotIn("extra", str(rows))
        self.assertNotIn("NEVER", str(clean([rows, result()])))

    def test_server_parts_before_say_removal_and_metadata_fallback(self):
        trace = Searches()
        trace.complete(
            SimpleNamespace(
                tools_call_extra_content={
                    "say": {
                        "google": {
                            "server_parts": [
                                {
                                    "tool_call": {
                                        "tool_type": "GOOGLE_SEARCH_WEB",
                                        "id": "a",
                                        "args": {"queries": ["甲"]},
                                    }
                                },
                                {
                                    "tool_response": {
                                        "tool_type": "GOOGLE_SEARCH_WEB",
                                        "id": "a",
                                    }
                                },
                            ]
                        }
                    }
                }
            )
        )
        self.assertEqual(next(iter(trace.rows()))["status"], "returned")
        trace = Searches()
        trace.observe(candidate([{"toolCall": {"toolType": "URL_CONTEXT"}}, result()]))
        self.assertEqual(list(trace.rows()), [])
        for query in ["甲", "甲", "乙"]:
            trace.observe(
                {"candidates": [{"groundingMetadata": {"webSearchQueries": [query]}}]}
            )
        (row,) = trace.rows()
        self.assertEqual(row["args"]["queries"], ["甲", "乙"])
        self.assertEqual(row["status"], "grounding")

    async def exercise(self, *, streaming, structured, mixed=False):
        async def endpoint(request):
            data = await request.json()
            self.assertTrue(any("googleSearch" in t for t in data["tools"]))
            last = {"text": "花开了"}
            if structured:
                last = {"functionCall": {"name": "say", "args": {"text": "花开了"}}}
            if mixed:
                last = {
                    "functionCall": {
                        "name": "web_search_deepseek",
                        "args": {"query": "蓝莓"},
                    }
                }
            if not streaming:
                return web.json_response(candidate([search(), result(), last]))
            frames = [candidate([p]) for p in [search(), result(), last]]
            frames[-1]["candidates"][0]["finishReason"] = "STOP"
            return web.Response(
                text="".join("data: " + json.dumps(f) + "\n\n" for f in frames),
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_post("/{path:.*}", endpoint)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        provider = ProviderGoogleGenAI(
            {
                "id": "test",
                "model": "gemini-helium",
                "key": ["test"],
                "type": "googlegenai_chat_completion",
                "api_base": str(server.make_url("/")),
                "modalities": ["text", "tool_use"],
                "gm_native_search": True,
            },
            {},
        )
        self.addAsyncCleanup(provider.terminate)
        bridge = Bridge()
        self.addCleanup(bridge.close)
        event = SimpleNamespace(send=AsyncMock())
        t = Turn(
            {"inspect_body": True, "structured": structured},
            "demo",
            {},
            [],
            "cid",
            provider,
            delivery=Delivery(event, "demo", lambda: None)
            if streaming and structured
            else None,
        )
        self.assertTrue(bridge.start(t))
        kw = {
            "contexts": [{"role": "user", "content": "蓝莓何时开花"}],
            "extra_user_content_parts": t.parts,
            "conversation_id": t.cid,
        }
        if streaming and not structured:
            reply = [item async for item in provider.text_chat_stream(**kw)][-1]
        else:
            reply = await provider.text_chat(**kw)
        bridge.finish(t)
        (step,) = t.steps
        self.assertEqual(
            step["tools"], [TOOL] + (["web_search_deepseek"] if mixed else [])
        )
        self.assertEqual(step["searches"], int(mixed))
        self.assertEqual(
            reply.tools_call_name, ["web_search_deepseek"] if mixed else []
        )
        if not mixed:
            self.assertEqual(reply.completion_text, "花开了")
        detail = bridge.inspector.detail(step["detail_id"])
        call = detail["output"]["calls"][0]
        self.assertEqual(call["status"], "returned")
        self.assertEqual(len(call["args"]["queries"]), 2)
        self.assertNotIn("NEVER", str(detail))
        self.assertNotIn("c2ln", str(detail))
        self.assertNotIn("蓝莓花期", str(step))
        self.assertEqual(
            bridge.inspector.store.feed()["turns"][0]["tools"], 1 + int(mixed)
        )
        self.assertEqual(
            event.send.await_count, int(streaming and structured and not mixed)
        )

    async def test_stream_search_then_say(self):
        await self.exercise(streaming=True, structured=True)

    async def test_plain_stream_before_final_text(self):
        await self.exercise(streaming=True, structured=False)

    async def test_nonstream_mixed(self):
        await self.exercise(streaming=False, structured=True, mixed=True)

    async def test_nonstream_say(self):
        await self.exercise(streaming=False, structured=True)
