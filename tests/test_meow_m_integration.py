"""Integration tests for M fixes: precise streaming dedup & pure tool_calls replay."""

import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.preset import Preset, Turn, dumps
from astrbot_plugin_tavern.streaming import Batch, Delivery


class _FakeFC:
    def __init__(self, name, args=None, *, id=None, partial_args=None, will_continue=False):
        self.name = name
        self.args = args
        self.id = id
        self.partial_args = partial_args
        self.will_continue = will_continue


class _FakePart:
    def __init__(self, fc, *, thought=False):
        self.function_call = fc
        self.thought = thought


class _FakeChunk:
    def __init__(self, parts):
        self.candidates = [SimpleNamespace(content=SimpleNamespace(parts=parts))]
        self.usage_metadata = None


async def _aiter(items):
    for item in items:
        yield item


class MeowMIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def _batch(self):
        event = SimpleNamespace(send=AsyncMock())
        turn = Turn({"intermediate_reply": True}, "s_m", {}, [], "cid_m", None)
        turn.delivery = Delivery(event, "s_m", lambda: None)
        return event, turn, Batch(turn)

    async def test_stream_partial_args_then_complete_in_consume_sends_once(self):
        """(a) collect sees only partial_args/will_continue; consume delivers full call."""
        event, turn, batch = self._batch()
        partial_chunk = _FakeChunk(
            [
                _FakePart(
                    _FakeFC(
                        "soliumbra_reply",
                        id=None,
                        partial_args='{"game_content":"<game>你',
                        will_continue=True,
                    )
                )
            ]
        )
        collected = [c async for c in batch.collect(_aiter([partial_chunk]))]
        self.assertEqual(len(collected), 1)
        self.assertEqual(batch.rows, [])

        final_resp = LLMResponse(
            "tool",
            tools_call_name=["soliumbra_reply"],
            tools_call_args=[{"game_content": "<game>你好</game>"}],
            tools_call_ids=["host-uuid-1"],
        )
        out = await batch.consume(_aiter([final_resp]))
        self.assertIs(out, final_resp)
        self.assertEqual([r["text"] for r in batch.rows], ["你好"])
        self.assertEqual(event.send.await_count, 1)

    async def test_stream_complete_without_id_then_consume_with_host_uuid_sends_once(self):
        """(b) collect sees complete call with id=None; consume carries host UUID."""
        event, turn, batch = self._batch()
        complete_chunk = _FakeChunk(
            [
                _FakePart(
                    _FakeFC(
                        "soliumbra_reply",
                        args={"game_content": "<game>花开了</game>"},
                        id=None,
                    )
                )
            ]
        )
        collected = [c async for c in batch.collect(_aiter([complete_chunk]))]
        self.assertEqual(len(collected), 1)
        self.assertEqual([r["text"] for r in batch.rows], ["花开了"])

        final_resp = LLMResponse(
            "tool",
            tools_call_name=["soliumbra_reply"],
            tools_call_args=[{"game_content": "<game>花开了</game>"}],
            tools_call_ids=["host-uuid-2"],
        )
        await batch.consume(_aiter([final_resp]))
        self.assertEqual([r["text"] for r in batch.rows], ["花开了"])
        self.assertEqual(event.send.await_count, 1)

    async def test_stream_first_call_collected_second_only_in_consume(self):
        """collect sees pos 0; consume has pos 0 (deduped) + pos 1 (queued)."""
        event, turn, batch = self._batch()
        chunk = _FakeChunk(
            [
                _FakePart(
                    _FakeFC(
                        "soliumbra_reply",
                        args={"game_content": "<game>第一句</game>"},
                        id=None,
                    )
                )
            ]
        )
        _ = [c async for c in batch.collect(_aiter([chunk]))]
        final_resp = LLMResponse(
            "tool",
            tools_call_name=["soliumbra_reply", "soliumbra_reply"],
            tools_call_args=[
                {"game_content": "<game>第一句</game>"},
                {"game_content": "<game>第二句</game>"},
            ],
            tools_call_ids=["uuid-a", "uuid-b"],
        )
        await batch.consume(_aiter([final_resp]))
        self.assertEqual([r["text"] for r in batch.rows], ["第一句", "第二句"])
        self.assertEqual(event.send.await_count, 2)

    def test_pure_tool_calls_history_soliumbra_reply_and_legacy_say(self):
        """Pure tool_calls assistant history turns replay cleanly and never mutate input."""
        for tool_name, args_obj in (
            (
                "soliumbra_reply",
                {
                    "think_nya": "绝不泄露",
                    "game_content": (
                        "<game>我刚才顺手折的</game>"
                        "<summary>折纸船</summary>"
                        "<comment>有点歪</comment>"
                        "<options>再折一个</options>"
                    ),
                },
            ),
            (
                "say",
                {
                    "text": "我刚才顺手折的",
                    "summary": "折纸船",
                    "comment": "有点歪",
                    "options": "再折一个",
                },
            ),
        ):
            raw_history = [
                {"role": "user", "content": "这是什么？"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "prev_1",
                            "type": "function",
                            "function": {
                                "name": tool_name,
                                "arguments": json.dumps(args_obj, ensure_ascii=False),
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "name": tool_name,
                    "tool_call_id": "prev_1",
                    "content": "",
                },
                {"role": "user", "content": "好看！"},
            ]
            snapshot = copy.deepcopy(raw_history)
            for level, expect_summary, expect_comment, expect_options in (
                ("轻度", True, True, True),
                ("标准", False, True, False),
                ("深度", False, False, False),
            ):
                t = Turn(
                    {"history_clean": level, "summaries": "可选"},
                    "s_hist",
                    {},
                    [],
                    "cid_h",
                    None,
                )
                projected = Preset().project(t, raw_history, True)
                self.assertEqual(raw_history, snapshot)
                wire = dumps(projected)
                self.assertNotIn("绝不泄露", wire)
                self.assertIn("我刚才顺手折的", wire)
                # Q1 and Q2 must stay in separate turns: Q2 follows the replayed reply tool response.
                reply_resp = next(
                    json.loads(m["content"])
                    for m in projected
                    if m.get("role") == "tool" and m.get("name") == "soliumbra_reply"
                )
                self.assertEqual(reply_resp.get("user_input"), "好看！")
                sync = next(
                    json.loads(m["content"])
                    for m in projected
                    if m.get("tool_call_id") == "call_sync_final"
                )
                self.assertNotIn("messages", sync)
                # Check 3-tier replay content
                hist_call = next(
                    m["tool_calls"][0]["function"]["arguments"]
                    for m in projected
                    if m.get("tool_calls")
                    and m["tool_calls"][0]["function"]["name"] == "soliumbra_reply"
                )
                gc = json.loads(hist_call)["game_content"]
                self.assertEqual("<summary>" in gc, expect_summary, (tool_name, level))
                self.assertEqual("<comment>" in gc, expect_comment, (tool_name, level))
                self.assertEqual("<options>" in gc, expect_options, (tool_name, level))
