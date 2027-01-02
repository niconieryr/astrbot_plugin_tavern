import asyncio
from copy import deepcopy
import json
import unittest

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.core.utils.image_input import prepare_request_images
from astrbot_plugin_tavern.bridge import Bridge, NAME
from astrbot_plugin_tavern.clean import visible
from astrbot_plugin_tavern.preset import (
    Preset,
    Turn,
    archive_count,
    dumps,
    route,
    entries,
)


def turn(provider=None, **config):
    return Turn(config, "session", {"name": "小雨", "id": "123"}, [], "cid", provider)


def user(text):
    return {"role": "user", "content": text}


def answer(text):
    return {"role": "assistant", "content": text}


def read(m, index=0):
    return json.loads(m["content"][index]["text"])


class PresetTests(unittest.TestCase):
    def test_guides(self):
        history = [
            dict(role="system", content="当前人设"),
            user("上文"),
            answer("昨晚早睡了"),
            user("独一份的新问题"),
        ]
        original = deepcopy(history)
        a = Preset().project(turn(), history, True)
        init = json.loads(a[2]["content"])
        self.assertEqual(init["context"], "init_world")
        self.assertIn("当前人设", init["instructions"])
        self.assertNotIn("【猫神 ·", dumps(a))
        self.assertNotIn("guide_rules", init)
        self.assertNotIn("guide_format", dumps(a))
        self.assertEqual(dumps(a).count("独一份的新问题"), 1)
        call = a[3]["tool_calls"][0]["function"]
        self.assertEqual(call["name"], "soliumbra_reply")
        self.assertEqual(
            json.loads(call["arguments"])["game_content"],
            "<game>昨晚早睡了</game>",
        )
        self.assertEqual(json.loads(a[4]["content"])["user_input"], "独一份的新问题")
        self.assertEqual(original, history)

    def test_custom_and_reset(self):
        x = turn(
            guide_entries='{"_layout":{"opening":["custom_0"],"format":["custom_1"]},"custom_0":{"title":"条目0","text":"头部"},"custom_1":{"title":"条目1","text":"尾部"}}'
        )
        r = Preset().project(x, [user("消息")], False)
        self.assertIn("头部", r[0]["content"])
        self.assertIn("尾部", dumps(read(r[1], 0)["guide_sections"]))
        x.config["guide_entries"] = "{}"
        self.assertNotIn("【猫神 ·", dumps(Preset().project(x, [user("x")], False)))

    def test_modes(self):
        cfg = {"routes": "群:111=A\n私:111=B\n群:222=关闭", "mode": "B 猫神引导"}
        self.assertEqual(route(cfg, "111", "888"), "开启")
        self.assertEqual(route(cfg, "", "111"), "开启")
        self.assertEqual(route(cfg, "222", "111"), "关闭")
        self.assertEqual(route(cfg, "333", "111"), "开启")
        self.assertEqual(route({}, "123", "111"), "关闭")

    def test_entries(self):
        x = turn(
            entries="背景|开会|工作,会议|周五见\n规则|约定|*|保密\n提醒|日历|周五|确认日期",
            scan=1,
        )
        r = Preset().project(x, [user("工作"), answer("行"), user("周五")], True)
        self.assertEqual(
            json.loads(r[2]["content"])["activated_info"], {"开会": "周五见"}
        )
        self.assertEqual(json.loads(r[4]["content"])["deactivated_info"], ["开会"])
        self.assertNotIn("activated_rules", json.loads(r[4]["content"]))
        self.assertEqual(
            json.loads(r[-1]["content"])["live_d0_directives"], ["确认日期"]
        )
        self.assertRaises(ValueError, entries, "错误")
        self.assertRaises(ValueError, entries, "背景|a|*|b\n背景|a|x|b")

    def test_archive(self):
        self.assertEqual(
            [archive_count(i, "高") for i in [19, 20, 31, 32]], [0, 12, 12, 24]
        )
        self.assertEqual(archive_count(100, "关闭"), 0)
        h = []
        p = Preset()
        x = turn()
        p.project(x, [user("问题0")], True)
        p.remember(x, "回答0", "真实小总结")
        for i in range(20):
            h.extend([user(f"问题{i}"), answer(f"回答{i}")])
        r = p.project(x, h + [user("现在")], True)
        a = json.loads(r[2]["content"])["archived_chapters"]
        self.assertEqual(len(a), 12)
        self.assertEqual(a[0]["answer"], "真实小总结")
        self.assertEqual(a[1]["answer"], "回答1")
        self.assertEqual(json.loads(r[2]["content"])["user_input"], "问题12")
        self.assertEqual(len(r), 21)
        x.scope = "other"
        self.assertNotIn("真实小总结", dumps(p.project(x, h + [user("现在")], True)))

    def test_only_clean_assistant(self):
        h = [
            user("<think>这是原话</think>"),
            answer("<think>内部</think><game>正文</game>"),
            user("好"),
        ]
        s = dumps(Preset().project(turn(), h, False))
        self.assertNotIn("内部", s)
        self.assertIn("<think>这是原话</think>", s)
        self.assertIn("正文", s)

    def test_cleanup(self):
        self.assertEqual(
            visible(
                "<think_nya~>a<summary>私</summary></think_nya~><game>好</game><summary>公开</summary><options>b</options>"
            ),
            ("好", "公开"),
        )
        self.assertEqual(visible("嗯<think>未结束")[0], "嗯")
        self.assertEqual(
            visible("|友人|问\n|夏目安安|答\n<UpdateVariable>内容</UpdateVariable>")[0],
            "答",
        )
        self.assertEqual(visible('{"soliumbra_reply":{"game_content":"答"}}')[0], "答")
        self.assertEqual(visible("好[[NM_abcd]]备注")[0], "好")

    def test_tool_and_media(self):
        marker = "[nm:" + "1" * 32 + "] video"
        parts = [
            {"type": "text", "text": "看这个"},
            {"type": "text", "text": "模拟记忆"},
            {"type": "text", "text": marker},
            {"type": "image_url", "image_url": {"url": "test"}},
        ]
        tool = {
            "role": "assistant",
            "tool_calls": [
                {"id": "t", "extra_content": {"google": {"thought_signature": "test"}}}
            ],
        }
        result = {"role": "tool", "tool_call_id": "t", "content": "ok"}
        x = turn()
        r = Preset().project(x, [user(parts), tool, result], True)
        self.assertEqual(r[-2:], [tool, result])
        self.assertTrue(x.stats["context_tools"])
        self.assertEqual(r[-3]["content"], parts[1:])
        self.assertEqual(dumps(r).count("模拟记忆"), 1)
        self.assertTrue(x.structured)


class Fake:
    provider_config = {"type": "googlegenai_chat_completion"}

    async def _prepare_conversation(self, payloads):
        return payloads

    async def text_chat(self, contexts, extra_user_content_parts, **kwargs):
        await asyncio.sleep(0)
        text = contexts[0]["content"]
        if text == "原样":
            return LLMResponse("assistant", completion_text=text)
        assert kwargs["func_tool"].get_tool(NAME)
        if kwargs["func_tool"].get_tool("context"):
            init_msg = next(
                m for m in contexts if m.get("tool_call_id") == "call_init_context_00"
            )
            text = init_msg["content"]
        return LLMResponse(
            "tool",
            tools_call_name=[NAME],
            tools_call_args=[
                {
                    "game_content": "<game>"
                    + ("自订" if "自订对白" in text else "默认")
                    + "</game>"
                }
            ],
            tools_call_ids=["t"],
        )

    async def text_chat_stream(self, contexts, extra_user_content_parts, **kwargs):
        for piece in ["<thi", "nk>内部</think>", "正文"]:
            yield LLMResponse("assistant", completion_text=piece, is_chunk=True)
        yield LLMResponse("assistant", completion_text="<think>内部</think>正文")


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_parts_rebuilt_after_hook(self):
        b = Bridge()
        p = Fake()
        a, c = turn(p, force_reply=True, summaries="必填"), turn(p)
        for t in (a, c):
            t.request = ProviderRequest(prompt="原样", extra_user_content_parts=t.parts)
            self.assertTrue(b.start(t))
            await prepare_request_images(t.request, None, max_size=512, prepared={})
            self.assertIsNot(t.parts, t.request.extra_user_content_parts)

        def prepare(parts):
            return b.prepare(
                p,
                dict(
                    contexts=[user("原样")],
                    conversation_id="cid",
                    extra_user_content_parts=parts,
                ),
            )

        self.assertIsNone(prepare(a.parts)[0])
        self.assertIsNone(prepare([])[0])
        matched, request = prepare(a.request.extra_user_content_parts)
        self.assertIs(matched, a)
        self.assertIs(a.parts, a.request.extra_user_content_parts)
        self.assertIn("init_world", dumps(request["contexts"]))
        self.assertIn("sync", dumps(request["contexts"]))
        self.assertEqual(request["tool_choice"], "required")
        self.assertIn(
            "game_content", request["func_tool"].get_tool(NAME).parameters["required"]
        )
        self.assertIs(prepare(c.request.extra_user_content_parts)[0], c)
        previous = a.parts
        await prepare_request_images(a.request, None, max_size=512, prepared={})
        self.assertIsNone(prepare(previous)[0])
        self.assertIs(prepare(a.current_parts())[0], a)
        c.request.extra_user_content_parts = a.current_parts()
        self.assertIsNone(prepare(a.parts)[0])
        b.finish(a)
        b.finish(c)
        self.assertIsNone(prepare(a.parts)[0])
        b.close()

    async def test_isolation(self):
        b = Bridge()
        p = Fake()
        original = p.text_chat
        a, c = (
            turn(
                p,
                guide_entries='{"_layout":{"opening":["custom_0"]},"custom_0":{"title":"条目0","text":"自订对白"}}',
            ),
            turn(p),
        )
        self.assertTrue(b.start(a) and b.start(c))
        tools = ToolSet(
            tools=[
                FunctionTool(
                    name="search", description="demo", parameters={"type": "object"}
                )
            ]
        )

        async def ask(parts, cid="cid"):
            return (
                await p.text_chat(
                    contexts=[user("原样")],
                    conversation_id=cid,
                    extra_user_content_parts=parts,
                    func_tool=tools,
                )
            ).completion_text

        self.assertEqual(
            await asyncio.gather(
                ask(a.parts), ask(c.parts), ask([]), ask(c.parts, "other")
            ),
            ["自订", "默认", "原样", "原样"],
        )
        self.assertEqual(len(tools.tools), 1)
        b.finish(a)
        self.assertEqual(await ask(a.parts), "原样")
        b.close()
        self.assertEqual(p.text_chat, original)

    async def test_stream(self):
        b = Bridge()
        p = Fake()
        t = turn(p, structured=False)
        b.start(t)
        chunks = [
            i
            async for i in p.text_chat_stream(
                conversation_id="cid",
                contexts=[user("内容")],
                extra_user_content_parts=t.parts,
            )
        ]
        self.assertEqual(
            [(c.is_chunk, c.completion_text) for c in chunks],
            [(True, "正文"), (False, "正文")],
        )
        b.close()

    async def test_mixed(self):
        t = turn()
        t.structured = True
        r = LLMResponse(
            "tool",
            tools_call_name=[NAME, "search"],
            tools_call_args=[{"text": "提前回答"}, {"key": "x"}],
            tools_call_ids=["temp", "real"],
            tools_call_extra_content={
                "real": {"google": {"thought_signature": "sample"}}
            },
        )
        Bridge().complete(t, r)
        self.assertEqual(
            (r.tools_call_name, r.tools_call_ids, r.tools_call_args),
            (["search"], ["real"], [{"key": "x"}]),
        )
        self.assertIn("real", r.tools_call_extra_content)
        self.assertFalse(r.completion_text)

    async def test_compact_memory_tool_wire_copy(self):
        b = Bridge()
        p = Fake()
        t = turn(p)
        b.start(t)
        recall = FunctionTool(
            name="recall_long_term_memory",
            description="Long English description about investigating evidence.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "English query desc"},
                    "target": {
                        "type": "string",
                        "enum": ["conversation", "current_speaker"],
                        "description": "English target desc",
                    },
                    "future_param": {"type": "boolean", "description": "keep me"},
                },
                "required": [],
            },
        )
        read = FunctionTool(
            name="read_memory_evidence",
            description="Deep-read memory evidence with lifecycle checks.",
            parameters={
                "type": "object",
                "properties": {
                    "memory_id": {"type": "integer", "description": "English id desc"},
                },
                "required": ["memory_id"],
            },
        )
        tools = ToolSet(tools=[recall, read])
        _, req = b.prepare(
            p,
            dict(
                contexts=[user("你好")],
                conversation_id="cid",
                extra_user_content_parts=t.parts,
                func_tool=tools,
            ),
        )
        wire = req["func_tool"]
        w_recall = wire.get_tool("recall_long_term_memory")
        w_read = wire.get_tool("read_memory_evidence")
        self.assertIn("回想脑海里", w_recall.description)
        self.assertIn("细想某段记忆", w_read.description)
        self.assertEqual(
            w_recall.parameters["properties"]["target"]["enum"],
            ["conversation", "current_speaker"],
        )
        self.assertEqual(
            w_recall.parameters["properties"]["future_param"]["description"], "keep me"
        )
        self.assertEqual(w_read.parameters["required"], ["memory_id"])
        # Original host tools must remain untouched.
        self.assertIn("English", recall.description)
        self.assertIn(
            "English", recall.parameters["properties"]["query"]["description"]
        )
        self.assertIn("lifecycle", read.description)
        b.close()
