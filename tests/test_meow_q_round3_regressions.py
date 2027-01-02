"""Task Q Round 3 independent black-box regressions covering Codex Round 2 findings (R1-R8)."""

import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI
from astrbot_plugin_tavern import bridge
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.streaming import Batch, Delivery

NAME = "soliumbra_reply"


def _lookup(key, cid=None):
    return {
        "functionCall": {
            "name": "lookup_book",
            "args": {"book": key},
            **({"id": cid} if cid else {}),
        }
    }


def _speech(content, cid=None):
    return {
        "functionCall": {
            "name": NAME,
            "args": {"game_content": content},
            **({"id": cid} if cid else {}),
        }
    }


async def _single(item):
    yield item


A = "<game>第一句</game>"
B = "<game>第二句</game>"
CLOSE = "<summary>两条已经说完</summary><comment>两条留言</comment>"


class TestMeowQRound3Wire(unittest.IsolatedAsyncioTestCase):
    async def _exercise(self, first, *, direct=True, intermediate=True, follow=None):
        requests, executed, sent, traces = [], [], [], []

        async def endpoint(request):
            requests.append(await request.json())
            parts = (
                first
                if len(requests) == 1
                else (
                    follow
                    if follow is not None
                    else [_speech("<game>查完了</game>" + CLOSE, "end")]
                )
            )
            body = {
                "candidates": [
                    {"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}
                ]
            }
            if "streamGenerateContent" in request.path:
                return web.Response(
                    content_type="text/event-stream",
                    text="data: " + json.dumps(body, ensure_ascii=False) + "\n\n",
                )
            return web.json_response(body)

        app = web.Application()
        app.router.add_post("/{p:.*}", endpoint)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)

        provider = ProviderGoogleGenAI(
            {
                "id": "mock_r3",
                "model": "gemini-q",
                "key": ["test"],
                "api_base": str(server.make_url("/")),
                "type": "googlegenai_chat_completion",
                "modalities": ["text", "tool_use"],
            },
            {},
        )
        self.addAsyncCleanup(provider.terminate)

        async def handler(event, book: str):
            executed.append(book)
            return "RESULT_" + book

        async def send(chain):
            sent.append(chain.chain[0].text)

        tool = FunctionTool(
            name="lookup_book",
            description="查询书籍",
            parameters={
                "type": "object",
                "properties": {"book": {"type": "string"}},
                "required": ["book"],
            },
            handler=handler,
        )
        req = ProviderRequest(prompt="查甲和乙", func_tool=ToolSet(tools=[tool]))
        req.conversation = NS(cid="cid_r3", token_usage=0)
        delivery = Delivery(NS(send=send), self.id(), lambda: None, 500) if direct else None
        if direct:
            delivery.interval = 0
            self.addCleanup(delivery.cancel)
        turn = Turn(
            {"force_reply": True, "summaries": "可选", "intermediate_reply": intermediate},
            "q_r3_fake",
            {"id": "110011", "name": "甲"},
            req.extra_user_content_parts,
            "cid_r3",
            provider,
            request=req,
            delivery=delivery,
            expressions={},
        )
        b = bridge.Bridge()
        self.addCleanup(b.close)
        self.assertTrue(b.start(turn))
        orig_complete = b.complete

        def observe(t, reply, *args, **kwargs):
            result = orig_complete(t, reply, *args, **kwargs)
            f = t.reply_flow.result()
            traces.append(
                (
                    reply.completion_text,
                    list(reply.tools_call_args),
                    f.has_closing_pair,
                    f.summary,
                    f.comment,
                )
            )
            return result

        runner = ToolLoopAgentRunner()
        with patch.object(b, "complete", observe):
            await runner.reset(
                provider=provider,
                fallback_providers=[],
                request=req,
                run_context=ContextWrapper(context=NS(event=NS())),
                tool_executor=FunctionToolExecutor(),
                agent_hooks=BaseAgentRunHooks(),
                streaming=False,
                request_max_retries=1,
            )
            async for _ in runner.step_until_done(max_step=4):
                pass
        self.assertTrue(requests and traces)
        return NS(requests=requests, executed=executed, sent=sent, records=traces, turn=turn)

    async def test_mixed_repeated_reply_id_keeps_distinct_identical_bubbles(self):
        for direct in (True, False):
            with self.subTest(direct=direct):
                d = await self._exercise(
                    [_speech(A, "f"), _speech(A, "f"), _speech(A, "g"),
                     _lookup("A", "q"), _speech(B)],
                    direct=direct,
                )
                self.assertEqual(d.executed, ["A"])
                self.assertEqual(d.records[0][0], "第一句\n第一句\n第二句")
                self.assertEqual(
                    [a["game_content"] for a in d.records[0][1] if "game_content" in a],
                    [A, A, B],
                )
                if direct:
                    self.assertEqual(d.sent, ["第一句", "第一句", "第二句", "查完了"])
                self.assertNotIn("未发送", str(d.requests[1]["contents"][-1]))

    async def test_suppressed_transition_and_format_retry_discard_old_notes(self):
        stale = "<summary>查询前的旧摘要</summary><options>旧选项</options>"
        for direct in (True, False):
            for first in ([_speech(A + stale), _lookup("A")], [_speech(stale)]):
                with self.subTest(direct=direct, count=len(first)):
                    d = await self._exercise(
                        first, direct=direct, intermediate=False, follow=[_speech(B)]
                    )
                    self.assertEqual(d.records[-1], ("第二句", [], False, "", ""))
                    self.assertEqual(d.turn.reply_flow.result().options, "")
                    self.assertNotIn("旧", str(d.turn.pending))
                    self.assertEqual(d.sent, ["第二句"] if direct else [])

    async def test_r1_control_distinct_ids(self):
        d = await self._exercise([_speech(A, "r1"), _lookup("A", "a"), _lookup("B", "b")])
        self.assertEqual(d.executed, ["A", "B"])
        self.assertIn("RESULT_B", str(d.requests[1]))

    async def test_r1_no_id_two_different_queries_plus_speech(self):
        d = await self._exercise([_speech(A), _lookup("A"), _lookup("B")])
        self.assertEqual(d.executed, ["A", "B"])
        self.assertIn("RESULT_A", str(d.requests[1]))
        self.assertIn("RESULT_B", str(d.requests[1]))

    async def test_r1_control_no_id_two_queries_without_speech(self):
        d = await self._exercise([_lookup("A"), _lookup("B")])
        self.assertEqual(d.executed, ["A", "B"])
        self.assertIn("RESULT_A", str(d.requests[1]))
        self.assertIn("RESULT_B", str(d.requests[1]))

    async def test_r2_no_id_mixed_tool_before_two_replies(self):
        d = await self._exercise([_lookup("A", "l"), _speech(A), _speech(B)])
        self.assertEqual(d.sent, ["第一句", "第二句", "查完了"])
        self.assertEqual(d.records[0][0], "第一句\n第二句")
        self.assertEqual(
            [a["game_content"] for a in d.records[0][1] if "game_content" in a], [A, B]
        )

    async def test_r4_host_path_duplicate_id_only_real_calls(self):
        d = await self._exercise([_lookup("A", "same"), _lookup("A", "same")], direct=False)
        self.assertEqual(d.executed, ["A"])

    async def test_r5_host_path_no_id_two_replies_and_metadata(self):
        d = await self._exercise([_speech(A), _speech(B), _speech(CLOSE)], direct=False)
        self.assertEqual(d.records[0][0], "第一句\n第二句")
        self.assertTrue(d.records[0][2], d.records[0])
        self.assertEqual(d.records[0][3:], ("两条已经说完", "两条留言"))

    async def test_r5_control_direct_no_id_two_replies_and_metadata(self):
        d = await self._exercise([_speech(A), _speech(B), _speech(CLOSE)], direct=True)
        self.assertEqual(d.sent, ["第一句", "第二句"])
        self.assertTrue(d.records[0][2], d.records[0])
        self.assertEqual(d.records[0][3:], ("两条已经说完", "两条留言"))


class TestMeowQRound3Boundaries(unittest.IsolatedAsyncioTestCase):
    async def _run_reply(self, *blocks):
        b = bridge.Bridge()
        self.addCleanup(b.close)
        turn = Turn({"history_clean": "轻度"}, "q_r3_b_fake", {}, [], "cid_r3_b", None)
        b.preset.project(turn, [{"role": "user", "content": "纸船"}], True)
        delivered = []

        async def send(chain):
            delivered.append(chain.chain[0].text)

        turn.delivery = Delivery(NS(send=send), self.id(), lambda: None)
        turn.delivery.interval = 0
        self.addCleanup(turn.delivery.cancel)
        turn.batch = Batch(turn)
        reply = LLMResponse(
            "tool",
            tools_call_name=[NAME] * len(blocks),
            tools_call_ids=[f"id_{i}" for i in range(len(blocks))],
            tools_call_args=[{"game_content": blk} for blk in blocks],
        )
        await turn.batch.consume(_single(reply))
        b.complete(turn, reply, can_retry=False)
        f = turn.reply_flow.result()
        note = turn.pending[1] if turn.pending else {}
        return delivered, f, note

    async def test_r3_do_not_mix_prior_pair_with_late_single(self):
        _, f, note = await self._run_reply(
            "<game>纸船</game><summary>第一份摘要</summary><comment>第一份留言</comment>",
            "<summary>另一份摘要</summary>",
        )
        if f.has_closing_pair:
            self.assertEqual(
                (note.get("summary"), note.get("extras", {}).get("comment")),
                ("第一份摘要", "第一份留言"),
            )

    async def test_r3_control_new_body_invalidates_pair(self):
        _, f, note = await self._run_reply(
            "<game>纸船</game><summary>第一份摘要</summary><comment>第一份留言</comment>",
            "<game>风筝</game>",
        )
        self.assertFalse(f.has_closing_pair)
        self.assertNotIn("第一份", str(note))

    async def test_r6_malformed_hidden_close_isolates_private_and_keeps_public(self):
        sent, _, _ = await self._run_reply(
            "<think_nya>草稿</think_nya broken><game>PRIVATE</game></think_nya><game>公开</game>"
        )
        self.assertNotIn("PRIVATE", str(sent))
        self.assertEqual(sent, ["公开"])

    async def test_r7_malformed_game_close_must_not_send(self):
        sent, _, _ = await self._run_reply("<game>不完整</game broken>")
        self.assertEqual(sent, [])

    async def test_r8_malformed_pair_close_must_not_close(self):
        _, f, _ = await self._run_reply(
            "<game>回复</game><summary>摘要</summary broken><comment>留言</comment>"
        )
        self.assertFalse(f.has_closing_pair)

    async def test_whitespace_closing_tags_and_malformed_opening_controls(self):
        sent, f, note = await self._run_reply(
            "<think_nya>内心  </think_nya  ><game>白纸船</game >"
            "<summary>合法摘要</summary ><comment>合法留言</comment  >"
        )
        self.assertEqual(sent, ["白纸船"])
        self.assertTrue(f.has_closing_pair)
        self.assertEqual(note.get("summary"), "合法摘要")
        self.assertEqual(note.get("extras", {}).get("comment"), "合法留言")

        sent2, _, _ = await self._run_reply(
            "<think_nya broken><game>PRIVATE</game></think_nya><game>公开</game>"
        )
        self.assertEqual(sent2, ["公开"])


if __name__ == "__main__":
    unittest.main()
