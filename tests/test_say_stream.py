"""Exercise Gemini streaming and QQ delivery without external APIs."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from time import monotonic

import httpx
from aiohttp import web
from aiohttp.test_utils import TestServer

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.event import MessageEventResult, ResultContentType
from astrbot.api.provider import ProviderRequest
from astrbot.core.agent.events import MessageCompleted
from astrbot.core.agent.hooks import BaseAgentRunHooks
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.astr_agent_runtime.tool_executor import FunctionToolExecutor
from astrbot.core.provider.sources.gemini_source import ProviderGoogleGenAI
from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial
from astrbot_plugin_tavern.bridge import Bridge, dump_message
from astrbot_plugin_tavern.main import Tavern, ECHOES, fallback_providers
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.streaming import (
    Delivery,
    Batch,
    adapt_media_note,
    filter_comments,
    sse_payload,
)


def chat(value, **fields):
    gc = f"<game>{value}</game>"
    if fields.get("emotion"):
        gc = f'<game emotion="{fields["emotion"]}">{value}</game>'
    if fields.get("summary"):
        gc += f"<summary>{fields['summary']}</summary>"
    if fields.get("comment"):
        gc += f"<comment>{fields['comment']}</comment>"
    if fields.get("tool_summary"):
        gc += f"<tool_summary>{fields['tool_summary']}</tool_summary>"
    if fields.get("chapter"):
        gc += f"<chapter>{fields['chapter']}</chapter>"
    if fields.get("media_notes"):
        items = []
        for item in fields["media_notes"]:
            inner = f"<description>{item['description']}</description>"
            if item.get("recognition"):
                inner = f"<recognition>{item['recognition']}</recognition>" + inner
            if item.get("impression"):
                inner += f"<impression>{item['impression']}</impression>"
            items.append(f'<media id="{item["id"]}">{inner}</media>')
        gc += "<media_notes>" + "".join(items) + "</media_notes>"
    args = {}
    if "think_nya" in fields:
        args["think_nya"] = fields["think_nya"]
    args["game_content"] = gc
    return {"functionCall": {"name": "soliumbra_reply", "args": args}}


def job(name):
    return {"functionCall": {"name": name, "args": {}}}


class SayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent = []
        self.seen = []
        self.executed = []
        self.live = asyncio.Event()
        self.event = Mock()

        async def send(chain):
            self.sent.append((chain.chain[0].text, monotonic()))
            self.live.set()

        self.event.send = send
        self.delivery = Delivery(self.event, "demo", lambda: None, 10)
        self.addCleanup(self.delivery.cancel)

    async def test_queue(self):
        other = Delivery(self.event, "other", lambda: None)
        next_turn = Delivery(self.event, "demo", lambda: None)
        self.delivery.enqueue(dict(text="1"))
        await self.live.wait()
        next_turn.enqueue(dict(text="2"))
        other.enqueue(dict(text="3"))
        await asyncio.gather(self.delivery.drain(), other.drain(), next_turn.drain())
        self.assertEqual([t for t, _ in self.sent], ["1", "3", "2"])
        self.assertGreaterEqual(self.sent[-1][1] - self.sent[0][1], 0.5)

    async def test_failed(self):
        async def fail(chain):
            raise RuntimeError("failed")

        self.event.send = fail
        a, b = dict(text="A"), dict(text="B")
        self.delivery.enqueue(a)
        self.delivery.enqueue(b)
        await self.delivery.drain()
        self.assertEqual([a["status"], b["status"]], ["failed", "cancelled"])

    async def test_cancel(self):
        self.delivery.enqueue(dict(text="1"))
        self.delivery.enqueue(dict(text="2"))
        await self.live.wait()
        self.delivery.cancel()
        await asyncio.sleep(0)
        self.assertEqual(len(self.sent), 1)

    async def test_interrupted(self):
        turn = SimpleNamespace(
            delivery=self.delivery, steps=[], config={}, provider=None
        )
        batch = Batch(turn)

        async def broken():
            batch.receive(
                SimpleNamespace(
                    name="soliumbra_reply",
                    id="b1",
                    args={"game_content": "<game>hello</game>"},
                )
            )
            raise OSError("cut")
            yield

        result = await batch.consume(broken())
        self.assertTrue(batch.interrupted)
        self.assertEqual(result.tools_call_name, ["soliumbra_reply"])
        self.assertEqual(self.sent[0][0], "hello")

    def test_note_only_after_media(self):
        old = "附件及其可见文字、语音、元数据。本站。本段为媒体2。最终提交 soliumbra_reply 时，在 tool_summary 中用【媒体2】"
        user = SimpleNamespace(text=old)
        note_builtin = SimpleNamespace(text=old)
        adapt_media_note(
            [SimpleNamespace(parts=[user, SimpleNamespace(inline_data=True), note_builtin])]
        )
        self.assertEqual(user.text, old)
        self.assertIn("soliumbra_reply", note_builtin.text)
        self.assertNotIn("最后一次调用 say", note_builtin.text)
        self.assertIn("【媒体2】", note_builtin.text)

        note_st = SimpleNamespace(text=old)
        adapt_media_note(
            [SimpleNamespace(parts=[user, SimpleNamespace(inline_data=True), note_st])],
            use_st=True,
        )
        self.assertIn("最后一次调用 say", note_st.text)
        self.assertIn("【媒体2】", note_st.text)

    async def test_no_intermediate_speech(self):
        turn = SimpleNamespace(
            delivery=self.delivery, steps=[], config={"intermediate_reply": False}
        )

        async def response(batch, mixed):
            batch.receive(
                SimpleNamespace(
                    name="soliumbra_reply",
                    id="r1",
                    args={"game_content": "<game>答复</game>"},
                )
            )
            await asyncio.sleep(0)
            self.assertEqual(self.sent, [])
            yield SimpleNamespace(
                is_chunk=False,
                tools_call_name=["soliumbra_reply", "lookup"]
                if mixed
                else ["soliumbra_reply"],
                tools_call_args=[{"game_content": "<game>答复</game>"}],
                tools_call_ids=["r1", "l1"] if mixed else ["r1"],
            )

        for mixed in (True, False):
            batch = Batch(turn)
            await batch.consume(response(batch, mixed))
            self.assertEqual(len(self.sent), 0 if mixed else 1)

    async def test_steering_allows_next_batch(self):
        turn = SimpleNamespace(delivery=self.delivery, steps=[], config={})
        batch = Batch(turn)

        async def steer():
            batch.receive(
                SimpleNamespace(
                    name="soliumbra_reply",
                    id="s1",
                    args={"game_content": "<game>旧消息</game>"},
                )
            )
            raise asyncio.CancelledError()
            yield

        with self.assertRaises(asyncio.CancelledError):
            await batch.consume(steer())
        self.delivery.enqueue(dict(text="新消息"))
        await self.delivery.drain()
        self.assertEqual([t for t, _ in self.sent], ["新消息"])
        self.assertEqual(batch.rows[0]["status"], "cancelled")

    async def endpoint(self, request):
        data = await request.json()
        if request.path.endswith("/chat/completions"):
            self.seen.append(data)
            assert data["stream"] and data["tool_choice"] == "required"
            assert (
                [t["function"]["name"] for t in data["tools"]].count("soliumbra_reply")
                == 1
            )
            calls = []
            for i, args in enumerate(
                [
                    dict(think_nya="private-draft", game_content="<game>开门啦。</game>"),
                    dict(
                        game_content=(
                            "<game>去北门。</game>"
                            "<summary>问了时间</summary>"
                            "<comment>备用</comment>"
                            "<tool_summary>查到开放时间与路线</tool_summary>"
                        )
                    ),
                ]
            ):
                calls.append(
                    dict(
                        index=i,
                        id=f"b{i}",
                        type="function",
                        function=dict(name="soliumbra_reply", arguments=json.dumps(args)),
                    )
                )
            msg = dict(role="assistant", content="private", tool_calls=calls)
            chunk = dict(
                id="demo",
                object="chat.completion.chunk",
                created=1,
                model="test-alt",
                choices=[dict(index=0, delta=msg, finish_reason="tool_calls")],
                usage=dict(prompt_tokens=20, completion_tokens=5, total_tokens=25),
            )
            return web.Response(
                text="data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n",
                content_type="text/event-stream",
            )
        assert "streamGenerateContent" in request.path
        if self.fallback and self.seen and "gemini-helium:" in request.path:
            self.primary_errors += 1
            return web.Response(
                text=": keepalive\n\ndata: invalid-json-demo\n\n",
                content_type="text/event-stream",
            )
        self.seen.append(data)
        assert data["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
        names = [
            d["name"] for t in data["tools"] for d in t.get("functionDeclarations", [])
        ]
        assert (
            names.count("soliumbra_reply") == 1
            and "soliumbra_say" not in names
            and "say" not in names
        )
        assert len(self.seen) <= 2
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await out.prepare(request)
        extra = {"media_notes": self.attachments} if self.attachments else {}
        blocks = (
            [
                [{"text": "private", "thought": True}, {"text": "hidden"}],
                [chat("稍等。", emotion="shy", comment="note", think_nya="private-draft")],
                [chat("我来看看。")],
                [job("lookup"), job("route")],
            ]
            if len(self.seen) == 1
            else [
                [chat("开门啦。")],
                [
                    chat(
                        "去北门。",
                        summary="问了时间",
                        tool_summary="查到开放时间与路线",
                        comment="备用",
                        chapter="",
                        **extra,
                    )
                ],
            ]
        )
        await out.write(b": kee")
        await out.write(b"palive\r\n\r\n")
        for i, parts in enumerate(blocks):
            await out.write(b": heartbeat\n\n")
            for j, part in enumerate(parts):
                if "functionCall" in part:
                    part["functionCall"]["id"] = f"id{len(self.seen)}_{i}_{j}"
                    if i == 1:
                        part["thoughtSignature"] = "c2ln"
            value = {"candidates": [{"content": {"role": "model", "parts": parts}}]}
            line = ("data: " + json.dumps(value, ensure_ascii=False) + "\n\n").encode()
            for k in range(0, len(line), 31):
                await out.write(line[k : k + 31])
            if len(self.seen) == 1 and i == 1:
                await asyncio.wait_for(self.live.wait(), 2)
        await out.write(
            b'data: {"candidates":[{"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":20,"candidatesTokenCount":12,"totalTokenCount":32}}\n\n'
        )
        await out.write_eof()
        return out

    async def test_split_sse_comments(self):
        raw = ': ping\r\ndata: {"text":": keepalive 你好"}\r\n: hello\n\n:\ndata: bad-json\n\n: tail'.encode()
        for size in (1, 2, 7, 99):

            async def chunks():
                for i in range(0, len(raw), size):
                    yield raw[i : i + size]

            batch = SimpleNamespace(comments=0)
            out = b"".join([item async for item in sse_payload(chunks(), batch)])
            self.assertEqual(
                out,
                'data: {"text":": keepalive 你好"}\r\n\ndata: bad-json\n\n'.encode(),
            )
            self.assertEqual(batch.comments, 4)
        untouched = SimpleNamespace()
        await filter_comments(untouched)
        self.assertFalse(vars(untouched))

    async def test_filter_only_owned_sse(self):
        turn = SimpleNamespace(delivery=self.delivery, steps=[], config={})
        batch = Batch(turn)
        sample = b": keepalive\n\ndata: ok\n\n"

        async def read(path, code=200):
            r = httpx.Response(
                code,
                request=httpx.Request("POST", "https://example.invalid/" + path),
                content=sample,
            )
            await filter_comments(r)
            body = b"".join([c async for c in r.aiter_bytes()])
            self.assertNotIn("aiter_bytes", vars(r))
            return body

        sse = "demo:streamGenerateContent?alt=sse"

        async def stream():
            self.assertEqual(await read(sse, 503), sample)
            self.assertEqual(await read("demo:generateContent"), sample)
            self.assertEqual(await asyncio.create_task(read(sse)), sample)
            self.assertEqual(await read(sse), b"\ndata: ok\n\n")
            yield SimpleNamespace(
                is_chunk=False, tools_call_name=[], tools_call_args=[]
            )

        await batch.consume(stream())
        self.assertEqual(batch.comments, 1)
        self.assertEqual(await read(sse), sample)

    async def test_sdk_runner_replay(self):
        await self.exercise()

    async def test_fallback_gemini(self):
        await self.exercise("gemini")

    async def test_fallback_compatible(self):
        await self.exercise("compatible")

    async def test_media_array_on_gemini_wire(self):
        await self.exercise(structured_media=True)

    async def exercise(self, fallback=None, structured_media=False):
        self.attachments = (
            [{"id": "媒体1", "recognition": "林间公园", "description": "北门有人排队"}]
            if structured_media
            else []
        )
        self.fallback = fallback
        self.primary_errors = 0
        app = web.Application()
        app.router.add_post("/{path:.*}", self.endpoint)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        provider = ProviderGoogleGenAI(
            dict(
                id="test",
                model="gemini-helium",
                key=["test"],
                api_base=str(server.make_url("/")),
                type="googlegenai_chat_completion",
                modalities=["text", "tool_use"],
            ),
            {},
        )
        self.addAsyncCleanup(provider.terminate)
        before = provider.client.models.generate_content_stream

        def query(name):
            async def run(event):
                self.executed.append(name)
                return "查询完成"

            return FunctionTool(
                name=name,
                description="查询",
                parameters={"type": "object", "properties": {}},
                handler=run,
            )

        tools = ToolSet(tools=[query("lookup"), query("route")])
        bridge = Bridge()
        self.addCleanup(bridge.close)
        req = ProviderRequest(prompt="问一下", func_tool=tools)
        req.conversation = SimpleNamespace(cid="demo", token_usage=0)
        turn = Turn(
            dict(
                force_reply=True,
                inspect_body=True,
                summaries="必填",
                guide_entries='{"_layout":{"opening":["custom_0"],"memory":["custom_1"],"history":["custom_2"],"format":["custom_3"]},"custom_0":{"title":"条目0","text":"起点甲"},"custom_1":{"title":"条目1","text":"起点乙"},"custom_2":{"title":"条目2","text":"起点丙"},"custom_3":{"title":"条目3","text":"末尾丁"}}',
            ),
            "demo",
            {"name": "小雨"},
            req.extra_user_content_parts,
            "demo",
            provider,
            request=req,
            delivery=self.delivery,
            expressions={},
        )
        if structured_media:
            turn.media_notes = SimpleNamespace(
                enable_media_notes=lambda: True, structured=True, rows=[{"number": 1}]
            )
        backups = []
        if fallback:
            other = fallback == "compatible"
            alt = (ProviderOpenAIOfficial if other else ProviderGoogleGenAI)(
                dict(
                    provider.provider_config,
                    id="backup",
                    model="test-alt" if other else "gemini-alt",
                    type="openai_chat_completion"
                    if other
                    else "googlegenai_chat_completion",
                ),
                {},
            )
            self.addAsyncCleanup(alt.terminate)
            backups = [alt]
        registry = SimpleNamespace(
            get_provider_by_id=lambda key: (
                backups[0] if key == "backup" and backups else None
            )
        )
        ids = ["backup", "backup", "missing", None]
        host = {"agent": {"config": {"model": {"fallback_provider_ids": ids}}}}
        self.assertTrue(bridge.start(turn, fallback_providers(registry, host)))
        self.assertEqual(len(turn.providers), len(backups) + 1)
        ctx = ContextWrapper(context=SimpleNamespace(event=Mock()))
        runner = ToolLoopAgentRunner()
        await runner.reset(
            provider=provider,
            fallback_providers=backups,
            request=req,
            run_context=ctx,
            tool_executor=FunctionToolExecutor(),
            agent_hooks=BaseAgentRunHooks(),
            streaming=False,
            request_max_retries=1,
        )
        self.event.get_extra.side_effect = lambda key: (
            turn.echoes if key == ECHOES else None
        )
        async for payload in runner.step_until_done(max_step=4):
            if isinstance(payload, MessageCompleted):
                result = MessageEventResult().set_result_content_type(
                    ResultContentType.LLM_RESULT
                )
                for p in payload.content:
                    if getattr(p, "text", ""):
                        result.message(p.text)
                self.event.get_result.return_value = result
                self.event.clear_result.reset_mock()
                await Tavern.delivered(None, self.event)
                self.event.clear_result.assert_called_once()
        self.assertFalse(turn.echoes)
        self.assertEqual(len(self.seen), 2)
        for wire in self.seen:
            text = str(wire.get("contents") or wire.get("messages"))
            tools_text = str(wire.get("tools"))
            # v1.0 15-step order: summon/bridge (04-06) -> custom sections/format (09) -> current input (11/13)
            markers = ["起点甲", "起点乙", "起点丙", "末尾丁", "问一下"]
            for token in markers:
                self.assertEqual(text.count(token), 1)
            offsets = [text.index(token) for token in markers]
            self.assertEqual(offsets, sorted(offsets))
            self.assertNotIn("【猫神 ·", text)
            for index in range(4):
                self.assertNotIn(f"条目{index}", text)
            if "contents" in wire:
                declaration = next(
                    d
                    for t in wire["tools"]
                    for d in t.get("functionDeclarations", [])
                    if d["name"] == "soliumbra_reply"
                )
            else:
                declaration = next(
                    t["function"] for t in wire["tools"]
                    if t["function"]["name"] == "soliumbra_reply"
                )
            schema = declaration["parameters"]
            self.assertEqual(schema["required"], ["game_content"])
            self.assertIn("think_nya", schema["properties"])
            self.assertNotIn("chapter", schema["properties"])
            self.assertNotIn("private-draft", text)
            self.assertIn("soliumbra_reply", tools_text)
            self.assertNotIn("chapter", str(wire.get("tools")))
            self.assertNotIn("shy", text)
        if fallback != "compatible":
            self.assertEqual(self.seen[0]["tools"], self.seen[1]["tools"])
        self.assertGreater(turn.steps[0]["sse_comments"], 0)
        for i, step in enumerate((turn.steps[0], turn.steps[-1])):
            saved = bridge.inspector.detail(step["detail_id"])
            tools = saved["request"]["tools"]
            declarations = (
                [t["function"] for t in tools] if saved["source"] == "openai"
                else [d for t in tools for d in t.get("functionDeclarations", [])]
            )
            declaration = next(d for d in declarations if d["name"] == "soliumbra_reply")
            prop = declaration["parameters"]["properties"]["think_nya"]
            self.assertIn("<think_nya>", prop["description"])
            calls = [c["args"] for c in saved["output"]["calls"] if c["reply"]]
            self.assertEqual(len(calls), 2)
            if i == 0 or saved["source"] == "openai":
                self.assertEqual(calls[0]["think_nya"], "private-draft")
            else:
                self.assertNotIn("think_nya", calls[0])
            self.assertNotIn("think_nya", calls[1])
        if fallback:
            self.assertEqual(self.primary_errors, 1)
            self.assertTrue(turn.steps[-1]["fallback"])
            self.assertEqual(turn.steps[-2]["transport"], "请求失败")
            self.assertEqual(turn.steps[-2]["sse_comments"], 1)
            self.assertEqual(turn.steps[-1]["model"], alt.provider_config["model"])
            data = bridge.inspector.detail(turn.steps[-1]["detail_id"])
            self.assertEqual(data["source"], "openai" if other else "gemini")
            self.assertNotIn("invalid-json-demo", str(data))
            self.assertEqual(len(data["timeline"]), 3)
            self.assertIn("查询完成", str(self.seen[-1]))
        self.assertCountEqual(self.executed, ["lookup", "route"])
        self.assertEqual(
            [x[0] for x in self.sent], ["稍等", "我来看看", "开门啦", "去北门"]
        )
        self.assertTrue(
            all(b[1] - a[1] >= 0.5 for a, b in zip(self.sent, self.sent[1:]))
        )
        self.assertEqual(turn.pending[1]["say_lengths"], [3, 3])
        self.assertEqual(turn.pending[1]["tool_summary"], "查到开放时间与路线")
        if structured_media:
            self.assertEqual(turn.pending[1]["media_notes"], self.attachments)
            self.assertIn("林间公园", turn.media_notes.rows[0]["observation"])
        bridge.finish(turn)
        row = bridge.inspector.store.feed()["turns"][0]
        self.assertNotIn("private-draft", str(row))
        self.assertEqual(row["tools"], 2)
        self.assertEqual(
            [r["text"] for r in row["speech"]] + [row["answer"]],
            [x[0] for x in self.sent],
        )
        self.assertEqual(row["summary"], "问了时间")
        self.assertEqual(row["last_say"]["status"], "sent")
        self.assertTrue(
            all(s["streamed"] for s in turn.steps if not s.get("error_type"))
        )
        self.assertEqual(turn.steps[-1]["input"], 20)
        history = [dump_message(m) for m in ctx.messages] + [
            dict(role="user", content="知道了")
        ]
        self.assertNotIn("shy", str(history))
        self.assertNotIn("private-draft", str(history))
        # Verify the live host transcript retained soliumbra_reply calls in order.
        for sent_text, _ in self.sent:
            self.assertIn(sent_text, str(history))
        # Stage 1 boundary: preset.py (owned by @e-preset) merges soliumbra_reply
        # replay in Stage 2; verify projection runs without leaking emotion tags.
        nxt = Turn(turn.config, "demo", turn.sender, [], "demo", provider)
        replay = bridge.preset.project(nxt, history, True)
        self.assertNotIn("shy", str(replay))
        self.assertNotIn("private-draft", str(replay))
        wire = await provider._prepare_conversation(
            {"messages": replay, "model": provider.get_model()}
        )
        self.assertTrue(wire)
        bridge.close()
        self.assertEqual(before, provider.client.models.generate_content_stream)
        self.assertNotIn(filter_comments, provider._http_client.event_hooks["response"])
