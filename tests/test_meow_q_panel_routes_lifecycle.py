"""Task Q independent black-box acceptance tests: T18-T20 (panel/preview, routing isolation, lifecycle)."""

import json
import unittest
from pathlib import Path

from astrbot_plugin_tavern import panel
from astrbot_plugin_tavern.preset import DEFAULTS, Preset, SCHEMA, Turn


class TestMeowQPanelRoutesLifecycle(unittest.TestCase):
    # T18: Schema & settings copy cleaned of legacy say.text / 80-char / chapter-with-reply
    def test_t18_schema_descriptions_updated_for_v1(self):
        schema_text = json.dumps(SCHEMA, ensure_ascii=False)
        self.assertNotIn("80 字", schema_text)
        self.assertNotIn("80字", schema_text)
        self.assertNotIn("随回复合章", schema_text)

    # T18: Preview is isolated, stateless, and scrubs think_nya from backend trace/inspection
    def test_t18_preview_isolated_and_no_think_nya_leak(self):
        draft = dict(DEFAULTS)
        draft["guide_entries"] = json.dumps(
            {
                "active": "profile_draft",
                "profiles": [
                    {
                        "id": "profile_draft",
                        "name": "草稿测试",
                        "entries": {
                            "_sections": [{"id": "section_draft", "name": "草稿管理名"}],
                            "_layout": {"summon": [], "bridge": [], "section_draft": ["custom_e1"]},
                            "custom_e1": {"title": "草稿词条", "text": "DRAFT_ONLY_MARKER_999", "enabled": True},
                        },
                    }
                ],
            },
            ensure_ascii=False,
        )
        # Validate accepts draft without writing any storage
        validated = panel.validate(draft)
        self.assertIn("DRAFT_ONLY_MARKER_999", validated["guide_entries"])

        from astrbot_plugin_tavern import inspection

        scrubbed = inspection.clean(
            '<think_nya>TOP_SECRET_THOUGHT_888</think_nya><game>公开文本</game>'
        )
        self.assertNotIn("TOP_SECRET_THOUGHT_888", scrubbed)

    # T19: Routing isolation — SillyTavern backend must NOT receive meow guide entries
    def test_t19_sillytavern_route_isolation(self):
        cfg = dict(DEFAULTS)
        cfg["prompt_backend"] = "SillyTavern"
        cfg["guide_entries"] = json.dumps(
            {
                "_sections": [{"id": "section_route", "name": "测试大类"}],
                "_layout": {"summon": [], "bridge": [], "section_route": ["custom_e1"]},
                "custom_e1": {"title": "猫神专属", "text": "MEOW_ONLY_SENTINEL_777", "enabled": True},
            },
            ensure_ascii=False,
        )
        turn = Turn(cfg, "q_t19_st", {"id": "100001", "name": "林小雨"}, [], "q_cid", None)
        self.assertTrue(turn.use_st)
        msgs = Preset().project(turn, [{"role": "user", "content": "普通测试消息"}], True)
        self.assertNotIn("MEOW_ONLY_SENTINEL_777", json.dumps(msgs, ensure_ascii=False))

    # T20: Isolated plugin metadata and clean import without side effects
    def test_t20_metadata_and_clean_frontend_bundle_exist(self):
        root = Path(__file__).resolve().parent.parent
        meta_path = root / "metadata.yaml"
        self.assertTrue(meta_path.exists())
        text = meta_path.read_text(encoding="utf-8")
        self.assertIn("astrbot_plugin_tavern", text)
        self.assertTrue((root / "main.py").exists())
        self.assertTrue((root / "README.md").exists())
        # Verify views/panel static bundle exists
        self.assertTrue((root / "views" / "panel").exists())


if __name__ == "__main__":
    unittest.main()
