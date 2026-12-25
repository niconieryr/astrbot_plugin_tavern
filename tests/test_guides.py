import json
from types import SimpleNamespace
import unittest

from astrbot_plugin_tavern.guides import INDEX, MODULES, SLOTS
from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, Turn, dumps


def config(**kw):
    return {**DEFAULTS, "b_modules": True, "summaries": "必填", **kw}


def simulate(values, mode="B", demo=False):
    return preview(
        {"values": values, "mode": mode, "demo": demo, "messages": ["唯一测试输入"]}
    )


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
        self.assertIn("召唤术", init["instructions"])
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

    def test_legacy_and_a_remain_independent(self):
        legacy = config(b_modules=False, guide_b="旧开场{{history}}旧收尾")
        modular = {
            **legacy,
            "b_modules": True,
            "b_edits": dumps({"summon": {"text": "自定义段落"}}),
        }
        self.assertEqual(simulate(legacy, "A"), simulate(modular, "A"))
        for values, yes, no in [
            (legacy, "旧开场", "自定义段落"),
            (modular, "自定义段落", "旧开场"),
        ]:
            text = dumps(simulate(values)["messages"])
            self.assertIn(yes, text)
            self.assertNotIn(no, text)

    def test_slots_and_conditional_prompts(self):
        messages = [
            dict(role="system", content="人设X"),
            dict(role="user", content="输入Y"),
        ]
        p = Preset()
        t = Turn(
            config(world="背景Z", summaries="关闭", chapters=False),
            "B",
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

    def test_bad_drafts(self):
        for v in [
            "[",
            "null",
            "[]",
            '{"unknown":{}}',
            '{"gift":false}',
            '{"gift":{"enabled":0}}',
            '{"gift":{"text":" "}}',
            '{"gift":{"text":"{{history}}"}}',
            dumps({"gift": {"text": "a" * 8001}}),
        ]:
            with self.subTest(v=v[:20]), self.assertRaises(ValueError):
                validate(config(b_edits=v))
