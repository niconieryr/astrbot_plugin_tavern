import json
from types import SimpleNamespace
import unittest

from astrbot_plugin_tavern.bridge import reply_tool
from astrbot_plugin_tavern.guides import INDEX, MODULES, SLOTS
from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, Turn, dumps
from astrbot_plugin_tavern.speech import SayTool


def config(**kw):
    return {**DEFAULTS, "summaries": "必填", **kw}


def simulate(values, demo=False):
    return preview({"values": values, "demo": demo, "messages": ["唯一测试输入"]})


def guide_text(result):
    blocks = []
    for m in result["messages"]:
        if m.get("tool_call_id") == "call_init_context_00":
            init = json.loads(m["content"])
            blocks.extend([init["instructions"], init.get("guide_rules", "")])
        elif m.get("role") == "assistant" and m.get("content"):
            blocks.append(m["content"])
    return "\n\n".join(blocks)


class GuideChecks(unittest.TestCase):
    def test_catalogue_and_paths(self):
        self.assertEqual(len(INDEX), len(MODULES))
        for m in MODULES:
            self.assertIn(m["slot"], SLOTS)
            for child in m.get("children", []):
                self.assertGreater(list(INDEX).index(child), list(INDEX).index(m["id"]))
        values = config()
        snapshot = Panel(SimpleNamespace(config=values)).snapshot()
        self.assertEqual(snapshot["modules"], MODULES)
        result = simulate(values, demo=True)
        self.assertEqual(result["stats"]["b_skipped"], {})
        text = dumps(result["messages"])
        for m in MODULES:
            self.assertEqual(guide_text(result).count(m["text"]), 1, m["title"])
        self.assertNotIn("{{", text)
        self.assertIn("style_examples", text)
        self.assertEqual(text.count("唯一测试输入"), 1)
        init = next(
            json.loads(m["content"])
            for m in result["messages"]
            if m.get("tool_call_id") == "call_init_context_00"
        )
        self.assertTrue(init["instructions"].startswith("【猫神 · 召唤术】"))
        self.assertIn("情绪与活人感", init["guide_rules"])
        self.assertEqual(result["messages"][-3]["content"], INDEX["return"]["text"])

    def test_every_toggle_removes_only_its_module(self):
        for key, m in INDEX.items():
            with self.subTest(key=key):
                result = simulate(
                    config(b_edits=dumps({key: {"enabled": False}})), demo=True
                )
                self.assertEqual(result["stats"]["b_skipped"], {key: "手动关闭"})
                self.assertNotIn(m["text"], guide_text(result))

    def test_legacy_text_cannot_override_modules(self):
        values = config(b_edits=dumps({"summon": {"text": "自定义段落"}}))
        legacy = dict(values, b_modules=False, guide_b="旧开场{{history}}旧收尾")
        snapshot = Panel(SimpleNamespace(config=legacy)).snapshot()
        self.assertEqual(snapshot["values"], values)
        self.assertEqual(snapshot["defaults"], DEFAULTS)
        with self.assertRaises(ValueError):
            validate(legacy)
        for structured in (True, False):
            t = Turn(legacy, "demo", {}, [], "demo", None)
            text = dumps(
                Preset().project(t, [dict(role="user", content="测试")], structured)
            )
            self.assertIn("自定义段落", text)
            self.assertNotIn("旧开场", text)
            self.assertNotIn("旧收尾", text)

    def test_slots_and_conditional_prompts(self):
        messages = [
            dict(role="system", content="人设X"),
            dict(role="user", content="输入Y"),
        ]
        p = Preset()
        t = Turn(
            config(world="背景Z", summaries="关闭", chapters=False),
            "demo",
            {"chat": "私聊"},
            [],
            "abc",
            None,
        )
        native = p.project(t, messages, True)
        init = json.loads(
            next(
                m["content"]
                for m in native
                if m.get("tool_call_id") == "call_init_context_00"
            )
        )
        intro = init["instructions"]
        self.assertLess(intro.index("召唤术"), intro.index("人设X"))
        self.assertLess(intro.index("人设X"), intro.index("认识安安"))
        self.assertLess(intro.index("背景Z"), intro.index("共同经历"))
        self.assertEqual(
            set(t.stats["b_skipped"]), {"examples", "group", "summary", "chapter"}
        )
        self.assertNotIn("输入Y", dumps(init))
        self.assertEqual(dumps(native).count("输入Y"), 1)
        old = t.base_key
        t.config["b_edits"] = dumps({"emotion": {"text": "新对白"}})
        self.assertIn("新对白", dumps(p.project(t, messages, True)))
        self.assertNotEqual(t.base_key, old)
        plain = p.project(t, messages, False)
        self.assertIn("新对白", plain[0]["content"])
        self.assertNotIn("神明的礼物", plain[0]["content"])
        self.assertNotIn("工具调用摘要】", plain[0]["content"])
        self.assertIn("guide_end", dumps(plain))

    def test_lone_prompts_and_disabled_all(self):
        edits = {k: {"enabled": False} for k in INDEX if k not in ("style", "continue")}
        r = simulate(config(b_edits=dumps(edits)))
        self.assertEqual(len(r["stats"]["b_skipped"]), len(INDEX))
        self.assertNotIn("小鱼干", dumps(r["messages"]))
        self.assertNotIn("guide_rules", dumps(r["messages"]))
        self.assertIn("唯一测试输入", dumps(r["messages"]))

    def test_image_lookup_and_independent_overrides(self):
        module = INDEX["image_lookup"]
        active = simulate(config())
        text = guide_text(active)
        self.assertLess(
            text.index(INDEX["web_lookup"]["text"]), text.index(module["text"])
        )
        self.assertLess(
            text.index(module["text"]), text.index(INDEX["media_guide"]["text"])
        )
        for tool in ("image_search", "image_extract", "image_view", "image_send"):
            self.assertEqual(module["text"].count(tool), 1)
        edits = {"web_lookup": {"text": "自订查资料对白"}}
        old = simulate(validate(config(b_edits=dumps(edits), structured=False)))
        plain = old["messages"][0]
        self.assertEqual(plain["role"], "system")
        self.assertEqual(plain["content"].count(module["text"]), 1)
        self.assertIn("自订查资料对白", plain["content"])
        edits["image_lookup"] = {"text": "自订找图对白"}
        custom = simulate(validate(config(b_edits=dumps(edits))))
        self.assertEqual(guide_text(custom).count("自订找图对白"), 1)
        self.assertNotIn(module["text"], guide_text(custom))
        edits["image_lookup"]["enabled"] = False
        off = simulate(validate(config(b_edits=dumps(edits))))
        self.assertNotIn("自订找图对白", guide_text(off))
        self.assertIn("自订查资料对白", guide_text(off))
        self.assertIn(INDEX["media_guide"]["text"], guide_text(off))
        self.assertEqual(active["schema"], off["schema"])

    def test_lookup_modules_keep_their_intro_when_enabled_alone(self):
        for key in ("web_lookup", "image_lookup"):
            with self.subTest(key=key):
                edits = {
                    k: {"enabled": False} for k in INDEX if k not in ("continue", key)
                }
                text = guide_text(simulate(config(b_edits=dumps(edits))))
                self.assertIn(INDEX["continue"]["text"], text)
                self.assertEqual(text.count(INDEX[key]["text"]), 1)

    def test_media_guide(self):
        active = simulate(config())
        text = guide_text(active)
        module = INDEX["media_guide"]
        self.assertLess(text.index(INDEX["tools"]["text"]), text.index(module["text"]))
        self.assertLess(text.index(module["text"]), text.index(INDEX["format"]["text"]))
        self.assertTrue(active["stats"]["media_guide"])
        # Reaction tag format lives in say.tool_summary schema instead of the opening text.
        t_on = Turn(config(), "demo", {"chat": "群聊"}, [], "cid", None)
        Preset().project(t_on, [dict(role="user", content="看图")], True)
        self.assertIn(
            "【图像1感受】",
            reply_tool(t_on).parameters["properties"]["tool_summary"]["description"],
        )
        edits = {"media_guide": {"text": "自订视听对白"}}
        custom = simulate(validate(config(b_edits=dumps(edits))))
        self.assertIn("自订视听对白", guide_text(custom))
        self.assertNotIn(module["text"], guide_text(custom))
        edits["media_guide"]["enabled"] = False
        off = simulate(config(b_edits=dumps(edits)))
        self.assertEqual(active["schema"], off["schema"])
        for r in (
            off,
            simulate(config(structured=False)),
        ):
            self.assertNotIn("media_guide", r["stats"])
            self.assertNotIn("自订视听对白", dumps(r["messages"]))
            self.assertNotIn(module["title"], dumps(r["messages"]))

    def test_message_habits(self):
        m = INDEX["message_habits"]
        result = simulate(config())
        text = guide_text(result)
        self.assertLess(text.index(INDEX["length"]["text"]), text.index(m["text"]))
        self.assertLess(text.index(m["text"]), text.index(INDEX["end"]["text"]))
        self.assertEqual(result["stats"]["message_habits"], "mixed")
        for part in (m["text"], m["before_tool"]):
            self.assertEqual(text.count(part), 1)
        # Turning off tool chatter keeps the final QQ bubbles.
        quiet = simulate(config(intermediate_reply=False))
        self.assertEqual(quiet["stats"]["message_habits"], "final")
        self.assertIn(m["text"], guide_text(quiet))
        self.assertNotIn(m["before_tool"], guide_text(quiet))
        self.assertEqual(quiet["schema"], result["schema"])

    def test_habits_scope_and_overrides(self):
        edits = {"message_habits": {"text": "自订节奏", "before_tool": "自订接话"}}
        values = config(b_edits=dumps(edits))
        text = guide_text(simulate(validate(values)))
        self.assertIn("自订节奏", text)
        self.assertIn("自订接话", text)
        self.assertNotIn(INDEX["message_habits"]["before_tool"], text)
        edits["message_habits"]["enabled"] = False
        off = simulate(config(b_edits=dumps(edits)))
        self.assertEqual(simulate(config())["schema"], off["schema"])
        for r in (
            off,
            simulate({**values, "structured": False}),
        ):
            self.assertNotIn("message_habits", r["stats"])
            for s in ("自订节奏", "自订接话"):
                self.assertNotIn(s, dumps(r["messages"]))

    def test_habits_follow_request_and_frozen_prefix(self):
        turn = Turn(config(), "demo", {"chat": "私聊"}, [], "test", None)
        p = Preset()
        msg = [dict(role="user", content="好久不见")]
        # A request without a runnable say acknowledgement can only speak at the end.
        quiet = p.project(turn, msg, True)
        old = turn.base_key
        self.assertEqual(turn.stats["message_habits"], "final")
        self.assertIn("优先一句一个气泡", reply_tool(turn).description)
        self.assertNotIn(
            INDEX["message_habits"]["before_tool"], guide_text({"messages": quiet})
        )
        turn.say = SayTool()
        first = p.project(turn, msg, True)
        self.assertNotEqual(old, turn.base_key)
        self.assertEqual(turn.stats["message_habits"], "mixed")
        self.assertIn(
            INDEX["message_habits"]["before_tool"], guide_text({"messages": first})
        )
        self.assertEqual(first, p.project(turn, msg, True))
        self.assertEqual(turn.stats["baseline"], "reused")
        fallback = p.project(turn, msg, True, context_tools=False)
        self.assertIn("发消息的习惯", fallback[0]["content"])
        turn.config["b_edits"] = dumps({"message_habits": {"enabled": False}})
        disabled = p.project(turn, msg, True)
        self.assertEqual(turn.stats["baseline"], "changed")
        self.assertNotIn("message_habits", turn.stats)
        self.assertNotIn("发消息的习惯", dumps(disabled))

    def test_bad_drafts(self):
        for v in [
            "[",
            "null",
            "[]",
            '{"unknown":{}}',
            '{"gift":false}',
            '{"gift":{"before_tool":"越界"}}',
            '{"message_habits":{"before_tool":" "}}',
            '{"message_habits":{"before_tool":"{{history}}"}}',
            '{"message_habits":{"before_tool":true}}',
            '{"gift":{"enabled":0}}',
            '{"gift":{"text":" "}}',
            '{"gift":{"text":"{{history}}"}}',
            dumps({"gift": {"text": "a" * 8001}}),
        ]:
            with self.subTest(v=v[:20]), self.assertRaises(ValueError):
                validate(config(b_edits=v))
