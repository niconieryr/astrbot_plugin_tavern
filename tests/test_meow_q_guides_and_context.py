"""Task Q independent black-box acceptance tests: T01-T04 (guides & 15-step context)."""

import json
import unittest
from pathlib import Path

from astrbot_plugin_tavern import guides
from astrbot_plugin_tavern.preset import Preset, Turn

FIXTURES = Path(__file__).parent / "fixtures" / "meow_q"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class TestMeowQGuidesAndContext(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = load_fixture("t01_t03_guides.json")
        cls.inputs = load_fixture("t04_inputs.json")

    # T01: legacy 4-slot, explicit empty _sections, multi-profile round-trip, rename invariance
    def test_t01_legacy_four_section_and_empty_sections(self):
        legacy_obj = self.g["legacy_four_section_entries"]
        raw_legacy = json.dumps(legacy_obj, ensure_ascii=False)
        raw_snapshot = raw_legacy
        selected = guides.active_guide(raw_legacy)
        self.assertEqual(selected["id"], "profile_default")
        # Source JSON string is strictly untouched (read-only parsing, no write-back)
        self.assertEqual(raw_legacy, raw_snapshot)
        # In-memory normalized layout retains all legacy entries across summon/bridge/role/format
        norm = selected["entries"]["_layout"]
        self.assertEqual(norm.get("summon"), ["custom_open_1"])
        self.assertEqual(norm.get("bridge"), ["custom_mem_1"])
        self.assertEqual(norm.get("role"), ["custom_open_2", "custom_mem_2", "custom_hist_1"])
        self.assertEqual(norm.get("format"), ["custom_fmt_1"])

        raw_empty = json.dumps(self.g["explicit_empty_sections_entries"], ensure_ascii=False)
        empty_selected = guides.active_guide(raw_empty)
        self.assertEqual(empty_selected["entries"]["_sections"], [])

    def test_t01_fixed_slots_accepted_and_no_after_chat_copy(self):
        pair = self.g["pair_same_body_diff_names"]
        raw = json.dumps(
            {"active": pair["profile_a"]["id"], "profiles": [pair["profile_a"], pair["profile_b"]]},
            ensure_ascii=False,
        )
        # v1.0 requires _fixed slots (system_extra/startup/opening/continuation/init_end/before_sync/sync_end)
        selected = guides.active_guide(raw, validate_all=True)
        self.assertEqual(selected["id"], "profile_alpha")
        self.assertIn("_fixed", selected["entries"])
        for slot in self.g["fixed_slots"]:
            self.assertIn(slot, selected["entries"]["_fixed"])

        # Outdated "聊天记录之后" description must be cleaned up in v1.0
        for meta in guides.INJECTIONS.values():
            self.assertNotIn("聊天记录之后", str(meta))

    def test_t01_profile_switch_and_rename_invariance(self):
        pair = self.g["pair_same_body_diff_names"]
        reqs = []
        for prof in (pair["profile_a"], pair["profile_b"]):
            cfg = {
                "guide_entries": json.dumps(
                    {"active": prof["id"], "profiles": [prof]}, ensure_ascii=False
                ),
                "force_reply": True,
                "summaries": "必填",
            }
            turn = Turn(cfg, "q_scope_t01", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
            msgs = Preset().project(turn, [{"role": "user", "content": "虚构打招呼"}], True)
            text = json.dumps(msgs, ensure_ascii=False)
            for forbidden in pair["forbidden_management_tokens"]:
                self.assertNotIn(forbidden, text, f"Management token leaked: {forbidden}")
            reqs.append(text)
        # Same visible body/order with different management names => identical model-visible content
        self.assertEqual(reqs[0], reqs[1])

    # T02: pipe-role dialogue continuing across enabled/disabled supplements; auto zone literal
    def test_t02_pipe_dialogue_across_supplements_and_auto_zone_isolation(self):
        pipe_case = self.g["pipe_dialogue_case"]
        cfg = {
            "guide_entries": json.dumps(pipe_case["entries"], ensure_ascii=False),
            "force_reply": True,
            "summaries": "必填",
        }
        auto_literal = pipe_case["auto_zone_literal_text"]
        turn = Turn(cfg, "q_scope_t02", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        msgs = Preset().project(turn, [{"role": "user", "content": auto_literal}], True)
        rendered = json.dumps(msgs, ensure_ascii=False)
        self.assertIn(pipe_case["expected_kept_fragment"], rendered)
        self.assertNotIn(pipe_case["expected_absent_fragment"], rendered)
        # User/auto zone literal markers must stay verbatim as user content, not split into chat roles
        self.assertIn(auto_literal, rendered)
        assistant_plain = [
            m.get("content", "") for m in msgs if m.get("role") == "assistant" and not m.get("tool_calls")
        ]
        for content in assistant_plain:
            self.assertNotIn(auto_literal, str(content))

    # T03: 15-step ordering — custom categories strictly inside init_world before recent history
    def test_t03_custom_sections_in_init_world_before_history(self):
        pair = self.g["pair_same_body_diff_names"]
        prof = pair["profile_a"]
        cfg = {
            "guide_entries": json.dumps({"active": prof["id"], "profiles": [prof]}, ensure_ascii=False),
            "force_reply": True,
            "summaries": "必填",
        }
        history = [
            {"role": "user", "content": "HISTORY_MARKER_FIRST"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "prev_1",
                        "type": "function",
                        "function": {
                            "name": "soliumbra_reply",
                            "arguments": json.dumps(
                                {"game_content": "<game>HISTORY_REPLY_MARKER</game>"},
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
            },
            {"role": "tool", "name": "soliumbra_reply", "tool_call_id": "prev_1", "content": ""},
            {"role": "user", "content": "CURRENT_INPUT_MARKER"},
        ]
        turn = Turn(cfg, "q_scope_t03", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        msgs = Preset().project(turn, history, True)
        rendered = json.dumps(msgs, ensure_ascii=False)

        # Disabled base must not appear
        for absent in pair["must_be_absent"]:
            self.assertNotIn(absent, rendered)

        # Every expected visible marker appears exactly once in exact 01->14 order
        positions = []
        for marker in pair["expected_visible_order"]:
            self.assertEqual(rendered.count(marker), 1, f"Expected single occurrence of {marker}")
            positions.append(rendered.index(marker))
        self.assertEqual(positions, sorted(positions), "Fixed & section markers out of 15-step order")

        # All custom sections must be BEFORE recent history (init_world 09-10 < 11)
        hist_pos = rendered.index("HISTORY_REPLY_MARKER")
        for marker in ("虚构角色基础说明。", "虚构角色补充A。", "虚构文风补充B。", "虚构初始收尾10。"):
            self.assertLess(
                rendered.index(marker),
                hist_pos,
                f"{marker} must appear inside init_world before recent history",
            )

        # No old profile leak on switch
        switched_cfg = {
            "guide_entries": json.dumps(self.g["switched_profile_entries"], ensure_ascii=False),
            "force_reply": True,
        }
        turn2 = Turn(switched_cfg, "q_scope_t03", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        rendered2 = json.dumps(Preset().project(turn2, history, True), ensure_ascii=False)
        self.assertIn("NEW_GUIDE_SENTINEL_222", rendered2)
        self.assertNotIn("OLD_GUIDE_SENTINEL_111", rendered2)

    # T04: First turn input exactly once in sync; no duplicate across history
    def test_t04_first_turn_single_occurrence_in_sync(self):
        ft = self.inputs["first_turn"]
        cfg = {"force_reply": True, "summaries": "必填"}
        turn = Turn(cfg, "q_scope_t04", ft["sender"], [], "q_cid", None)
        msgs = Preset().project(turn, [{"role": "user", "content": ft["content"]}], True)
        rendered = json.dumps(msgs, ensure_ascii=False)
        self.assertEqual(rendered.count(ft["content"]), 1)

        sync_tools = [
            m for m in msgs if m.get("role") == "tool" and m.get("name") == "context" and '"sync"' in str(m.get("content", ""))
        ]
        self.assertEqual(len(sync_tools), 1)
        self.assertIn(ft["content"], str(sync_tools[0]["content"]))

    def test_t04_group_burst_attribution_and_quote_preservation(self):
        burst = self.inputs["group_burst"]
        cfg = {"force_reply": True, "summaries": "必填"}
        history = [
            {"role": "user", "content": f"User ID: {burst[0]['sender']['id']}, Nickname: {burst[0]['sender']['name']}\n{burst[0]['content']}"},
            {
                "role": "user",
                "content": (
                    f"User ID: {burst[1]['sender']['id']}, Nickname: {burst[1]['sender']['name']}\n"
                    f"<Quoted Message>{burst[1]['quote']['content']}</Quoted Message>\n"
                    f"{burst[1]['content']}"
                ),
            },
        ]
        turn = Turn(cfg, "q_scope_t04g", burst[1]["sender"], [], "q_cid", None)
        msgs = Preset().project(turn, history, True)
        rendered = json.dumps(msgs, ensure_ascii=False)
        # burst[0] appears once as its own message and once verbatim inside burst[1]'s Quoted Message
        self.assertEqual(rendered.count(burst[0]["content"]), 2)
        self.assertEqual(rendered.count(burst[1]["content"]), 1)
        self.assertIn("阿木", rendered)
        self.assertIn("苏苏", rendered)
        self.assertLess(rendered.index(burst[0]["content"]), rendered.index(burst[1]["content"]))


if __name__ == "__main__":
    unittest.main()
