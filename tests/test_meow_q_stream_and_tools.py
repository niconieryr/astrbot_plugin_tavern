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
            {
                "id": "q_gemini",
                "model": "gemini-q",
                "key": ["test"],
                "api_base": str(server.make_url("/")),
                "type": "googlegenai_chat_completion",
                "modalities": ["text", "tool_use"],
            },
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
        b1, b2, b3 = {"text": "第一句"}, {"text": "第二句"}, {"text": "第三句"}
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
        self.delivery.enqueue({"text": "A1"})
        await self.first_delivered.wait()
        next_turn.enqueue({"text": "A2"})
        other.enqueue({"text": "B1"})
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

    # T09: real closing-pair revocation on follow-up body & real tool, then re-closing
    def test_t09_closing_pair_revoked_by_new_body_and_real_tool_then_reclosed(self):
        from astrbot_plugin_tavern.reply_flow import ReplyFlow

        flow = ReplyFlow()
        flow.begin_request("req_1")
        accepted, rows1, _ = flow.complete_call(
            "c1",
            {
                "game_content": (
                    "<game>第一句</game>"
                    "<summary>旧总结。</summary>"
                    "<comment>旧留言。</comment>"
                )
            },
            request_id="req_1",
        )
        self.assertTrue(accepted)
        self.assertEqual(len(rows1), 1)
        self.assertTrue(flow.result().has_closing_pair)

        # Follow-up body revokes previous closing pair
        flow.complete_call(
            "c2",
            {"game_content": "<game>补一句</game>"},
            request_id="req_1",
        )
        self.assertFalse(flow.result().has_closing_pair)

        # Re-close then receive a real tool call => revoked and stale notes cleared
        flow.complete_call(
            "c3",
            {"game_content": "<summary>中段总结。</summary><comment>中段留言。</comment>"},
            request_id="req_1",
        )
        self.assertTrue(flow.result().has_closing_pair)
        flow.record_real_tool("t1", "lookup_library", request_id="req_1")
        mid = flow.result()
        self.assertFalse(mid.has_closing_pair)
        self.assertEqual(mid.summary, "")
        self.assertEqual(mid.comment, "")

        # Next request after tool result re-closes with final group
        flow.begin_request("req_2")
        flow.complete_call(
            "c4",
            {
                "game_content": (
                    "<game>查询结果在这</game>"
                    "<summary>最终总结。</summary>"
                    "<comment>最终留言。</comment>"
                )
            },
            request_id="req_2",
        )
        end = flow.result()
        self.assertTrue(end.has_closing_pair)
        self.assertEqual(end.summary, "最终总结。")
        self.assertEqual(end.comment, "最终留言。")

    # T11: incomplete closing (single summary / single comment), no cross-call combine, annotation-only, summaries off
    def test_t11_incomplete_closing_annotation_only_and_summary_off(self):
        from astrbot_plugin_tavern.clean import history_extras
        from astrbot_plugin_tavern.reply_flow import ReplyFlow

        # Cross-call <summary> then <comment> must NOT combine into has_closing_pair=True
        flow = ReplyFlow()
        flow.begin_request("req_a")
        flow.complete_call("c1", {"game_content": "<game>好呀</game><summary>仅总结</summary>"}, request_id="req_a")
        self.assertFalse(flow.result().has_closing_pair)
        self.assertEqual(flow.result().summary, "仅总结")
        flow.complete_call("c2", {"game_content": "<comment>仅留言</comment>"}, request_id="req_a")
        res = flow.result()
        self.assertFalse(res.has_closing_pair)
        self.assertEqual(res.comment, "仅留言")

        # Annotation-only single call with both tags closes without bubbles
        flow2 = ReplyFlow()
        flow2.begin_request("req_b")
        flow2.complete_call(
            "c_only",
            {"game_content": "<summary>独立总结</summary><comment>独立留言</comment>"},
            request_id="req_b",
        )
        res2 = flow2.result()
        self.assertTrue(res2.has_closing_pair)
        self.assertEqual(res2.deliveries, [])

        # summaries="关闭" omits summary from replay
        extras = history_extras({"history_clean": "轻度", "summaries": "关闭"}, "应省略", {"comment": "保留留言"})
        self.assertNotIn("summary", extras)
        self.assertEqual(extras.get("comment"), "保留留言")

    # T14: external soliumbra_reply conflict preserved, context conflict falls back to text, plain mode omits reply tool
    def test_t14_external_tool_conflict_context_conflict_and_plain_fallback(self):
        from astrbot_plugin_tavern.speech import install

        async def ext_handler(event):
            return "external_ok"

        ext_reply = FunctionTool(
            name="soliumbra_reply",
            description="外部同名工具",
            parameters={"type": "object", "properties": {}},
            handler=ext_handler,
        )
        shared_tools = ToolSet(tools=[ext_reply])
        req = ProviderRequest(prompt="测试冲突", func_tool=shared_tools)
        turn = Turn(
            {"structured": True, "intermediate_reply": True},
            "q_t14_conflict",
            {"id": "100001", "name": "甲"},
            [],
            "q_cid",
            None,
            request=req,
        )
        install(turn)
        # External soliumbra_reply must NOT be replaced
        self.assertIs(req.func_tool.get_tool("soliumbra_reply"), ext_reply)

        # Plain-text mode (structured=False) must NOT install soliumbra_reply
        real_tool = FunctionTool(
            name="lookup_weather",
            description="查天气",
            parameters={"type": "object", "properties": {}},
            handler=ext_handler,
        )
        plain_tools = ToolSet(tools=[real_tool])
        plain_req = ProviderRequest(prompt="测试纯文本", func_tool=plain_tools)
        plain_turn = Turn(
            {"structured": False, "intermediate_reply": True},
            "q_t14_plain",
            {"id": "100001", "name": "甲"},
            [],
            "q_cid",
            None,
            request=plain_req,
        )
        install(plain_turn)
        self.assertIsNone(plain_req.func_tool.get_tool("soliumbra_reply"))

        # External context tool conflict triggers text projection (no synthetic context tool calls)
        ctx_tools = ToolSet(
            tools=[
                FunctionTool(
                    name="context",
                    description="外部 context 工具",
                    parameters={"type": "object", "properties": {}},
                    handler=ext_handler,
                )
            ]
        )
        ctx_req = ProviderRequest(prompt="测试 context 冲突", func_tool=ctx_tools)
        ctx_turn = Turn(
            {"force_reply": True},
            "q_t14_ctx",
            {"id": "100001", "name": "甲"},
            [],
            "q_cid",
            None,
            request=ctx_req,
        )
        from astrbot_plugin_tavern.preset import Preset

        projected = Preset().project(ctx_turn, [{"role": "user", "content": "你好"}], False)
        synth_calls = [
            c
            for m in projected
            for c in m.get("tool_calls", [])
            if c.get("function", {}).get("name") == "context"
        ]
        self.assertEqual(synth_calls, [])


if __name__ == "__main__":
    unittest.main()
