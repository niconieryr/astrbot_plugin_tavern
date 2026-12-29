"""Ordinary AstrBot messages, real tool execution, synthetic QQ and model."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.core.agent.events import MessageCompleted
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI

from astrbot_plugin_tavern.bridge import Bridge, NAME, dump_message
from astrbot_plugin_tavern.preset import Turn, dumps
from astrbot_plugin_tavern.speech import SAY, SayTool, spoken_text


def calls(*batch):
    return LLMResponse(
        "tool",
        tools_call_name=[name for name, _ in batch],
        tools_call_args=[args for _, args in batch],
        tools_call_ids=[name for name, _ in batch],
        tools_call_extra_content={
            batch[0][0]: {"google": {"thought_signature": "c2ln"}}
        },
    )


class Provider:
    provider_config = {"type": "googlegenai_chat_completion", "id": "demo"}

    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    def get_model(self):
        return "gemini-3"

    async def _prepare_conversation(self, payload):
        return await ProviderGoogleGenAI._prepare_conversation(None, payload)

    async def text_chat(self, extra_user_content_parts, **kwargs):
        self.requests.append(kwargs)
        return next(self.replies)

    async def text_chat_stream(self, extra_user_content_parts, **kwargs):
        self.requests.append(kwargs)
        yield next(self.replies)


def make(p, tools, **options):
    req = ProviderRequest(prompt="画一只猫", func_tool=tools)
    req.conversation = SimpleNamespace(cid="demo", token_usage=0)
    config = dict(force_reply=True, inspect_body=True, **options)
    return Turn(
        config,
        "demo",
        {"name": "测试"},
        req.extra_user_content_parts,
        "demo",
        p,
        request=req,
    )


class SpeechTests(unittest.IsolatedAsyncioTestCase):
    def test_bubble_punctuation(self):
        for raw, expected in [
            ("等一下。我找找。  \n", "等一下。我找找"),
            ("第一行。\n第二行。<comment>留言。</comment>", "第一行。\n第二行"),
            ("看完了。【图像1】小猫。【/图像1】", "看完了"),
            ("版本 1.2.3.", "版本 1.2.3"),
            ("好．", "好"),
            ("真的？！", "真的？！"),
            ("嗯……", "嗯……"),
            ("嗯...", "嗯..."),
            ("。", ""),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(spoken_text({"text": raw}), expected)
        self.assertEqual(spoken_text({"text": "旧消息。"}, replay=True), "旧消息。")

    async def run_case(self, reverse=False, error=False, stream=False, steer=False):
        events = []

        async def draw(event, mode, prompt):
            self.assertEqual(mode, "draw")
            events.append(prompt)
            if steer:
                runner.follow_up(message_text="发到这里就好")
            return "error: failed" if error else "picture-ready"

        original = ToolSet(
            tools=[
                FunctionTool(
                    name="artroom",
                    description="画图",
                    parameters={
                        "type": "object",
                        "properties": {
                            "mode": {"type": "string"},
                            "prompt": {"type": "string"},
                        },
                    },
                    handler=draw,
                )
            ]
        )
        batch = [
            (SAY, {"text": "我先找支笔。<comment>仅后台</comment>"}),
            ("artroom", {"mode": "draw", "prompt": "白猫"}),
        ]
        if reverse:
            batch.reverse()
        end = "没画成" if error else "画好啦"
        p = Provider(
            calls(*batch),
            calls(
                (
                    NAME,
                    {
                        "text": end + "。",
                        "summary": "画猫",
                        "tool_summary": "绘图失败" if error else "绘图成功",
                        "comment": "仅后台",
                    },
                )
            ),
        )
        b = Bridge()
        self.addCleanup(b.close)
        t = make(p, original)
        self.assertTrue(b.start(t))
        self.assertIsNone(original.get_tool(SAY))
        self.assertIsInstance(t.request.func_tool.get_tool(SAY), SayTool)
        runner = ToolLoopAgentRunner()
        ctx = ContextWrapper(context=SimpleNamespace(event=Mock()))
        await runner.reset(
            provider=p,
            request=t.request,
            run_context=ctx,
            tool_executor=FunctionToolExecutor(),
            agent_hooks=BaseAgentRunHooks(),
            streaming=stream,
        )
        async for payload in runner.step_until_done(max_step=4):
            if isinstance(payload, MessageCompleted):
                events.extend(
                    part.text for part in payload.content if hasattr(part, "text")
                )
        self.assertEqual(events, ["我先找支笔", "白猫", end])
        self.assertEqual(len(p.requests), 2)
        first, second = p.requests
        self.assertEqual(first["func_tool"].names(), second["func_tool"].names())
        self.assertEqual(second["tool_choice"], "required")
        self.assertEqual(t.tool_names, ["artroom"])
        if not steer:
            self.assertEqual(
                first["contexts"], second["contexts"][: len(first["contexts"])]
            )
        wire = await p._prepare_conversation(
            {"messages": second["contexts"], "model": p.get_model()}
        )
        self.assertEqual(dumps(second["contexts"]).count("我先找支笔"), 1)
        self.assertNotIn("我先找支笔。", dumps(second["contexts"]))
        self.assertNotIn("仅后台", dumps(second["contexts"]))
        parts = [part for msg in wire for part in msg.parts]
        fc = [part for part in parts if part.function_call][-2:]
        self.assertEqual(fc[0].thought_signature, b"sig")
        self.assertEqual(
            [x.function_call.name for x in fc], [name for name, _ in batch]
        )
        self.assertEqual(
            [part.function_response.name for part in parts if part.function_response][
                -2:
            ],
            [name for name, _ in batch],
        )
        b.finish(t)
        row = b.inspector.store.feed()["turns"][0]
        self.assertEqual((row["steps"], row["tools"], row["answer"]), (2, 1, end))
        self.assertEqual([x["text"] for x in row["speech"]], ["我先找支笔"])
        self.assertEqual(row["summary"], "画猫")
        if steer:
            self.assertEqual(row["followups"][0]["step"], 2)
            self.assertIn("发到这里就好", row["followups"][0]["question"])
        detail = b.inspector.detail(row["speech"][0]["detail_id"])
        real = next(c for c in detail["output"]["calls"] if not c["reply"])
        self.assertIn("failed" if error else "picture-ready", real["result"])
        h = [dump_message(m) for m in ctx.messages] + [
            dict(role="user", content="继续")
        ]
        nxt = make(p, original, history_clean="深度")
        nxt.say = SayTool()
        replay = b.preset.project(nxt, h, True)
        text = dumps(replay)
        self.assertEqual(text.count("我先找支笔"), 1)
        self.assertEqual(text.count(end), 1)
        self.assertLess(text.index("我先找支笔"), text.index(end))
        if steer:
            self.assertLess(text.index("我先找支笔"), text.index("发到这里就好"))
            self.assertLess(text.index("发到这里就好"), text.index(end))
        self.assertNotIn("picture-ready", text)
        self.assertNotIn("仅后台", text)
        self.assertIn("绘图失败" if error else "绘图成功", text)

    async def test_runner(self):
        for settings in (
            {},
            {"reverse": True, "error": True},
            {"stream": True},
            {"steer": True},
        ):
            with self.subTest(settings=settings):
                await self.run_case(**settings)

    def test_isolation(self):
        b = Bridge()
        self.addCleanup(b.close)
        tools = ToolSet(
            tools=[
                FunctionTool(
                    name="demo", description="demo", parameters={"type": "object"}
                )
            ]
        )
        for options in ({"intermediate_reply": False}, {"structured": False}):
            t = make(Provider(), tools, **options)
            self.assertTrue(b.start(t))
            self.assertIs(t.request.func_tool, tools)
        tools.add_tool(
            FunctionTool(
                name=SAY, description="external", parameters={"type": "object"}
            )
        )
        t = make(Provider(), tools)
        self.assertTrue(b.start(t))
        self.assertIs(t.request.func_tool, tools)

    def test_duplicates_and_final(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = make(Provider(), None)
        t.structured = True
        t.say = SayTool()
        for text, expected in [
            ("先等等。", "先等等"),
            ("先等等", ""),
            ("<think>旁白</think>", ""),
        ]:
            r = calls((SAY, {"text": text}), ("search", {}))
            r.completion_text = "先等等"
            b.complete(t, r)
            self.assertEqual(r.completion_text, expected)
            self.assertEqual(r.tools_call_name, [SAY, "search"])
        result = calls((SAY, {"text": "跳过"}), (NAME, {"text": "最终"}))
        b.complete(t, result)
        self.assertEqual(result.completion_text, "跳过\n最终")
        self.assertFalse(result.tools_call_name)
