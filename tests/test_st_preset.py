"""Synthetic Chat Completion settings and the authenticated read-only route."""

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.st_preset import AssemblyError, preset_entries


def sample():
    return {
        "main_api": "openai",
        "extension_settings": {"secret": "unrelated"},
        "oai_settings": {
            "preset_settings_openai": "测试用预设",
            "prompts": [
                {"identifier": "spare", "content": "备用"},
                {"identifier": "chatHistory", "marker": True},
                {
                    "identifier": "format",
                    "name": "正文格式",
                    "role": "system",
                    "content": "<game>{{char}}</game>",
                    "injection_position": 1,
                    "injection_depth": 0,
                    "injection_trigger": ["normal"],
                    "extra": {"secret": "unrelated"},
                },
            ],
            "prompt_order": [
                {"character_id": 100000, "order": [{"identifier": "spare"}]},
                {
                    "character_id": "100001",
                    "order": [
                        {"identifier": "format", "enabled": False},
                        {"identifier": "chatHistory", "enabled": True},
                    ],
                },
            ],
        },
    }


class PresetTests(unittest.IsolatedAsyncioTestCase):
    def test_order_switches_markers_and_unlisted(self):
        settings = sample()
        original = deepcopy(settings)
        data = preset_entries(settings)
        self.assertEqual(settings, original)
        self.assertEqual(data["name"], "测试用预设")
        first, marker, spare = data["entries"]
        self.assertEqual(first["position"], 1)
        self.assertIs(first["enabled"], False)
        self.assertEqual(first["content"], "<game>{{char}}</game>")
        self.assertEqual((first["depth"], first["order"]), (0, 100))
        self.assertEqual(first["triggers"], ["normal"])
        self.assertTrue(marker["marker"] and marker["enabled"])
        self.assertEqual(marker["identifier"], "chatHistory")
        self.assertIsNone(spare["position"])
        self.assertIsNone(spare["enabled"])
        self.assertNotIn("unrelated", str(data))

    def test_missing_reference_and_absent_global_order(self):
        settings = sample()
        groups = settings["oai_settings"]["prompt_order"]
        groups[1]["character_id"] = 100001
        groups[1]["order"].insert(0, {"identifier": "missing", "enabled": True})
        missing = preset_entries(settings)["entries"][0]
        self.assertTrue(missing["missing"])
        self.assertEqual(missing["content"], "")
        groups.pop()
        self.assertTrue(
            all(e["position"] is None for e in preset_entries(settings)["entries"])
        )

    def test_invalid_settings_are_not_silently_substituted(self):
        settings = sample()
        for value in (
            dict(settings, main_api="textgenerationwebui"),
            {"main_api": "openai"},
        ):
            with self.assertRaises(AssemblyError):
                preset_entries(value)
        prompts = settings["oai_settings"]["prompts"]
        prompts.append(prompts[0])
        with self.assertRaises(AssemblyError):
            preset_entries(settings)

    async def fetch(self, handler):
        client = httpx.AsyncClient
        panel = Panel(SimpleNamespace(config={"st_port": 18765}))
        with patch(
            "astrbot_plugin_tavern.st_preset.httpx.AsyncClient",
            lambda **kw: client(transport=httpx.MockTransport(handler), **kw),
        ):
            return await panel.st_preset()

    async def test_only_reads_saved_settings_with_session_token(self):
        calls = []

        def handle(req):
            calls.append((req.method, req.url.path))
            self.assertEqual((req.url.host, req.url.port), ("127.0.0.1", 18765))
            if req.url.path == "/csrf-token":
                return httpx.Response(
                    200,
                    json={"token": "test"},
                    headers={"Set-Cookie": "sid=demo; Path=/"},
                )
            self.assertEqual(req.headers["x-csrf-token"], "test")
            self.assertEqual(req.headers["cookie"], "sid=demo")
            self.assertEqual(json.loads(req.content), {})
            return httpx.Response(
                200,
                json={
                    "settings": json.dumps(sample()),
                    "openai_settings": ["unrelated"],
                },
            )

        result = await self.fetch(handle)
        self.assertEqual(calls, [("GET", "/csrf-token"), ("POST", "/api/settings/get")])
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(result.body), preset_entries(sample()))

    async def test_redirect_and_invalid_response_never_expose_raw_data(self):
        for response in (
            httpx.Response(
                302, headers={"Location": "https://example.invalid/unrelated"}
            ),
            httpx.Response(200, text="unrelated"),
        ):
            handler = Mock(return_value=response)
            data = json.loads((await self.fetch(handler)).body)
            self.assertEqual(data["status"], "error")
            self.assertNotIn("unrelated", str(data))
            handler.assert_called_once()

    async def test_closed_panel_never_connects(self):
        panel = Panel(SimpleNamespace(config={}))
        panel.closed = True
        with patch("astrbot_plugin_tavern.panel.read_preset") as read:
            self.assertEqual(
                json.loads((await panel.st_preset()).body)["status"], "error"
            )
            read.assert_not_called()
