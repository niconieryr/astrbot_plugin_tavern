import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME, reply_tool
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.inspection import clean, attach_returns
from astrbot_plugin_tavern.trace_privacy import HIDDEN, clean_trace


def turn(p, scope="demo", active=True):
    return Turn(dict(inspect_body=active), scope, {}, [], "cid", p)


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
            tools_call_args=[
                dict(
                    think_nya="面板专用样本",
                    game_content="<game>好</game><summary>排练</summary><comment>备注</comment>"
                )
            ],
            tools_call_ids=["demo"],
            reasoning_content="NEVER",
        )

    async def text_chat_stream(self, contexts, extra_user_content_parts, **kw):
        await self.send("stream")
        yield LLMResponse("assistant", completion_text="完整<comment>旁", is_chunk=True)
        yield LLMResponse(
            "assistant",
            completion_text="完整<comment>旁注</comment><summary>小结</summary>",
        )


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

    async def test_media_status_does_not_leak_into_trace_list(self):
        t = turn(self.p)
        card = dict(number=1, status="pending", id="media_demo")
        t.media_notes = SimpleNamespace(rows=[card])
        key = await self.ask(t)
        self.assertEqual(self.b.inspector.detail(key)["media"][0]["status"], "pending")
        card.update(status="saved", summary="蓝色窗帘")
        self.b.finish(t)
        self.assertEqual(self.b.inspector.detail(key)["media"], [card])
        self.assertNotIn("蓝色窗帘", (await self.panel.traces()).body.decode())
        self.assertNotIn("media_demo", str(t.steps))
        self.assertIsNone(self.b.inspector.detail(key, "different-room"))

    async def test_http_isolation(self):
        a, b, disabled = await asyncio.gather(
            self.ask(turn(self.p, "test-a"), "短句甲"),
            self.ask(turn(self.p, "test-b"), "短句乙"),
            self.ask(turn(self.p, active=False)),
        )
        self.assertIsNone(disabled)
        self.assertNotIn("短句", (await self.panel.traces()).body.decode())
        self.assertNotIn("面板专用样本", str(self.b.inspector.store.feed()))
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
                self.assertIn("排练", d["output"]["calls"][0]["args"]["game_content"])
                self.assertEqual(d["output"]["calls"][0]["args"]["think_nya"], "面板专用样本")
                self.assertEqual(d["output"]["visible"], "好")
        self.b.inspector.pause()
        self.assertTrue(self.b.inspector.get(a))
        self.assertTrue(self.b.inspector.get(b))

    async def test_stream_persistence(self):
        t = turn(self.p)
        t.config["structured"] = False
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
        self.assertEqual([c.completion_text for c in chunks], ["完整", "完整"])
        row = self.b.inspector.store.feed()["turns"][0]
        self.assertEqual(
            (row["answer"], row["comment"], row["summary"]), ("完整", "旁注", "小结")
        )

    async def test_final_notes_after_tools(self):
        t = turn(self.p)
        t.config.update(summaries="必填", history_clean="深度")
        t.structured = True
        schema = reply_tool(t).parameters
        self.assertIn("game_content", schema["required"])
        self.assertIn("think_nya", schema["properties"])
        self.assertNotIn("chapter", schema["properties"])
        first = self.send_step(t, ["lookup"])
        store = self.b.inspector.store
        before = store.feed()
        self.assertNotIn("comment", before["turns"][0])
        self.assertNotIn("summary", before["turns"][0])
        self.b.inspector.begin(t)
        response = LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_ids=["answer"],
            tools_call_args=[
                dict(
                    game_content=(
                        "<game>下午见</game>"
                        "<summary>约在下午排练</summary>"
                        "<comment>期待合奏</comment>"
                        "<tool_summary>查询时间</tool_summary>"
                    )
                )
            ],
        )
        self.b.complete(t, response, {"contexts": []})
        self.b.finish(t)
        self.assertEqual(response.completion_text, "下午见")
        self.assertFalse(response.tools_call_args)
        after = store.feed(since=before["revision"])
        row = after["turns"][0]
        self.assertEqual(
            (row["answer"], row["summary"], row["comment"]),
            ("下午见", "约在下午排练", "期待合奏"),
        )
        self.assertNotIn("tool_summary", row)
        self.assertEqual(
            self.inspect(first)["timeline"][-1]["output"]["comment"], "期待合奏"
        )
        self.assertNotIn("期待合奏", (await self.panel.traces()).body.decode())

    async def test_filtered_notes(self):
        t = turn(self.p)
        t.config["structured"] = False
        t.config["summaries"] = "关闭"
        self.b.inspector.begin(t)
        response = LLMResponse(
            "assistant",
            completion_text="收到<summary>忽略</summary><think><comment>隐藏</comment></think><comment>口令 password=DEMO</comment>",
        )
        self.b.complete(t, response, {"contexts": []})
        self.assertEqual(response.completion_text, "收到")
        row = self.b.inspector.store.feed()["turns"][0]
        self.assertNotIn("summary", row)
        self.assertNotIn("DEMO", row["comment"])
        self.assertTrue(row["comment"].startswith("口令"))

    async def test_clear_inflight(self):
        t = turn(self.p)
        self.b.inspector.begin(t)
        self.b.inspector.pause()
        step = {}
        self.b.inspector.finish(t, {"contexts": []}, {"text": "demo"}, step)
        self.assertFalse(step)
        self.assertFalse(self.b.inspector.store.feed()["turns"])

    def send_step(self, t, calls, body=None):
        self.b.inspector.begin(t)
        if body:
            t.capture.update(source="gemini", body=body)
        self.b.complete(
            t,
            LLMResponse(
                "tool",
                tools_call_name=["lookup"] * len(calls),
                tools_call_ids=calls,
                tools_call_args=[{"q": k} for k in calls],
            ),
            {"contexts": []},
        )
        return t.steps[-1]

    def inspect(self, step):
        return self.b.inspector.detail(step["detail_id"])

    async def test_interleaved_rounds_and_repeat_calls(self):
        a, b = turn(self.p), turn(self.p)
        first = self.send_step(a, ["a", "b"])
        other = self.send_step(b, ["separate"])
        body = {
            "contents": [
                {"role": "model", "parts": []},
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": "lookup",
                                "id": k,
                                "response": {"content": k + "!"},
                            }
                        }
                        for k in ("b", "a")
                    ],
                },
            ]
        }
        second = self.send_step(a, ["c"], body)
        self.assertNotEqual(first["turn_id"], other["turn_id"])
        for step in (first, second):
            detail = self.inspect(step)
            self.assertNotIn("separate", str(detail))
            flow = detail["timeline"]
            self.assertEqual([row["step"] for row in flow], [1, 2])
            self.assertEqual(
                [call["result"] for call in flow[0]["output"]["calls"]], ["a!", "b!"]
            )
        self.assertEqual(len(self.inspect(other)["timeline"]), 1)
        self.b.inspector.pause()
        self.assertIsNotNone(self.inspect(first))

    async def test_execution_without_follow_up(self):
        step = self.send_step(turn(self.p), ["x", "y"])
        inspector = self.b.inspector
        result = SimpleNamespace(
            content=[
                SimpleNamespace(text='{"api_key":"NEVER","text":"private-result"}')
            ],
            isError=True,
        )
        inspector.tool_result(step, "lookup", {"q": "y"}, result)
        inspector.tool_result(step, "lookup", {"q": "x"}, None)
        self.assertEqual(step["responses"], 2)
        data = self.inspect(step)
        self.assertNotIn("NEVER", str(data))
        self.assertNotIn("private-result", (await self.panel.traces()).body.decode())
        first, second = data["output"]["calls"]
        self.assertEqual(first["status"], "empty")
        self.assertEqual(second["status"], "error")
        self.assertIn("private-result", second["result"])
        self.assertEqual(inspector.store.feed()["turns"][0]["tools"], 2)
        self.assertEqual(
            inspector.get(step["detail_id"])["output"]["calls"][0]["status"], "empty"
        )

    def test_projected_returns_without_id(self):
        calls = [dict(name="lookup", id="lookup") for _ in range(3)]
        msgs = [
            dict(role="tool", name="lookup", content=k) for k in ("one", "two", "three")
        ]
        attach_returns(calls, dict(source="projected", request=dict(contexts=msgs[:1])))
        self.assertNotIn("result", str(calls))
        attach_returns(calls, dict(source="projected", request=dict(contexts=msgs)))
        self.assertEqual([c["result"] for c in calls], ["one", "two", "three"])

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

    def test_reply_detail_exception_is_scoped_to_the_declared_field(self):
        schema = reply_tool(turn(self.p)).parameters
        decl = dict(name=NAME, parameters=schema)
        args = dict(think_nya="样本\n第二行", game_content="<game>好</game>")
        output = dict(
            calls=[
                dict(name=NAME, reply=True, args=args),
                dict(name=NAME, reply=True, args=dict(think_nya="")),
                dict(name=NAME, reply=True, args=dict(think_nya=None)),
                dict(name=NAME, reply=True, args={}),
                dict(name=NAME, reply=True, args=dict(think_nya="token=NEVER")),
                dict(name=NAME, reply=True, args=dict(think_nya={"text": "NEVER"})),
                dict(name="other", reply=True, args=args),
                dict(name=NAME, reply=False, args=args),
            ]
        )
        request = dict(
            tools=[decl, dict(name="other", parameters=schema)],
            contexts=[dict(name=NAME, args=args)],
        )
        detail = clean_trace(dict(request=request, output=output))
        tools = detail["request"]["tools"]
        self.assertEqual(tools[0]["parameters"], schema)
        self.assertEqual(tools[1]["parameters"]["properties"]["think_nya"], HIDDEN)
        self.assertEqual(detail["request"]["contexts"][0]["args"]["think_nya"], HIDDEN)
        values = [c["args"].get("think_nya", "absent") for c in detail["output"]["calls"]]
        self.assertEqual(
            values,
            [args["think_nya"], "", None, "absent", "token=" + HIDDEN, HIDDEN, HIDDEN, HIDDEN],
        )
        self.assertEqual(clean_trace(detail), detail)
        self.assertEqual(clean(args)["think_nya"], HIDDEN)
        self.assertNotIn("NEVER", str(detail))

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
