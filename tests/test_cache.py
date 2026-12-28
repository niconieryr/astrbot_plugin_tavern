import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from astrbot.api import FunctionTool, ToolSet
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.cache_report import compare
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.preset import Preset, Turn, dumps, digest


def turn(**config):
    return Turn(
        {"history_budget": 0, "tool_budget": 0, **config},
        "sample",
        {"id": "42", "name": "雨"},
        [],
        "test",
        None,
    )


def msg(text, role="user"):
    return {"role": role, "content": text}


def sample(name="雨", time="12:03", quote="原话"):
    return msg(
        [
            {"type": "text", "text": s}
            for s in [
                "同一句",
                f"<system_reminder>User ID: 42, Nickname: {name}\nCurrent datetime: 2026-02-01 {time} (CST), Weekday: Sunday</system_reminder>",
                f"<Quoted Message>(云): {quote}</Quoted Message>",
            ]
        ]
    )


class FreezeTests(unittest.TestCase):
    def test_persistent_prefix_and_rebuild(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Ledger(Path(folder) / "notes.db")
            p = Preset()
            t = turn()
            head = msg("模拟人设", "system")
            p.project(t, [head, sample()], True)
            p.remember(t, "好", "小结", tool_summary="已找到")
            store.save(t.scope, *t.pending)
            history = [
                head,
                sample("测试昵称改动后", "12:44"),
                msg("好", "assistant"),
                msg("接着呢"),
            ]
            before = p.project(turn(), history, True)
            self.assertIn("12:03", dumps(before))
            self.assertNotIn("测试昵称改动后", dumps(before))
            u = turn()
            u.records = store.read(u.scope)
            fresh = Preset()
            self.assertEqual(fresh.project(u, history, True), before)
            self.assertEqual(u.stats["baseline"], "restored")
            self.assertEqual(u.stats["frozen"], 1)
            self.assertNotIn("模拟人设", dumps(u.records))
            self.assertNotIn("原话", dumps(u.records))
            after = fresh.project(u, [msg("新设定", "system"), *history[1:]], True)
            self.assertEqual(u.stats["baseline"], "changed")
            self.assertIn("新设定", dumps(after))
            store.rebuild(u.scope)
            fresh.rebuild(u.scope)
            u.records = store.read(u.scope)
            after = fresh.project(u, history, True)
            self.assertIn("12:44", dumps(after))
            self.assertIn("已找到", dumps(after))
            self.assertEqual(u.stats["frozen"], 0)
            self.assertEqual(u.stats["baseline"], "new")

    def test_chain_repeats_edit_retract_and_retry(self):
        p = Preset()
        h = []
        for i in range(4):
            t = turn()
            h.append(sample(time=f"12:0{i}"))
            p.project(t, h, True)
            p.remember(t, "嗯", "好", tool_summary=f"摘要{i}")
            h.append(msg("嗯", "assistant"))
        h.append(msg("后续"))
        result = dumps(p.project(turn(), h, True))
        for i in range(4):
            self.assertEqual(result.count(f"摘要{i}"), 1)
        changed = deepcopy(h)
        changed[2] = sample(quote="新的引用")
        altered = dumps(p.project(turn(), changed, True))
        self.assertIn("摘要0", altered)
        for i in range(1, 4):
            self.assertNotIn(f"摘要{i}", altered)
        self.assertNotIn("摘要3", dumps(p.project(turn(), h[:6] + h[-1:], True)))
        self.assertEqual(result, dumps(p.project(turn(), h, True)))

    def test_live_prompt_is_not_written_back(self):
        p = Preset()
        h = [msg("开场"), msg("好", "assistant"), sample()]
        cfg = dict(
            entries="提醒|现在|同一句|本轮提醒", force_reply=True, extra="本轮指令"
        )
        t = turn(**cfg)
        old = p.project(t, h, True)
        p.remember(t, "继续", "正常")
        new = p.project(
            turn(force_reply=True), h + [msg("继续", "assistant"), msg("下一条")], True
        )
        self.assertIn("本轮提醒", dumps(old[-1]))
        self.assertNotIn("本轮提醒", dumps(new))
        self.assertNotIn("本轮指令", dumps(new))
        self.assertEqual(old[:-3], new[: len(old) - 3])

    def test_read_legacy(self):
        t = turn()
        t.records[digest(t.scope, "早", "早呀")] = dict(
            scope=t.scope,
            previous="",
            state={},
            summary="问好",
            sender=t.sender,
            tool_summary="旧版摘要",
        )
        x = Preset().project(
            t, [msg("早"), msg("早呀", "assistant"), msg("新消息")], True
        )
        self.assertIn("旧版摘要", dumps(x))

    def test_fifth_result_and_parallel_followup(self):
        bridge = Bridge()
        self.addCleanup(bridge.close)
        t = turn(inspect_body=True)
        t.provider = SimpleNamespace(provider_config={})
        bridge.active[id(t)] = t
        ctx = [msg("帮忙看看")]

        def prepare(order):
            tools = ToolSet(
                tools=[
                    FunctionTool(name=n, description=n, parameters={"type": "object"})
                    for n in order
                ]
            )
            _, req = bridge.prepare(
                t.provider,
                dict(
                    func_tool=tools,
                    conversation_id=t.cid,
                    extra_user_content_parts=t.parts,
                    contexts=ctx,
                ),
            )
            self.assertEqual(order, [n.name for n in tools.tools])
            return req

        names = ["web_search", "bili_search"]
        first = prepare(names)
        prev = first
        for step, batch in enumerate(
            [["web_search"] * 4, ["web_search", "bili_search"], ["web_search"]]
        ):
            ids = [str(step * 10 + i) for i in range(len(batch))]
            reply = LLMResponse(
                "tool",
                tools_call_name=batch,
                tools_call_ids=ids,
                tools_call_args=[{} for _ in ids],
            )
            bridge.complete(t, reply, prev)
            self.assertEqual(reply.tools_call_ids, ids)
            ctx.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {"id": k, "function": {"name": n, "arguments": "{}"}}
                        for k, n in zip(ids, batch)
                    ],
                }
            )
            ctx.extend(
                dict(role="tool", tool_call_id=k, content="演示结果") for k in ids
            )
            now = prepare(names[::-1])
            self.assertEqual(prev["contexts"], now["contexts"][: len(prev["contexts"])])
            self.assertEqual(
                dumps(now["contexts"]).count("停止调用 web_search"), int(step >= 1)
            )
            self.assertEqual(first["func_tool"].tools, now["func_tool"].tools)
            prev = now
        self.assertEqual(t.searches, 6)
        self.assertEqual(t.tool_names.count("bili_search"), 1)
        self.assertNotIn("停止调用 web_search", dumps(ctx))
        self.assertTrue(t.steps[-1]["search_reminder"])


class CacheReportTests(unittest.TestCase):
    def test_wire(self):
        def body(summary):
            return dict(
                source="gemini",
                model="example",
                request=dict(
                    tools=[{"name": "sample"}],
                    contents=[
                        {
                            "parts": [
                                dict(
                                    functionCall=dict(
                                        name="soliumbra_reply",
                                        args={
                                            "game_content": "好",
                                            "tool_summary": summary,
                                        },
                                    )
                                )
                            ]
                        },
                        {
                            "parts": [
                                dict(
                                    functionResponse=dict(
                                        name="soliumbra_reply",
                                        response={
                                            "content": json.dumps({"time": "12:01"})
                                        },
                                    )
                                )
                            ]
                        },
                        {
                            "parts": [
                                dict(
                                    functionCall=dict(
                                        name="context", args={"query": "sync"}
                                    )
                                )
                            ]
                        },
                    ],
                ),
            )

        a = body("测试")
        b = body("未公开")
        r = compare(a, b)
        self.assertEqual(r["first"], "工具摘要")
        self.assertEqual(r["briefs"], [0, 1])
        self.assertNotIn("未公开", dumps(r))
        self.assertEqual(compare(None, b)["status"], "missing")
        self.assertEqual(compare(a, a)["status"], "same")
        b["request"]["tools"] = []
        self.assertEqual(compare(a, b)["first"], "工具定义或顺序")
        b = deepcopy(a)
        b["request"]["contents"].append({"parts": [{"text": "新"}]})
        self.assertEqual(compare(a, b)["status"], "append")
        b["request"]["contents"][2] = a["request"]["contents"][0]
        self.assertEqual(compare(a, b)["status"], "roll")
        b["request"]["contents"][1]["parts"][0]["functionResponse"]["response"][
            "content"
        ] = '{"time":"12:02"}'
        self.assertEqual(compare(a, b)["first"], "时间")

    def test_reference_scope_and_step(self):
        bridge = Bridge()
        self.addCleanup(bridge.close)
        store = bridge.inspector.store
        for i, (scope, index) in enumerate(
            [("A", 1), ("A", 2), ("B", 1), ("A", 1), ("A", 2)]
        ):
            meta = dict(
                scope=scope,
                at=100 + i,
                detail_id=str(i),
                turn_id=str(i - index),
                step=index,
                transport="demo",
            )
            messages = [msg(scope)] + ([msg("tool")] if index == 2 else [])
            store.save(
                meta,
                dict(
                    source="projected",
                    request=dict(contexts=messages),
                    output=dict(calls=[], visible="ok"),
                ),
                initial=True,
            )
        one, two = bridge.inspector.detail("4")["requests"]
        self.assertEqual(one["comparison"]["status"], "same")
        self.assertEqual(one["comparison"]["previous_at"], 100)
        self.assertEqual(two["comparison"]["status"], "append")
        self.assertNotIn("comparison", store.steps("4")[0])

    def test_tool_media_native_mode_and_filtering(self):
        bridge = Bridge()
        self.addCleanup(bridge.close)
        t = turn()
        t.provider = SimpleNamespace(
            provider_config={"type": "googlegenai_chat_completion"}
        )
        bridge.active[id(t)] = t
        sys_msg = msg(
            "<persona_instructions>人设</persona_instructions>\n"
            "<skills_instructions>\n## Skills\n- pdf\n"
            "User has not enabled the Computer Use feature.\n"
            "</skills_instructions>\n",
            "system",
        )
        marker = "[nm:" + "a" * 32 + "] media_1 有声视频 已载入"
        ctx = [
            sys_msg,
            msg("看看这个视频"),
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call1",
                        "function": {"name": "bili_understand", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "name": "bili_understand",
                "tool_call_id": "call1",
                "content": marker,
            },
        ]
        tools = ToolSet(
            tools=[
                FunctionTool(name=n, description=n, parameters={"type": "object"})
                for n in ("bili_understand", "send_message_to_user", "future_task")
            ]
        )
        _, req = bridge.prepare(
            t.provider,
            dict(
                func_tool=tools,
                conversation_id=t.cid,
                extra_user_content_parts=t.parts,
                contexts=ctx,
            ),
        )
        self.assertTrue(t.stats["context_tools"])
        names = [tool.name for tool in req["func_tool"].tools]
        self.assertIn("bili_understand", names)
        self.assertIn("say", names)
        self.assertNotIn("send_message_to_user", names)
        self.assertNotIn("future_task", names)
        wire = dumps(req["contexts"])
        self.assertNotIn("<skills_instructions>", wire)
        self.assertIn("<persona_instructions>", wire)
