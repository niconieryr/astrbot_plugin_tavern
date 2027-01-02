"""Boundary contract shared by the panel, native model and text transport."""

import unittest
from types import SimpleNamespace

from astrbot_plugin_tavern.guides import AFTER_CHAT, SLOTS, active_guide, assemble
from astrbot_plugin_tavern.panel import Panel, preview, validate
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, Turn, dumps


def entries():
    return {
        "custom_a": {"title": "开场", "text": "开场甲"},
        "custom_b": {"title": "回忆", "text": "回忆乙"},
        "custom_c": {"title": "对话", "text": "对话丙"},
        "custom_d": {"title": "格式", "text": "格式丁"},
        "custom_e": {"title": "风格", "text": "文风戊"},
        "custom_f": {"title": "补充", "text": "设定己"},
        "_layout": {
            "format": ["custom_d"],
            "extra": ["custom_f"],
            "bridge": ["custom_b"],
            "summon": ["custom_a"],
            "style": ["custom_e"],
            "role": ["custom_c"],
        },
    }


def config(**kw):
    return validate({**DEFAULTS, "guide_entries": dumps(entries()), **kw})


def profiles(active="profile_a"):
    b = entries()
    b["custom_a"]["text"] = "另一个开场"
    b["custom_b"]["enabled"] = False
    b["_layout"] = {
        "role": ["custom_c", "custom_a", "custom_b", "custom_d", "custom_e", "custom_f"]
    }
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

    def test_custom_sections_control_both_transports_and_keep_names_local(self):
        obj = entries()
        obj["_sections"] = [
            {"id": "style", "name": "编辑名甲"},
            {"id": "section_custom", "name": "编辑名乙"},
            {"id": "section_blank", "name": "空白"},
            {"id": "extra", "name": "编辑名丙"},
            {"id": "format", "name": "编辑名丁"},
            {"id": "role", "name": "编辑名戊"},
        ]
        obj["_bases"] = {
            "section_custom": {"text": "新段正文"},
            "role": {"text": "关闭基础", "enabled": False},
        }
        obj["custom_1"] = {"title": "选项标题甲", "text": "后段"}
        obj["custom_2"] = {"title": "选项标题乙", "text": "前段"}
        obj["_layout"]["section_custom"] = ["custom_2", "custom_1"]
        obj["custom_f"]["enabled"] = False
        cfg = config(guide_entries=dumps(obj))
        self.assertEqual(active_guide(cfg["guide_entries"])["entries"], obj)
        blocks, skipped = assemble(cfg)
        self.assertEqual(
            list(blocks), ["summon", "bridge"] + [s["id"] for s in obj["_sections"]]
        )
        self.assertEqual(blocks["section_custom"], "新段正文\n\n前段\n\n后段")
        self.assertEqual(set(skipped), {"role", "custom_f"})
        for native, structured in [(True, True), (False, True), (False, False)]:
            t = Turn(dict(cfg), "session", {}, [], "cid", None)
            result = Preset().project(
                t,
                [{"role": "user", "content": "本轮输入"}],
                structured,
                context_tools=native,
            )
            self.ordered(
                result,
                [
                    "开场甲",
                    "回忆乙",
                    "文风戊",
                    "新段正文",
                    "前段",
                    "后段",
                    "格式丁",
                    "对话丙",
                    "本轮输入",
                ],
            )
            self.assertEqual(
                t.stats["guide_sections"],
                ["编辑名甲", "编辑名乙", "编辑名丁", "编辑名戊"],
            )
            for marker in (
                "编辑名",
                "选项标题",
                "section_custom",
                "custom_2",
                "关闭基础",
                "设定己",
            ):
                self.assertNotIn(marker, dumps(result))

    def test_section_rename_keeps_cache_and_reorder_updates_it(self):
        obj = {
            "_sections": [
                {"id": "role", "name": "原名"},
                {"id": "section_b", "name": "第二类"},
            ],
            "_bases": {"section_b": {"text": "正文乙"}, "role": {"text": "正文甲"}},
        }
        t = Turn(config(), "session", {}, [], "cid", None)
        p = Preset()

        def project():
            t.config["guide_entries"] = dumps(obj)
            return p.project(t, [{"role": "user", "content": "当轮输入"}], True)

        before = project()
        self.ordered(before, ["正文甲", "正文乙", "当轮输入"])
        obj["_sections"][0]["name"] = "新的分类名"
        self.assertEqual(project(), before)
        self.assertEqual(t.stats["baseline"], "reused")
        self.assertEqual(t.stats["guide_sections"][0], "新的分类名")
        obj["_sections"].reverse()
        self.ordered(project(), ["正文乙", "正文甲", "当轮输入"])
        self.assertEqual(t.stats["baseline"], "changed")

    def test_all_sections_can_be_deleted_in_just_one_profile(self):
        group = profiles()
        first = group["profiles"][0]["entries"]
        for key in ["role", "style", "format", "extra"]:
            for item in first["_layout"].pop(key):
                del first[item]
        first["_sections"] = []
        cfg = config(guide_entries=dumps(group))
        self.assertEqual(assemble(cfg)[0], {"summon": "开场甲", "bridge": "回忆乙"})
        self.assertEqual(active_guide(cfg["guide_entries"])["entries"]["_sections"], [])
        result = preview({"values": cfg, "messages": ["输入甲"]})
        self.ordered(result["messages"], ["开场甲", "回忆乙", "输入甲"])
        self.assertNotIn("guide_sections", dumps(result["messages"]))
        self.assertNotIn("对话丙", dumps(result["messages"]))
        group["active"] = "profile_b"
        self.assertEqual(
            list(assemble(config(guide_entries=dumps(group)))[0]), list(SLOTS)
        )

    def test_invalid_section_lists_and_orphans_in_inactive_profiles_rejected(self):
        group = profiles()
        item = {"id": "section_new", "name": "新类"}
        for sections in (
            None,
            {},
            "bad",
            [42],
            [{}],
            [dict(item, other=True)],
            [dict(item, id=[])],
            [dict(item, id="summon")],
            [dict(item, id="bridge")],
            [dict(item, id="custom_a")],
            [dict(item, id="__proto__")],
            [item, dict(item, name="重用标识")],
            [item, dict(item, id="role")],
            *[
                [dict(item, name=n)]
                for n in ("", " X", "a\nb", "衔接", "召唤术", "a" * 41, None)
            ],
        ):
            group["profiles"][1]["entries"] = {"_sections": sections}
            with (
                self.subTest(sections=sections),
                self.assertRaisesRegex(ValueError, "第二版.*大类"),
            ):
                config(guide_entries=dumps(group))
        for bad in (
            {"_layout": {"role": []}},
            {"_bases": {"format": {"text": "失去大类"}}},
        ):
            group["profiles"][1]["entries"] = {"_sections": [], **bad}
            with self.assertRaisesRegex(ValueError, "第二版"):
                config(guide_entries=dumps(group))

    def test_bases_then_selected_supplements_follow_chat_without_labels(self):
        obj = entries()
        obj["_bases"] = {
            "format": {"text": "格式基础"},
            "extra": {"text": "额外基础"},
            "style": {"text": "文风基础"},
            "intimacy": {"text": "独立基础"},
            "role": {"text": "角色基础"},
        }
        obj["custom_g"] = {"title": "标题甲", "text": "其他补充"}
        obj["custom_h"] = {"title": "标题乙", "text": "停用内容", "enabled": False}
        obj["_layout"]["role"] = ["custom_g", "custom_h", "custom_c"]
        obj["custom_i"] = {"title": "标题丙", "text": "选项甲"}
        obj["custom_j"] = {"title": "标题丁", "text": "选项乙"}
        obj["_layout"]["intimacy"] = ["custom_j", "custom_i"]
        cfg = config(guide_entries=dumps(obj))
        blocks, skipped = assemble(cfg)
        self.assertEqual(blocks["role"], "角色基础\n\n其他补充\n\n对话丙")
        self.assertEqual(blocks["intimacy"], "独立基础\n\n选项乙\n\n选项甲")
        self.assertEqual(skipped, {"custom_h": "手动关闭"})
        for native, structured in [(True, True), (False, True), (False, False)]:
            t = Turn(dict(cfg), "session", {}, [], "cid", None)
            result = Preset().project(
                t,
                [{"role": "user", "content": "本轮消息甲"}],
                structured,
                context_tools=native,
            )
            self.ordered(
                result,
                [
                    "开场甲",
                    "回忆乙",
                    "角色基础",
                    "其他补充",
                    "对话丙",
                    "独立基础",
                    "选项乙",
                    "选项甲",
                    "文风基础",
                    "文风戊",
                    "额外基础",
                    "设定己",
                    "格式基础",
                    "格式丁",
                    "本轮消息甲",
                ],
            )
            for marker in [
                "标题甲",
                "标题丙",
                "涩涩要求",
                "停用内容",
                "【猫神 ·",
                "_bases",
            ]:
                self.assertNotIn(marker, dumps(result))

    def test_intimacy_is_optional_and_switches_are_profile_local(self):
        data = profiles()
        edits = data["profiles"][0]["entries"]
        original = config(guide_entries=dumps(data))
        self.assertEqual(active_guide(original["guide_entries"])["entries"], entries())
        self.assertEqual(assemble(original)[0]["intimacy"], "")
        edits["_bases"] = {"intimacy": {"text": "单独基础", "enabled": False}}
        edits["custom_i"] = {"title": "新项", "text": "单独补充"}
        edits["_layout"]["intimacy"] = ["custom_i"]
        blocks, skipped = assemble(config(guide_entries=dumps(data)))
        self.assertEqual(blocks["intimacy"], "单独补充")
        self.assertEqual(skipped, {"intimacy": "基础正文已关闭"})
        data["active"] = "profile_b"
        self.assertEqual(assemble(config(guide_entries=dumps(data)))[0]["intimacy"], "")
        data["active"] = "profile_a"
        edits["custom_i"]["enabled"] = False
        disabled = config(guide_entries=dumps(data))
        for cfg in (original, disabled):
            messages = preview({"values": cfg, "messages": ["当前消息"]})["messages"]
            self.assertNotIn("guide_intimacy", dumps(messages))
            self.ordered(messages, ["对话丙", "文风戊", "当前消息"])

    def test_base_and_options_can_each_stand_alone(self):
        obj = {
            "_bases": {
                "role": {"text": "单独正文"},
                "style": {"text": "不发", "enabled": False},
                "extra": {"text": "  "},
            },
            "_layout": {"style": ["custom_1"], "role": ["custom_2"]},
            "custom_1": {"title": "风格", "text": "单独补充"},
            "custom_2": {"title": "选项", "text": "不发", "enabled": False},
        }
        blocks, skipped = assemble(config(guide_entries=dumps(obj)))
        self.assertEqual(
            blocks, dict(dict.fromkeys(SLOTS, ""), role="单独正文", style="单独补充")
        )
        self.assertEqual(set(skipped), {"style", "custom_2"})
        for slot in AFTER_CHAT:
            cfg = config(guide_entries=dumps({"_bases": {slot: {"text": "只有基础"}}}))
            data = preview({"values": cfg, "messages": ["先输入"]})
            self.ordered(data["messages"], ["只有基础", "先输入"])

    def test_base_only_edits_and_profile_switch_refresh_cached_text(self):
        data = profiles()
        t = Turn(config(), "session", {}, [], "cid", None)
        p = Preset()
        data["profiles"][1]["entries"]["_bases"] = {"role": {"text": "另一版"}}
        for key, content, expected in [
            ("profile_a", "初版", "初版"),
            ("profile_a", "修改版", "修改版"),
            ("profile_b", "修改版", "另一版"),
            ("profile_c", "修改版", ""),
        ]:
            data["active"] = key
            data["profiles"][0]["entries"]["_bases"] = {"role": {"text": content}}
            t.config["guide_entries"] = dumps(data)
            result = dumps(p.project(t, [{"role": "user", "content": "本轮"}], True))
            for text in ["初版", "修改版", "另一版"]:
                self.assertEqual(result.count(text), int(text == expected))
            self.assertIn(t.stats["baseline"], {"new", "changed"})

    def test_invalid_bases_in_inactive_profiles_block_save(self):
        data = profiles()
        for bad in [
            [],
            None,
            {"summon": {"text": "test"}},
            {"bridge": {}},
            {"unknown": {}},
            *[
                {"style": b}
                for b in [
                    None,
                    "x",
                    {},
                    {"text": 42},
                    {"text": "{{user}}"},
                    {"text": "x", "enabled": 0},
                    {"text": "x", "title": "y"},
                ]
            ],
        ]:
            data["profiles"][1]["entries"]["_bases"] = bad
            raw = dumps(data)
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(ValueError, "第二版.*基础正文"),
            ):
                config(guide_entries=raw)
            self.assertEqual(assemble({"guide_entries": raw}), assemble(config()))

    def test_only_bodies_reach_the_model_and_renaming_preserves_the_baseline(self):
        obj = entries()
        obj["custom_g"] = {"title": "另一条", "text": "第二段正文"}
        obj["_layout"]["style"].append("custom_g")
        for key in obj.keys() - {"_layout"}:
            obj[key]["title"] = "EDITOR_LABEL_" + key
        cfg = config(guide_entries=dumps(obj))
        blocks, _ = assemble(cfg)
        self.assertEqual(blocks["style"], "文风戊\n\n第二段正文")
        for native, structured in [(True, True), (False, True), (False, False)]:
            t = Turn(dict(cfg), "session", {}, [], "cid", None)
            p = Preset()
            inp = [{"role": "user", "content": "当前正文"}]
            a = p.project(t, inp, structured, context_tools=native)
            self.assertNotIn("EDITOR_LABEL_", dumps(a))
            self.assertNotIn("【猫神 ·", dumps(a))
            self.ordered(
                a,
                [
                    "开场甲",
                    "回忆乙",
                    "对话丙",
                    "文风戊",
                    "第二段正文",
                    "设定己",
                    "格式丁",
                    "当前正文",
                ],
            )
            t.config["guide_entries"] = cfg["guide_entries"].replace(
                "EDITOR_LABEL_", "RENAMED_"
            )
            b = p.project(t, inp, structured, context_tools=native)
            self.assertEqual(a, b)
            if native:
                self.assertEqual(t.stats["baseline"], "reused")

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
                self.ordered(
                    result,
                    ["对话丙", "另一个开场", "格式丁", "文风戊", "设定己", "问题甲"],
                )
                self.assertNotIn("开场甲", dumps(result))
                self.assertNotIn("回忆乙", dumps(result))
                self.assertEqual(turn.stats["b_skipped"], {"custom_b": "手动关闭"})
            elif key == "profile_c":
                for text in [
                    "开场甲",
                    "另一个开场",
                    "格式丁",
                    "对话丙",
                    "文风戊",
                    "设定己",
                ]:
                    self.assertNotIn(text, dumps(result))
                self.assertFalse(turn.stats["b_skipped"])
            else:
                self.ordered(
                    result,
                    [
                        "开场甲",
                        "回忆乙",
                        "对话丙",
                        "文风戊",
                        "设定己",
                        "格式丁",
                        "问题甲",
                    ],
                )
                self.assertNotIn("另一个开场", dumps(result))
            self.assertIn(turn.stats["baseline"], {"new", "changed"})
        turn.config["prompt_backend"] = "SillyTavern"
        result = preset.project(turn, [{"role": "user", "content": "问题乙"}], True)
        self.assertNotIn("guide_profile", turn.stats)
        self.assertNotIn("开场甲", dumps(result))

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
            [
                "召唤术",
                "衔接",
                "角色控制",
                "涩涩要求",
                "文风要求",
                "额外设定",
                "格式要求",
            ],
        )
        self.assertEqual(
            [x["title"] for x in view["injections"].values()],
            ["安安人设注入", "记忆注入", "聊天记录注入"],
        )
        self.assertEqual(
            [x["after"] for x in view["injections"].values()],
            ["summon", "bridge", "init_end"],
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
                            *(["archived_chapters"] if count == 7 else []),
                            *(
                                ["旧输入0"]
                                if count == 7 or (count == 1 and native)
                                else []
                            ),
                            "对话丙",
                            "文风戊",
                            "设定己",
                            "格式丁",
                            *(
                                ["旧输入0", "旧回答0"]
                                if count == 1 and not native
                                else (
                                    ["旧回答0"]
                                    if count == 1
                                    else (
                                        [f"旧输入{count - 1}", f"旧回答{count - 1}"]
                                        if count
                                        else []
                                    )
                                )
                            ),
                            "当轮消息",
                            "召回数据",
                        ],
                    )
                    self.assertGreater(
                        dumps(result).index("尾部提醒"), dumps(result).index("对话丙")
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
                result,
                [
                    "对话丙",
                    "文风戊",
                    "设定己",
                    "格式丁",
                    "附件问题",
                    "photo.jpg",
                    "补充说明",
                ],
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
                "周五在哪排练",
                "对话丙",
                "文风戊",
                "设定己",
                "格式丁",
                "本轮测试",
                "模拟记忆",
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
        self.assertNotIn("开场甲", dumps(p.project(t, messages, True)))
        self.assertEqual(t.stats["baseline"], "changed")

    def test_moves_switches_and_deletion_do_not_change_tools(self):
        obj = entries()
        obj["_layout"] = {
            "style": [
                "custom_c",
                "custom_a",
                "custom_d",
                "custom_b",
                "custom_f",
                "custom_e",
            ]
        }
        obj["custom_d"]["enabled"] = False
        obj["custom_a"]["title"] = "召唤术"
        cfg = config(guide_entries=dumps(obj))
        a = preview({"values": cfg, "messages": ["问题甲"]})
        b = preview({"values": DEFAULTS, "messages": ["问题甲"]})
        self.ordered(
            a["messages"], ["对话丙", "开场甲", "回忆乙", "设定己", "文风戊", "问题甲"]
        )
        self.assertNotIn("格式丁", dumps(a["messages"]))
        self.assertEqual(a["stats"]["b_skipped"], {"custom_d": "手动关闭"})
        self.assertEqual(a["schema"], b["schema"])
        self.assertEqual(a["context_schema"], b["context_schema"])

    def test_four_section_compatibility_preserves_every_entry_and_switch(self):
        obj = entries()
        obj["_layout"] = {
            "opening": ["custom_a", "custom_e"],
            "memory": ["custom_b", "custom_f"],
            "history": ["custom_c"],
            "format": ["custom_d"],
        }
        obj["custom_e"]["enabled"] = False
        data = profiles()
        data["profiles"][0]["entries"] = obj
        for source in [obj, data]:
            raw = dumps(source)
            cfg = config(guide_entries=raw)
            self.assertEqual(cfg["guide_entries"], raw)
            edits = active_guide(raw)["entries"]
            self.assertEqual(edits["_layout"]["summon"], ["custom_a"])
            self.assertEqual(edits["_layout"]["bridge"], ["custom_b"])
            self.assertEqual(
                edits["_layout"]["role"], ["custom_e", "custom_f", "custom_c"]
            )
            for key in obj.keys() - {"_layout"}:
                self.assertEqual(edits[key], obj[key])
            out = preview({"values": cfg, "messages": ["问题甲"]})
            self.ordered(
                out["messages"],
                ["开场甲", "回忆乙", "设定己", "对话丙", "格式丁", "问题甲"],
            )
            self.assertNotIn("文风戊", dumps(out["messages"]))
            self.assertEqual(out["stats"]["b_skipped"], {"custom_e": "手动关闭"})

    def test_single_slots_reject_second_entry_including_disabled_and_inactive(self):
        for slot in ["summon", "bridge"]:
            data = profiles()
            obj = data["profiles"][0]["entries"]
            obj["custom_c"]["enabled"] = False
            obj["_layout"][slot].extend(obj["_layout"].pop("role"))
            data["active"] = "profile_c"
            with self.assertRaisesRegex(ValueError, SLOTS[slot] + ".*只能放一个"):
                config(guide_entries=dumps(data))
            self.assertFalse(any(assemble({"guide_entries": dumps(data)})[0].values()))

    def test_each_tail_section_on_its_own_follows_the_current_message(self):
        for slot in AFTER_CHAT:
            obj = {
                "custom_x": {"title": "示例", "text": "单段正文"},
                "_layout": {slot: ["custom_x"]},
            }
            cfg = config(guide_entries=dumps(obj))
            result = preview({"values": cfg, "messages": ["当前正文"]})
            self.ordered(result["messages"], ["单段正文", "当前正文"])
            self.assertIn("guide_sections", dumps(result["messages"]))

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
