import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.api import ToolSet, FunctionTool
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge, NAME
from astrbot_plugin_tavern.preset import Turn
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.trace_store import TraceStore

WEB = "web_search_deepseek"
OTHER = [
    "bili_search",
    "get_group_message_history",
    "recall_long_term_memory",
    "deepseek_fetch_web_page",
]


def turn():
    return Turn(
        {"inspect_body": True, "force_reply": True},
        "A",
        "test",
        {"name": "小雨"},
        [],
        "cid",
        SimpleNamespace(provider_config={}),
    )


def reply(names):
    return LLMResponse(
        "tool",
        tools_call_name=names,
        tools_call_args=[{"q": str(i)} for i in range(len(names))],
        tools_call_ids=[str(i) for i in range(len(names))],
        tools_call_extra_content={str(i): {"demo": i} for i in range(len(names))},
    )


class ChatTests(unittest.IsolatedAsyncioTestCase):
    def prepare(self, b, t):
        b.active[id(t)] = t
        tools = ToolSet(
            tools=[
                FunctionTool(
                    name=n,
                    description=n,
                    parameters={"type": "object", "properties": {}},
                )
                for n in [WEB, *OTHER]
            ]
        )
        _, request = b.prepare(
            t.provider,
            dict(
                contexts=[dict(role="user", content="这周几点？")],
                extra_user_content_parts=t.parts,
                conversation_id=t.cid,
                func_tool=tools,
            ),
        )
        self.assertTrue(tools.get_tool(WEB))
        return request

    async def test_parallel_search(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = turn()
        for names in ([WEB, WEB], [WEB, WEB], [OTHER[0], WEB, WEB, *OTHER[1:]]):
            req = self.prepare(b, t)
            self.assertTrue(req["func_tool"].get_tool(WEB))
            r = reply(names)
            b.complete(t, r, req)
        self.assertEqual(t.searches, 6)
        self.assertEqual(r.tools_call_name, [OTHER[0], WEB, WEB, *OTHER[1:]])
        self.assertEqual(len(r.tools_call_ids), 6)
        self.assertEqual(set(r.tools_call_extra_content), set(r.tools_call_ids))
        step = t.steps[-1]
        self.assertFalse(step["search_reminder"])
        self.assertFalse(
            any(
                x.get("blocked")
                for x in b.inspector.detail(step["detail_id"])["output"]["calls"]
            )
        )
        for i in range(10):
            req = self.prepare(b, t)
            self.assertTrue(req["func_tool"].get_tool(WEB))
            self.assertIn("停止网页搜索", req["contexts"][-1]["content"])
            self.assertTrue(all(req["func_tool"].get_tool(n) for n in [*OTHER, NAME]))
            b.complete(t, reply(OTHER), req)
        self.assertEqual(t.searches, 6)
        self.assertEqual(len(t.steps), 13)
        self.assertTrue(self.prepare(b, turn())["func_tool"].get_tool(WEB))

    async def test_disabled_logging_and_extra_search(self):
        b = Bridge()
        self.addCleanup(b.close)
        t = turn()
        t.config.update(inspect_body=False, structured=False)
        b.complete(t, reply([WEB] * 5), self.prepare(b, t))
        req = self.prepare(b, t)
        self.assertTrue(req["func_tool"].get_tool(WEB))
        r = reply([WEB])
        b.complete(t, r, req)
        self.assertEqual(r.tools_call_name, [WEB])
        self.assertTrue(t.steps[-1]["search_reminder"])
        self.assertEqual(r.role, "tool")
        self.assertFalse(b.inspector.store.feed()["turns"])

    async def test_retention_and_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.db"
            b = Bridge(path)
            for i in range(44):
                t = turn()
                b.complete(
                    t,
                    LLMResponse("assistant", completion_text=f"回复{i}"),
                    self.prepare(b, t),
                )
                t.steps[-1]["storage"] = "已写入"
                b.finish(t)
                if i == 0:
                    key = t.steps[0]["detail_id"]
            b.close()
            b = Bridge(path)
            try:
                a = b.inspector.store.feed()
                self.assertEqual(len(a["turns"]), 20)
                self.assertEqual(a["turns"][0]["question"], "这周几点？")
                self.assertTrue(a["more"])
                self.assertEqual(
                    b.inspector.detail(key)["requests"][0]["storage"], "已写入"
                )
                self.assertEqual(b.inspector.get(key)["output"]["visible"], "回复0")
                c = b.inspector.store.feed(before=a["turns"][-1]["seq"])
                self.assertEqual(c["turns"][0]["answer"], "回复23")
                self.assertFalse(b.inspector.store.feed(since=a["revision"])["turns"])
                t = turn()
                b.complete(t, reply([WEB]), self.prepare(b, t))
                changed = b.inspector.store.feed(since=a["revision"])
                self.assertEqual(len(changed["turns"]), 1)
                b.complete(
                    t,
                    LLMResponse("assistant", completion_text="完成"),
                    self.prepare(b, t),
                )
                self.assertEqual(
                    b.inspector.store.feed(since=changed["revision"])["turns"][0][
                        "steps"
                    ],
                    2,
                )
                panel = Panel(SimpleNamespace(bridge=b, config={"inspect_body": False}))
                with patch(
                    "astrbot_plugin_tavern.panel.request",
                    SimpleNamespace(json=AsyncMock(return_value={})),
                ):
                    self.assertTrue(json.loads((await panel.chat()).body)["disabled"])
                    panel.plugin.config["inspect_body"] = True
                    self.assertEqual(
                        len(json.loads((await panel.chat()).body)["turns"]), 20
                    )
            finally:
                b.close()

    async def test_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            record = {
                "step": dict(
                    turn_id="test",
                    step=1,
                    detail_id="one",
                    at=1,
                    scope="demo",
                    transport="结构化回复",
                ),
                "data": {
                    "request": {
                        "contents": [
                            {
                                "role": "user",
                                "parts": [
                                    {
                                        "functionResponse": {
                                            "name": NAME,
                                            "response": {
                                                "content": json.dumps(
                                                    {"user_input": "原文"}
                                                )
                                            },
                                        }
                                    }
                                ],
                            }
                        ]
                    },
                    "output": {"visible": "完成", "calls": []},
                },
            }
            (folder / "one.json").write_text(json.dumps(record), encoding="utf8")
            store = TraceStore()
            self.addCleanup(store.close)
            store.import_previous(folder)
            store.import_previous(folder)
            self.assertEqual(len(store.feed()["turns"]), 1)
            self.assertEqual(store.feed()["turns"][0]["question"], "原文")
            self.assertEqual(store.get("one"), record["data"])
