"""Only artificial session metadata is used by these picker tests."""

import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from astrbot_plugin_tavern.main import Tavern
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.preset import DEFAULTS

DM = "demo:FriendMessage:12345"
OTHER = "second:FriendMessage:12345"
GROUP = "demo:GroupMessage:12345"


class Config(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.save_config = Mock()


class PickerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = AsyncMock()
        self.db.get_umo_aliases.return_value = []
        self.db.get_umo_senders.return_value = []
        self.db.get_filtered_conversations.return_value = ([], 0)
        platforms = [
            NS(meta=lambda: NS(id="demo", name="aiocqhttp")),
            NS(meta=lambda: NS(id="second", name="onebot")),
            NS(meta=lambda: NS(id="other", name="telegram")),
        ]
        self.context = NS(
            platform_manager=NS(get_insts=lambda: platforms),
            get_db=lambda: self.db,
        )
        self.config = Config()
        self.plugin = NS(config=self.config, context=self.context)
        self.panel = Panel(self.plugin)

    async def test_selection_from_metadata_only(self):
        now = datetime.now()
        self.db.get_umo_aliases.return_value = [
            NS(umo=umo, user_alias="小雨", auto_name="Rain", updated_at=now)
            for umo in (DM, GROUP, "other:FriendMessage:12345", "demo:FriendMessage:x")
        ]
        self.db.get_umo_senders.return_value = [
            (NS(umo=umo, sender_name="小林", updated_at=now), None)
            for umo in (DM, GROUP, "demo:FriendMessage:55")
        ]
        self.db.get_filtered_conversations.return_value = (
            [
                NS(user_id=umo, updated_at=now + timedelta(seconds=1), title="私密标题")
                for umo in (OTHER, OTHER, GROUP)
            ],
            3,
        )
        res = await self.panel.private_sessions()
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.assertEqual(
            json.loads(res.body)["sessions"],
            [
                {"origin": OTHER, "alias": "", "name": ""},
                {"origin": DM, "alias": "小雨", "name": "Rain"},
                {"origin": "demo:FriendMessage:55", "alias": "", "name": "小林"},
            ],
        )
        args = self.db.get_filtered_conversations.await_args.kwargs
        self.assertFalse(args["include_history"])
        self.assertEqual(args["platform_ids"], ["demo", "second"])
        self.assertEqual(args["message_types"], ["FriendMessage"])
        self.config.save_config.assert_not_called()

    async def test_empty_or_failed_listing_never_changes_saved_selection(self):
        self.config["active_chats"] = [DM]
        self.assertEqual(
            json.loads((await self.panel.private_sessions()).body)["sessions"], []
        )
        self.db.get_umo_aliases.side_effect = RuntimeError("private detail")
        res = json.loads((await self.panel.private_sessions()).body)
        self.assertEqual(res["status"], "error")
        self.assertNotIn("private detail", str(res))
        self.panel.closed = True
        res = json.loads((await self.panel.private_sessions()).body)
        self.assertEqual(res["status"], "error")
        self.assertEqual(self.panel.snapshot()["values"]["active_chats"], [DM])
        self.config.save_config.assert_not_called()

    async def test_resident_picker_includes_groups_and_leaves_dm_lists_alone(self):
        now = datetime.now()
        self.db.get_filtered_conversations.return_value = (
            [NS(user_id=origin, updated_at=now) for origin in (GROUP, DM)],
            2,
        )
        res = json.loads((await self.panel.st_sessions()).body)
        self.assertEqual({i["origin"] for i in res["sessions"]}, {GROUP, DM})
        self.assertFalse(
            self.db.get_filtered_conversations.await_args.kwargs["include_history"]
        )
        res = json.loads((await self.panel.private_sessions()).body)
        self.assertEqual([i["origin"] for i in res["sessions"]], [DM])
        self.plugin.bridge = Mock()
        self.plugin.preload = Mock()
        payload = self.panel.snapshot()
        payload["values"]["st_keep_chats"] = [GROUP, DM]
        with patch(
            "astrbot_plugin_tavern.panel.request",
            NS(json=AsyncMock(return_value=payload)),
        ):
            saved = json.loads((await self.panel.save()).body)
        self.assertEqual(saved["values"]["st_keep_chats"], [GROUP, DM])
        self.assertEqual(saved["values"]["active_chats"], [])
        self.assertEqual(saved["values"]["dialogue_chats"], [])
        self.assertEqual(self.plugin.bridge.sillytavern.pool.targets, {GROUP, DM})
        self.plugin.preload.assert_called_once()

    async def test_residency_persistence_and_rollback(self):
        self.plugin.bridge = Mock()
        Tavern.set_residency(self.plugin, GROUP, True)
        Tavern.set_residency(self.plugin, GROUP, True)
        self.assertEqual(self.config["st_keep_chats"], [GROUP])
        self.config.save_config.assert_called_once()
        self.config.save_config.side_effect = OSError("no space")
        with self.assertRaises(ValueError):
            Tavern.set_residency(self.plugin, GROUP, False)
        self.assertEqual(self.config["st_keep_chats"], [GROUP])
        self.assertEqual(self.plugin.bridge.sillytavern.pool.targets, {GROUP})
        self.assertEqual(self.config.save_config.call_count, 2)

    async def test_legacy_upgrade_and_explicit_save(self):
        self.config["active_chats"] = f" {DM}\r\n\n{OTHER} "
        self.plugin.panel = Mock()
        await Tavern.initialize(self.plugin)
        self.assertEqual(self.config["active_chats"], [DM, OTHER])
        await Tavern.initialize(self.plugin)
        self.config.save_config.assert_called_once()
        payload = self.panel.snapshot()
        self.plugin.proactive = AsyncMock()
        with patch(
            "astrbot_plugin_tavern.panel.request",
            NS(json=AsyncMock(return_value=payload)),
        ):
            for selection in ([OTHER], []):
                payload["values"]["active_chats"] = selection
                result = json.loads((await self.panel.save()).body)
                self.assertEqual(self.config["active_chats"], selection)
                self.assertEqual(result["values"]["active_chats"], selection)
                payload.update(result)
        self.assertEqual(self.plugin.proactive.configure.await_count, 2)
