import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiocqhttp.event import Event
from astrbot.api.provider import LLMResponse
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.ledger import Ledger
from astrbot_plugin_tavern.main import TURN, Tavern
from astrbot_plugin_tavern.message_time import event_timing, message_clock
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.preset import Preset, Turn


SENT = int(datetime(2026, 5, 21, 15, 59, 32, tzinfo=timezone.utc).timestamp())
RECEIVED = SENT + 1
START = SENT + 180


def incoming(sent=SENT, received=RECEIVED):
    return SimpleNamespace(raw_message=Event(time=sent), timestamp=received)


def user():
    return dict(
        role="user",
        content=[
            dict(type="text", text="再说一句"),
            dict(
                type="text",
                text="<system_reminder>Current datetime: 2026-05-22 00:02 (CST), Weekday: Friday</system_reminder>",
            ),
        ],
    )


class MessageTimeTests(unittest.IsolatedAsyncioTestCase):
    def test_onebot_seconds_milliseconds_and_fallbacks(self):
        for stamp in [SENT, str(SENT), SENT * 1000 + 123, str(SENT * 1000)]:
            clock = event_timing(incoming(stamp), START)
            self.assertEqual(clock["sent_at"], SENT)
            self.assertEqual(message_clock(clock, "Asia/Shanghai"), "2026-05-21 23:59")
            self.assertEqual(message_clock(clock, "UTC"), "2026-05-21 15:59")
        for bad in [True, None, "oops", 0, -1, {}, START + 1000, "9" * 5000]:
            clock = event_timing(incoming(bad), START)
            self.assertNotIn("sent_at", clock)
            self.assertEqual(clock["received_at"], RECEIVED)
            self.assertEqual(message_clock(clock, "UTC"), "2026-05-21 15:59")
        missing = event_timing(incoming(None, None), START)
        self.assertIsNone(message_clock(missing, "UTC"))
        self.assertEqual(missing, {"processing_at": START})
        self.assertEqual(message_clock(clock, "not/a/zone"), message_clock(clock, None))

    async def prepare(self, enabled=True, **config):
        bridge = Bridge()
        self.addCleanup(bridge.close)
        provider = SimpleNamespace(provider_config={})
        context = Mock()
        context.get_using_provider_async = AsyncMock(return_value=provider)
        context.get_config.return_value = {
            "timezone": "Asia/Shanghai",
            "provider_settings": {"datetime_system_prompt": enabled},
        }
        plugin = SimpleNamespace(
            current=AsyncMock(return_value=("开启", "", "猫神引导")),
            bridge=bridge,
            context=context,
            config={"ledger": False, "inspect_body": True, **config},
        )
        event = Mock(message_obj=incoming(), unified_msg_origin="demo")
        event.get_extra.return_value = None
        event.get_platform_name.return_value = "aiocqhttp"
        event.get_self_id.return_value = "901"
        event.get_group_id.return_value = "456"
        event.get_sender_id.return_value = "123"
        event.get_sender_name.return_value = "小雨"
        event.get_messages.return_value = []
        req = SimpleNamespace(
            conversation=SimpleNamespace(cid="demo"),
            extra_user_content_parts=[],
            contexts=[],
        )
        with (
            patch("astrbot_plugin_tavern.main.time", return_value=START),
            patch.object(bridge, "bind", return_value=True),
        ):
            await Tavern.prepare(plugin, event, req)
        context.get_config.assert_called_once_with("demo")
        name, turn = event.set_extra.call_args.args
        self.assertEqual(name, TURN)
        return plugin, turn

    async def test_invalid_entries_skip_guide_only_for_this_request(self):
        plugin, turn = await self.prepare(
            guide_entries="[", b_modules=False, guide_b="旧文案"
        )
        result = plugin.bridge.preset.project(turn, [user()], True)
        init = next(
            json.loads(m["content"])
            for m in result
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertNotIn("【猫神 ·", init["instructions"])
        self.assertNotIn("旧文案", str(result))
        self.assertEqual(plugin.config["guide_entries"], "[")

    async def test_delayed_event_and_replay_across_midnight(self):
        plugin, t = await self.prepare()
        preset = plugin.bridge.preset
        result = preset.project(t, [user()], True)
        self.assertEqual(json.loads(result[-1]["content"])["time"], "2026-05-21 23:59")
        self.assertIn(
            "2026-05-22 00:02", json.loads(result[-1]["content"])["current_time"]
        )
        preset.remember(t, "收到", "记录")
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(Path(tmp) / "test.db")
            ledger.save(t.scope, *t.pending)
            later = Turn({}, t.scope, t.sender, [], t.cid, None)
            later.records = ledger.read(t.scope)
            history = [
                user(),
                dict(role="assistant", content="收到"),
                dict(role="user", content="继续"),
            ]
            replay = Preset().project(later, history, True)
            self.assertIn("2026-05-21 23:59", str(replay))
            self.assertNotIn("2026-05-22 00:02", str(replay))

    async def test_time_prompt_disabled(self):
        plugin, t = await self.prepare(False)
        self.assertNotIn("time", t.qq)
        self.assertEqual(t.timing["sent_at"], SENT)

    async def test_no_platform_time_does_not_invent_a_send_time(self):
        plugin, t = await self.prepare()
        t.timing = event_timing(incoming(None, None), START)
        t.qq = {}
        b = plugin.bridge
        _, req = b.prepare(
            t.provider,
            dict(
                contexts=[user()],
                extra_user_content_parts=t.parts,
                conversation_id=t.cid,
            ),
        )
        current = json.loads(req["contexts"][-1]["content"])
        self.assertNotIn("time", current)
        self.assertIn("current_time", current)
        b.complete(
            t,
            LLMResponse(
                "tool",
                tools_call_name=["say"],
                tools_call_ids=["a"],
                tools_call_args=[{"text": "好"}],
            ),
            req,
        )
        b.finish(t)
        row = b.inspector.store.feed()["turns"][0]
        self.assertNotIn("sent_at", row)
        self.assertNotIn("received_at", row)
        self.assertEqual(row["processing_at"], START)

    async def test_active_completed_and_multi_step_timestamps(self):
        plugin, t = await self.prepare()
        panel = Panel(plugin)
        b = plugin.bridge
        for n in range(2):
            with patch("astrbot_plugin_tavern.inspection.time") as clock:
                clock.time.return_value = START + n * 100
                clock.monotonic.side_effect = [1.0, 3.25]
                _, req = b.prepare(
                    t.provider,
                    dict(
                        contexts=[user()],
                        extra_user_content_parts=t.parts,
                        conversation_id=t.cid,
                    ),
                )
                if not n:
                    with patch(
                        "astrbot_plugin_tavern.panel.request",
                        SimpleNamespace(json=AsyncMock(return_value={})),
                    ):
                        active = json.loads((await panel.chat()).body)["active"][0]
                    self.assertEqual(active["at"], SENT)
                    self.assertEqual(active["processing_at"], START)
                reply = (
                    LLMResponse(
                        "tool",
                        tools_call_name=["say"],
                        tools_call_ids=["a"],
                        tools_call_args=[{"text": "好了"}],
                    )
                    if n
                    else LLMResponse(
                        "tool",
                        tools_call_name=["lookup"],
                        tools_call_ids=["demo"],
                        tools_call_args=[{}],
                    )
                )
                with patch(
                    "astrbot_plugin_tavern.metrics.time",
                    return_value=START + n * 100 + 2,
                ):
                    b.complete(t, reply, req)
        b.finish(t)
        row = b.inspector.store.feed()["turns"][0]
        self.assertEqual(row["at"], SENT)
        self.assertEqual(row["received_at"], RECEIVED)
        self.assertEqual(row["answer_at"], START + 102)
        detail = b.inspector.detail(row["latest"])
        self.assertEqual(detail["timeline"][0]["sent_at"], SENT)
        self.assertNotIn("sent_at", detail["timeline"][1])
        self.assertEqual([s["duration_ms"] for s in detail["requests"]], [2250, 2250])
        self.assertEqual(detail["requests"][1]["request_at"], START + 100)
