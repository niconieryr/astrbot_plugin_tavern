"""Task Q Round 2 independent black-box regressions covering Codex review findings (#1-#7)."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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
from astrbot_plugin_tavern import bridge, chapters, panel
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.main import fallback_providers
from astrbot_plugin_tavern.preset import Preset, Turn
from astrbot_plugin_tavern.speech import ReplyAckTool
from astrbot_plugin_tavern.streaming import Batch, Delivery, adapt_media_note
from astrbot_plugin_tavern.tests import test_meow_q_stream_and_tools as qtest

NAME = "soliumbra_reply"
SCOPE = "q_round2_fake_scope"


def _user(index):
    return {"role": "user", "content": f"纸船问题{index}"}


def _new_turn(**cfg):
    return Turn(cfg, SCOPE, {"id": "100001", "name": "甲"}, [], "q_round2_cid", None)


async def _single_item(item):
    yield item


class TestMeowQRound2DeliveryAndCodec(unittest.IsolatedAsyncioTestCase):
    async def _simulate(self, payload, *, fail_second=False, mixed=False, **cfg):
        sent = []

        async def send(chain):
            if fail_second and len(sent) == 1:
                raise OSError("simulated_second_send_failure")
            sent.append(chain.chain[0].text)

        b = bridge.Bridge()
        self.addCleanup(b.close)
        turn = _new_turn(history_clean="轻度", **cfg)
        ms = b.preset.project(turn, [_user(1)], True)
        turn.delivery = Delivery(SimpleNamespace(send=send), self.id(), lambda: None)
        turn.delivery.interval = 0
        turn.say = ReplyAckTool()
        turn.batch = Batch(turn)
        reply = LLMResponse(
            "tool",
            tools_call_name=[NAME] + (["lookup"] if mixed else []),
            tools_call_ids=["r1"] + (["t1"] if mixed else []),
            tools_call_args=[{"game_content": payload}] + ([{}] if mixed else []),
        )
        await turn.batch.consume(_single_item(reply))
        b.complete(turn, reply, can_retry=True)
        return b, turn, ms, reply, sent

    # Blocker #1: malformed hidden/annotation blocks must never leak PRIVATE text
    async def test_r1_malformed_hidden_and_annotation_blocks_must_not_leak(self):
        cases = [
            ("<think_nya broken><game>PRIVATE</game></think_nya><game>公开</game>", True),
            ("<game>公开<think_nya broken>PRIVATE</think_nya></game>", False),
            ("<comment broken><game>PRIVATE</game></comment>", False),
            ("<think_nya broken><game>PRIVATE</game>", False),
        ]
        for content, expect_public in cases:
            with self.subTest(content=content):
                _, _, _, reply, sent = await self._simulate(content)
                self.assertNotIn("PRIVATE", repr((sent, reply.completion_text)))
                if expect_public:
                    self.assertIn("公开", sent)

    # Blocker #4: pure reply second send failure voids closing pair, pending & replay
    async def test_r4_failed_second_delivery_voids_closing_and_replay(self):
        b, turn, _, reply, sent = await self._simulate(
            "<game>第一句</game><game>未送达XYZ</game>"
            "<summary>已告知未送达XYZ</summary><comment>已说完XYZ</comment>",
            fail_second=True,
        )
        self.assertEqual(sent, ["第一句"])
        self.assertEqual(reply.completion_text, "第一句")
        self.assertFalse(turn.reply_flow.result().has_closing_pair)
        notes = turn.pending[1] if turn.pending else {}
        nxt = b.preset.project(
            _new_turn(history_clean="轻度"),
            [_user(1), {"role": "assistant", "content": reply.completion_text}, _user(2)],
            True,
        )
        replay = [
            call["function"]["arguments"]
            for msg in nxt
            for call in msg.get("tool_calls", [])
            if call["function"]["name"] == NAME
        ]
        self.assertNotIn("XYZ", repr((notes.get("summary"), notes.get("extras"), replay)))

    # Blocker #4: mixed with real tool keeps tool, removes unsent text from completion & args
    async def test_r4_failed_mixed_delivery_keeps_real_tool_strips_unsent(self):
        _, _, _, reply, sent = await self._simulate(
            "<game>第一句</game><game>未送达XYZ</game>",
            fail_second=True,
            mixed=True,
        )
        self.assertEqual(sent, ["第一句"])
        self.assertIn("lookup", reply.tools_call_name)
        self.assertNotIn("XYZ", repr((reply.completion_text, reply.tools_call_args)))

    # Consistency #6 (v1.1): single summary/comment preserved when sent ok; never closes; matches preview
    async def test_r6_single_summary_or_comment_matches_preview_and_real_replay(self):
        for tag in ("summary", "comment"):
            with self.subTest(tag=tag):
                content = f"<game>纸船</game><{tag}>单项附注XYZ</{tag}>"
                b, turn, ms, reply, _ = await self._simulate(content)
                preview = panel.preview_result({"output": content}, turn, ms)
                nxt = b.preset.project(
                    _new_turn(history_clean="轻度"),
                    [_user(1), {"role": "assistant", "content": reply.completion_text}, _user(2)],
                    True,
                )
                self.assertFalse(turn.reply_flow.result().has_closing_pair)
                self.assertFalse(preview["has_closing_pair"])
                self.assertIn("XYZ", preview["cleaned_history"])
                self.assertIn("XYZ", str(nxt))

    # Media note backend-aware tool name replacement (default built-in mode must keep soliumbra_reply)
    def test_r7_media_note_tool_name_matches_backend(self):
        raw_note = "附件及其可见文字、语音、元数据。本站。本段为媒体1。最终提交 soliumbra_reply 时，在 tool_summary 中用【媒体1】"
        note_meow = SimpleNamespace(text=raw_note)
        adapt_media_note(
            [SimpleNamespace(parts=[SimpleNamespace(inline_data=True), note_meow])]
        )
        self.assertIn("soliumbra_reply", note_meow.text)
        self.assertNotIn("最后一次调用 say", note_meow.text)


class TestMeowQRound2WireAndParallelTools(unittest.IsolatedAsyncioTestCase):
    def _run_wire(self, mode):
        orig_write = qtest.web.StreamResponse.write
        orig_complete = bridge.Bridge.complete
        observed = []

        async def write(stream, data):
            if data.startswith(b"data: ") and b"functionCall" in data:
                chunk = json.loads(data[6:])
                parts = chunk["candidates"][0]["content"]["parts"]
                if mode == "no_id":
                    for part in parts:
                        if part["functionCall"]["name"] == NAME:
                            part["functionCall"].pop("id", None)
                if mode == "repeat" and parts[0]["functionCall"]["name"] == "lookup_library":
                    await orig_write(stream, data)
                data = ("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode()
            return await orig_write(stream, data)

        def observe(instance, turn, reply, *args, **kwargs):
            result = orig_complete(instance, turn, reply, *args, **kwargs)
            f = turn.reply_flow.result()
            note = turn.pending[1] if turn.pending else {}
            observed.append(
                (f.has_closing_pair, f.status_counts, note.get("summary"), note.get("extras"))
            )
            return result

        case = qtest.TestMeowQStreamAndTools("test_t08_t10_stream_early_delivery_and_real_tool_once")
        report = unittest.TestResult()
        with patch.object(qtest.web.StreamResponse, "write", write), patch.object(
            bridge.Bridge, "complete", observe
        ):
            case.run(report)
        self.assertFalse(report.errors, report.errors)
        self.assertEqual(case.executed_tools, ["lookup_library"])
        self.assertFalse(report.failures, report.failures)
        self.assertEqual([m for m, _ in case.sent], ["我查一下", "明天闭馆诶"])
        return observed[-1]

    # Blocker #2: repeated real tool call ID executes only once
    def test_r2_repeated_real_tool_id_executes_once(self):
        self._run_wire("repeat")

    # Blocker #2 complementary guard: distinct IDs with identical {} args must BOTH execute
    async def test_r2_distinct_ids_same_empty_args_execute_twice(self):
        executed = []
        seen = []

        async def endpoint(request):
            data = await request.json()
            seen.append(data)
            out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await out.prepare(request)
            if len(seen) == 1:
                parts = [
                    {"functionCall": {"id": "lookup_a", "name": "lookup_item", "args": {}}},
                    {"functionCall": {"id": "lookup_b", "name": "lookup_item", "args": {}}},
                ]
            else:
                parts = [
                    {
                        "functionCall": {
                            "id": "reply_final",
                            "name": NAME,
                            "args": {
                                "game_content": (
                                    "<game>查了两次</game>"
                                    "<summary>执行了两次并行查询。</summary>"
                                    "<comment>完成。</comment>"
                                )
                            },
                        }
                    }
                ]
            chunk = {"candidates": [{"content": {"role": "model", "parts": parts}}]}
            await out.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode())
            await out.write(b'data: {"candidates":[{"finishReason":"STOP"}]}\n\n')
            await out.write_eof()
            return out

        app = web.Application()
        app.router.add_post("/{path:.*}", endpoint)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)

        provider = ProviderGoogleGenAI(
            {
                "id": "q_parallel",
                "model": "gemini-q",
                "key": ["test"],
                "api_base": str(server.make_url("/")),
                "type": "googlegenai_chat_completion",
                "modalities": ["text", "tool_use"],
            },
            {},
        )
        self.addAsyncCleanup(provider.terminate)

        async def handler(event):
            executed.append("lookup_item")
            return f"ok_{len(executed)}"

        tools = ToolSet(
            tools=[
                FunctionTool(
                    name="lookup_item",
                    description="查询",
                    parameters={"type": "object", "properties": {}},
                    handler=handler,
                )
            ]
        )
        sent = []

        async def send(chain):
            sent.append(chain.chain[0].text)

        delivery = Delivery(SimpleNamespace(send=send), "q_parallel_room", lambda: None, 500)
        self.addCleanup(delivery.cancel)
        b = bridge.Bridge()
        self.addCleanup(b.close)
        req = ProviderRequest(prompt="并行查询两次", func_tool=tools)
        req.conversation = SimpleNamespace(cid="q_cid", token_usage=0)
        turn = Turn(
            {"force_reply": True, "summaries": "必填", "intermediate_reply": True},
            "q_scope_parallel",
            {"id": "100001", "name": "甲"},
            req.extra_user_content_parts,
            "q_cid",
            provider,
            request=req,
            delivery=delivery,
            expressions={},
        )
        self.assertTrue(b.start(turn, fallback_providers(SimpleNamespace(), {})))
        ctx = ContextWrapper(context=SimpleNamespace(event=SimpleNamespace()))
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
        self.assertEqual(len(executed), 2, "Two distinct call IDs with {} args must both execute")
        self.assertEqual(sent, ["查了两次"])

    # Blocker #3: reply tool without ID keeps exact sent/queued counts and closing metadata
    def test_r3_no_id_soliumbra_reply_exact_counts_and_closing_metadata(self):
        closed, counts, summary, extras = self._run_wire("no_id")
        self.assertTrue(closed, (closed, counts, summary, extras))
        self.assertEqual((counts["sent"], counts["queued"]), (2, 0))
        self.assertIn("明天闭馆", summary)
        self.assertIn("下次记得提醒早点去", extras["comment"])


class TestMeowQRound2Chapters(unittest.TestCase):
    def _history(self, n):
        return [
            m
            for i in range(1, n + 1)
            for m in (_user(i), {"role": "assistant", "content": f"纸船回答{i}"})
        ]

    # Blocker #5: 32 pairs with cleared legacy 1..12 => remaining 13..24 (12 < 16) => no new batch
    def test_r5_cleared_legacy_12_skipped_at_32_pairs(self):
        history = self._history(32)
        cfg = {"archive": "高", "chapters": True, "ledger": True}
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "review.sqlite")
            old = _new_turn(**cfg, chapter_step=12)
            Preset().project(old, [*history, _user(33)], True)
            key = next(k for k, (offset, rows) in old.gaps.items() if offset == 0 and len(rows) == 12)
            db.fill(SCOPE, key, "旧版第一章")
            db.clear(SCOPE)
            self.assertIn(key, db.skips(SCOPE))
            gaps = chapters.outstanding(
                cfg, SCOPE, json.dumps(history), *db.load(SCOPE), db.skips(SCOPE)
            )
            allowed = [
                (start + 1, start + len(rows))
                for k, (start, rows) in gaps.items()
                if db.missing(SCOPE, k)
            ]
            self.assertEqual(allowed, [])

    # Blocker #5: 44 pairs with cleared legacy 1..12 => archive 36 leaves 13..36 => batch 13..28
    def test_r5_cleared_legacy_12_starts_at_13_at_44_pairs(self):
        history = self._history(44)
        cfg = {"archive": "高", "chapters": True, "ledger": True}
        with tempfile.TemporaryDirectory() as tmp:
            db = Ledger(Path(tmp) / "review.sqlite")
            old = _new_turn(**cfg, chapter_step=12)
            Preset().project(old, [*history, _user(45)], True)
            key = next(k for k, (offset, rows) in old.gaps.items() if offset == 0 and len(rows) == 12)
            db.fill(SCOPE, key, "旧版第一章")
            db.clear(SCOPE)
            gaps = chapters.outstanding(
                cfg, SCOPE, json.dumps(history), *db.load(SCOPE), db.skips(SCOPE)
            )
            allowed = sorted(
                (start + 1, start + len(rows))
                for k, (start, rows) in gaps.items()
                if db.missing(SCOPE, k)
            )
            self.assertEqual(allowed, [(13, 28)])

    # Threshold switch (12 / 16 / 24) and restart skip persistence
    def test_r5_threshold_switch_and_restart_scan(self):
        history = self._history(44)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "review.sqlite"
            db = Ledger(db_path)
            for step, expected_first in ((12, (1, 12)), (16, (1, 16)), (24, (1, 24))):
                cfg = {"archive": "高", "chapters": True, "ledger": True, "chapter_step": step}
                gaps = chapters.outstanding(
                    cfg, SCOPE, json.dumps(history), *db.load(SCOPE), db.skips(SCOPE)
                )
                ranges = sorted((start + 1, start + len(rows)) for start, rows in gaps.values())
                self.assertEqual(ranges[0], expected_first)
            # Fill & clear 1..12, reopen SQLite (simulates restart), verify skip persists
            cfg12 = {"archive": "高", "chapters": True, "ledger": True, "chapter_step": 12}
            t12 = _new_turn(**cfg12)
            Preset().project(t12, [*history, _user(45)], True)
            k12 = next(k for k, (s, r) in t12.gaps.items() if s == 0 and len(r) == 12)
            db.fill(SCOPE, k12, "旧章")
            db.clear(SCOPE)
            reopened = Ledger(db_path)
            self.assertIn(k12, reopened.skips(SCOPE))


if __name__ == "__main__":
    unittest.main()
