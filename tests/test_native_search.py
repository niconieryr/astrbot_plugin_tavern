"""Exercise the provider's SDK and the inspector against a local Gemini stub."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.inspection import clean
from astrbot_plugin_tavern.native_search import TOOL, URL_TOOL, Searches, restore_urls
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.streaming import Delivery
from astrbot_plugin_tavern.url_targets import Targets, safe_target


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


FIRST = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/test_abc="
SECOND = "https://example.org/blueberries"
SUCCESS = "URL_RETRIEVAL_STATUS_SUCCESS"
ERROR = "URL_RETRIEVAL_STATUS_ERROR"


def visit(key="u"):
    return {
        "toolCall": {
            "toolType": "URL_CONTEXT",
            "id": key,
            "args": {"urls": [FIRST, SECOND]},
        }
    }


def visited(key="u"):
    return {
        "toolResponse": {
            "toolType": "URL_CONTEXT",
            "id": key,
            "response": {
                "url_metadata": [
                    {"retrieved_url": SECOND, "url_retrieval_status": ERROR},
                    {"retrieved_url": FIRST, "url_retrieval_status": SUCCESS},
                ]
            },
        }
    }


class URLTests(unittest.IsolatedAsyncioTestCase):
    def test_calls_by_id_and_results_by_url(self):
        trace = Searches()
        trace.observe(candidate([visit(), search("u"), visit("b"), visit()]))
        trace.observe(candidate([result("u"), visited(), visited()]))
        rows = list(trace.rows())
        self.assertEqual([r["name"] for r in rows], [URL_TOOL, TOOL, URL_TOOL])
        self.assertEqual(
            [r["status"] for r in rows], ["returned", "returned", "observed"]
        )
        self.assertEqual(
            rows[0]["result"],
            [{"url": FIRST, "status": SUCCESS}, {"url": SECOND, "status": ERROR}],
        )
        self.assertEqual(rows[-1]["result"][0]["status"], "")

    def test_metadata_without_calls(self):
        trace = Searches()
        item = candidate([])
        item["candidates"][0]["urlContextMetadata"] = {
            "urlMetadata": [{"retrievedUrl": SECOND, "urlRetrievalStatus": SUCCESS}]
        }
        trace.observe(item)
        trace.observe(item)
        (row,) = trace.rows()
        self.assertEqual(row["status"], "metadata")
        self.assertEqual(row["result"], [{"url": SECOND, "status": SUCCESS}])
        trace.parts([visit(), visited()])
        (row,) = trace.rows()
        self.assertEqual(row["result"][1]["status"], ERROR)

    def test_reconstruct_only_matching_adjacent_tool_batch(self):
        trace = Searches()
        trace.parts([search(), result()])
        fn = {"name": "demo", "id": "custom"}
        saved = {"calls": [*trace.rows(), fn]}
        previous = {"output": saved}
        step = {"tools": [TOOL, "demo"], "searches": 0}
        parts = [visit(), search(), visited(), result(), {"functionCall": fn}]
        contents = [{"role": "model", "parts": parts}, {"role": "user", "parts": []}]
        data = {"request": {"contents": contents}, "source": "gemini"}
        contents.append({"role": "model", "parts": [visit("earlier")]})
        restore_urls(previous, step, data)
        self.assertEqual(len(previous["output"]["calls"]), 2)
        contents.pop()
        restore_urls(previous, step, data)
        restore_urls(previous, step, data)
        self.assertEqual(step["tools"], [URL_TOOL, TOOL, "demo"])
        self.assertTrue(previous["output"]["calls"][0]["reconstructed"])
        self.assertEqual(len(saved["calls"]), 2)
        self.assertEqual(step["searches"], 0)

    async def test_restricted_resolution_and_cache(self):
        targets = Targets()
        trace = Searches()
        trace.parts([visit(), visited()])
        calls = list(trace.rows())
        rows = calls[0]["result"]
        rows.extend(
            {"url": u}
            for u in (
                FIRST + "?next=ignored",
                FIRST + "/../",
                FIRST.replace(".com/", ".com.invalid/"),
                FIRST.replace("https:", "http:"),
                "https://example.org/",
            )
        )
        with patch("aiohttp.ClientSession.get") as get:
            get.return_value.__aenter__.return_value = MagicMock(
                status=302, headers={"Location": SECOND}
            )
            for _ in range(2):
                self.assertEqual(await targets.resolve(calls, 0), {FIRST: SECOND})
            get.assert_called_once_with(FIRST, proxy=None, allow_redirects=False)
            get.side_effect = TimeoutError
            self.assertEqual(await targets.resolve(calls, 8080), {})
            self.assertEqual(get.call_args.kwargs["proxy"], "http://127.0.0.1:8080")
        for link in (
            "javascript:alert(1)",
            "//example.org",
            "https://a:b@example.org/",
            "https://[",
        ):
            self.assertFalse(safe_target(link))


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
                last = {
                    "functionCall": {
                        "name": "soliumbra_reply",
                        "args": {"game_content": "<game>花开了</game>"},
                    }
                }
            if mixed:
                last = {
                    "functionCall": {
                        "name": "web_search_deepseek",
                        "args": {"query": "蓝莓"},
                    }
                }
            self.assertTrue(any("urlContext" in t for t in data["tools"]))
            parts = [search(), visit(), result(), visited(), last]
            if not streaming:
                return web.json_response(candidate(parts))
            frames = [candidate([p]) for p in parts]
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
                "gm_url_context": True,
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
            step["tools"], [TOOL, URL_TOOL] + (["web_search_deepseek"] if mixed else [])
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
        urls = detail["output"]["calls"][1]
        self.assertEqual(urls["args"]["urls"], [FIRST, SECOND])
        self.assertEqual([r["status"] for r in urls["result"]], [SUCCESS, ERROR])
        self.assertNotIn(FIRST, str(step))
        self.assertNotIn("NEVER", str(detail))
        self.assertNotIn("c2ln", str(detail))
        self.assertNotIn("蓝莓花期", str(step))
        self.assertEqual(
            bridge.inspector.store.feed()["turns"][0]["tools"], 2 + int(mixed)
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
