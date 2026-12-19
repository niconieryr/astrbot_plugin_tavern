import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.inspection import clean


def turn(p, scope="demo", active=True):
    return Turn(dict(inspect_body=active), "A", scope, {}, [], "cid", p)


class Provider:
    provider_config = dict(type="googlegenai_chat_completion", model="demo")

    def __init__(self):
        self._http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={}))
        )

    async def _prepare_conversation(self, payloads):
        pass

    async def send(self, body):
        await asyncio.sleep(0)
        await self._http_client.post(
            "https://example.invalid/v1/models/demo:generateContent?key=NEVER",
            headers={"Authorization": "NEVER"},
            json={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": body},
                            {"inlineData": {"data": "NEVER"}},
                            {"thoughtSignature": "NEVER"},
                        ],
                    }
                ]
            },
        )

    async def text_chat(self, contexts, extra_user_content_parts, **kw):
        await self.send(extra_user_content_parts[0]["text"])
        return LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_args=[dict(game_content="好", summary="排练")],
            tools_call_ids=["demo"],
            reasoning_content="NEVER",
        )

    async def text_chat_stream(self, contexts, extra_user_content_parts, **kw):
        await self.send("stream")
        yield LLMResponse("assistant", completion_text="部分", is_chunk=True)
        yield LLMResponse("assistant", completion_text="完整")


class InspectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b = Bridge()
        self.p = Provider()
        self.panel = Panel(
            SimpleNamespace(bridge=self.b, config={"inspect_body": True})
        )

    async def asyncTearDown(self):
        self.b.close()
        self.assertFalse(self.p._http_client.event_hooks["request"])
        await self.p._http_client.aclose()

    async def ask(self, t, text="demo"):
        self.b.start(t)
        t.parts.append(dict(type="text", text=text))
        await self.p.text_chat(
            contexts=[dict(role="user", content="test")],
            extra_user_content_parts=t.parts,
            conversation_id=t.cid,
        )
        self.b.finish(t)
        return t.steps[-1].get("detail_id")

    async def test_http_isolation(self):
        a, b, disabled = await asyncio.gather(
            self.ask(turn(self.p, "test-a"), "短句甲"),
            self.ask(turn(self.p, "test-b"), "短句乙"),
            self.ask(turn(self.p, active=False)),
        )
        self.assertIsNone(disabled)
        self.assertNotIn("短句", (await self.panel.traces()).body.decode())
        for key, text in ((a, "短句甲"), (b, "短句乙")):
            with patch(
                "astrbot_plugin_tavern.panel.request",
                SimpleNamespace(json=AsyncMock(return_value={"id": key})),
            ):
                res = await self.panel.detail()
                self.assertEqual(res.headers["cache-control"], "no-store")
                d = json.loads(res.body)
                self.assertEqual(d["source"], "gemini")
                self.assertNotIn("NEVER", str(d))
                self.assertEqual(d["request"]["contents"][0]["parts"][0]["text"], text)
                self.assertEqual(d["output"]["calls"][0]["args"]["summary"], "排练")
                self.assertEqual(d["output"]["visible"], "好")
        self.b.inspector.clear("test-a")
        self.assertIsNone(self.b.inspector.get(a))
        self.assertTrue(self.b.inspector.get(b))
        await self.panel.clear_details()
        self.assertIsNone(self.b.inspector.get(b))

    async def test_stream_expiry(self):
        t = turn(self.p)
        self.b.start(t)
        chunks = [
            m
            async for m in self.p.text_chat_stream(
                contexts=[dict(role="user", content="demo")],
                extra_user_content_parts=t.parts,
                conversation_id=t.cid,
            )
        ]
        self.assertEqual(len(t.steps), 1)
        key = t.steps[0]["detail_id"]
        d = self.b.inspector.get(key)
        self.assertEqual(d["source"], "gemini")
        self.assertEqual(d["output"]["visible"], chunks[-1].completion_text)
        with patch("astrbot_plugin_tavern.inspection.monotonic", return_value=1e20):
            self.assertIsNone(self.b.inspector.get(key))
            self.assertEqual(self.b.inspector.total, 0)

    async def test_clear_inflight(self):
        t = turn(self.p)
        self.b.inspector.begin(t)
        self.b.inspector.clear()
        step = {}
        self.b.inspector.finish(t, {"contexts": []}, {"text": "demo"}, step)
        self.assertFalse(step)
        self.assertFalse(self.b.inspector.items)

    async def test_history_reminders(self):
        t = turn(self.p)
        p = self.b.preset
        msg = {
            "role": "user",
            "content": [
                {"type": "text", "text": "几点"},
                {"type": "text", "text": "<system_reminder>示例</system_reminder>"},
            ],
        }
        p.project(t, [msg], True)
        p.remember(t, "七点", "确认时间")
        projected = p.project(
            t,
            [
                msg,
                {"role": "assistant", "content": "七点"},
                {"role": "user", "content": "好"},
            ],
            True,
        )
        self.assertEqual(t.stats["matched"], 1)
        self.assertIn("示例", str(projected))

    def test_cleanup(self):
        data = clean(
            {
                "api_key": "NEVER",
                "token": "NEVER",
                "apiKey": "NEVER",
                "args": {"password": "NEVER"},
                "content": '{"access_token":"NEVER"}',
                "text": "Authorization: Bearer NEVER",
                "parts": [
                    {"type": "think", "think": "NEVER"},
                    {"thought": True, "text": "NEVER"},
                ],
            }
        )
        self.assertNotIn("NEVER", str(data))
