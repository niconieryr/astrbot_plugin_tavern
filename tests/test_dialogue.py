"""Real aiocqhttp dispatch and AstrBot quoted-media collection, offline receipts."""

import base64
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, call, patch

from aiocqhttp import CQHttp
from astrbot.api.event import MessageEventResult, ResultContentType
from astrbot.api.message_components import Image, Plain, Reply
from astrbot.api.provider import LLMResponse
from astrbot.core.astr_agent_runtime.main_agent.request import collect_initial_request
from astrbot.core.platform.astr_message_event import event_context
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)
from astrbot.core.utils.quoted_message.extractor import extract_quoted_message_text
from astrbot_plugin_tavern.bridge import Bridge, reply_tool
from astrbot_plugin_tavern.dialogue import BOUND, Dialogue, RestoreQuotes
from astrbot_plugin_tavern.dialogue_card import render
from astrbot_plugin_tavern.main import Tavern
from astrbot_plugin_tavern.panel import validate
from astrbot_plugin_tavern.preset import DEFAULTS, Turn
from astrbot_plugin_tavern.qq_context import provenance
from astrbot_plugin_tavern.streaming import Batch, Delivery
from PIL import Image as Pillow
from PIL import ImageFont

ORIGIN = "demo:FriendMessage:12345"
TEXT = "你回来啦？\n窗边还有座位。"
PHOTO = {
    "type": "image",
    "data": {"file": "photo.jpg", "url": "https://example.invalid/test.jpg"},
}


class DialogueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.bot = CQHttp()
        self.api = self.bot.api
        self.original = self.api.call_action = AsyncMock(
            return_value={"message_id": -77}
        )
        self.meta = PlatformMetadata("aiocqhttp", "test", "demo")
        platform = NS(meta=lambda: self.meta, get_client=lambda: self.bot)
        self.plugin = NS(
            config={"dialogue_chats": [ORIGIN]},
            context=NS(platform_manager=NS(get_insts=lambda: [platform])),
        )
        await self.load()

    async def load(self):
        self.dialogue = Dialogue(self.plugin, self.root)
        self.addCleanup(self.dialogue.close)
        await self.dialogue.start()
        self.dialogue.card = AsyncMock(return_value="YWJj")

    def event(self, *parts, peer="12345", bot="88"):
        msg = AstrBotMessage()
        msg.self_id = bot
        msg.message_id = "101"
        msg.type = MessageType.FRIEND_MESSAGE
        msg.sender = MessageMember(peer, "小林")
        msg.session_id = peer
        msg.message = list(parts) + [Plain("回来啦")]
        msg.message_str = "回来啦"
        msg.raw_message = {}
        return AiocqhttpMessageEvent(msg.message_str, msg, self.meta, peer, self.bot)

    def turn(self, event):
        turn = Turn(self.plugin.config, "demo", {"name": "小林"}, [], "test", None)
        turn.expressions = self.dialogue.enable(event)
        turn.structured = True
        return turn

    def test_expression_schema_only_for_bound_chat(self):
        other = self.turn(self.event(peer="55555"))
        original = reply_tool(other).parameters
        self.assertIn("game_content", original["required"])
        self.assertNotIn("emotion", original["properties"])
        turn = self.turn(self.event())
        schema = reply_tool(turn).parameters
        # v1.0: soliumbra_reply carries per-bubble emotions via <game emotion="...">
        self.assertIn("game_content", schema["required"])
        self.assertIn("emotion", schema["properties"]["game_content"]["description"])
        self.assertNotIn("emotion", schema["properties"])
        self.assertEqual(reply_tool(other).parameters, original)

    async def test_streamed_expressions_follow_say_not_keywords(self):
        event = self.event()
        turn = self.turn(event)
        turn.delivery = Delivery(event, ORIGIN, lambda: None)
        batch = Batch(turn)
        batch.accept({"text": "我没有生气。", "emotion": "shy"})
        batch.accept({"text": "我没有生气。", "emotion": "angry"})
        batch.accept(json.dumps({"text": "好呀！", "emotion": "sad"}))
        batch.accept({"text": "谢谢", "emotion": ["angry"]})
        batch.accept({"text": "才没有"})
        await turn.delivery.drain()
        self.assertEqual(
            self.dialogue.card.await_args_list,
            [
                call("我没有生气", "shy"),
                call("好呀！", "sad"),
                call("谢谢", "neutral"),
                call("才没有", "neutral"),
            ],
        )

    async def test_host_merged_say_preserves_faces_and_plain_history(self):
        event = self.event()
        turn = self.turn(event)
        bridge = Bridge()
        self.addCleanup(bridge.close)
        reply = LLMResponse(
            "tool",
            tools_call_name=["soliumbra_reply", "soliumbra_reply"],
            tools_call_args=[
                dict(game_content='<game emotion="surprise">诶？</game>'),
                dict(game_content='<game emotion="shy">才没有。</game>'),
            ],
            tools_call_ids=["a", "b"],
        )
        bridge.complete(turn, reply)
        self.assertEqual(reply.completion_text, "诶？\n才没有")
        self.assertEqual(reply.tools_call_args, [])
        self.assertNotIn("emotion", str(turn.pending))
        bridge.finish(turn)
        with event_context(event):
            for body in (reply.completion_text, "才没有", "修改后"):
                result = MessageEventResult().set_result_content_type(
                    ResultContentType.LLM_RESULT
                )
                result.chain = [Plain(body)]
                event.set_result(result)
                await event.send(result.derive(result.chain))
        self.assertEqual(
            self.dialogue.card.await_args_list,
            [
                call("诶？\n才没有", segments={"诶？": "surprise", "才没有": "shy"}),
                call("才没有", "shy"),
                call("修改后", None),
            ],
        )

    async def test_say_reload_quote_fallback_and_history(self):
        event = self.event()
        self.dialogue.enable(event)
        row = {"text": TEXT, "emotion": "happy"}
        queue = Delivery(event, ORIGIN, lambda: None)
        queue.enqueue(row)
        await queue.drain()
        self.assertEqual(row["status"], "sent")
        self.dialogue.card.assert_awaited_once_with(TEXT, "happy")
        self.original.assert_awaited_once_with(
            "send_private_msg",
            user_id=12345,
            message=[{"type": "image", "data": {"file": "base64://YWJj"}}],
        )
        self.dialogue.close()
        self.assertIs(self.api.call_action, self.original)
        self.plugin.config["dialogue_chats"] = []
        await self.load()
        reply = Reply(
            id=-77, sender_id=88, chain=[Image(file="photo.jpg")], message_str="[图片]"
        )
        follow = self.event(reply)
        incoming = {
            "message_id": -77,
            "sender": {"user_id": 88},
            "message": [PHOTO],
            "raw_message": "[CQ:image,file=photo.jpg]",
        }
        self.original.return_value = {"data": incoming}
        with event_context(follow):
            self.assertFalse(RestoreQuotes().filter(follow, {}))
            self.assertEqual(
                (reply.message_str, reply.text, reply.chain[0].text), (TEXT, TEXT, TEXT)
            )
            self.assertNotIn(
                "image_sources", provenance(follow.get_messages(), "12345")
            )
            self.assertIn(
                "窗边还有座位", await extract_quoted_message_text(follow, reply)
            )
            cfg = NS(
                provider_wake_prefix="",
                provider_settings={},
                max_quoted_fallback_images=4,
            )
            with patch.object(
                Image, "convert_to_file_path", side_effect=AssertionError
            ):
                req, ref = await collect_initial_request(follow, None, cfg)
            self.assertIsNone(ref)
            self.assertEqual(req.image_urls, [])
            self.assertEqual(
                (await self.bot.get_msg(message_id=-77))["data"]["raw_message"], TEXT
            )
            self.assertEqual(incoming["message"], [PHOTO])
            self.original.return_value = {"message": [PHOTO]}
            self.assertEqual((await self.bot.get_msg(id=-77))["raw_message"], TEXT)
            self.original.return_value = {**incoming, "sender": {"user_id": 51}}
            self.assertEqual((await self.bot.get_msg(id=-77))["message"], [PHOTO])
        other = {**incoming, "message_id": 9}
        self.original.return_value = {"messages": [incoming, other]}
        result = await self.bot.get_friend_msg_history(user_id=12345)
        self.assertEqual(
            result["messages"][0]["message"], [{"type": "text", "data": {"text": TEXT}}]
        )
        self.assertEqual(result["messages"][1], other)
        mismatch = await self.bot.get_friend_msg_history(user_id=55555)
        self.assertEqual(mismatch["messages"][0], incoming)

    async def test_ordinary_text_retains_result_and_quote_header(self):
        event = self.event()
        self.dialogue.enable(event)
        result = MessageEventResult().set_result_content_type(
            ResultContentType.LLM_RESULT
        )
        result.chain = [Reply(id=12), Plain(TEXT)]
        event.set_result(result)
        with event_context(event):
            await Tavern.delivered(self.plugin, event)
            await event.send(result.derive(result.chain))
        self.assertFalse(result.use_t2i_)
        self.assertEqual(result.get_plain_text().strip(), TEXT)
        self.assertEqual(
            [p["type"] for p in self.original.call_args.kwargs["message"]],
            ["reply", "image"],
        )
        self.assertEqual(result.chain[-1].text, TEXT)

    async def test_wrong_scope_sender_and_real_photos_untouched(self):
        await self.dialogue.receipts.save(("demo", "88", "12345"), -77, TEXT)
        for peer, bot, sender, mid in (
            ("23456", "88", "88", -77),
            ("12345", "99", "99", -77),
            ("12345", "88", "12345", -77),
            ("12345", "88", "88", 123),
        ):
            reply = Reply(id=mid, sender_id=sender, chain=[Image(file="photo.jpg")])
            self.dialogue.restore(self.event(reply, peer=peer, bot=bot))
            self.assertIsInstance(reply.chain[0], Image)
        reply = Reply(id=-77)
        event = self.event(reply, Image(file="photo.jpg"))
        self.dialogue.restore(event)
        self.assertEqual(reply.chain[0].text, TEXT)
        self.assertIsInstance(event.get_messages()[1], Image)
        group = self.event(Reply(id=-77, chain=[Image(file="photo.jpg")]))
        group.message_obj.type = MessageType.GROUP_MESSAGE
        group.message_obj.group_id = "12345"
        self.dialogue.enable(group)
        self.dialogue.restore(group)
        self.assertIsInstance(group.get_messages()[0].chain[0], Image)
        self.assertIsNone(group.get_extra(BOUND))
        for targets in (["demo:GroupMessage:12345"], [ORIGIN, ORIGIN], [None], ORIGIN):
            with self.assertRaises(ValueError):
                validate({**DEFAULTS, "dialogue_chats": targets})

    async def test_unlisted_disabled_and_render_failure_stay_text_no_send_retry(self):
        self.dialogue.enable(self.event())
        self.dialogue.card.side_effect = OSError()
        for peer in ("12345", "67890"):
            event = self.event(peer=peer)
            self.dialogue.enable(event)
            await Delivery(event, peer, lambda: None)._deliver({"text": TEXT})
            self.assertEqual(
                self.original.call_args.kwargs["message"][0]["type"], "text"
            )
        self.dialogue.card.assert_awaited_once()
        self.dialogue.card.side_effect = None
        self.original.reset_mock()
        self.original.side_effect = TimeoutError()
        event = self.event()
        self.dialogue.enable(event)
        row = {"text": TEXT}
        await Delivery(event, "timeout", lambda: None)._deliver(row)
        self.assertEqual(row["status"], "failed")
        self.original.assert_awaited_once()
        self.assertFalse(self.dialogue.receipts.rows)

    def test_card_pagination_and_plaintext_fallback(self):
        with patch(
            "astrbot_plugin_tavern.dialogue_card.font",
            side_effect=lambda size, path=None: ImageFont.load_default(size=size),
        ):
            encoded = render(self.root, "sample\n" * 8)
            with Pillow.open(BytesIO(base64.b64decode(encoded))) as image:
                self.assertEqual(image.size, (1600, 1200))
            self.assertIsNone(render(self.root, "https://example.invalid/page"))
            self.assertIsNone(render(self.root, "a\n" * 45))

    def test_local_preset_uses_emotion_and_layer_order(self):
        for directory, color in (
            ("portraits/neutral", "green"),
            ("portraits/happy", "red"),
            ("backgrounds", "blue"),
            ("components", "yellow"),
        ):
            folder = self.root / directory
            folder.mkdir(parents=True)
            Pillow.new("RGB", (32, 32), color).save(folder / "fixture.png")
        style = {
            "canvas_width": 1600,
            "canvas_height": 600,
            "background_color": "black",
            "character_left": 0,
            "character_bottom": 0,
            "character_width": 300,
            "box_left": 220,
            "box_top": 300,
            "box_width": 1300,
            "box_height": 300,
            "text_color": "white",
            "text_stroke_width": 1,
            "text_stroke_color": "white",
            "font_size": 54,
            "padding": 22,
            "line_height": 1.1,
            "body_font": "demo.ttf",
            "character_z_index": 2,
            "textbox_z_index": 3,
            "text_overlays": [
                {
                    "type": "image",
                    "image": "fixture.png",
                    "width": 400,
                    "height": 100,
                    "left": 0,
                    "top": 480,
                    "z_index": 1,
                },
                {
                    "type": "text",
                    "text": "A",
                    "font": "demo.ttf",
                    "font_size": 32,
                    "left": 200,
                    "top": 230,
                    "color": "white",
                    "stroke_width": 1,
                    "stroke_color": "black",
                    "z_index": 4,
                },
            ],
        }
        (self.root / "anan.json").write_text(
            json.dumps({"layout": style}), encoding="utf-8"
        )
        with patch(
            "astrbot_plugin_tavern.dialogue_card.font",
            side_effect=lambda size, path=None: ImageFont.load_default(size=size),
        ):
            encoded = render(self.root, "hello", "happy")
            joined = render(
                self.root, "yes\nno", segments={"yes": "happy", "no": "../backgrounds"}
            )
            edited = render(self.root, "好呀", segments={"old": "happy"})
        with Pillow.open(BytesIO(base64.b64decode(joined))) as image:
            self.assertEqual(image.size, (1600, 1200))
            self.assertGreater(image.getpixel((100, 500))[0], 240)
            self.assertGreater(image.getpixel((100, 1100))[1], 110)
        with Pillow.open(BytesIO(base64.b64decode(edited))) as image:
            self.assertLess(image.getpixel((100, 500))[0], 15)
        with Pillow.open(BytesIO(base64.b64decode(encoded))) as image:
            self.assertEqual(image.size, (1600, 600))
            self.assertGreater(image.getpixel((100, 500))[0], 240)
            self.assertLess(image.getpixel((100, 500))[1], 15)
            self.assertGreater(image.getpixel((350, 500))[1], 240)
            self.assertGreater(image.getpixel((100, 100))[2], 240)
