import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS


class Config(dict):
    def save_config(self):
        self.saved = dict(self)


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = Config(DEFAULTS)
        self.panel = Panel(SimpleNamespace(config=self.config))

    async def save(self, body):
        with patch(
            "astrbot_plugin_tavern.panel.request",
            SimpleNamespace(json=AsyncMock(return_value=body)),
        ):
            return json.loads((await self.panel.save()).body)

    def test_fields(self):
        for change in [
            {"mode": "invalid"},
            {"extra": None},
            {"scan": True},
            {"scan": 0},
            {"scan": 13},
            {"structured": "true"},
            {"private": "x"},
            {"routes": "私:123=B\n私:123=A"},
            {"routes": "群:123=C"},
            {"entries": "背景|||"},
            {"guide_a": "{{history}}{{history}}"},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate({**DEFAULTS, **change})
        validate(
            {
                **DEFAULTS,
                "entries": "规则|测试|*|示例",
                "routes": "群:123=B\n私:123=关闭",
                "guide_b": "",
            }
        )

    async def test_save_conflict(self):
        body = self.panel.snapshot()
        body["values"].update(mode="B 猫神引导", guide_b="自定义")
        result = await self.save(body)
        self.assertNotEqual(result["revision"], body["revision"])
        self.assertEqual(self.config.saved["guide_b"], "自定义")
        body["values"]["guide_b"] = "过期的编辑"
        self.assertEqual((await self.save(body))["status"], "error")
        self.assertEqual(self.config["guide_b"], "自定义")
        self.panel.closed = True
        self.assertEqual((await self.save(result))["status"], "error")

    async def test_failed_save(self):
        body = self.panel.snapshot()
        body["values"]["guide_b"] = "草稿"
        with patch.object(self.config, "save_config", side_effect=OSError):
            self.assertEqual((await self.save(body))["status"], "error")
        self.assertEqual(self.config, DEFAULTS)

    def test_isolated_preview(self):
        values = {
            **DEFAULTS,
            "entries": "背景|排练|吉他|周五见",
            "guide_b": "开场{{history}}结束",
        }
        result = preview(
            {
                "mode": "B",
                "messages": ["早上好", "早呀", "吉他在哪"],
                "values": values,
                "output": "<game>桌上</game><summary>找到吉他</summary>",
            }
        )
        self.assertEqual(result["active"], ["排练"])
        self.assertEqual(result["text"], "桌上")
        self.assertEqual(result["summary"], "找到吉他")
        self.assertIn(
            "开场", json.loads(result["messages"][3]["content"])["instructions"]
        )
        self.assertIn(
            "结束", json.loads(result["messages"][-1]["content"])["guide_end"]
        )
        self.assertEqual(self.config, DEFAULTS)
        for messages in [[], [""], ["a", "b"], ["a"] * 67]:
            with self.assertRaises(ValueError):
                preview({"mode": "B", "messages": messages, "values": values})
