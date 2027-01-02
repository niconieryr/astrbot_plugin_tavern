"""Task C (I3) unit & integration tests covering T08–T12 and T19."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import NAME, Bridge, reply_tool
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.reply_flow import (
    LEGACY_SAY_TOOL,
    REPLY_TOOL,
    TOOL_COMPAT,
    USING_CODEC_STUB,
    ReplyFlow,
    parse_legacy_say,
)
from astrbot_plugin_tavern.speech import SAY, ReplyAckTool, SayTool, install
from astrbot_plugin_tavern.streaming import Batch, Delivery
from test_speech import Provider, make


def gc(content, think_nya=None):
    args = {"game_content": content}
    if think_nya is not None:
        args["think_nya"] = think_nya
    return args


class ReplyFlowStateTests(unittest.TestCase):
    def test_tool_constants_and_schema(self):
        self.assertEqual(NAME, REPLY_TOOL)
        self.assertEqual(REPLY_TOOL, "soliumbra_reply")
        self.assertEqual(LEGACY_SAY_TOOL, "say")
        self.assertEqual(TOOL_COMPAT["say"], "soliumbra_reply")
        self.assertEqual(TOOL_COMPAT["soliumbra_say"], "soliumbra_reply")
        # Both declarations must agree on field order and which field is required.
        t = Turn({}, "s", {"name": "tester"}, [], "c", None)
        tool = reply_tool(t)
        self.assertEqual(tool.name, "soliumbra_reply")
        props = tool.parameters["properties"]
        fields = ["think_nya", "game_content"]
        self.assertEqual(list(props), fields)
        self.assertEqual(tool.parameters["required"], ["game_content"])
        self.assertEqual(tool.parameters["propertyOrdering"], fields)
        for prop in props.values():
            self.assertEqual(prop["type"], "string")
        self.assertTrue(props["think_nya"].get("nullable"))
        self.assertFalse(props["game_content"].get("nullable"))
        self.assertEqual(ReplyAckTool().parameters, tool.parameters)
        self.assertNotIn("chapter", props)
        self.assertNotIn("八十字", str(tool.parameters))
        self.assertNotIn("80字", str(tool.parameters))

        # ST backend remains isolated on legacy say schema.
        st_turn = Turn(
            {"prompt_backend": "SillyTavern"}, "s", {"name": "tester"}, [], "c", None
        )
        st_tool = reply_tool(st_turn)
        self.assertEqual(st_tool.name, SAY)
        self.assertNotIn("think_nya", st_tool.parameters["properties"])
        self.assertIn("chapter", st_tool.parameters["required"])

    def test_legacy_say_compat_read_only(self):
        legacy_args = {"text": "旧消息。", "summary": "旧总结", "comment": "旧备注"}
        snapshot = dict(legacy_args)
        parsed = parse_legacy_say(legacy_args, replay=True)
        self.assertEqual(legacy_args, snapshot)
        self.assertEqual([b.text for b in parsed.bubbles], ["旧消息。"])
        self.assertEqual(parsed.summary, "旧总结")
        self.assertEqual(parsed.comment, "旧备注")

    def test_t08_stream_fragments_dedup_and_separate_closing(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        # Partial fragment must NOT emit bubbles.
        flow.feed_fragment("c1", '{"game_content":"<game>半截', request_id=req)
        self.assertEqual(flow.bubbles, [])
        # First complete reply call.
        ok, rows, _ = flow.complete_call(
            "c1", gc("<game>一颗星</game>", think_nya="草稿1"), request_id=req
        )
        self.assertTrue(ok)
        self.assertEqual([r["text"] for r in rows], ["一颗星"])
        self.assertFalse(flow.has_closing_pair)
        # Re-reporting the same call ID (e.g. final whole-packet) MUST be deduped.
        ok_dup, rows_dup, _ = flow.complete_call(
            "c1", gc("<game>一颗星</game>"), request_id=req
        )
        self.assertFalse(ok_dup)
        self.assertEqual(rows_dup, [])
        # Second reply call.
        ok2, rows2, _ = flow.complete_call(
            "c2",
            gc("<game>就在船头折角上\n真的</game>"),
            request_id=req,
        )
        self.assertTrue(ok2)
        self.assertEqual([r["text"] for r in rows2], ["就在船头折角上\n真的"])
        # Third call submits closing pair only (no <game>).
        ok3, rows3, _ = flow.complete_call(
            "c3",
            gc("<summary>对方问图案，确认是星星。</summary><comment>差点看成折痕。</comment>"),
            request_id=req,
        )
        self.assertTrue(ok3)
        self.assertEqual(rows3, [])
        self.assertTrue(flow.has_closing_pair)
        # Mark sent & check result.
        for r in flow.bubbles:
            r["status"] = "sent"
        res = flow.result()
        self.assertTrue(res.has_closing_pair)
        self.assertEqual(res.replay_text, "一颗星\n就在船头折角上\n真的")
        self.assertNotIn("草稿1", json.dumps(res.to_dict(), ensure_ascii=False))

    def test_t09_new_body_or_real_tool_revokes_closing_pair(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        flow.complete_call(
            "c1",
            gc(
                "<game>先说一句</game>"
                "<summary>旧总结</summary><comment>旧留言</comment>"
            ),
            request_id=req,
        )
        self.assertTrue(flow.has_closing_pair)
        # New body arrives -> revokes earlier closing pair.
        flow.complete_call("c2", gc("<game>等等再补一句</game>"), request_id=req)
        self.assertFalse(flow.has_closing_pair)
        self.assertEqual(flow.summary, "")
        self.assertEqual(flow.comment, "")
        # New closing pair replaces.
        flow.complete_call(
            "c3",
            gc("<summary>中段总结</summary><comment>中段留言</comment>"),
            request_id=req,
        )
        self.assertTrue(flow.has_closing_pair)
        # Real tool arrives -> revokes closing pair again!
        flow.record_real_tool("t1", "lookup", request_id=req)
        self.assertFalse(flow.has_closing_pair)
        self.assertEqual(flow.summary, "")
        self.assertEqual(flow.comment, "")
        # Next model request after tool result re-closes.
        req2 = flow.begin_request()
        flow.complete_call(
            "c4",
            gc(
                "<game>查到了</game>"
                "<summary>最终总结</summary><comment>最终留言</comment>"
                "<tool_summary>调用 lookup 成功。</tool_summary>"
            ),
            has_tool_results=True,
            request_id=req2,
        )
        self.assertTrue(flow.has_closing_pair)
        for r in flow.bubbles:
            r["status"] = "sent"
        res = flow.result()
        self.assertEqual(res.summary, "最终总结")
        self.assertEqual(res.comment, "最终留言")
        self.assertEqual(res.tool_summary, "调用 lookup 成功。")

    def test_t11_incomplete_closing_and_250_char_summary(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        # Only <summary>, missing <comment>.
        flow.complete_call(
            "c1", gc("<game>你好</game><summary>只有总结</summary>"), request_id=req
        )
        self.assertFalse(flow.has_closing_pair)
        # Full 250-char summary + comment in same call.
        long_summary = "摘" * 250
        flow.complete_call(
            "c2",
            gc(f"<summary>{long_summary}</summary><comment>留言</comment>"),
            request_id=req,
        )
        self.assertTrue(flow.has_closing_pair)
        self.assertEqual(len(flow.summary), 250)

    def test_t19_think_nya_and_stray_text_strictly_isolated(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        ok, rows, _ = flow.complete_call(
            "c1",
            gc(
                "工具外裸文本<think_nya><game>假正文</game><summary>假总结</summary>"
                "<comment>假留言</comment></think_nya><game>真正文</game>",
                think_nya="机密草稿不应出现",
            ),
            request_id=req,
        )
        self.assertTrue(ok)
        self.assertEqual([r["text"] for r in rows], ["真正文"])
        self.assertFalse(flow.has_closing_pair)
        dump = json.dumps(flow.result().to_dict(), ensure_ascii=False)
        self.assertNotIn("机密草稿不应出现", dump)
        self.assertNotIn("假正文", dump)
        self.assertNotIn("工具外裸文本", dump)

    def test_media_notes_last_valid_wins_and_chapter_ignored(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        flow.complete_call(
            "c1",
            gc(
                "<game>看图</game>"
                "<chapter>不应保存的章节</chapter>"
                "<media_notes>"
                '<media id="图像1"><description>旧描述</description></media>'
                '<media id="图像1"><recognition>纸船</recognition><description>新描述</description><impression>好小</impression></media>'
                '<media id="图像9"><description>未知编号</description></media>'
                '<media id="图像2"><description></description></media>'
                "</media_notes>"
            ),
            allowed_media_ids={"图像1", "图像2"},
            impressions=True,
            request_id=req,
        )
        res = flow.result()
        self.assertEqual(len(res.media_notes), 1)
        self.assertEqual(
            res.media_notes[0],
            {"id": "图像1", "description": "新描述", "recognition": "纸船", "impression": "好小"},
        )
        self.assertTrue(any(i["code"] == "chapter_ignored" for i in res.issues))
        self.assertTrue(any(i["code"] == "media_unknown_id" for i in res.issues))
        self.assertTrue(any(i["code"] == "media_missing_description" for i in res.issues))


class FlowAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent = []
        self.live = asyncio.Event()
        self.event = Mock()

        async def send(chain):
            self.sent.append(chain.chain[0].text)
            self.live.set()

        self.event.send = send
        self.delivery = Delivery(self.event, "meow_c", lambda: None, 10)
        self.addCleanup(self.delivery.cancel)

    async def test_t10_intermediate_reply_off_blocks_mixed_batch(self):
        t = Turn(
            {"intermediate_reply": False},
            "s",
            {"name": "tester"},
            [],
            "c",
            None,
            delivery=self.delivery,
        )
        # Mixed batch: soliumbra_reply + real tool -> must NOT send transition speech!
        batch_mixed = Batch(t)

        async def mixed_stream():
            batch_mixed.receive(
                SimpleNamespace(
                    name=REPLY_TOOL,
                    id="r1",
                    args=gc("<game>过渡语不该发</game>"),
                )
            )
            await asyncio.sleep(0)
            self.assertEqual(self.sent, [])
            yield LLMResponse(
                "tool",
                tools_call_name=[REPLY_TOOL, "lookup"],
                tools_call_args=[gc("<game>过渡语不该发</game>"), {}],
                tools_call_ids=["r1", "l1"],
            )

        await batch_mixed.consume(mixed_stream())
        self.assertEqual(self.sent, [])

        # Reply-only batch: soliumbra_reply without real tool -> sends after stream finishes!
        batch_only = Batch(t)

        async def reply_only_stream():
            batch_only.receive(
                SimpleNamespace(
                    name=REPLY_TOOL,
                    id="r2",
                    args=gc("<game>第一句</game><game>第二句</game>"),
                )
            )
            await asyncio.sleep(0)
            self.assertEqual(self.sent, [])
            yield LLMResponse(
                "tool",
                tools_call_name=[REPLY_TOOL],
                tools_call_args=[gc("<game>第一句</game><game>第二句</game>")],
                tools_call_ids=["r2"],
            )

        await batch_only.consume(reply_only_stream())
        self.assertEqual(self.sent, ["第一句", "第二句"])

    async def test_t12_interrupt_and_cancel_status_distinction(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_send(chain):
            started.set()
            await release.wait()
            self.sent.append(chain.chain[0].text)

        self.event.send = slow_send
        d = Delivery(self.event, "meow_c_unconf", lambda: None, 10)
        r1 = {"text": "在途中", "status": "queued"}
        r2 = {"text": "未发送", "status": "queued"}
        d.enqueue(r1)
        d.enqueue(r2)
        await started.wait()
        d.cancel(stop=True)
        await asyncio.sleep(0.05)
        self.assertEqual(r1["status"], "unconfirmed")
        self.assertEqual(r2["status"], "cancelled")

    async def test_t19_external_soliumbra_reply_conflict_preserved(self):
        async def external_handler(event):
            return "external-real-tool"

        ext_tool = FunctionTool(
            name=REPLY_TOOL,
            description="real-external",
            parameters={"type": "object"},
            handler=external_handler,
        )
        shared = ToolSet(tools=[ext_tool])
        b = Bridge()
        self.addCleanup(b.close)
        p = Provider()
        t = make(p, shared, strict=True)
        self.assertTrue(b.start(t))
        # Must NOT overwrite or shadow external tool!
        self.assertIs(t.request.func_tool, shared)
        self.assertIs(shared.get_tool(REPLY_TOOL), ext_tool)
        # Bridge.prepare must flag conflict and pause strict output safely.
        _, req = b.prepare(
            p,
            {
                "contexts": [{"role": "user", "content": "hi"}],
                "conversation_id": t.cid,
                "extra_user_content_parts": t.parts,
                "func_tool": shared,
            },
        )
        self.assertIsNone(req)
        self.assertTrue(t.stats.get("reply_tool_conflict"))

    async def test_t19_install_does_not_mutate_shared_toolset(self):
        real = FunctionTool(
            name="search", description="s", parameters={"type": "object"}
        )
        shared = ToolSet(tools=[real])
        t = make(Provider(), shared)
        install(t)
        self.assertIsNone(shared.get_tool(REPLY_TOOL))
        self.assertIsInstance(t.request.func_tool.get_tool(REPLY_TOOL), ReplyAckTool)
        # ST turn installs legacy SayTool instead.
        t_st = make(Provider(), shared, prompt_backend="SillyTavern")
        install(t_st)
        self.assertIsNone(shared.get_tool(SAY))
        self.assertIsInstance(t_st.request.func_tool.get_tool(SAY), SayTool)


class Fix2RegressionTests(unittest.IsolatedAsyncioTestCase):
    def test_no_codec_stub(self):
        self.assertFalse(USING_CODEC_STUB)

    def test_single_annotations_preserved_without_stitching_close(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        flow.complete_call(
            "c1", gc("<game>纸船</game><summary>仅总结</summary>"), request_id=req
        )
        for r in flow.bubbles:
            r["status"] = "sent"
        res1 = flow.result()
        self.assertFalse(res1.has_closing_pair)
        self.assertEqual(res1.summary, "仅总结")
        self.assertEqual(res1.comment, "")

        # Adding <comment> in a separate call must NOT stitch has_closing_pair=True.
        flow.complete_call("c2", gc("<comment>仅留言</comment>"), request_id=req)
        res2 = flow.result()
        self.assertFalse(res2.has_closing_pair)
        self.assertEqual(res2.summary, "仅总结")
        self.assertEqual(res2.comment, "仅留言")

    async def test_collect_dedups_same_real_id_but_keeps_distinct_ids(self):
        t = Turn({}, "s", {"name": "tester"}, [], "c", None)
        d = Delivery(Mock(send=Mock()), "dedup_test", lambda: None, 10)
        t.delivery = d
        batch = Batch(t)

        def part(name, cid, args=None, thought=False):
            return SimpleNamespace(
                function_call=SimpleNamespace(
                    name=name, id=cid, args=args or {}, partial_args=None, will_continue=False
                ),
                thought=thought,
            )

        def chunk(*parts):
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=SimpleNamespace(parts=list(parts)))],
                usage_metadata=None,
            )

        async def stream():
            yield chunk(part("lookup_library", "tool_lookup_42", {}))
            # Duplicate replay of the exact same non-empty ID must be dropped.
            yield chunk(part("lookup_library", "tool_lookup_42", {}))
            # Legitimate parallel call with DIFFERENT ID and identical {} args must stay.
            yield chunk(part("lookup_library", "tool_lookup_99", {}))

        collected = [item async for item in batch.collect(stream())]
        self.assertEqual(len(collected), 1)
        out_parts = collected[0].candidates[0].content.parts
        self.assertEqual(
            [p.function_call.id for p in out_parts],
            ["tool_lookup_42", "tool_lookup_99"],
        )

    async def test_failed_second_delivery_invalidates_closing_and_mixed_args(self):
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                sent = []

                async def send(chain, sent=sent):
                    if len(sent) == 1:
                        raise OSError("simulated_second_send_failure")
                    sent.append(chain.chain[0].text)

                b = Bridge()
                self.addCleanup(b.close)
                t = Turn(
                    {"history_clean": "轻度"},
                    "fix2_scope",
                    {"id": "100001", "name": "甲"},
                    [],
                    "cid_fix2",
                    None,
                )
                b.preset.project(t, [{"role": "user", "content": "问题1"}], True)
                t.delivery = Delivery(SimpleNamespace(send=send), f"k_{mixed}", lambda: None)
                t.delivery.interval = 0
                t.say = ReplyAckTool()
                t.batch = Batch(t)
                payload = (
                    "<game>第一句</game><game>未送达XYZ</game>"
                    "<summary>已告知未送达XYZ</summary><comment>已说完XYZ</comment>"
                )
                reply = LLMResponse(
                    "tool",
                    tools_call_name=[REPLY_TOOL] + (["lookup"] if mixed else []),
                    tools_call_ids=["r1"] + (["t1"] if mixed else []),
                    tools_call_args=[{"game_content": payload}] + ([{}] if mixed else []),
                )

                async def resp(reply=reply):
                    yield reply

                await t.batch.consume(resp())
                b.complete(t, reply, can_retry=True)
                self.assertEqual(sent, ["第一句"])
                self.assertEqual(reply.completion_text, "第一句")
                self.assertFalse(t.reply_flow.result().has_closing_pair)
                if mixed:
                    self.assertIn("lookup", reply.tools_call_name)
                    self.assertNotIn("XYZ", repr((reply.completion_text, reply.tools_call_args)))
                else:
                    notes = t.pending[1] if t.pending else {}
                    self.assertNotIn("XYZ", repr((notes.get("summary"), notes.get("extras"))))


class Fix3RegressionTests(unittest.IsolatedAsyncioTestCase):
    def test_r1_r4_r5_effective_call_id_distinguishes_backfill(self):
        from astrbot_plugin_tavern.reply_flow import (
            effective_call_id,
            is_explicit_call_id,
        )

        self.assertFalse(is_explicit_call_id(None, "lookup_book"))
        self.assertFalse(is_explicit_call_id("", "lookup_book"))
        self.assertFalse(is_explicit_call_id("lookup_book", "lookup_book"))
        self.assertTrue(is_explicit_call_id("call_123", "lookup_book"))
        self.assertEqual(effective_call_id("lookup_book", "lookup_book", 2), "pos_2")
        self.assertEqual(effective_call_id("call_123", "lookup_book", 2), "call_123")

    def test_r3_atomic_closing_pair_ignores_late_single_annotation(self):
        flow = ReplyFlow()
        req = flow.begin_request()
        flow.complete_call(
            "c1",
            gc("<game>纸船</game><summary>第一份摘要</summary><comment>第一份留言</comment>"),
            request_id=req,
        )
        # Late summary-only call must NOT half-overwrite the established closing pair.
        flow.complete_call("c2", gc("<summary>另一份摘要</summary>"), request_id=req)
        # Late comment-only call must NOT half-overwrite either.
        flow.complete_call("c3", gc("<comment>另一份留言</comment>"), request_id=req)
        for r in flow.bubbles:
            r["status"] = "sent"
        res = flow.result()
        self.assertTrue(res.has_closing_pair)
        self.assertEqual(res.summary, "第一份摘要")
        self.assertEqual(res.comment, "第一份留言")
        # A second complete closing pair DOES replace atomically.
        flow.complete_call(
            "c4",
            gc("<summary>第二份摘要</summary><comment>第二份留言</comment>"),
            request_id=req,
        )
        res2 = flow.result()
        self.assertTrue(res2.has_closing_pair)
        self.assertEqual((res2.summary, res2.comment), ("第二份摘要", "第二份留言"))

    def test_r4_pure_real_tool_batch_dedups_only_explicit_duplicate_ids(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = Turn({}, "s", {"name": "tester"}, [], "c", None)
        t.structured = True
        # Explicit duplicate ID -> deduplicated to 1.
        r_dup = LLMResponse(
            "tool",
            tools_call_name=["lookup_book", "lookup_book"],
            tools_call_ids=["same", "same"],
            tools_call_args=[{"book": "A"}, {"book": "A"}],
        )
        b.complete(t, r_dup, can_retry=False)
        self.assertEqual(r_dup.tools_call_ids, ["same"])
        # Backfilled tool-name IDs -> NEVER deduplicated!
        r_backfill = LLMResponse(
            "tool",
            tools_call_name=["lookup_book", "lookup_book"],
            tools_call_ids=["lookup_book", "lookup_book"],
            tools_call_args=[{"book": "A"}, {"book": "B"}],
        )
        b.complete(t, r_backfill, can_retry=False)
        self.assertEqual(r_backfill.tools_call_args, [{"book": "A"}, {"book": "B"}])

    def test_r5_host_path_no_id_multiple_replies_and_closing_pair(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = Turn({"history_clean": "轻度"}, "s", {"name": "tester"}, [], "c", None)
        b.preset.project(t, [{"role": "user", "content": "hi"}], True)
        # Simulate Gemini adapter backfilling tool name as ID for all 3 calls.
        r = LLMResponse(
            "tool",
            tools_call_name=[REPLY_TOOL, REPLY_TOOL, REPLY_TOOL],
            tools_call_ids=[REPLY_TOOL, REPLY_TOOL, REPLY_TOOL],
            tools_call_args=[
                gc("<game>第一句</game>"),
                gc("<game>第二句</game>"),
                gc("<summary>两条已经说完</summary><comment>两条留言</comment>"),
            ],
        )
        b.complete(t, r, can_retry=False)
        self.assertEqual(r.completion_text, "第一句\n第二句")
        f = t.reply_flow.result()
        self.assertTrue(f.has_closing_pair)
        self.assertEqual((f.summary, f.comment), ("两条已经说完", "两条留言"))


if __name__ == "__main__":
    unittest.main()
