"""Boundary contract shared by the panel, native model and text transport."""

import unittest
from types import SimpleNamespace

from astrbot_plugin_tavern.guides import SLOTS, active_guide, assemble
from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, Turn, dumps


def entries():
    return {
        "custom_a": {"title": "开场", "text": "开场甲"},
        "custom_b": {"title": "回忆", "text": "回忆乙"},
        "custom_c": {"title": "对话", "text": "对话丙"},
        "custom_d": {"title": "格式", "text": "格式丁"},
        "_layout": {
            "format": ["custom_d"],
            "memory": ["custom_b"],
            "opening": ["custom_a"],
            "history": ["custom_c"],
        },
    }


def config(**kw):
    return validate({**DEFAULTS, "guide_entries": dumps(entries()), **kw})


def profiles(active="profile_a"):
    b = entries()
    b["custom_a"]["text"] = "另一个开场"
    b["custom_b"]["enabled"] = False
    b["_layout"] = {"history": ["custom_c", "custom_a", "custom_b", "custom_d"]}
    return {
        "active": active,
        "profiles": [
            {"id": "profile_a", "name": "第一版", "entries": entries()},
            {"id": "profile_b", "name": "第二版", "entries": b},
            {"id": "profile_c", "name": "空白版", "entries": {}},
        ],
    }


class GuideChecks(unittest.TestCase):
    def ordered(self, data, markers):
        text = dumps(data)
        for marker in markers:
            self.assertEqual(text.count(marker), 1, marker)
        offsets = [text.index(marker) for marker in markers]
        self.assertEqual(offsets, sorted(offsets))

    def test_legacy_and_named_guide_produce_identical_prompts(self):
        single = config()
        multi = config(guide_entries=dumps(profiles()))
        self.assertEqual(active_guide(single["guide_entries"])["name"], "默认配置")
        for structured in (True, False):
            a, b = [
                preview(
                    {"values": dict(cfg, structured=structured), "messages": ["测试"]}
                )
                for cfg in (single, multi)
            ]
            self.assertEqual(a["messages"], b["messages"])
            self.assertEqual(b["stats"]["guide_profile"], "第一版")
            self.assertEqual(b["stats"]["guide_profile_id"], "profile_a")
            self.assertNotIn("第一版", dumps(b["messages"]))
            self.assertNotIn("另一个开场", dumps(b["messages"]))

    def test_switch_profile_updates_cached_context_and_skips(self):
        preset = Preset()
        turn = Turn(config(), "test", {}, [], "cid", None)
        for key in ("profile_a", "profile_b", "profile_c", "profile_a"):
            turn.config["guide_entries"] = dumps(profiles(key))
            result = preset.project(turn, [{"role": "user", "content": "问题甲"}], True)
            self.assertEqual(turn.stats["guide_profile_id"], key)
            if key == "profile_b":
                self.ordered(result, ["对话丙", "另一个开场", "格式丁", "问题甲"])
                self.assertNotIn("开场甲", dumps(result))
                self.assertNotIn("回忆乙", dumps(result))
                self.assertEqual(turn.stats["b_skipped"], {"custom_b": "手动关闭"})
            elif key == "profile_c":
                self.assertNotIn("【猫神 ·", dumps(result))
                self.assertFalse(turn.stats["b_skipped"])
            else:
                self.ordered(result, ["开场甲", "回忆乙", "对话丙", "问题甲", "格式丁"])
                self.assertNotIn("另一个开场", dumps(result))
            self.assertIn(turn.stats["baseline"], {"new", "changed"})
        turn.config["prompt_backend"] = "SillyTavern"
        result = preset.project(turn, [{"role": "user", "content": "问题乙"}], True)
        self.assertNotIn("guide_profile", turn.stats)
        self.assertNotIn("【猫神 ·", dumps(result))

    def test_saving_checks_inactive_entries_without_disabling_valid_active_guide(self):
        data = profiles()
        data["profiles"][1]["entries"]["custom_a"]["text"] = ""
        raw = dumps(data)
        with self.assertRaisesRegex(ValueError, "第二版.*正文不能为空"):
            config(guide_entries=raw)
        self.assertEqual(assemble({"guide_entries": raw}), assemble(config()))

    def test_invalid_profile_records_rejected(self):
        group = profiles()
        a, b, _ = group["profiles"]
        for bad in [
            {"profiles": [a]},
            dict(group, active="profile_missing"),
            dict(group, active=None),
            dict(group, profiles=[]),
            dict(group, profiles={}),
            dict(group, extra={}),
            *[
                dict(group, profiles=[a, p])
                for p in [
                    None,
                    {},
                    dict(b, id=a["id"]),
                    dict(b, id="invalid"),
                    dict(b, name=a["name"]),
                    dict(b, name=""),
                    dict(b, name=" 尾"),
                    dict(b, name="换\n行"),
                    dict(b, name="长" * 41),
                    dict(b, name=[]),
                    dict(b, unused=True),
                    dict(b, entries=[]),
                    dict(b, entries=group),
                ]
            ],
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config(guide_entries=dumps(bad))

    def test_empty_by_default_even_with_old_records(self):
        old = dumps(
            {
                "summon": {"text": "不要恢复"},
                "custom_1": {"title": "曾经", "text": "旧对白"},
                "_layout": {"opening": ["custom_1"]},
            }
        )
        cfg = dict(DEFAULTS, b_edits=old)
        view = Panel(SimpleNamespace(config=cfg)).snapshot()
        self.assertEqual(
            list(view["slots"].values()),
            ["人设之前", "记忆之前", "聊天记录之前", "格式要求"],
        )
        self.assertEqual(
            [x["title"] for x in view["injections"].values()],
            ["安安人设注入", "记忆注入", "聊天记录注入"],
        )
        self.assertEqual(view["values"]["guide_entries"], "{}")
        self.assertNotIn("b_edits", view["values"])
        slots, skipped = assemble(cfg)
        self.assertEqual(slots, dict.fromkeys(SLOTS, ""))
        self.assertFalse(skipped)
        for structured in (True, False):
            t = Turn(cfg, "demo", {}, [], "cid", None)
            result = dumps(
                Preset().project(
                    t, [{"role": "user", "content": "本轮原话"}], structured
                )
            )
            for token in (
                "【猫神 ·",
                "不要恢复",
                "旧对白",
                "guide_history",
                "guide_format",
                "小鱼干",
            ):
                self.assertNotIn(token, result)
            self.assertIn("本轮原话", result)

    def test_order_with_and_without_history_and_archives(self):
        for native, structured in [(True, True), (False, True), (False, False)]:
            for count in (0, 1, 7):
                with self.subTest(native=native, structured=structured, rounds=count):
                    cfg = config(
                        world="固定背景",
                        member_profiles="123|456|成员资料",
                        archive="短",
                        extra="尾部提醒",
                        history_budget=0,
                    )
                    t = Turn(
                        cfg,
                        "session",
                        {"chat": "群聊"},
                        [],
                        "cid",
                        None,
                        group_id="123",
                    )
                    history = [{"role": "system", "content": "独有人设"}]
                    for i in range(count):
                        history.extend(
                            [
                                {"role": "user", "content": f"旧输入{i}"},
                                {"role": "assistant", "content": f"旧回答{i}"},
                            ]
                        )
                    history.append(
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "当轮消息"},
                                {
                                    "type": "text",
                                    "text": "<RAG-Faiss-Memory>召回数据</RAG-Faiss-Memory>",
                                    "_no_save": True,
                                },
                            ],
                        }
                    )
                    result = Preset().project(
                        t, history, structured, context_tools=native
                    )
                    self.ordered(
                        result,
                        [
                            "开场甲",
                            "独有人设",
                            "固定背景",
                            "回忆乙",
                            "成员资料",
                            "召回数据",
                            *(["archived_chapters", "旧输入0"] if count == 7 else []),
                            "对话丙",
                            *(
                                [f"旧输入{count - 1}", f"旧回答{count - 1}"]
                                if count
                                else []
                            ),
                            "当轮消息",
                            "格式丁",
                        ],
                    )
                    self.assertLess(
                        dumps(result).index("尾部提醒"), dumps(result).index("格式丁")
                    )
                    self.assertNotIn("召回数据", dumps(t.snapshot))
                    self.assertEqual(t.stats["memories"], 1)

    def test_first_multipart_message_before_format(self):
        from astrbot_plugin_tavern.input_view import describe

        message = {
            "role": "user",
            "content": [
                {"type": "text", "text": "附件问题"},
                {
                    "type": "image_url",
                    "image_url": {"url": "https://example.invalid/photo.jpg"},
                },
                {"type": "text", "text": "补充说明"},
            ],
        }
        for native in (True, False):
            t = Turn(config(), "demo", {}, [], "cid", None)
            result = Preset().project(t, [message], native)
            self.ordered(
                result, ["对话丙", "附件问题", "photo.jpg", "补充说明", "格式丁"]
            )
            self.assertIn("附件问题", describe({"contexts": result})["question"])

    def test_examples_memory_dedup_and_static_reuse(self):
        values = config(world="背景甲")
        demo = preview(
            {
                "values": values,
                "demo": True,
                "messages": ["本轮测试"],
                "memory": "模拟记忆",
                "repeat": True,
            }
        )
        self.ordered(
            demo["messages"],
            [
                "开场甲",
                "晚安啦",
                "背景甲",
                "回忆乙",
                "模拟记忆",
                "对话丙",
                "周五在哪排练",
                "本轮测试",
                "格式丁",
            ],
        )
        self.assertEqual(demo["stats"]["duplicates"], 1)
        p = Preset()
        t = Turn(values, "session", {}, [], "cid", None)
        for marker in ("第一次召回", "第二次召回"):
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "当轮消息"},
                        {
                            "type": "text",
                            "_no_save": True,
                            "text": "<memory_briefing>" + marker,
                        },
                    ],
                }
            ]
            result = p.project(t, messages, True)
            self.assertEqual(dumps(result).count(marker), 1)
        self.assertEqual(t.stats["baseline"], "reused")
        self.assertNotIn("第一次召回", dumps(result))
        self.assertNotIn("第二次召回", str(p.bases))
        t.config["guide_entries"] = "{}"
        self.assertNotIn("【猫神 ·", dumps(p.project(t, messages, True)))
        self.assertEqual(t.stats["baseline"], "changed")

    def test_moves_switches_and_deletion_do_not_change_tools(self):
        obj = entries()
        obj["_layout"] = {"memory": ["custom_c", "custom_a", "custom_d", "custom_b"]}
        obj["custom_d"]["enabled"] = False
        obj["custom_a"]["title"] = "召唤术"
        cfg = config(guide_entries=dumps(obj))
        a = preview({"values": cfg, "messages": ["问题甲"]})
        b = preview({"values": DEFAULTS, "messages": ["问题甲"]})
        self.ordered(a["messages"], ["对话丙", "开场甲", "回忆乙", "问题甲"])
        self.assertNotIn("格式丁", dumps(a["messages"]))
        self.assertEqual(a["stats"]["b_skipped"], {"custom_d": "手动关闭"})
        self.assertEqual(a["schema"], b["schema"])
        self.assertEqual(a["context_schema"], b["context_schema"])

    def test_long_guide_entries_reach_preview_intact(self):
        obj = entries()
        obj["custom_d"]["text"] = "好" * 40000 + "结束"
        cfg = config(guide_entries=dumps(obj))
        result = preview({"values": cfg, "messages": ["问题"]})
        self.assertIn(obj["custom_d"]["text"], dumps(result["messages"]))

    def test_bad_layouts_and_custom_records(self):
        entry = {"title": "称呼", "text": "你好"}
        for layout in [
            [],
            {},
            {"other": ["custom_1"]},
            {"memory": "custom_1"},
            {"opening": ["custom_1", "unknown"]},
            {"opening": ["custom_1"], "format": ["custom_1"]},
            {"history": [{}]},
        ]:
            with self.subTest(layout=layout), self.assertRaises(ValueError):
                config(guide_entries=dumps({"custom_1": entry, "_layout": layout}))
        for bad in [
            None,
            {},
            {"title": "空"},
            dict(entry, title=" 重复"),
            dict(entry, title="【换行】\\n"),
            dict(entry, title="长" * 41),
            dict(entry, text="{{user}}"),
            dict(entry, text=" "),
            dict(entry, enabled=1),
            dict(entry, need="group"),
            dict(entry, before_tool="隐藏段落"),
        ]:
            with self.subTest(bad=str(bad)[:30]), self.assertRaises(ValueError):
                config(
                    guide_entries=dumps(
                        {"custom_1": bad, "_layout": {"format": ["custom_1"]}}
                    )
                )
        with self.assertRaises(ValueError):
            config(
                guide_entries=dumps(
                    {
                        "custom_1": entry,
                        "custom_2": entry,
                        "_layout": {"format": ["custom_1", "custom_2"]},
                    }
                )
            )
        for raw in ("[", "null", "[]", '{"summon":{"text":"旧"}}'):
            with self.assertRaises(ValueError):
                config(guide_entries=raw)
