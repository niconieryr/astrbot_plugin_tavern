"""Real native steering, model projection and output path with synthetic events."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.message_components import At, Plain, Reply
from astrbot.api.provider import LLMResponse
from astrbot.core.agent.events import MessageCompleted
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.message import dump_messages, TextPart
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.runtime import AgentTurn, AgentInput
from astrbot.core.astr_agent_runtime.session import NativeAgentSession
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.message_type import MessageType

from astrbot_plugin_tavern.bridge import Bridge, NAME
from astrbot_plugin_tavern.followups import observe
from astrbot_plugin_tavern.input_view import new_inputs
from astrbot_plugin_tavern.preset import dumps, Preset
from astrbot_plugin_tavern.speech import REPLY_TOOL, ReplyAckTool
from test_speech import Provider, calls, make

SECRET = "示例内部草稿"
SENT = 1770000000


def incoming(uid, name, text, offset=0):
    parts = [
        Reply(id="q", sender_id=42, sender_nickname="小猫", chain=[Plain("下午见")]),
        At(qq="42", name="小猫"),
        Plain(text),
    ]
    event = Mock(
        message_obj=SimpleNamespace(
            message=parts,
            raw_message={"time": SENT + offset},
            timestamp=SENT + offset + 1,
        ),
        unified_msg_origin="demo",
        plugins_name=None,
    )
    event.get_message_type.return_value = MessageType.GROUP_MESSAGE
    event.get_message_str.return_value = text
    event.get_messages.return_value = parts
    event.get_self_id.return_value = "42"
    event.get_group_id.return_value = "52"
    event.get_sender_id.return_value = uid
    event.get_sender_name.return_value = name
    event.get_extra.return_value = None
    return event


def output():
    return calls(
        (
            NAME,
            {
                "game_content": (
                    "<game>好呀</game>"
                    "<summary>商量时间</summary>"
                    "<comment>仅后台</comment>"
                    "<tool_summary>查了天气</tool_summary>"
                )
            },
        )
    )


class GuardTests(unittest.IsolatedAsyncioTestCase):
    def test_old_merged_inspection_keeps_snapshot(self):
        first = "首条\n<RAG-Faiss-Memory>资料</RAG-Faiss-Memory>\n召回策略"
        v = dict(
            user_input=first
            + "\n\n第二条\n\n<Quoted Message>\n(小猫): 下午见\n</Quoted Message>",
            notices=["This is a steer for the current turn."],
            prior_inputs=[dict(chars=len(first))],
        )
        data = dict(
            request=dict(contents=[dict(role="user", parts=[dict(text=dumps(v))])])
        )
        snapshot = dumps(data)
        a, b = new_inputs(data)
        self.assertEqual([a["question"], b["question"]], ["首条", "第二条"])
        self.assertEqual(b["quotes"][0]["name"], "小猫")
        self.assertNotIn("资料", dumps([a, b]))
        self.assertEqual(snapshot, dumps(data))

    async def test_correct_once_and_never_emit_raw(self):
        for stream in (True, False):
            for success in (True, False):
                raw = LLMResponse(
                    "assistant", completion_text=SECRET, reasoning_content=SECRET
                )
                follow = output() if success else calls((NAME, {"game": SECRET}))
                follow.completion_text = SECRET
                p = Provider(raw, follow)
                b = Bridge()
                self.addCleanup(b.close)
                t = make(p, None)
                b.start(t)
                kwargs = dict(
                    contexts=[dict(role="user", content="早")],
                    conversation_id=t.cid,
                    extra_user_content_parts=t.parts,
                )
                if stream:
                    answers = [a async for a in p.text_chat_stream(**kwargs)]
                else:
                    answers = [await p.text_chat(**kwargs)]
                self.assertEqual(len(p.requests), 2)
                self.assertEqual(t.steps[0]["transport"], "格式重试")
                self.assertEqual(answers[-1].completion_text, "好呀" if success else "")
                self.assertNotIn(SECRET, dumps([a.completion_text for a in answers]))
                self.assertNotIn(SECRET, dumps([x["contexts"] for x in p.requests]))
                self.assertEqual(bool(t.pending), success)
                self.assertEqual(
                    t.steps[-1]["transport"], "结构化回复" if success else "已拦截"
                )
                self.assertEqual(t.steps[0]["blocked_chars"], len(SECRET))
                self.assertNotIn(
                    SECRET, dumps(b.inspector.get(t.steps[0]["detail_id"]))
                )

    async def test_only_trusted_speech_survives_native_chain(self):
        for talk in (True, False):
            b = Bridge()
            self.addCleanup(b.close)
            t = make(Provider(), None)
            t.structured = True
            t.say = ReplyAckTool()
            batch = [("search", {}), ("lookup", {})]
            if talk:
                batch.insert(
                    0, (REPLY_TOOL, {"game_content": "<game>等等哦</game>"})
                )
            r = calls(*batch)
            r.result_chain = MessageChain(chain=[Plain(SECRET), Plain(SECRET)])
            r.reasoning_content = SECRET
            b.inspector.begin(t)
            b.complete(t, r, dict(contexts=[]))
            self.assertEqual(r.completion_text, "等等哦" if talk else "")
            self.assertFalse(r.reasoning_content)
            self.assertFalse(r.result_chain)
            self.assertEqual(r.tools_call_name, [n for n, _ in batch])
            self.assertNotIn(SECRET, dumps(b.inspector.detail(t.steps[0]["detail_id"])))

    async def test_native_group(self):
        for during in (False, True):
            with self.subTest(during=during):
                await self.exercise(during)

    async def test_interrupt_inflight_model(self):
        await asyncio.wait_for(self.exercise(False, interrupt=True), timeout=5)

    async def exercise(self, during, interrupt=False):
        starter = incoming("11", "阿星", "下午几点")

        def append():
            for i, name in enumerate(["小雨", "小雪"], 2):
                receipt = native.steer(
                    AgentInput(incoming(str(i * 11), name, "一样的提问", i * 60), 0)
                )
                self.assertIsNotNone(receipt)

        async def lookup(event):
            if during:
                append()
            return "晴"

        tools = ToolSet(
            tools=[
                FunctionTool(
                    name="lookup",
                    description="查天气",
                    parameters={"type": "object", "properties": {}},
                    handler=lookup,
                )
            ]
        )
        r = calls(("lookup", {}))
        r.completion_text = SECRET
        p = Provider(r, output())
        cancelled = asyncio.Event()
        if interrupt:

            async def interrupted(extra_user_content_parts, **kwargs):
                if not cancelled.is_set():
                    append()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        cancelled.set()
                return await Provider.text_chat(p, extra_user_content_parts, **kwargs)

            p.text_chat = interrupted
        p.provider_config = {**p.provider_config, "modalities": ["image", "tool_use"]}
        b = Bridge()
        self.addCleanup(b.close)
        t = make(p, tools)
        t.request.prompt = "下午几点"
        t.sender = dict(name="阿星", id="11", chat="群聊")
        t.bot_id, t.group_id = "42", "52"
        t.qq = dict(time="2026-02-02 10:40", mentions=["42"])
        t.timing = dict(sent_at=SENT)
        t.request.extra_user_content_parts = [
            TextPart(text="<Quoted Message>\n(小猫): 下午见\n</Quoted Message>"),
            TextPart(
                text="<RAG-Faiss-Memory>\n资料块\n</RAG-Faiss-Memory>"
            ).mark_as_temp(),
            TextPart(
                text="<Agent-Recall-Policy>召回策略</Agent-Recall-Policy>"
            ).mark_as_temp(),
        ]
        self.assertTrue(b.start(t))
        runner = ToolLoopAgentRunner()
        session = SimpleNamespace(_runner=runner, _steering=[], umo="demo")
        session.steer_turn = NativeAgentSession.steer_turn.__get__(session)
        native = AgentTurn(session, AgentInput(starter, 0))
        session.active_turn = native
        ctx = ContextWrapper(
            context=SimpleNamespace(event=starter, _output_turn=native)
        )
        await runner.reset(
            provider=p,
            request=t.request,
            run_context=ctx,
            tool_executor=FunctionToolExecutor(),
            agent_hooks=BaseAgentRunHooks(),
            streaming=False,
        )
        observe(t, starter, ctx, dict(timezone="Asia/Shanghai"))
        self.assertIsNone(
            native.steer(AgentInput(incoming("99", "拒绝", "一样的提问"), 1))
        )
        if not during and not interrupt:
            append()
        said = []
        async for item in runner.step_until_done(max_step=5):
            if isinstance(item, MessageCompleted):
                said.extend(v.text for v in item.content if getattr(v, "text", None))
        self.assertEqual(said, ["好呀"])
        self.assertEqual(cancelled.is_set(), interrupt)
        self.assertEqual(len(p.requests), 2)
        projected = p.requests[1]["contexts"]
        self.assertNotIn(SECRET, dumps(projected))
        self.assertEqual(dumps(projected).count("资料块"), 1)
        self.assertEqual(dumps(projected).count("一样的提问"), 2)
        self.assertEqual(t.stats["memories"], 1)
        if not during:
            sync = next(
                json.loads(m["content"])
                for m in projected
                if m.get("tool_call_id") == "call_sync_final"
            )
            self.assertEqual(
                [v["sender"]["id"] for v in sync["messages"]], ["11", "22", "33"]
            )
            self.assertNotIn("资料块", dumps(sync["messages"]))
            self.assertNotIn("memory_briefing", sync)
            base = next(
                json.loads(m["content"])
                for m in projected
                if m.get("tool_call_id") == "call_init_context_00"
            )
            self.assertIn("资料块", dumps(base["memory_briefing"]))
        self.assertEqual(t.tool_names, ["lookup"])
        self.assertEqual([a[0]["sender"]["id"] for a in t.inputs], ["11", "22", "33"])
        for v, _ in t.inputs:
            self.assertEqual(v["quoted_messages"], [dict(name="小猫", text="下午见")])
            self.assertEqual(v["mentions"], ["42"])
            self.assertNotIn("资料块", v["user_input"])
            self.assertNotIn("<Quoted", v["user_input"])
        wire = await p._prepare_conversation(
            dict(messages=projected, model=p.get_model())
        )
        self.assertEqual(
            [
                part.function_call.name
                for m in wire
                for part in m.parts
                if part.function_call
            ][-1],
            "lookup",
        )
        b.finish(t)
        self.assertNotIn("steer", vars(native))
        row = b.inspector.store.feed()["turns"][0]
        self.assertEqual((row["sender"], row["question"]), ("阿星", "下午几点"))
        self.assertEqual([a["sender"] for a in row["followups"]], ["小雨", "小雪"])
        self.assertEqual(
            [a["sent_at"] for a in row["followups"]], [SENT + 120, SENT + 180]
        )
        self.assertEqual(row["blocked_chars"], len(SECRET))
        self.assertFalse(row["speech"])
        detail = b.inspector.detail(row["latest"])
        self.assertNotIn(SECRET, dumps(detail))
        self.assertEqual(
            detail["timeline"][int(during)]["more_inputs"][-1]["sender"], "小雪"
        )
        history = dump_messages(ctx.messages)
        self.assertNotIn(SECRET, dumps(history))
        self.assertNotIn("资料块", dumps(history))
        later = make(p, tools)
        later.records = {t.pending[0]: json.loads(dumps(t.pending[1]))}
        self.assertNotIn("一样的提问", dumps(later.records))
        result = Preset().project(
            later, [*history, dict(role="user", content="之后呢")], True
        )
        self.assertEqual(later.stats["matched"], 1)
        self.assertIn("小雨", dumps(result))
        self.assertIn("小雪", dumps(result))
        self.assertIn("阿星", dumps(result))
        self.assertEqual(dumps(result).count("一样的提问"), 2)
        self.assertIn("查了天气", dumps(result))
        return b, t, ctx
