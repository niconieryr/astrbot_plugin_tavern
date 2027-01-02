import json
import sqlite3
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
from astrbot_plugin_tavern.trace_store import TraceStore, WAKE_INPUT, WAKE_SENDER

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
        "test",
        {"name": "小雨"},
        [],
        "cid",
        SimpleNamespace(provider_config={}),
    )


def final(text):
    return LLMResponse(
        "tool",
        tools_call_name=[NAME],
        tools_call_ids=["final"],
        tools_call_args=[{"game_content": f"<game>{text}</game>"}],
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
    def test_jump_to_contact_in_old_page_and_match_exact_room(self):
        b = Bridge()
        self.addCleanup(b.close)
        store = b.inspector.store
        room = "private:12:20"
        first = turn()
        first.sender = {"name": WAKE_SENDER, "id": "", "recipient_id": "20"}
        first.bot_id = "12"
        entry = {
            "turn_id": first.turn_id,
            "at": 123,
            "origin": "demo:FriendMessage:20",
            "trigger": "模型预约",
            "topic": "天气",
            "result": "生成中",
            "sent": 0,
        }
        store.record_contact(entry)
        b.complete(first, reply([WEB]), self.prepare(b, first))
        b.complete(first, final("记得带伞"), self.prepare(b, first))
        b.finish(first)
        store.record_contact(dict(entry, result="已发送", sent=1))
        for i in range(31):
            normal = turn()
            normal.bot_id = "12"
            normal.sender["id"] = "20"
            b.complete(normal, final(str(i)), self.prepare(b, normal))
            b.finish(normal)
        (record,) = store.contacts(True)
        self.assertEqual(record["actions"], [WEB, "say"])
        self.assertEqual(record["excerpt"], "记得带伞")
        self.assertEqual(record["turn_id"], first.turn_id)
        self.assertEqual(record["room"], room)
        latest = store.feed(room=room)
        self.assertFalse(latest["historical"])
        self.assertFalse(any(r["proactive"] for r in latest["turns"]))
        old = store.feed(room=room, focus=first.turn_id)
        self.assertTrue(old["historical"])
        (selected,) = [r for r in old["turns"] if r["proactive"]]
        self.assertEqual(selected["turn_id"], first.turn_id)
        self.assertEqual(selected["room_seq"], 1)
        self.assertFalse(store.feed(room="private:13:20", focus=first.turn_id)["turns"])
        self.assertFalse(store.feed(room=room, focus=normal.turn_id)["historical"])

    def test_legacy_contacts_migrate_once_without_modifying_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.db"
            b = Bridge(path)
            store = b.inspector.store
            for i in range(3):
                t = turn()
                t.bot_id = "12"
                t.sender["id"] = "20"
                b.complete(t, final("模拟输出"), self.prepare(b, t))
                b.finish(t)
                with store.db:
                    store.db.execute(
                        "UPDATE conversations SET sender=?, question=? WHERE turn_id=?",
                        (
                            "普通用户" if i == 1 else WAKE_SENDER,
                            "普通来信" if i == 2 else WAKE_INPUT,
                            t.turn_id,
                        ),
                    )
            with store.db:
                store.db.execute("DROP TABLE contacts")
            raw = list(store.db.execute("SELECT * FROM requests"))
            b.close()
            for _ in range(2):
                store = TraceStore(path)
                try:
                    (record,) = store.contacts(True)
                    self.assertFalse(store.contacts(False))
                    self.assertEqual(record["trigger"], "历史记录")
                    self.assertEqual(record["result"], "发送状态未知")
                    self.assertEqual(
                        [r["proactive"] for r in store.feed()["turns"]],
                        [False, False, True],
                    )
                    self.assertEqual(
                        raw, list(store.db.execute("SELECT * FROM requests"))
                    )
                finally:
                    store.close()

    def test_backfill_does_not_stream_old_pages_into_live_chat(self):
        b = Bridge()
        self.addCleanup(b.close)
        store = b.inspector.store
        ids = []
        for i in range(7):
            t = turn()
            b.complete(t, final(f"回复{i}"), self.prepare(b, t))
            b.finish(t)
            ids.append(t.turn_id)
        with store.lock, store.db:
            for uid in ids[:4]:
                store.bump(uid)
        page = store.feed(limit=2)
        self.assertEqual([r["turn_id"] for r in page["turns"]], ids[:-3:-1])
        self.assertFalse(store.feed(since=page["revision"])["turns"])
        earlier = store.feed(before=page["turns"][-1]["seq"], limit=2)
        self.assertEqual([r["turn_id"] for r in earlier["turns"]], [ids[4], ids[3]])
        with store.lock, store.db:
            for uid in ids[-3:]:
                store.bump(uid)
        delta = store.feed(since=page["revision"], limit=2)
        self.assertTrue(delta["more"])
        rest = store.feed(since=delta["revision"], limit=2)
        self.assertEqual(
            [r["turn_id"] for r in delta["turns"] + rest["turns"]], ids[-3:]
        )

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
            notice = req["contexts"][-1]["content"]
            self.assertIn("停止调用 web_search", notice)
            self.assertIn("原生搜索、网页读取和其他工具仍可使用", notice)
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
                    final(f"回复{i}"),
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
                    final("完成"),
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

    async def test_qq_rooms(self):
        b = Bridge()
        self.addCleanup(b.close)
        panel = Panel(SimpleNamespace(bridge=b, config={"inspect_body": True}))

        async def chat(**params):
            with patch(
                "astrbot_plugin_tavern.panel.request",
                SimpleNamespace(json=AsyncMock(return_value=params)),
            ):
                return json.loads((await panel.chat()).body)

        def create(group, sender, scope, bot="12", running=False):
            t = turn()
            t.group_id = group
            t.group_name = "同名群"
            t.bot_id = bot
            t.sender["id"] = sender
            t.scope = scope
            req = self.prepare(b, t)
            if not running:
                b.complete(t, final(scope), req)
                b.finish(t)
            return t

        self.assertEqual((await chat())["rooms"], [])
        group = create("20", "21", "group-a")
        a = await chat()
        key = a["room"]
        self.assertEqual(a["rooms"][0]["name"], "同名群")
        private = create("", "20", "private")
        create("30", "20", "another group")
        create("20", "21", "another bot", "13")
        create("", "21", "another private")
        self.assertEqual((await chat(room=key, since=a["revision"]))["turns"], [])
        create("20", "22", "group-b")
        self.assertEqual(
            [r["answer"] for r in (await chat(room=key))["turns"]],
            ["group-b", "group-a"],
        )
        live = create("20", "23", "group-b", running=True)
        other = create("", "24", "pending", running=True)
        update = await chat(room=key, since=a["revision"])
        self.assertEqual(len(update["rooms"]), 6)
        self.assertEqual([r["turn_id"] for r in update["active"]], [live.turn_id])
        self.assertEqual([r["answer"] for r in update["turns"]], ["group-b"])
        early = await chat(room=key, before=update["turns"][0]["seq"])
        self.assertEqual([r["turn_id"] for r in early["turns"]], [group.turn_id])
        pending = await chat(room="private:12:24")
        self.assertEqual(pending["turns"], [])
        self.assertEqual(pending["active"][0]["turn_id"], other.turn_id)
        self.assertIsNone(b.inspector.detail(private.steps[0]["detail_id"], key))
        self.assertIsNotNone(b.inspector.detail(group.steps[0]["detail_id"], key))
        self.assertFalse((await chat(room="invalid"))["turns"])
        panel.plugin.config["inspect_body"] = False
        self.assertNotIn("rooms", await chat(room=key))

    def test_legacy_rooms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            db = sqlite3.connect(path)
            db.executescript("""
                CREATE TABLE conversations(
                    seq INTEGER PRIMARY KEY, turn_id TEXT UNIQUE, at INTEGER, scope TEXT,
                    question TEXT, sender TEXT, answer TEXT, transport TEXT, steps INTEGER,
                    tools INTEGER, latest TEXT, revision INTEGER, finished INTEGER DEFAULT 0
                );
                CREATE TABLE requests(
                    detail_id TEXT PRIMARY KEY, turn_id TEXT, step INTEGER,
                    meta BLOB, payload BLOB, UNIQUE(turn_id,step)
                );
            """)
            refs = ["aaa1", "aaa2", None, "bbb3", None]
            for i, ref in enumerate(refs):
                short = "aaa" if i < 3 else "bbb"
                db.execute(
                    "INSERT INTO conversations (turn_id,scope,revision) VALUES(?,?,?)",
                    (str(i), short, i),
                )
                db.execute(
                    "INSERT INTO requests VALUES(?,?,1,?,?)",
                    (
                        str(i),
                        str(i),
                        json.dumps(dict(scope_ref=ref)).encode(),
                        b"unchanged",
                    ),
                )
            db.commit()
            db.close()
            store = TraceStore(path)
            self.assertEqual(len(store.rooms()), 4)
            store.bind_room("bbb3", "private:12:30", "小雨")
            store.bind_room("aaa1", "group:12:30", "乐队")
            store.close()
            store = TraceStore(path)
            try:
                self.assertEqual(
                    {r["id"]: r["turns"] for r in store.rooms()},
                    {
                        "private:12:30": 2,
                        "group:12:30": 1,
                        "legacy:aaa2": 1,
                        "legacy:aaa": 1,
                    },
                )
                self.assertTrue(
                    all(
                        r[0] == b"unchanged"
                        for r in store.db.execute("SELECT payload FROM requests")
                    )
                )
            finally:
                store.close()
