"""Task E (I5) tests covering T03, T04, T13-T16, T19 and the 4 fictional fixtures."""

import json
import unittest
from copy import deepcopy

from astrbot_plugin_tavern.history_projection import (
    CHAPTER_LIMIT,
    REPLY_TOOL,
    SUMMARY_LIMIT,
    plan_archive_coverage,
    split_confirmed_bubbles,
)
from astrbot_plugin_tavern.preset import (
    DEFAULTS,
    Preset,
    Turn,
    archive_count,
    digest,
    dumps,
)


def make_turn(**cfg):
    return Turn(
        {**DEFAULTS, "history_budget": 0, **cfg},
        "meow_e_scope",
        {"id": "1001", "name": "小雨", "chat": "群聊"},
        [],
        "cid_e",
        None,
        group_id="50001",
    )


def user(content):
    return {"role": "user", "content": content}


def assistant(content):
    return {"role": "assistant", "content": content}


def find_context(messages, query):
    call_id = "call_init_context_00" if query == "init_world" else "call_sync_final"
    return next(
        json.loads(m["content"])
        for m in messages
        if m.get("role") == "tool" and m.get("tool_call_id") == call_id
    )


def find_context_index(messages, query):
    call_id = "call_init_context_00" if query == "init_world" else "call_sync_final"
    return next(
        i
        for i, m in enumerate(messages)
        if m.get("role") == "tool" and m.get("tool_call_id") == call_id
    )


def rich_guide_json(profile_name="测试配置A", section_name="自定义大类甲", entry_title="词条一"):
    return dumps(
        {
            "active": "profile_a",
            "profiles": [
                {
                    "id": "profile_a",
                    "name": profile_name,
                    "entries": {
                        "_sections": [{"id": "role", "name": section_name}],
                        "_bases": {
                            "role": {
                                "text": "基础说明\n|用户|",
                                "enabled": True,
                            }
                        },
                        "_layout": {
                            "summon": ["custom_summon"],
                            "bridge": ["custom_bridge"],
                            "role": ["custom_sup"],
                        },
                        "_fixed": {
                            "system_extra": {"text": "FIXED_SYS", "enabled": True},
                            "startup": {"text": "FIXED_START", "enabled": True},
                            "opening": {"text": "FIXED_OPEN", "enabled": True},
                            "continuation": {"text": "FIXED_CONT", "enabled": True},
                            "init_end": {"text": "FIXED_INIT_END", "enabled": True},
                            "before_sync": {"text": "FIXED_BEFORE_SYNC", "enabled": True},
                            "sync_end": {"text": "FIXED_SYNC_END", "enabled": True},
                        },
                        "custom_summon": {"title": "召唤标题", "text": "SUMMON_TEXT", "enabled": True},
                        "custom_bridge": {"title": "衔接标题", "text": "BRIDGE_TEXT", "enabled": True},
                        "custom_sup": {"title": entry_title, "text": "跨条用户发言", "enabled": True},
                    },
                }
            ],
        }
    )


class MeowProjectionTests(unittest.TestCase):
    def test_turn_reply_flow_slot_exists(self):
        t = make_turn()
        self.assertIsNone(t.reply_flow)
        t.reply_flow = {"state": "open"}
        self.assertEqual(t.reply_flow["state"], "open")

    def test_fixture_first_turn_15_step_order_and_management_isolation(self):
        """T03/T04: First turn with all _fixed slots follows exact 15-step order."""
        cfg_a = rich_guide_json("管理名A", "内部大类A", "内部词条A")
        cfg_b = rich_guide_json("管理名B", "内部大类B", "内部词条B")
        history = [{"role": "system", "content": "虚构人设"}, user("首轮唯一输入")]
        original = deepcopy(history)

        ta = make_turn(guide_entries=cfg_a, world="常驻世界设定")
        tb = make_turn(guide_entries=cfg_b, world="常驻世界设定")
        wire_a = Preset().project(ta, history, True)
        wire_b = Preset().project(tb, history, True)

        self.assertEqual(history, original)
        # Model-visible messages are identical despite different management names.
        self.assertEqual(wire_a, wire_b)
        dumped = dumps(wire_a)
        for hidden_name in ("管理名A", "内部大类A", "内部词条A", "profile_a", "custom_sup"):
            self.assertNotIn(hidden_name, dumped)

        # 01 System + system_extra
        self.assertEqual(wire_a[0]["role"], "system")
        self.assertIn("FIXED_SYS", wire_a[0]["content"])
        self.assertIn(REPLY_TOOL, wire_a[0]["content"])
        # 02 User startup
        self.assertEqual(wire_a[1], {"role": "user", "content": "FIXED_START"})
        # 03 Assistant opening
        self.assertEqual(wire_a[2], {"role": "assistant", "content": "FIXED_OPEN"})
        # 04-10 init_world
        init_idx = find_context_index(wire_a, "init_world")
        init_payload = json.loads(wire_a[init_idx]["content"])
        keys = list(init_payload.keys())
        self.assertLess(keys.index("summon"), keys.index("instructions"))
        self.assertLess(keys.index("instructions"), keys.index("bridge"))
        self.assertLess(keys.index("bridge"), keys.index("continuation"))
        self.assertLess(keys.index("continuation"), keys.index("guide_sections"))
        self.assertLess(keys.index("guide_sections"), keys.index("init_end"))
        self.assertEqual(init_payload["summon"], "SUMMON_TEXT")
        self.assertEqual(init_payload["bridge"], "BRIDGE_TEXT")
        self.assertEqual(init_payload["continuation"], "FIXED_CONT")
        self.assertEqual(init_payload["init_end"], "FIXED_INIT_END")
        # Vertical-bar speaker carries from base into supplement (real guide_plan format).
        section_text = init_payload["guide_sections"][0]
        self.assertIn('"role": "用户"', section_text)
        self.assertIn('"content": "跨条用户发言"', section_text)

        # 12 Assistant before_sync
        sync_idx = find_context_index(wire_a, "sync")
        self.assertEqual(wire_a[sync_idx - 2], {"role": "assistant", "content": "FIXED_BEFORE_SYNC"})
        # 13-14 sync holds first-turn current input and sync_end, NO guide_sections, NO chapter_request.
        sync_payload = json.loads(wire_a[sync_idx]["content"])
        self.assertEqual(sync_payload["user_input"], "首轮唯一输入")
        self.assertEqual(sync_payload["sync_end"], "FIXED_SYNC_END")
        self.assertNotIn("guide_sections", sync_payload)
        self.assertNotIn("chapter_request", sync_payload)
        self.assertEqual(dumped.count("首轮唯一输入"), 1)
        self.assertEqual(ta.chapter_key, "")

    def test_summon_mappings_reach_init_world_only_in_guide_bodies(self):
        config = json.loads(rich_guide_json())
        entries = config["profiles"][0]["entries"]
        entries["custom_summon"]["text"] = (
            "|用户：user|\n|小猫之神：soliumbra|\n|夏目安安：anan|\n\n"
            "|夏目安安|准备好了。\n|小猫之神|收到。"
        )
        entries["custom_bridge"]["text"] = "|用户|换个话题。"
        entries["_bases"]["role"]["text"] = "|夏目安安|"
        entries["custom_sup"]["text"] = "跨词条对白。"
        entries["_fixed"]["startup"]["text"] = "|用户|启动原文"
        turn = make_turn(guide_entries=dumps(config))
        wire = Preset().project(
            turn, [{"role": "system", "content": "|夏目安安|人设原文"}, user("|用户|聊天原文")], True
        )
        init = find_context(wire, "init_world")
        self.assertEqual([json.loads(v) for v in init["summon"].splitlines()], [
            {"role": "anan", "content": "准备好了。"},
            {"role": "soliumbra", "content": "收到。"},
        ])
        self.assertEqual(json.loads(init["bridge"]), {"role": "user", "content": "换个话题。"})
        self.assertEqual(json.loads(init["guide_sections"][0]), {"role": "anan", "content": "跨词条对白。"})
        self.assertEqual(wire[1]["content"], "|用户|启动原文")
        self.assertIn("|夏目安安|人设原文", init["instructions"])
        self.assertEqual(find_context(wire, "sync")["user_input"], "|用户|聊天原文")
        self.assertNotIn("|用户：user|", dumps(wire))
        self.assertFalse(any(m["role"] in {"anan", "soliumbra"} for m in wire))

    def test_guide_rebuild_immediately_removes_disabled_content(self):
        """T03: Changing guide_entries rebuilds completely with no stale freeze or patch."""
        p = Preset()
        t = make_turn(guide_entries=rich_guide_json())
        first = p.project(t, [user("第一句")], True)
        self.assertIn("SUMMON_TEXT", dumps(first))
        self.assertIn("跨条用户发言", dumps(first))

        # Disable everything / clear config and verify immediate disappearance.
        t.config["guide_entries"] = dumps({"_sections": []})
        second = p.project(t, [user("第一句"), assistant("好的"), user("第二句")], True)
        dumped = dumps(second)
        for token in ("SUMMON_TEXT", "BRIDGE_TEXT", "跨条用户发言", "FIXED_SYS", "FIXED_SYNC_END"):
            self.assertNotIn(token, dumped)
        self.assertNotIn("deactivated_guide", dumped)
        self.assertEqual(dumped.count("第二句"), 1)

    def test_fixture_with_history_three_levels_and_250_char_summary(self):
        """T04/T13: 3-level replay, think_nya stripped, 250-char summary preserved."""
        p = Preset()
        long_summary = "这是一段用于测试两百五十字符边界的虚构小总结内容。" * 10
        self.assertEqual(len(long_summary), 250)
        self.assertGreaterEqual(SUMMARY_LIMIT, 300)
        self.assertEqual(CHAPTER_LIMIT, 1200)

        t0 = make_turn()
        hist = [
            user(
                [
                    {"type": "text", "text": "窗台纸船是什么图案"},
                    {"type": "text", "text": "<Quoted Message>\n(阿星): 看这里\n</Quoted Message>"},
                ]
            )
        ]
        p.project(t0, hist, True)
        p.remember(
            t0,
            "一颗星\n就在折角上",
            long_summary,
            chapter="章" * 900,
            tool_summary="查看附件图像1",
            extras={"comment": "差点看成折痕", "options": "继续追问"},
        )
        saved_note = t0.pending[1]
        self.assertEqual(len(saved_note["summary"]), 250)
        self.assertEqual(len(saved_note["chapter"]), 900)

        full_hist = hist + [assistant("一颗星\n就在折角上"), user("星星是什么颜色的")]
        for level, expect_comment, expect_summary, expect_options in [
            ("轻度", True, True, True),
            ("标准", True, False, False),
            ("深度", False, False, False),
        ]:
            with self.subTest(level=level):
                t = make_turn(history_clean=level)
                t.records = {t0.pending[0]: saved_note}
                wire = p.project(t, full_hist, True)
                call = next(
                    c["function"]
                    for m in wire
                    for c in m.get("tool_calls") or []
                    if c["function"]["name"] == REPLY_TOOL
                )
                args = json.loads(call["arguments"])
                gc = args["game_content"]
                self.assertIn("<game>一颗星\n就在折角上</game>", gc)
                self.assertNotIn("think_nya", gc)
                self.assertEqual("<comment>差点看成折痕</comment>" in gc, expect_comment)
                self.assertEqual("<summary>" in gc, expect_summary)
                if expect_summary:
                    self.assertIn(long_summary, gc)
                self.assertEqual("<options>继续追问</options>" in gc, expect_options)
                # Tool summary sits under independent sibling field, not duplicated in game_content.
                self.assertEqual(args.get("tool_summary"), "查看附件图像1")
                self.assertNotIn("查看附件图像1", gc)
                # Current input appears once inside the last reply's tool return.
                self.assertEqual(dumps(wire).count("星星是什么颜色的"), 1)
                self.assertNotIn("user_input", find_context(wire, "sync"))

    def test_fixture_real_tool_turn_and_tool_budget_separation(self):
        """T04/T14: Real tool calls keep order and pairing with mid-turn speech."""
        t = make_turn()
        tool_call = {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "real_1",
                    "type": "function",
                    "function": {"name": "search_lib", "arguments": '{"q":"图书馆"}'},
                }
            ],
        }
        tool_result = {
            "role": "tool",
            "name": "search_lib",
            "tool_call_id": "real_1",
            "content": '{"open":false}',
        }
        history = [
            user("早"),
            assistant("早呀"),
            user("明天图书馆开吗"),
            tool_call,
            tool_result,
        ]
        wire = Preset().project(t, history, True)
        self.assertEqual(t.tool_names, ["search_lib"])
        self.assertEqual(wire[-2:], [tool_call, tool_result])
        self.assertEqual(dumps(wire).count("明天图书馆开吗"), 1)

    def test_fixture_legacy_replay_boundaries_no_newline_guessing(self):
        """T13: Confirmed say_lengths restore multiple <game> blocks; missing stays 1."""
        self.assertEqual(
            split_confirmed_bubbles("第一条\n第二条", {"say_lengths": [3, 3]}),
            ["第一条", "第二条"],
        )
        # Missing boundaries: NEVER split on newline!
        self.assertEqual(
            split_confirmed_bubbles("第一行\n第二行", {}),
            ["第一行\n第二行"],
        )
        self.assertEqual(
            split_confirmed_bubbles("第一行\n第二行", {"say_lengths": [2, 2]}),
            ["第一行\n第二行"],
        )

    def test_archive_window_16_pair_threshold_and_legacy_1_12(self):
        """T15/T16: 19/20/31/32/33/44 table + legacy 1-12 hit + cleared protection."""
        keys = [digest("k", i) for i in range(44)]
        # 19 pairs -> archive_end=0
        self.assertEqual(archive_count(19, "高"), 0)
        # 20 pairs -> archive_end=12, no 16-pair batch yet
        covered, pending = plan_archive_coverage(keys, archive_count(20, "高"), {})
        self.assertEqual((covered, pending), ([], []))
        # 31 pairs -> archive_end=12
        self.assertEqual(archive_count(31, "高"), 12)
        # 32 pairs -> archive_end=24, triggers 0..16
        covered, pending = plan_archive_coverage(keys, archive_count(32, "高"), {})
        self.assertEqual(len(pending), 1)
        self.assertEqual((pending[0][1], pending[0][2]), (0, 16))
        # 33 pairs with 0..16 saved -> covered 0..16, no new batch
        ch_16 = {digest(keys[0:16]): "新第一章"}
        covered, pending = plan_archive_coverage(keys, archive_count(33, "高"), ch_16)
        self.assertEqual([(s, e) for s, e, _, _ in covered], [(0, 16)])
        self.assertEqual(pending, [])
        # 44 pairs with 0..16 saved -> triggers 16..32
        covered, pending = plan_archive_coverage(keys, archive_count(44, "高"), ch_16)
        self.assertEqual([(s, e) for s, e, _, _ in covered], [(0, 16)])
        self.assertEqual([(s, e) for _, s, e in pending], [(16, 32)])

        # Legacy 1-12 chapter must stay matched and NOT trigger re-merge of 0..16.
        legacy_key = digest(keys[0:12])
        covered, pending = plan_archive_coverage(
            keys, archive_count(32, "高"), {legacy_key: "旧第一章"}
        )
        self.assertEqual([(s, e) for s, e, _, _ in covered], [(0, 12)])
        self.assertEqual(pending, [])
        # At 44 pairs, archive_end=36 -> picks 12..28 without touching 0..12.
        covered, pending = plan_archive_coverage(
            keys, archive_count(44, "高"), {legacy_key: "旧第一章"}
        )
        self.assertEqual([(s, e) for s, e, _, _ in covered], [(0, 12)])
        self.assertEqual([(s, e) for _, s, e in pending], [(12, 28)])

        # Cleared 0..12 batch must never revive via 0..16 batching.
        covered, pending = plan_archive_coverage(
            keys, archive_count(32, "高"), {}, cleared_batches={legacy_key}
        )
        self.assertEqual(covered, [])
        self.assertEqual(pending, [])

    def test_preview_never_populates_gaps_or_chapter_request(self):
        """T15: Preview (simulate=True) must not schedule background chapter tasks."""
        history = []
        for i in range(32):
            history.extend([user(f"问{i}"), assistant(f"答{i}")])
        history.append(user("第33问"))
        sim_turn = make_turn()
        sim_turn.simulate = True
        wire = Preset().project(sim_turn, history, True)
        self.assertEqual(sim_turn.gaps, {})
        self.assertEqual(sim_turn.chapter_key, "")
        self.assertNotIn("chapter_request", dumps(wire))

        real_turn = make_turn()
        Preset().project(real_turn, history, True)
        self.assertEqual(len(real_turn.gaps), 1)
        _batch, (start, rows) = next(iter(real_turn.gaps.items()))
        self.assertEqual(start, 0)
        self.assertEqual(len(rows), 16)

    def test_text_fallback_and_sillytavern_isolation(self):
        """T14/T19: context_tools=False omits synthetic tools; SillyTavern stays isolated."""
        cfg = rich_guide_json()
        # Non-native fallback (context tool name conflict / plain text mode)
        fallback_turn = make_turn(guide_entries=cfg)
        fb = Preset().project(fallback_turn, [user("你好")], True, context_tools=False)
        self.assertFalse(fallback_turn.stats["context_tools"])
        self.assertFalse(any(m.get("tool_calls") for m in fb))
        self.assertIn("SUMMON_TEXT", dumps(fb))
        self.assertIn("FIXED_INIT_END", dumps(fb))
        self.assertIn("FIXED_SYNC_END", dumps(fb))

        # SillyTavern backend: zero Meow guide, zero _fixed, zero soliumbra_reply!
        st_turn = make_turn(prompt_backend="SillyTavern", guide_entries=cfg)
        st_wire = Preset().project(st_turn, [user("你好")], True)
        st_dump = dumps(st_wire)
        for token in (
            "SUMMON_TEXT",
            "BRIDGE_TEXT",
            "跨条用户发言",
            "FIXED_SYS",
            "FIXED_START",
            "FIXED_OPEN",
            "FIXED_CONT",
            "FIXED_INIT_END",
            "FIXED_BEFORE_SYNC",
            "FIXED_SYNC_END",
            REPLY_TOOL,
        ):
            self.assertNotIn(token, st_dump)
        self.assertIn("say", st_wire[0]["content"])

    def test_turn_skipped_blocks_legacy_1_12_in_32_and_schedules_13_28_in_44(self):
        """Blocker #5: Turn.skipped is passed to archive_plan before partitioning."""
        # Confirm Turn.skipped defaults to an empty set.
        default_turn = make_turn()
        self.assertIsInstance(default_turn.skipped, set)
        self.assertEqual(default_turn.skipped, set())

        history_44 = [
            m
            for i in range(1, 45)
            for m in (user(f"纸船问题{i}"), assistant(f"纸船回答{i}"))
        ]
        # Compute legacy 1-12 batch digest using chapter_step=12.
        old = make_turn(archive="高", chapters=True, ledger=True, chapter_step=12)
        Preset().project(old, [*history_44[:64], user("第33问")], True)
        legacy_key = next(
            k for k, (offset, rows) in old.gaps.items() if offset == 0 and len(rows) == 12
        )

        # 32 pairs (archive_end=24): skipping 1-12 leaves 13-24 (12 < 16) -> no new task.
        t32 = make_turn(archive="高", chapters=True, ledger=True)
        t32.skipped = {legacy_key}
        Preset().project(t32, [*history_44[:64], user("第33问")], True)
        self.assertEqual(t32.gaps, {})

        # 44 pairs (archive_end=36): skipping 1-12 leaves 13-36 (24 >= 16) -> schedules 13-28 (offset=12, len=16).
        t44 = make_turn(archive="高", chapters=True, ledger=True)
        t44.skipped = {legacy_key}
        Preset().project(t44, [*history_44, user("第45问")], True)
        scheduled = [(offset, len(rows)) for offset, rows in t44.gaps.values()]
        self.assertEqual(scheduled, [(12, 16)])

    def test_single_annotation_replay_rules_v11(self):
        """Consistency #6 (v1.1): Single summary/comment preserved per level; failed turn omits both."""
        cases = [
            # (summary, extras, summaries_cfg, level, expect_summary, expect_comment)
            ("单项小总结", {}, "可选", "轻度", True, False),
            ("单项小总结", {}, "可选", "标准", False, False),
            ("单项小总结", {}, "可选", "深度", False, False),
            ("单项小总结", {}, "关闭", "轻度", False, False),
            ("", {"comment": "单项留言"}, "可选", "轻度", False, True),
            ("", {"comment": "单项留言"}, "可选", "标准", False, True),
            ("", {"comment": "单项留言"}, "可选", "深度", False, False),
            # Failed/interrupted turn drops candidate summary/comment/options before saving.
            ("", {}, "可选", "轻度", False, False),
        ]
        for summary, extras, summaries_cfg, level, expect_s, expect_c in cases:
            with self.subTest(
                summary=summary, extras=extras, summaries=summaries_cfg, level=level
            ):
                p = Preset()
                t0 = make_turn(history_clean=level, summaries=summaries_cfg)
                hist = [user("纸船问题1")]
                p.project(t0, hist, True)
                p.remember(t0, "第一句", summary, extras=extras)
                t1 = make_turn(history_clean=level, summaries=summaries_cfg)
                t1.records = {t0.pending[0]: t0.pending[1]}
                wire = p.project(
                    t1, [*hist, assistant("第一句"), user("纸船问题2")], True
                )
                call = next(
                    c["function"]
                    for m in wire
                    for c in m.get("tool_calls") or []
                    if c["function"]["name"] == REPLY_TOOL
                )
                gc = json.loads(call["arguments"])["game_content"]
                self.assertIn("<game>第一句</game>", gc)
                self.assertEqual("<summary>单项小总结</summary>" in gc, expect_s)
                self.assertEqual("<comment>单项留言</comment>" in gc, expect_c)
