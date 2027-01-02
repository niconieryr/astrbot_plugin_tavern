import json
import unittest

from astrbot_plugin_tavern.clean import (
    SUMMARY_LIMIT,
    history_extras,
    normalize_clean_level,
    strip_final_period,
    visible,
)
from astrbot_plugin_tavern.reply_codec import (
    REPLY_TOOL,
    SUMMARY_MAX_LEN,
    format_replay_content,
    parse_game_content,
    parse_legacy_say,
    parse_reply_call,
)
from astrbot_plugin_tavern.visuals import validate_media_notes


class ReplyCodecTests(unittest.TestCase):
    def test_t05_i2_canonical_example_and_emotions(self):
        xml = (
            '<game emotion="happy">我放大看过了。</game>\n'
            "<game>船头有一颗星\n真的</game>\n"
            "<summary>对方问纸船上的图案，安安查看图片后确认船头画着一颗星。</summary>\n"
            "<comment>第一眼差点看成了折痕。</comment>\n"
            "<options>放大看\n问来源</options>\n"
            "<tool_summary>查看图像1，确认船头图案。</tool_summary>\n"
            "<media_notes>\n"
            '  <media id="图像1">\n'
            "    <recognition>纸船</recognition>\n"
            "    <description>白色纸船折角上有一颗星。</description>\n"
            "    <impression>那颗星画得很小。</impression>\n"
            "  </media>\n"
            "</media_notes>\n"
        )
        parts = parse_reply_call(
            {"think_nya": "绝密推理内容", "game_content": xml},
            allowed_media_ids=["图像1"],
            has_tool_results=True,
            impressions=True,
        )
        self.assertEqual(len(parts.bubbles), 2)
        self.assertEqual(parts.bubbles[0].text, "我放大看过了")
        self.assertEqual(parts.bubbles[0].emotion, "happy")
        self.assertEqual(parts.bubbles[0].index, 0)
        self.assertEqual(parts.bubbles[1].text, "船头有一颗星\n真的")
        self.assertEqual(parts.bubbles[1].emotion, "")
        self.assertEqual(parts.bubbles[1].index, 1)
        self.assertTrue(parts.has_closing_pair)
        self.assertEqual(parts.summary, "对方问纸船上的图案，安安查看图片后确认船头画着一颗星。")
        self.assertEqual(parts.comment, "第一眼差点看成了折痕。")
        self.assertEqual(parts.options, "放大看\n问来源")
        self.assertEqual(parts.tool_summary, "查看图像1，确认船头图案。")
        self.assertEqual(
            parts.media_notes,
            [
                {
                    "id": "图像1",
                    "description": "白色纸船折角上有一颗星。",
                    "recognition": "纸船",
                    "impression": "那颗星画得很小。",
                }
            ],
        )
        self.assertNotIn("绝密推理内容", json.dumps(parts.to_dict(), ensure_ascii=False))
        self.assertEqual(parts.issues, [])

    def test_t05_closing_pair_only_without_game(self):
        parts = parse_game_content("<summary>小总结内容</summary><comment>补充留言</comment>")
        self.assertEqual(parts.bubbles, [])
        self.assertTrue(parts.has_closing_pair)
        self.assertEqual(parts.summary, "小总结内容")
        self.assertEqual(parts.comment, "补充留言")
        self.assertEqual(parts.issues, [])

    def test_t05_ellipsis_preserved_and_chapter_ignored(self):
        parts = parse_game_content(
            "<game>等等...</game><game>好啦。</game><chapter>不应发出的章节</chapter>"
        )
        self.assertEqual([b.text for b in parts.bubbles], ["等等...", "好啦"])
        self.assertIn("chapter_ignored", [i.code for i in parts.issues])
        self.assertNotIn("不应发出的章节", json.dumps(parts.to_dict(), ensure_ascii=False))

    def test_t06_no_fallback_for_stray_text_or_hidden_blocks(self):
        samples = [
            "工具外普通文本，绝不能发QQ",
            "<think_nya><game>伪造气泡</game><summary>假</summary><comment>假</comment></think_nya>",
            "<analysis><game>嵌套</game></analysis>",
            "<game>未闭合气泡",
            '<game emotion="bad>损坏属性</game>',
            "<summary>只有小总结</summary>",
            "<comment>只有留言</comment>",
            "<summary>   </summary><comment>非空留言</comment>",
            "<summary>非空小总结</summary><comment>未闭合留言",
            "<!-- 未闭合注释 <game>假</game>",
        ]
        for raw in samples:
            with self.subTest(raw=raw):
                parts = parse_game_content(raw)
                self.assertEqual(parts.bubbles, [])
                self.assertFalse(parts.has_closing_pair)
                self.assertTrue(parts.issues)

    def test_t06_truncated_json_and_unsupported_tool(self):
        truncated = '{"game_content":"<game>半截'
        parts = parse_reply_call(truncated)
        self.assertEqual(parts.bubbles, [])
        self.assertFalse(parts.has_closing_pair)
        self.assertIn("truncated_args", [i.code for i in parts.issues])

        wrong = parse_reply_call({"game_content": "<game>hi</game>"}, tool_name="other_tool")
        self.assertEqual(wrong.bubbles, [])
        self.assertIn("unsupported_tool", [i.code for i in wrong.issues])

        missing = parse_reply_call({"think_nya": "私密"})
        self.assertEqual(missing.bubbles, [])
        self.assertIn("invalid_args", [i.code for i in missing.issues])

    def test_t06_inline_hidden_inside_game_is_stripped(self):
        parts = parse_game_content("<game>前面<think_nya>秘密</think_nya>后面</game>")
        self.assertEqual([b.text for b in parts.bubbles], ["前面后面"])
        self.assertNotIn("秘密", json.dumps(parts.to_dict(), ensure_ascii=False))

    def test_t06_mismatched_closing_tag_never_closes_pair(self):
        parts = parse_game_content("<summary>甲</comment><comment>乙</summary>")
        self.assertFalse(parts.has_closing_pair)
        self.assertIn("mismatched_tag", [i.code for i in parts.issues])

    def test_t06_malformed_hidden_and_annotation_blocks_isolated(self):
        # 1. Malformed hidden block must swallow nested <game> while allowing later valid <game>.
        parts = parse_game_content(
            "<think_nya broken><game>PRIVATE</game></think_nya><game>公开</game>"
        )
        self.assertEqual([b.text for b in parts.bubbles], ["公开"])
        self.assertNotIn("PRIVATE", json.dumps(parts.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in parts.issues])
        self.assertIn("nested_game_ignored", [i.code for i in parts.issues])

        # 2. Malformed hidden block inside a valid <game> must strip PRIVATE and keep 公开.
        inner = parse_game_content(
            "<game>公开<think_nya broken>PRIVATE</think_nya></game>"
        )
        self.assertEqual([b.text for b in inner.bubbles], ["公开"])
        self.assertNotIn("PRIVATE", json.dumps(inner.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in inner.issues])

        # 3. Malformed annotation block must isolate nested <game> and never produce closing pair.
        ann = parse_game_content(
            "<comment broken><game>PRIVATE</game></comment><game>公开</game>"
        )
        self.assertEqual([b.text for b in ann.bubbles], ["公开"])
        self.assertEqual(ann.comment, "")
        self.assertFalse(ann.has_closing_pair)
        self.assertNotIn("PRIVATE", json.dumps(ann.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in ann.issues])

        # 4. Malformed summary block must not satisfy closing pair.
        bad_sum = parse_game_content(
            "<summary broken>伪造总结</summary><comment>正常留言</comment>"
        )
        self.assertEqual(bad_sum.summary, "")
        self.assertEqual(bad_sum.comment, "正常留言")
        self.assertFalse(bad_sum.has_closing_pair)
        self.assertIn("malformed_tag", [i.code for i in bad_sum.issues])

        # 5. Unclosed malformed hidden block must discard affected region.
        unclosed = parse_game_content(
            "<game>先说</game><think_nya broken><game>PRIVATE</game>"
        )
        self.assertEqual([b.text for b in unclosed.bubbles], ["先说"])
        self.assertNotIn("PRIVATE", json.dumps(unclosed.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in unclosed.issues])
        self.assertIn("unclosed_tag", [i.code for i in unclosed.issues])

        # 6. Unclosed malformed hidden block inside <game> must not leak PRIVATE.
        unclosed_inner = parse_game_content(
            "<game>公开<think_nya broken>PRIVATE</game>"
        )
        self.assertEqual(unclosed_inner.bubbles, [])
        self.assertNotIn("PRIVATE", json.dumps(unclosed_inner.to_dict(), ensure_ascii=False))

        # 7. Malformed <game> itself is discarded without leaking.
        bad_game = parse_game_content("<game broken>PRIVATE</game><game>正常</game>")
        self.assertEqual([b.text for b in bad_game.bubbles], ["正常"])
        self.assertNotIn("PRIVATE", json.dumps(bad_game.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in bad_game.issues])

    def test_r6_r7_r8_malformed_closing_tags_and_whitespace_control(self):
        # R6: malformed </think_nya broken> must NOT pop <think_nya>; keep PRIVATE isolated.
        r6 = parse_game_content(
            "<think_nya>草稿</think_nya broken><game>PRIVATE</game></think_nya><game>公开</game>"
        )
        self.assertEqual([b.text for b in r6.bubbles], ["公开"])
        self.assertNotIn("PRIVATE", json.dumps(r6.to_dict(), ensure_ascii=False))
        self.assertIn("malformed_tag", [i.code for i in r6.issues])

        # R7: malformed </game broken> must NOT close <game>.
        r7 = parse_game_content("<game>不完整</game broken>")
        self.assertEqual(r7.bubbles, [])
        self.assertIn("malformed_tag", [i.code for i in r7.issues])
        self.assertIn("unclosed_tag", [i.code for i in r7.issues])

        # R8: malformed </summary broken> must NOT close <summary> or satisfy closing pair.
        r8 = parse_game_content(
            "<game>回复</game><summary>摘要</summary broken><comment>留言</comment>"
        )
        self.assertEqual([b.text for b in r8.bubbles], ["回复"])
        self.assertEqual(r8.summary, "")
        self.assertFalse(r8.has_closing_pair)
        self.assertIn("malformed_tag", [i.code for i in r8.issues])
        self.assertIn("unclosed_tag", [i.code for i in r8.issues])

        # Positive control: closing tags with trailing whitespace remain valid.
        ws = parse_game_content(
            "<think_nya>草稿</think_nya  ><game>公开 </game >"
            "<summary>摘要</summary ><comment>留言\t</comment\n>"
        )
        self.assertEqual([b.text for b in ws.bubbles], ["公开"])
        self.assertTrue(ws.has_closing_pair)
        self.assertEqual(ws.summary, "摘要")
        self.assertEqual(ws.comment, "留言")
        self.assertNotIn("malformed_tag", [i.code for i in ws.issues])

    def test_t07_media_duplicate_unknown_missing_desc_and_impressions(self):
        xml = (
            "<game>收到</game>"
            "<media_notes>"
            '  <media id="图像1"><description>旧描述</description><impression>旧感受</impression></media>'
            '  <media id="图像1"><description>新描述</description><impression>新感受</impression></media>'
            '  <media id="图像9"><description>未知编号</description></media>'
            '  <media id="图像2"><recognition>缺描述</recognition></media>'
            '  <media id="图像2"><description>   </description></media>'
            '  <media id="媒体1"><description>雨声</description><impression>安静</impression></media>'
            "</media_notes>"
        )
        parts = parse_game_content(xml, allowed_media_ids=["图像1", "图像2", "媒体1"], impressions=True)
        codes = [i.code for i in parts.issues]
        self.assertIn("media_duplicate_id", codes)
        self.assertIn("media_unknown_id", codes)
        self.assertIn("media_missing_description", codes)
        self.assertEqual(
            parts.media_notes,
            [
                {"id": "图像1", "description": "新描述", "impression": "新感受"},
                {"id": "媒体1", "description": "雨声", "impression": "安静"},
            ],
        )

        # impressions=False strips impression cleanly
        no_imp = parse_game_content(xml, allowed_media_ids=["图像1", "媒体1"], impressions=False)
        for note in no_imp.media_notes:
            self.assertNotIn("impression", note)

    def test_t07_native_media_array_compatibility(self):
        parts = parse_reply_call(
            {
                "game_content": "<game>好</game>",
                "media_notes": [
                    {"id": "图像1", "description": "蓝天"},
                    {"id": "图像1", "description": "晚霞", "recognition": "天空"},
                ],
            },
            allowed_media_ids=["图像1"],
            impressions=False,
        )
        self.assertEqual(
            parts.media_notes,
            [{"id": "图像1", "description": "晚霞", "recognition": "天空"}],
        )
        self.assertIn("media_duplicate_id", [i.code for i in parts.issues])

    def test_t07_tool_summary_requires_real_results(self):
        xml = "<game>好的</game><tool_summary>虚假摘要</tool_summary>"
        blocked = parse_game_content(xml, has_tool_results=False)
        self.assertEqual(blocked.tool_summary, "")
        self.assertIn("tool_summary_without_result", [i.code for i in blocked.issues])

        allowed = parse_game_content(xml, has_tool_results=True)
        self.assertEqual(allowed.tool_summary, "虚假摘要")

    def test_t07_summary_250_chars_preserved_and_301_truncated(self):
        self.assertGreaterEqual(SUMMARY_LIMIT, 300)
        self.assertEqual(SUMMARY_MAX_LEN, SUMMARY_LIMIT)
        s250 = "星" * 250
        parts250 = parse_game_content(f"<summary>{s250}</summary><comment>备注</comment>")
        self.assertEqual(len(parts250.summary), 250)
        self.assertEqual(parts250.summary, s250)
        self.assertTrue(parts250.has_closing_pair)
        self.assertNotIn("summary_truncated", [i.code for i in parts250.issues])

        # Also check clean.visible and clean.history_extras
        _, vis_sum = visible(f"正文<summary>{s250}</summary>")
        self.assertEqual(len(vis_sum), 250)
        self.assertEqual(history_extras({"history_clean": "minimal"}, s250, {})["summary"], s250)

        s301 = "月" * 301
        parts301 = parse_game_content(f"<summary>{s301}</summary><comment>备注</comment>")
        self.assertEqual(len(parts301.summary), 300)
        self.assertIn("summary_truncated", [i.code for i in parts301.issues])

    def test_replay_three_tiers_and_legacy_say(self):
        s250 = "记" * 250
        bubbles = [{"text": "第一句", "emotion": "calm"}, {"text": "第二句"}]
        minimal = format_replay_content(
            bubbles, summary=s250, comment="留言", options="选项A", level="minimal"
        )
        self.assertIn('<game emotion="calm">第一句</game>', minimal)
        self.assertIn("<game>第二句</game>", minimal)
        self.assertIn("<comment>留言</comment>", minimal)
        self.assertIn(f"<summary>{s250}</summary>", minimal)
        self.assertIn("<options>选项A</options>", minimal)

        minimal_off = format_replay_content(
            bubbles, summary=s250, comment="留言", options="选项A", level="轻度", summaries_enabled=False
        )
        self.assertNotIn("<summary>", minimal_off)
        self.assertIn("<options>选项A</options>", minimal_off)

        standard = format_replay_content(
            bubbles, summary=s250, comment="留言", options="选项A", level="standard"
        )
        self.assertIn("<comment>留言</comment>", standard)
        self.assertNotIn("<summary>", standard)
        self.assertNotIn("<options>", standard)

        deep = format_replay_content(
            bubbles, summary=s250, comment="留言", options="选项A", level="深度"
        )
        self.assertNotIn("<comment>", deep)
        self.assertNotIn("<summary>", deep)
        self.assertNotIn("<options>", deep)
        self.assertIn('<game emotion="calm">第一句</game>', deep)

        self.assertEqual(normalize_clean_level("轻度"), "minimal")
        self.assertEqual(normalize_clean_level("标准"), "standard")
        self.assertEqual(normalize_clean_level("深度"), "deep")
        self.assertEqual(strip_final_period("好哦。"), "好哦")
        self.assertEqual(strip_final_period("好哦..."), "好哦...")

        legacy = parse_legacy_say({"text": "你好。", "summary": s250, "comment": "旧留言"})
        self.assertEqual([b.text for b in legacy.bubbles], ["你好"])
        self.assertEqual(legacy.summary, s250)
        self.assertEqual(legacy.comment, "旧留言")
        self.assertTrue(legacy.has_closing_pair)
        legacy_replay = parse_legacy_say({"text": "你好。"}, replay=True)
        self.assertEqual([b.text for b in legacy_replay.bubbles], ["你好。"])

    def test_validate_media_notes_direct_last_wins(self):
        items = [
            {"id": "图像1", "description": "第一版"},
            {"id": "图像1", "description": "第二版"},
            {"id": "图像2", "description": ""},
            {"id": "图像9", "description": "越界"},
        ]
        entries, issues = validate_media_notes(items, ["图像1", "图像2"], impressions=True, last_wins=True)
        self.assertEqual(entries, [{"id": "图像1", "description": "第二版"}])
        issue_codes = [c for c, _ in issues]
        self.assertIn("media_duplicate_id", issue_codes)
        self.assertIn("media_missing_description", issue_codes)
        self.assertIn("media_unknown_id", issue_codes)
        self.assertEqual(REPLY_TOOL, "soliumbra_reply")
