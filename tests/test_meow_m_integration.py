"""Integration tests for M fixes: precise streaming dedup & pure tool_calls replay."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.main import TURN, Tavern
from astrbot_plugin_tavern.preset import Preset, Turn, digest, dumps
from astrbot_plugin_tavern.reply_flow import ReplyFlow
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

    async def test_tavern_prepare_loads_ledger_skips_for_32_pair_history(self):
        """(a) Tavern.prepare populates turn.skipped so cleared legacy 1-12 stays blocked."""
        import asyncio

        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "notes.sqlite3")
            history = [
                {"role": role, "content": f"{role}-{i}"}
                for i in range(32)
                for role in ("user", "assistant")
            ] + [{"role": "user", "content": "第33句"}]
            cid = "cid_skip"
            bot = "901"
            origin = "demo:GroupMessage:456"
            scope = digest("mode_" + digest(bot, origin), cid)
            keys = [digest(scope, f"user-{i}", f"assistant-{i}") for i in range(12)]
            legacy_12 = digest(keys)
            db.clear(scope, [legacy_12])

            provider = SimpleNamespace(provider_config={})
            context = Mock()
            context.get_using_provider_async = AsyncMock(return_value=provider)
            context.get_config.return_value = {"provider_settings": {}}
            plugin = SimpleNamespace(
                current=AsyncMock(return_value=("开启", "", "猫神引导")),
                bridge=SimpleNamespace(start=Mock(return_value=True)),
                context=context,
                config={"ledger": True, "archive": "高", "chapters": True},
                ledger=db,
                lock=asyncio.Lock(),
            )
            event = Mock(
                message_obj=SimpleNamespace(raw_message={}, timestamp=1000, group=None),
                unified_msg_origin=origin,
            )
            event.get_extra.return_value = None
            event.get_platform_name.return_value = "aiocqhttp"
            event.get_self_id.return_value = bot
            event.get_group_id.return_value = "456"
            event.get_sender_id.return_value = "123"
            event.get_sender_name.return_value = "小雨"
            event.get_messages.return_value = []
            req = SimpleNamespace(
                conversation=SimpleNamespace(cid=cid),
                extra_user_content_parts=[],
                contexts=[],
            )
            await Tavern.prepare(plugin, event, req)
            name, turn = event.set_extra.call_args.args
            self.assertEqual(name, TURN)
            self.assertIn(legacy_12, turn.skipped)

            Preset().project(turn, history, True)
            self.assertEqual(turn.gaps, {})

    async def test_tavern_finish_voids_candidate_notes_on_delivery_failure(self):
        """(b) Tavern.finish must not persist stale XYZ summary/comment/options after failure."""
        import asyncio

        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "notes.sqlite3")
            flow = ReplyFlow()
            req_id = flow.begin_request()
            flow.complete_call(
                "call_1",
                {
                    "game_content": (
                        "<game>第一句</game>"
                        "<game>第二句XYZ</game>"
                        "<summary>候选总结XYZ</summary>"
                        "<comment>候选留言XYZ</comment>"
                        "<options>候选选项XYZ</options>"
                    )
                },
                tool_name="soliumbra_reply",
                request_id=req_id,
            )
            # Mark first sent, second failed
            flow.bubbles[0]["status"] = "sent"
            flow.bubbles[1]["status"] = "failed"

            last = {"storage": "待写入", "summary_chars": 7}
            turn = Turn({"ledger": True}, "scope_fail", {}, [], "cid_fail", None)
            turn.reply_flow = flow
            turn.steps = [last]
            turn.pending = (
                "row_fail",
                {
                    "state": {},
                    "summary": "候选总结XYZ",
                    "extras": {"comment": "候选留言XYZ", "options": "候选选项XYZ"},
                },
            )
            save_mock = Mock(wraps=db.save)
            plugin = SimpleNamespace(
                lock=asyncio.Lock(),
                ledger=SimpleNamespace(save=save_mock),
                chapters=SimpleNamespace(submit=Mock()),
                bridge=SimpleNamespace(finish=Mock()),
                record=Mock(),
            )
            event = Mock(unified_msg_origin="demo:FriendMessage:1")
            event.get_extra.return_value = turn
            event.get_self_id.return_value = "901"

            await Tavern.finish(
                plugin,
                event,
                None,
                SimpleNamespace(role="assistant", completion_text="第一句"),
            )
            save_mock.assert_called_once()
            self.assertFalse(last["has_closing_pair"])
            self.assertEqual(last["summary_chars"], 0)
            saved = db.read("scope_fail")["row_fail"]
            self.assertEqual(saved["summary"], "")
            self.assertNotIn("extras", saved)
            self.assertNotIn("XYZ", dumps(saved))

    def test_mixed_batch_intermediate_reply_off_drops_unsent_transition(self):
        """When intermediate_reply=False in a mixed batch, unsent speech must not leak."""
        from astrbot_plugin_tavern.bridge import Bridge
        from astrbot_plugin_tavern.speech import ReplyAckTool

        b = Bridge()
        t = Turn(
            {"intermediate_reply": False}, "s_mix_off", {}, [], "cid_mix_off", None
        )
        t.structured = True
        t.say = ReplyAckTool()
        t.batch = SimpleNamespace(
            flow=ReplyFlow(),
            request_id="req_mix_off",
            rows=[],
            _done_ids=set(),
            _done_pos=set(),
            comments=0,
            received_ms=None,
            interrupted=False,
        )
        t.reply_flow = t.batch.flow
        resp = LLMResponse(
            "tool",
            tools_call_name=["soliumbra_reply", "lookup_library"],
            tools_call_args=[
                {"game_content": "<game>未发出的过渡语</game>"},
                {"q": "开放时间"},
            ],
            tools_call_ids=["rep_1", "tool_1"],
        )
        b.complete(t, resp)
        self.assertEqual(resp.completion_text, "")
        self.assertEqual(resp.tools_call_args[0], {"game_content": ""})
        self.assertEqual(resp.tools_call_name, ["soliumbra_reply", "lookup_library"])
        self.assertEqual(resp.tools_call_ids, ["rep_1", "tool_1"])

    def test_mixed_batch_preserves_legitimate_duplicate_bubble_texts(self):
        """Two identical bubbles: keep both when both sent, keep one when second fails."""
        from astrbot_plugin_tavern.bridge import Bridge
        from astrbot_plugin_tavern.speech import ReplyAckTool

        for statuses, expected_text, expected_gc in (
            (["sent", "sent"], "等等\n等等", "<game>等等</game><game>等等</game>"),
            (["sent", "failed"], "等等", "<game>等等</game>"),
        ):
            b = Bridge()
            flow = ReplyFlow()
            t = Turn({"intermediate_reply": True}, "s_dup", {}, [], "cid_dup", None)
            t.structured = True
            t.say = ReplyAckTool()
            req_id = flow.begin_request()
            _, rows, _ = flow.complete_call(
                "rep_dup",
                {"game_content": "<game>等等</game><game>等等</game>"},
                tool_name="soliumbra_reply",
                request_id=req_id,
            )
            for row, status in zip(rows, statuses):
                row["status"] = status
            t.batch = SimpleNamespace(
                flow=flow,
                request_id=req_id,
                rows=rows,
                _done_ids={"rep_dup"},
                _done_pos={0},
                comments=0,
                received_ms=None,
                interrupted=False,
            )
            t.reply_flow = flow
            resp = LLMResponse(
                "tool",
                tools_call_name=["soliumbra_reply", "lookup_library"],
                tools_call_args=[
                    {"game_content": "<game>等等</game><game>等等</game>"},
                    {},
                ],
                tools_call_ids=["rep_dup", "tool_dup_1"],
            )
            b.complete(t, resp)
            self.assertEqual(resp.completion_text, expected_text)
            self.assertEqual(resp.tools_call_args[0], {"game_content": expected_gc})
            self.assertIn("lookup_library", resp.tools_call_name)

    def test_nonstream_complete_dedups_repeated_real_tool_id_keeps_distinct(self):
        """Non-stream Bridge.complete deduplicates repeated real IDs and keeps distinct IDs."""
        from astrbot_plugin_tavern.bridge import Bridge
        from astrbot_plugin_tavern.speech import ReplyAckTool

        b = Bridge()
        t = Turn({}, "s_id_dedup", {}, [], "cid_id_dedup", None)
        t.structured = True
        t.say = ReplyAckTool()
        resp = LLMResponse(
            "tool",
            tools_call_name=[
                "soliumbra_reply",
                "lookup_library",
                "lookup_library",
                "lookup_library",
                "lookup_library",
            ],
            tools_call_args=[
                {"game_content": "<game>我查一下</game>"},
                {"k": "dup"},
                {"k": "dup_ignored"},
                {},
                {},
            ],
            tools_call_ids=["rep_1", "tool_dup", "tool_dup", "tool_a", "tool_b"],
        )
        b.complete(t, resp)
        self.assertEqual(
            resp.tools_call_ids, ["rep_1", "tool_dup", "tool_a", "tool_b"]
        )
        self.assertEqual(resp.tools_call_args[1], {"k": "dup"})
        self.assertEqual(resp.tools_call_args[2:], [{}, {}])
