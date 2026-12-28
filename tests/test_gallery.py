"""Test the real inspector hooks with generated images and a mock provider."""

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image, PngImagePlugin
from astrbot.api.message_components import Image as QQImage
from astrbot_plugin_tavern.bridge import Bridge
from astrbot_plugin_tavern.gallery import deliveries, request_pictures, turn_gallery
from astrbot_plugin_tavern.main import Tavern
from astrbot_plugin_tavern.panel import Panel
from astrbot_plugin_tavern.trace_store import TraceStore
from test_inspection import Provider, turn


def sample(color):
    with io.BytesIO() as out:
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "PRIVATE")
        Image.new("RGB", (600, 400), color).save(out, "PNG", pnginfo=info)
        return out.getvalue()


def inline(color):
    value = base64.urlsafe_b64encode(sample(color)).decode().rstrip("=")
    return dict(inlineData=dict(mimeType="image/png", data=value))


def envelope(row):
    return dict(
        functionResponse=dict(
            name="soliumbra_reply", response=dict(content=json.dumps(row))
        )
    )


class GalleryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "plugin_data" / "test" / "inspection.sqlite3"
        self.path.parent.mkdir(parents=True)
        self.bridge = Bridge(self.path)
        self.addCleanup(self.bridge.close)
        self.store = self.bridge.inspector.store
        self.provider = Provider()
        self.addAsyncCleanup(self.provider._http_client.aclose)
        self.cfg = dict(inspect_body=True)
        self.plugin = SimpleNamespace(bridge=self.bridge, config=self.cfg)
        self.panel = self.plugin.panel = Panel(self.plugin)
        self.plugin.sent = lambda *a, **kw: Tavern.sent(self.plugin, *a, **kw)
        self.room = "group:10:20"

    async def capture(self, steps=1):
        inspector = self.bridge.inspector
        t = turn(self.provider)
        t.bot_id, t.group_id = "10", "20"
        t.sender = {"name": "小雨", "id": "30"}
        row = dict(
            sender=t.sender, user_input="换个颜色", image_sources=[{"source": "quote"}]
        )
        t.inputs = [(row, {})]
        body = {
            "contents": [
                dict(
                    role="user",
                    parts=[envelope(dict(user_input="之前")), inline("red")],
                ),
                dict(role="user", parts=[envelope(row), inline("blue")]),
                dict(
                    role="user",
                    parts=[
                        dict(functionResponse=dict(name="example", response={})),
                        inline("green"),
                    ],
                ),
                dict(role="model", parts=[dict(thought=True, **inline("white"))]),
            ]
        }
        for i in range(steps):
            inspector.begin(t)
            with inspector.tracking(t):
                await self.provider._http_client.post(
                    "https://example.invalid/models/demo:generateContent", json=body
                )
            step = dict(
                step=i + 1,
                scope="demo",
                turn_id=t.turn_id,
                transport="结构化回复",
                at=20 + i,
                tools=[],
            )
            inspector.finish(t, dict(contexts=[]), dict(calls=[], visible="完成"), step)
            self.assertIn("detail_id", step)
            t.steps.append(step)
        return t

    async def picture(self, room, key, full=False):
        request = SimpleNamespace(
            json=AsyncMock(return_value={"room": room, "id": key, "full": full})
        )
        with patch("astrbot_plugin_tavern.panel.request", request):
            response = await self.panel.picture()
        return json.loads(response.body)

    async def test_wire_preview_isolated_deduplicated_and_persistent(self):
        t = await self.capture(2)
        step = t.steps[-1]
        detail = self.bridge.inspector.detail(step["detail_id"], self.room)
        self.assertNotIn(inline("blue")["inlineData"]["data"], str(detail))
        self.assertEqual(
            self.store.db.execute("select count(*) from pictures").fetchone()[0], 3
        )
        for s in detail["timeline"]:
            self.assertEqual(
                [p["kind"] for p in s["images"]], ["history", "quote", "context"]
            )
        gallery = detail["gallery"]
        self.assertEqual(
            [(p["kind"], p["steps"]) for p in gallery["viewed"]],
            [("quote", [1, 2])],
        )
        self.assertEqual(gallery["history"][0]["kind"], "history")
        self.assertEqual(gallery["context"][0]["steps"], [1, 2])
        self.assertFalse(gallery["sent"] or gallery["projected"])
        first = self.bridge.inspector.detail(t.steps[0]["detail_id"], self.room)
        self.assertEqual(gallery, first["gallery"])
        other = TraceStore(self.path)
        self.addCleanup(other.close)
        row = other.feed(room=self.room)["turns"][0]
        self.assertEqual(row["sender_id"], "30")
        self.assertEqual(len(row["images"]), 1)
        key = row["images"][0]["id"]
        for full, width in ((True, 600), (False, 336)):
            reply = await self.picture(self.room, key, full)
            raw = base64.b64decode(reply["jpeg"])
            with Image.open(io.BytesIO(raw)) as img:
                self.assertEqual(img.format, "JPEG")
                self.assertEqual(img.width, width)
                self.assertNotIn("Comment", img.info)
        for room, id_ in (("private:10:30", key), (self.room, "../image.png")):
            self.assertNotIn("jpeg", await self.picture(room, id_))
        self.cfg["inspect_body"] = False
        self.assertNotIn("jpeg", await self.picture(self.room, key))

    def test_gallery_counts_only_confirmed_inputs_once_in_request_order(self):
        def link(key, step, kind="context"):
            return dict(
                id=key,
                step=step,
                kind=kind,
                msg=-1 if kind == "sent" else 0,
                width=80,
                height=50,
            )

        gallery = turn_gallery(
            [
                link("a", 1, "sent"),
                link("b", 1),
                link("b", 1, "quote"),
                link("c", 2),
                link("a", 2),
                link("d", 3, "sent"),
                link("a", 3),
                link("b", 3),
            ],
            {1: "gemini", 2: "projected", 3: "gemini"},
        )
        self.assertEqual(
            [(p["id"], p["steps"]) for p in gallery["viewed"]],
            [("b", [1, 3])],
        )
        self.assertEqual(gallery["viewed"][0]["kind"], "quote")
        self.assertEqual(gallery["context"][0]["sent_steps"], [1])
        self.assertEqual([p["id"] for p in gallery["sent"]], ["d"])
        self.assertEqual([p["id"] for p in gallery["projected"]], ["c"])
        self.assertFalse(any(turn_gallery([], {}).values()))

    async def test_sends_only_after_success_and_detach(self):
        t = await self.capture()
        event = SimpleNamespace(send=AsyncMock(side_effect=[RuntimeError, True, True]))
        orig = event.send
        Tavern.observe_sends(self.plugin, event, t)
        msg = SimpleNamespace(chain=[QQImage.fromBytes(sample("orange"))])
        with self.assertRaises(RuntimeError):
            await event.send(msg)

        def feed():
            return self.store.feed(room=self.room)["turns"][0]

        self.assertNotIn("sent_images", feed())
        rev = feed()["revision"]
        self.assertTrue(await event.send(msg))
        await event.send(msg)
        self.assertGreater(feed()["revision"], rev)
        self.assertEqual(len(feed()["sent_images"]), 1)
        gallery = self.bridge.inspector.detail(t.steps[-1]["detail_id"])["gallery"]
        self.assertEqual(len(gallery["viewed"]), 1)
        self.assertEqual(gallery["sent"][0]["id"], feed()["sent_images"][0]["id"])
        self.bridge.finish(t)
        self.assertIs(event.send, orig)

    def test_history_is_not_a_new_image_even_if_the_step_is_repeated(self):
        def item(key, step, kind):
            return dict(id=key, step=step, kind=kind, msg=2, width=1, height=1)

        images = [
            item("a", 1, "history_quote"),
            item("b", 1, "context"),
            item("c", 1, "context"),
            item("a", 2, "context"),
            item("d", 2, "quote"),
            item("e", 2, "context"),
        ]
        visuals = [
            dict(digest="b", status="original", age=3, kind="tool"),
            dict(digest="c", status="original", age=1, kind="review"),
        ]
        result = turn_gallery(images, {1: "gemini", 2: "gemini"}, visuals)
        self.assertEqual([r["id"] for r in result["viewed"]], ["d"])
        self.assertEqual([r["id"] for r in result["history"]], ["a", "b"])
        self.assertEqual(result["history"][0]["steps"], [1, 2])
        self.assertEqual(result["history"][1]["age"], 3)
        self.assertEqual(result["review"][0]["id"], "c")
        self.assertEqual(result["context"][0]["id"], "e")
        self.assertFalse(turn_gallery(images[:3], {1: "gemini"})["viewed"])

    def test_tool_images_and_mixed_video(self):
        row = dict(user_input="hi", image_sources=[dict(source="quote")])
        parts = [
            envelope(row),
            dict(inlineData=dict(mimeType="video/mp4", data="aaaa")),
            inline("orange"),
            dict(
                functionResponse=dict(
                    name="draw", parts=[inline("blue"), inline("green")]
                )
            ),
        ]
        body = dict(contents=[dict(role="user", parts=parts)])
        refs = request_pictures(body, self.store, [row])
        self.assertEqual([r[2] for r in refs], ["quote", "tool", "tool"])
        self.assertEqual(len({r[1] for r in refs}), 3)

    def test_search_gallery_receipts_flat_nested_and_history(self):
        from astrbot_plugin_tavern.pictures import SEARCH_LABELS

        body = dict(
            contents=[
                dict(
                    role="user",
                    parts=[
                        dict(
                            functionResponse=dict(
                                name="image_search", parts=[inline("green")]
                            )
                        ),
                        dict(text=SEARCH_LABELS["image_view"]),
                        inline("blue"),
                        dict(text=SEARCH_LABELS["image_send"]),
                        inline("orange"),
                    ],
                )
            ]
        )
        refs = request_pictures(body, self.store, [])
        self.assertEqual(
            [r[2] for r in refs], ["search_grid", "search_view", "search_sent"]
        )
        images = [
            dict(id=x[5], msg=x[0], step=2, kind=x[2], width=200, height=200)
            for x in refs
        ]
        images.append(dict(images[1], step=3, kind="sent", msg=-1))
        gallery = turn_gallery(images, {2: "gemini", 3: "gemini"})
        self.assertEqual(len(gallery["grids"]), 1)
        self.assertEqual(len(gallery["selected"]), 2)
        self.assertEqual(gallery["selected"][0]["sent_steps"], [3])
        self.assertFalse(gallery["viewed"] or gallery["sent"])
        old = turn_gallery(
            [images[1]],
            {2: "gemini"},
            [dict(digest=refs[1][5], kind="search_view", status="original", age=2)],
        )
        self.assertEqual(old["history"][0]["age"], 2)

    def test_web_grids_are_distinct_from_selections_for_both_provider_layouts(self):
        from astrbot_plugin_tavern.pictures import SEARCH_LABELS

        body = dict(
            contents=[
                dict(
                    role="user",
                    parts=[
                        dict(
                            functionResponse=dict(
                                name="image_extract", parts=[inline("green")]
                            )
                        ),
                        dict(text=SEARCH_LABELS["image_extract"]),
                        inline("blue"),
                        dict(text=SEARCH_LABELS["image_search"]),
                        inline("red"),
                    ],
                )
            ]
        )
        refs = request_pictures(body, self.store, [])
        images = [
            dict(id=x[5], msg=x[0], step=step, kind=x[2], width=200, height=200)
            for step in (2, 3)
            for x in refs
        ]
        gallery = turn_gallery(images, {2: "gemini", 3: "gemini"})
        self.assertEqual(
            [r["kind"] for r in gallery["grids"]],
            ["search_web_grid", "search_web_grid", "search_grid"],
        )
        self.assertTrue(all(r["steps"] == [2, 3] for r in gallery["grids"]))
        self.assertFalse(
            gallery.get("selected") or gallery["viewed"] or gallery["sent"]
        )

    async def test_restrict_local_files_and_handle_artroom(self):
        t = await self.capture()
        folder = self.path.parent.parent / "astrbot_plugin_artroom" / "media"
        folder.mkdir(parents=True)
        asset = "a" * 32
        (folder / (asset + ".png")).write_bytes(sample("purple"))
        outside = self.root / "unknown.png"
        outside.write_bytes(sample("black"))
        allowed = self.root / "temp" / "image.png"
        allowed.parent.mkdir()
        allowed.write_bytes(sample("yellow"))
        chain = [
            QQImage.fromFileSystem(outside),
            QQImage.fromURL("https://example.invalid/image.png"),
            QQImage.fromBase64("!"),
            QQImage.fromFileSystem(allowed),
        ]
        deliveries(
            self.store,
            t.steps[0]["detail_id"],
            41,
            assets=["../bad", asset],
            chain=chain,
        )
        row = self.store.feed(room=self.room)["turns"][0]
        self.assertEqual(len(row["sent_images"]), 2)
        self.assertTrue(all(p["at"] == 41 for p in row["sent_images"]))

    def test_separate_caption_and_command(self):
        row = dict(user_input="看这张")
        caption = "[Image 1 in quoted message: original path ignored.jpg]"
        body = dict(
            contents=[
                dict(
                    role="user",
                    parts=[envelope(row), dict(text=caption), inline("red")],
                )
            ]
        )
        self.assertEqual(
            request_pictures(body, self.store, [row])[0][2:4], ("quote", 0)
        )
        self.assertEqual(
            request_pictures(body, self.store, [row], True)[0][2:4], ("artwork", -1)
        )

    def test_batch_projection_and_incomplete_metadata(self):
        rows = [
            dict(user_input="一", image_sources=[dict(source="sender")]),
            dict(user_input="二", image_sources=[dict(source="quote")]),
        ]
        image = {
            "type": "image_url",
            "image_url": {
                "url": "data:image/png;base64,"
                + base64.b64encode(sample("pink")).decode()
            },
        }
        body = dict(
            contexts=[
                dict(
                    role="tool", name="context", content=json.dumps(dict(messages=rows))
                ),
                dict(role="user", content=[image, image]),
            ]
        )
        records = request_pictures(body, self.store, rows)
        self.assertEqual([r[2:4] for r in records], [("input", 0), ("quote", 1)])
        records = request_pictures(body, self.store, [{"user_input": "未确认"}])
        self.assertTrue(all(r[3] == -1 for r in records))
        image["image_url"]["url"] = "https://example.invalid/test.png"
        self.assertEqual(request_pictures(body, self.store, rows), [])
