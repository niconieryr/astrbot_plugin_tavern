"""Unit tests for Task A / I1 GuidePlan, compatibility, and pipe dialogue."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest

from astrbot_plugin_tavern.guide_plan import (
    DIALOGUE_ROLES,
    FIXED_SLOT_IDS,
    GUIDE_STEPS,
    DialogueSegment,
    GuidePlan,
    build_guide_plan,
    dialogue_records,
    parse_dialogue,
    render_dialogue,
)
from astrbot_plugin_tavern.guides import (
    AFTER_CHAT,
    INJECTIONS,
    SECTION_SLOTS,
    SINGLE,
    SLOTS,
    active_guide,
    assemble,
)


class GuidePlanTests(unittest.TestCase):
    def test_pure_module_does_not_import_astrbot(self):
        code = (
            "import sys; "
            "import astrbot_plugin_tavern.guide_plan as gp; "
            "assert 'astrbot' not in sys.modules; "
            "print(len(gp.GUIDE_STEPS))"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "15")

    def test_step_order_and_slot_metadata(self):
        self.assertEqual([s["step"] for s in GUIDE_STEPS], [f"{i:02d}" for i in range(1, 16)])
        self.assertEqual(
            FIXED_SLOT_IDS,
            (
                "system_extra",
                "startup",
                "opening",
                "continuation",
                "init_end",
                "before_sync",
                "sync_end",
            ),
        )
        self.assertEqual(SECTION_SLOTS, AFTER_CHAT)
        self.assertEqual(
            list(SECTION_SLOTS), ["role", "intimacy", "style", "extra", "format"]
        )
        self.assertEqual(
            [SLOTS[k] for k in SECTION_SLOTS],
            ["角色控制", "涩涩要求", "文风要求", "额外设定", "格式要求"],
        )
        self.assertEqual(SINGLE, ("summon", "bridge"))
        for info in INJECTIONS.values():
            self.assertIn("step", info)
            self.assertIn("position", info)
            self.assertNotIn("聊天记录之后", json.dumps(info, ensure_ascii=False))

    def test_missing_sections_defaults_to_five_and_explicit_empty_stays_empty(self):
        legacy_raw = json.dumps({"_bases": {"role": {"text": "虚构角色设定"}}}, ensure_ascii=False)
        plan = build_guide_plan(legacy_raw)
        self.assertIsInstance(plan, GuidePlan)
        self.assertFalse(plan.has_explicit_sections)
        self.assertEqual([s.id for s in plan.sections], list(SECTION_SLOTS))
        self.assertEqual(plan.section_texts, ["虚构角色设定"])

        empty_raw = json.dumps({"_sections": []}, ensure_ascii=False)
        empty_plan = build_guide_plan(empty_raw)
        self.assertTrue(empty_plan.has_explicit_sections)
        self.assertEqual(empty_plan.sections, ())
        self.assertEqual(empty_plan.section_texts, [])
        self.assertEqual(empty_plan.section_rendered, [])

    def test_four_section_legacy_layout_read_does_not_mutate_raw(self):
        raw = json.dumps(
            {
                "custom_a": {"title": "开场", "text": "虚构召唤"},
                "custom_b": {"title": "衔接", "text": "虚构衔接"},
                "custom_c": {"title": "补充", "text": "虚构补充"},
                "custom_d": {"title": "格式", "text": "虚构格式"},
                "_layout": {
                    "opening": ["custom_a"],
                    "memory": ["custom_b"],
                    "history": ["custom_c"],
                    "format": ["custom_d"],
                },
            },
            ensure_ascii=False,
        )
        snapshot_before = raw
        stats = {}
        plan = build_guide_plan(raw, stats=stats)
        self.assertEqual(raw, snapshot_before)
        self.assertEqual(plan.summon, "虚构召唤")
        self.assertEqual(plan.bridge, "虚构衔接")
        by_id = {s.id: s.raw_text for s in plan.sections}
        self.assertEqual(by_id["role"], "虚构补充")
        self.assertEqual(by_id["format"], "虚构格式")
        self.assertEqual(stats["guide_profile_id"], "profile_default")
        self.assertNotIn("guide_sections", stats)

    def test_same_body_different_management_names_produce_identical_model_view(self):
        def make_profile(pid, pname, sec_name, title_prefix):
            return json.dumps(
                {
                    "active": pid,
                    "profiles": [
                        {
                            "id": pid,
                            "name": pname,
                            "entries": {
                                "_sections": [{"id": "section_one", "name": sec_name}],
                                "_bases": {"section_one": {"text": "基础文本", "enabled": True}},
                                "_fixed": {"startup": {"text": "启动文本", "enabled": True}},
                                "custom_1": {"title": f"{title_prefix}甲", "text": "补充一"},
                                "custom_2": {"title": f"{title_prefix}乙", "text": "补充二"},
                                "_layout": {"section_one": ["custom_1", "custom_2"]},
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            )

        plan_a = build_guide_plan(make_profile("profile_alpha", "配置甲", "大类甲", "标题甲"))
        plan_b = build_guide_plan(make_profile("profile_beta", "配置乙", "大类乙", "标题乙"))
        self.assertEqual(plan_a.model_view(), plan_b.model_view())

        dumped = json.dumps(plan_a.model_view(), ensure_ascii=False)
        for leak in ("profile_alpha", "配置甲", "大类甲", "section_one", "标题甲", "custom_1"):
            self.assertNotIn(leak, dumped)

    def test_base_disabled_supplement_enabled_and_cross_entry_dialogue(self):
        raw = json.dumps(
            {
                "_sections": [{"id": "role", "name": "角色控制"}],
                "_bases": {"role": {"text": "前置说明\n|用户|", "enabled": True}},
                "custom_1": {"title": "关掉的一句", "text": "不该出现", "enabled": False},
                "custom_2": {"title": "开启的一句", "text": "我是用户说的话", "enabled": True},
                "custom_3": {"title": "猫神接话", "text": "|小猫之神|收到啦\"测试\"\n第二行", "enabled": True},
                "_layout": {"role": ["custom_1", "custom_2", "custom_3"]},
            },
            ensure_ascii=False,
        )
        plan = build_guide_plan(raw)
        sec = plan.sections[0]
        self.assertTrue(sec.has_dialogue)
        self.assertEqual(plan.skipped, {"custom_1": "手动关闭"})
        self.assertEqual(
            sec.segments,
            (
                DialogueSegment(role=None, text="前置说明"),
                DialogueSegment(role="用户", text="我是用户说的话"),
                DialogueSegment(role="soliumbra", text='收到啦"测试"\n第二行'),
            ),
        )
        self.assertNotIn("不该出现", sec.rendered)
        lines = sec.rendered.splitlines()
        self.assertEqual(lines[0], "前置说明")
        self.assertEqual(json.loads(lines[1]), {"role": "用户", "content": "我是用户说的话"})
        self.assertEqual(
            json.loads(lines[2]),
            {"role": "soliumbra", "content": '收到啦"测试"\n第二行'},
        )
        self.assertEqual(
            sec.dialogue_records(),
            [
                {"role": None, "content": "前置说明"},
                {"role": "用户", "content": "我是用户说的话"},
                {"role": "soliumbra", "content": '收到啦"测试"\n第二行'},
            ],
        )

        # Now disable base while keeping supplement enabled.
        raw_base_off = json.dumps(
            {
                "_sections": [{"id": "role", "name": "角色控制"}],
                "_bases": {"role": {"text": "停用基础", "enabled": False}},
                "custom_1": {"title": "补充", "text": "单独生效", "enabled": True},
                "_layout": {"role": ["custom_1"]},
            },
            ensure_ascii=False,
        )
        plan_off = build_guide_plan(raw_base_off)
        self.assertEqual(plan_off.skipped, {"role": "基础正文已关闭"})
        self.assertEqual(plan_off.sections[0].raw_text, "单独生效")
        self.assertFalse(plan_off.sections[0].has_dialogue)
        self.assertEqual(plan_off.sections[0].rendered, "单独生效")

    def test_dialogue_roles_directive_and_auto_data_isolation(self):
        text = "|用户：旅人|\n|小猫之神|你好\n|友人|帮个忙\n|模型|普通回答\n|用户|再问一句"
        segs, has_dlg = parse_dialogue(text)
        self.assertTrue(has_dlg)
        self.assertEqual(
            [s.role for s in segs],
            [DIALOGUE_ROLES["小猫之神"], DIALOGUE_ROLES["友人"], DIALOGUE_ROLES["模型"], "旅人"],
        )
        self.assertEqual(segs[-1].text, "再问一句")
        self.assertNotIn("用户：旅人", render_dialogue(segs))
        self.assertEqual(dialogue_records(segs)[-1], {"role": "旅人", "content": "再问一句"})

        # Fixed slots never undergo pipe-dialogue parsing.
        raw = json.dumps(
            {
                "_fixed": {
                    "startup": {"text": "|小猫之神|原样保留", "enabled": True},
                    "opening": {"text": "已关闭内容", "enabled": False},
                    "init_end": {"text": "   ", "enabled": True},
                    "sync_end": {"text": "当轮补充"},
                }
            },
            ensure_ascii=False,
        )
        plan = build_guide_plan(raw)
        self.assertEqual(plan.fixed["startup"], "|小猫之神|原样保留")
        self.assertEqual(plan.fixed["opening"], "")
        self.assertEqual(plan.fixed["init_end"], "")
        self.assertEqual(plan.fixed["sync_end"], "当轮补充")
        self.assertEqual(plan.active_fixed(), {"startup": "|小猫之神|原样保留", "sync_end": "当轮补充"})
        self.assertEqual(plan.skipped, {"fixed:opening": "固定槽位已关闭"})

    def test_summon_header_aliases_are_literal_and_scoped_to_one_profile(self):
        def profile(key, name):
            return {
                "id": key, "name": name,
                "entries": {
                    "_layout": {"summon": ["custom_s"], "bridge": ["custom_b"]},
                    "custom_s": {
                        "title": "映射",
                        "text": f"|访客[1]：old|\r\n\r\n| 访客[1] : {name} |\r\n|A+B：{name}|",
                    },
                    "custom_b": {
                        "title": "衔接",
                        "text": "|访客[1]|第一句|A+B|第二句|访客1|照抄|小猫之神|原文",
                    },
                },
            }

        a, b = profile("profile_a", "alpha"), profile("profile_b", "beta")
        for current in [a, b, a]:
            config = {"active": current["id"], "profiles": [a, b]}
            plan = build_guide_plan(json.dumps(config))
            self.assertEqual(plan.summon_rendered, "")
            self.assertEqual(plan.bridge_segments, (
                DialogueSegment(current["name"], "第一句"),
                DialogueSegment(current["name"], "第二句|访客1|照抄|小猫之神|原文"),
            ))
        a["entries"]["custom_s"]["enabled"] = False
        plan = build_guide_plan(json.dumps(a["entries"]))
        self.assertTrue(plan.bridge_rendered.startswith("|访客[1]|第一句|A+B|"))

    def test_mapping_stops_at_body_and_never_parses_another_block_as_header(self):
        raw = json.dumps({
            "_layout": {"summon": ["custom_s"], "bridge": ["custom_b"]},
            "custom_s": {"title": "召唤", "text": "|旅人：guest|\n正文\n|旅人：late|\n|旅人|你好"},
            "custom_b": {"title": "桥", "text": "|旅人：other|\n|旅人|再见"},
            "_bases": {"role": {"text": "|旅人|保持原样\n|旅人：inline|"}},
        })
        plan = build_guide_plan(raw)
        self.assertEqual(plan.summon_segments, (
            DialogueSegment(None, "正文\n|旅人：late|"), DialogueSegment("guest", "你好"),
        ))
        self.assertEqual(plan.bridge_segments, (
            DialogueSegment(None, "|旅人：other|"), DialogueSegment("guest", "再见"),
        ))
        self.assertEqual(plan.sections[0].segments, (
            DialogueSegment("guest", "保持原样\n|旅人：inline|"),
        ))

    def test_old_repeated_user_rename_is_compatible_with_global_header(self):
        entries = {
            "_layout": {"summon": ["custom_s"], "bridge": ["custom_b"]},
            "custom_s": {"title": "召唤", "text": "|用户：旅人|\n|小猫之神|你好"},
            "custom_b": {"title": "桥", "text": "|用户：旅人|\n|用户|你好"},
            "_bases": {"style": {"text": "|用户|你好"}},
        }
        plan = build_guide_plan(json.dumps(entries))
        self.assertEqual(plan.summon_segments, (DialogueSegment("soliumbra", "你好"),))
        self.assertEqual(plan.bridge_segments, (DialogueSegment("旅人", "你好"),))
        self.assertEqual(plan.section_rendered, [plan.bridge_rendered])
        entries["custom_s"]["text"] = "|用户：user|\n|小猫之神：cat|\n|小猫之神|你好"
        plan = build_guide_plan(json.dumps(entries))
        self.assertEqual(plan.summon_segments, (DialogueSegment("cat", "你好"),))
        self.assertEqual(plan.bridge_segments, (DialogueSegment("user", "你好"),))
        self.assertNotIn("旅人", str(plan.model_view()))

    def test_invalid_fixed_slots_rejected_including_inactive_profile(self):
        def multi(fixed_obj):
            return json.dumps(
                {
                    "active": "profile_a",
                    "profiles": [
                        {"id": "profile_a", "name": "第一版", "entries": {}},
                        {"id": "profile_b", "name": "第二版", "entries": {"_fixed": fixed_obj}},
                    ],
                },
                ensure_ascii=False,
            )

        for bad in (
            [],
            "bad",
            {"unknown_slot": {"text": "x"}},
            {"startup": "not-a-dict"},
            {"startup": {"text": 123}},
            {"startup": {"text": "x", "enabled": 1}},
            {"startup": {"text": "x", "extra": True}},
            {"startup": {"text": "{{user}}"}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                active_guide(multi(bad), validate_all=True)

        # Active profile remains readable when only inactive profile is invalid.
        slots, skipped = assemble({"guide_entries": multi({"bad": {"text": "x"}})})
        self.assertEqual(slots, dict.fromkeys(SLOTS, ""))
        self.assertEqual(skipped, {})

    def test_to_dict_is_json_serializable_and_assemble_matches_plan(self):
        raw = json.dumps(
            {
                "_sections": [{"id": "style", "name": "文风"}],
                "_bases": {"style": {"text": "简洁"}},
                "custom_1": {"title": "开场", "text": "召唤文本"},
                "_layout": {"summon": ["custom_1"]},
                "_fixed": {"before_sync": {"text": "最终引导"}},
            },
            ensure_ascii=False,
        )
        stats_plan, stats_legacy = {}, {}
        plan = build_guide_plan(raw, stats=stats_plan)
        slots, skipped = assemble({"guide_entries": raw}, stats=stats_legacy)
        self.assertEqual(stats_plan, stats_legacy)
        self.assertEqual(slots["summon"], plan.summon)
        self.assertEqual(slots["style"], plan.sections[0].raw_text)
        self.assertEqual(skipped, {})
        serialized = json.loads(json.dumps(plan.to_dict(), ensure_ascii=False))
        self.assertEqual(serialized["fixed"]["before_sync"], "最终引导")


if __name__ == "__main__":
    unittest.main()
