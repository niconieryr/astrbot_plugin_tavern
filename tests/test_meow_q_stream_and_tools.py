"""Task Q independent black-box acceptance tests: T08-T12 & T14 (streaming, real tools, delivery)."""

import asyncio
import json
import unittest
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import ProviderRequest
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.main import fallback_providers
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.streaming import Batch, Delivery


def _reply_fc(game_content, think_nya="", call_id="c1"):
    return {
        "functionCall": {
            "id": call_id,
            "name": "soliumbra_reply",
            "args": {"think_nya": think_nya, "game_content": game_content},
        }
    }


def _tool_fc(name, call_id="t1"):
    return {"functionCall": {"id": call_id, "name": name, "args": {}}}


class TestMeowQStreamAndTools(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent = []
        self.seen_requests = []
        self.executed_tools = []
        self.first_delivered = asyncio.Event()
        self.stream_closed_at_first_delivery = None
        self.stream_closed = False
        self.event = Mock()

        async def send(chain):
            if not self.first_delivered.is_set():
                self.stream_closed_at_first_delivery = self.stream_closed
            self.sent.append((chain.chain[0].text, monotonic()))
            self.first_delivered.set()

        self.event.send = send
        self.delivery = Delivery(self.event, "meow_q_demo", lambda: None, 500)
        self.addCleanup(self.delivery.cancel)

    # T08 + T10: mock SSE server asserts soliumbra_reply only, no chapter param,
    # bubble 1 sent BEFORE SSE closes, real tool executed exactly once with ID pairing
    async def test_t08_t10_stream_early_delivery_and_real_tool_once(self):
        async def endpoint(request):
            data = await request.json()
            self.seen_requests.append(data)
            decls = [
                d for t in data["tools"] for d in t.get("functionDeclarations", [])
            ]
            names = [d["name"] for d in decls]
            # v1.0: only soliumbra_reply declared, no say / soliumbra_say
            self.assertIn("soliumbra_reply", names)
            self.assertNotIn("say", names)
            self.assertNotIn("soliumbra_say", names)

            # v1.0: soliumbra_reply must NOT contain chapter parameter
            reply_decl = next(d for d in decls if d["name"] == "soliumbra_reply")
            props = reply_decl.get("parameters", {}).get("properties", {})
            self.assertIn("game_content", props)
            self.assertNotIn("chapter", props)

            # v1.0: sync must NOT contain chapter_request
            self.assertNotIn("chapter_request", json.dumps(data, ensure_ascii=False))

            out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await out.prepare(request)
            if len(self.seen_requests) == 1:
                # Call 1: intermediate speech before real tool
                chunk1 = {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [_reply_fc("<game>我查一下</game>", think_nya="HIDDEN_1", call_id="r1")],
                            }
                        }
                    ]
                }
                await out.write(("data: " + json.dumps(chunk1, ensure_ascii=False) + "\n\n").encode())
                # MUST deliver first bubble while SSE stream is still open!
                await asyncio.wait_for(self.first_delivered.wait(), 2.0)
                chunk2 = {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [_tool_fc("lookup_library", call_id="tool_lookup_42")],
                            }
                        }
                    ]
                }
                await out.write(("data: " + json.dumps(chunk2, ensure_ascii=False) + "\n\n").encode())
            else:
                # Verify real tool result is paired with call ID tool_lookup_42
                wire_text = json.dumps(data, ensure_ascii=False)
                self.assertIn("明天闭馆", wire_text)
                self.assertIn("tool_lookup_42", wire_text)
                chunk3 = {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    _reply_fc(
                                        "<game>明天闭馆诶</game>",
                                        think_nya="HIDDEN_2",
                                        call_id="r2",
                                    ),
                                    _reply_fc(
                                        "<summary>对方问图书馆开放时间，查询后告知明天闭馆。</summary>"
                                        "<comment>下次记得提醒早点去。</comment>"
                                        "<tool_summary>调用 lookup_library，确认明天闭馆。</tool_summary>",
                                        call_id="r3",
                                    ),
                                ],
                            }
                        }
                    ]
                }
                await out.write(("data: " + json.dumps(chunk3, ensure_ascii=False) + "\n\n").encode())

            await out.write(b'data: {"candidates":[{"finishReason":"STOP"}]}\n\n')
            self.stream_closed = True
            await out.write_eof()
            return out

        app = web.Application()
        app.router.add_post("/{path:.*}", endpoint)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)

        provider = ProviderGoogleGenAI(
            dict(
                id="q_gemini",
                model="gemini-q",
                key=["test"],
                api_base=str(server.make_url("/")),
                type="googlegenai_chat_completion",
                modalities=["text", "tool_use"],
            ),
            {},
        )
        self.addAsyncCleanup(provider.terminate)

        async def lookup_handler(event):
            self.executed_tools.append("lookup_library")
            return "明天闭馆"

        tools = ToolSet(
            tools=[
                FunctionTool(
                    name="lookup_library",
                    description="查询图书馆开放时间",
                    parameters={"type": "object", "properties": {}},
                    handler=lookup_handler,
                )
            ]
        )
        bridge = Bridge()
        self.addCleanup(bridge.close)
        req = ProviderRequest(prompt="明天图书馆开吗", func_tool=tools)
        req.conversation = SimpleNamespace(cid="q_cid", token_usage=0)
        turn = Turn(
            {"force_reply": True, "summaries": "必填", "intermediate_reply": True},
            "q_scope_stream",
            {"id": "100001", "name": "林小雨"},
            req.extra_user_content_parts,
            "q_cid",
            provider,
            request=req,
            delivery=self.delivery,
            expressions={},
        )
        self.assertTrue(bridge.start(turn, fallback_providers(SimpleNamespace(), {})))
        ctx = ContextWrapper(context=SimpleNamespace(event=Mock()))
        runner = ToolLoopAgentRunner()
        await runner.reset(
            provider=provider,
            fallback_providers=[],
            request=req,
            run_context=ctx,
            tool_executor=FunctionToolExecutor(),
            agent_hooks=BaseAgentRunHooks(),
            streaming=False,
            request_max_retries=1,
        )
        async for _ in runner.step_until_done(max_step=4):
            pass

        self.assertFalse(self.stream_closed_at_first_delivery, "Bubble 1 must be delivered BEFORE stream closes")
        self.assertEqual(self.executed_tools, ["lookup_library"], "Real tool must execute exactly once")
        self.assertEqual([t for t, _ in self.sent], ["我查一下", "明天闭馆诶"])
        joined_sent = "\n".join(t for t, _ in self.sent)
        self.assertNotIn("HIDDEN_1", joined_sent)
        self.assertNotIn("HIDDEN_2", joined_sent)
        self.assertNotIn("下次记得提醒早点去", joined_sent)

    # T12: Send failure stops subsequent bubbles in the same turn queue
    async def test_t12_send_failure_stops_queue(self):
        attempts = []

        async def fail_second(chain):
            text = chain.chain[0].text
            attempts.append(text)
            if len(attempts) == 2:
                raise RuntimeError("qq_send_failed")

        self.event.send = fail_second
        b1, b2, b3 = dict(text="第一句"), dict(text="第二句"), dict(text="第三句")
        self.delivery.enqueue(b1)
        self.delivery.enqueue(b2)
        self.delivery.enqueue(b3)
        await self.delivery.drain()
        self.assertEqual(b1["status"], "sent")
        self.assertEqual(b2["status"], "failed")
        self.assertEqual(b3["status"], "cancelled")
        self.assertEqual(attempts, ["第一句", "第二句"])

    # T12: Overlapping turns in same session stay ordered; different sessions do not block
    async def test_t12_session_fifo_and_cross_session_independence(self):
        other = Delivery(self.event, "meow_q_other", lambda: None, 500)
        next_turn = Delivery(self.event, "meow_q_demo", lambda: None, 500)
        self.delivery.enqueue(dict(text="A1"))
        await self.first_delivered.wait()
        next_turn.enqueue(dict(text="A2"))
        other.enqueue(dict(text="B1"))
        await asyncio.gather(self.delivery.drain(), other.drain(), next_turn.drain())
        texts = [t for t, _ in self.sent]
        self.assertEqual(texts[0], "A1")
        self.assertEqual(set(texts), {"A1", "B1", "A2"})
        self.assertLess(texts.index("A1"), texts.index("A2"))

    # T12: Interrupted stream preserves already queued bubble and sets interrupted flag
    async def test_t12_interrupted_stream_marks_partial(self):
        turn = SimpleNamespace(delivery=self.delivery, steps=[], config={}, provider=None)
        batch = Batch(turn)

        async def broken():
            batch.receive(
                SimpleNamespace(
                    name="soliumbra_reply",
                    args={"game_content": "<game>第一句</game>"},
                )
            )
            raise OSError("stream_cut")
            yield

        await batch.consume(broken())
        self.assertTrue(batch.interrupted)
        self.assertEqual([t for t, _ in self.sent], ["第一句"])

    # T09 / T11 / T14: reply_flow state machine contract verification (when C lands)
    def test_t09_t11_t14_reply_flow_module_contract(self):
        from astrbot_plugin_tavern import reply_flow

        # Verify module exposes turn-level state class/entry without side effects
        self.assertTrue(
            hasattr(reply_flow, "ReplyFlow") or hasattr(reply_flow, "TurnFlow"),
            "reply_flow must expose ReplyFlow or TurnFlow state machine",
        )


if __name__ == "__main__":
    unittest.main()
