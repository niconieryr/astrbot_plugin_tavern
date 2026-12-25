"""Compare live and replayed user parts after AstrBot's Gemini conversion."""

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.core.provider.sources import gemini_source
from astrbot_plugin_tavern.preset import Preset, Turn


def turn():
    return Turn(
        {"b_modules": True},
        "B",
        "test",
        {"name": "小雨", "chat": "群聊"},
        [],
        "cid",
        None,
    )


def user(content):
    return {"role": "user", "content": content}


def text(value):
    return {"type": "text", "text": value}


def image(value):
    return {"type": "image_url", "image_url": {"url": value}}


async def wire(messages):
    resolve = AsyncMock(
        return_value=SimpleNamespace(base64_data="YWJj", mime_type="image/png")
    )
    with patch.object(gemini_source, "resolve_media_ref_to_base64_data", resolve):
        return await gemini_source.ProviderGoogleGenAI._prepare_conversation(
            None, {"messages": messages, "model": "gemini-3"}
        )


class ImageReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_attachment_stays_outside_the_user_envelope(self):
        direct = text("[Image 1: original path example.png]")
        quoted = text("[Image 1 in quoted message: original path example.png]")
        skipped = text(
            "[Image Attachment: original path sample.gif; skipped: image unavailable]"
        )
        for parts in (
            [direct, image("one")],
            [quoted, image("one")],
            [text("[Image unavailable]")],
            [skipped],
            [
                direct,
                text("[Image 2 in quoted message: original path other.png]"),
                image("one"),
                image("two"),
            ],
            [text("[Image Caption in quoted message]: 一片树叶")],
        ):
            with self.subTest(label=parts[0]["text"], length=len(parts)):
                p = Preset()
                t = turn()
                history = [
                    user("早"),
                    {"role": "assistant", "content": "早呀"},
                    user(
                        [
                            text("看这里"),
                            text("<Quoted Message>\n(小风): 叶子\n</Quoted Message>"),
                            *parts,
                        ]
                    ),
                ]
                original = deepcopy(history)
                live = await wire(p.project(t, history, True))
                p.remember(t, "看到了", "测试小结")
                replay = await wire(
                    p.project(
                        turn(),
                        history
                        + [{"role": "assistant", "content": "看到了"}, user("然后呢")],
                        True,
                    )
                )
                i = next(
                    i
                    for i, c in enumerate(live)
                    if c.parts[0].function_response
                    and c.parts[0].function_response.name == "soliumbra_reply"
                )
                payload = json.loads(
                    live[i].parts[0].function_response.response["content"]
                )
                self.assertEqual(payload["user_input"], "看这里")
                self.assertEqual(payload["quoted_messages"][0]["name"], "小风")
                self.assertEqual(len(live[i].parts), len(parts) + 1)
                self.assertEqual(live[i].parts[1].text, parts[0]["text"])
                self.assertEqual(live[: i + 1], replay[: i + 1])
                self.assertEqual(history, original)

    def test_first_message_and_fallback(self):
        label = "[Image 1 in quoted message: original path sample.png]"
        parts = [text(label), image("one")]
        for native in (True, False):
            ms = Preset().project(
                turn(),
                [
                    user([text("看看"), *parts]),
                    {"role": "assistant", "content": "嗯"},
                    user("还有吗"),
                ],
                native,
            )
            if native:
                init = next(
                    m for m in ms if m.get("tool_call_id") == "call_init_context_00"
                )
                value = json.loads(init["content"])
                self.assertIn(user(parts), ms)
            else:
                value = json.loads(ms[1]["content"][0]["text"])
                self.assertEqual(ms[1]["content"][1:], parts)
            self.assertEqual(value["user_input"], "看看")
