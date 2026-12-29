import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from assemble_gemini_report_from_briefs import _extract_targeted_section, _normalize_brief, _synthesis_issues


class TargetedSynthesisTests(unittest.TestCase):
    def test_late_arrival_note_follows_locked_original_title(self) -> None:
        brief = "#### 情报 19：电商基础设施\n- 原始标题：模型旧题\n- 核心内容摘要：正文。"
        episode = {
            "index": 19,
            "episode_title": "Inside Flipkart's Rise",
            "late_arrival_note": "迟到补入，原属 261204 窗口",
        }
        normalized = _normalize_brief(brief, episode)
        self.assertIn(
            "- 原始标题：Inside Flipkart's Rise\n- 窗口说明：迟到补入，原属 261204 窗口",
            normalized,
        )

    def test_restores_verified_episode_url(self) -> None:
        brief = "#### 情报 1：主题\n- 原始标题：旧题\n- 原始链接：https://wrong.example/path"
        normalized = _normalize_brief(
            brief,
            {"index": 1, "episode_title": "原题", "rss_episode_url": "https://source.example/episode"},
        )
        self.assertIn("- 原始链接：https://source.example/episode", normalized)
        self.assertNotIn("wrong.example", normalized)

    def test_restores_misspelled_episode_heading(self) -> None:
        normalized = _normalize_brief(
            "#### 情原 13：原则与算法\n- 原始标题：旧题",
            {"index": 13, "episode_title": "原题"},
        )
        self.assertIn("#### 情报 13：原则与算法", normalized)
        self.assertIn("- 原始标题：原题", normalized)

    def test_extra_sections_do_not_extend_summary(self) -> None:
        text = "# 总结句 (A summary)\n\n## 第一部分：摘要 (Summary)\n正文。\n\n## 第二部分：多余\n不应并入。"
        title, first = _extract_targeted_section(text, "title_first")
        self.assertEqual(title, "# 总结句 (A summary)")
        self.assertEqual(first, "## 第一部分：摘要 (Summary)\n正文。")

    def test_summary_gate_rejects_broken_bilingual_title(self) -> None:
        title = "# 中文结论 (Incomplete English\n translation)"
        issues = _synthesis_issues((title, "a" * 700, "a" * 1500, "a" * 1000, "a" * 1200))
        self.assertTrue(any("主标题缺少括号内英文翻译" in issue for issue in issues))

    def test_summary_gate_rejects_prescriptive_title_and_placeholder_theme(self) -> None:
        title = "# 唯有保持冗余才能降低风险 (Only redundancy reduces risk)"
        fifth = "## 第五部分\n**主题一：...**\n" + "a" * 1200 + "。"
        issues = _synthesis_issues((title, "a" * 700, "a" * 1500, "a" * 1000, fifth))
        self.assertTrue(any("行动指令" in issue for issue in issues))
        self.assertTrue(any("省略号占位符" in issue for issue in issues))

    def test_restores_evidence_label_without_invented_timestamps(self) -> None:
        brief = "#### 情报 1：主题\n- 关键金句 / 结论：\n  - 原句。\n  - *Translation.*\n- 证据锚点：\n  - [1:42] 证据。"
        episode = {"episode_title": "原题", "transcript": {"segments": [{"timestamp": "unknown", "text": "证据。"}]}}
        normalized = _normalize_brief(brief, episode)
        self.assertIn("    *Translation.*\n- 证据锚点：", normalized)
        self.assertIn("  - [原文段落 1] *证据。*", normalized)
        self.assertNotIn("[1:42]", normalized)

    def test_separates_glued_evidence_heading(self) -> None:
        brief = "#### 情报 1：主题\n- 关键金句 / 结论：\n  - 原句。- 证据锚点：\n  - [1:42] 证据。"
        normalized = _normalize_brief(brief, {"episode_title": "原题"})
        self.assertIn("原句。\n- 证据锚点：", normalized)

    def test_reuses_existing_anchor_translation_for_chinese_quote(self) -> None:
        brief = (
            "#### 情报 1：主题\n- 关键金句 / 结论：\n  - 有意义的原句。\n"
            "- 证据锚点：\n  - [1:42] 有意义的原句。\n    *A meaningful original sentence.*"
        )
        normalized = _normalize_brief(brief, {"episode_title": "原题"})
        self.assertIn("  - 有意义的原句。\n    *A meaningful original sentence.*\n- 证据锚点：", normalized)

    def test_pairs_italic_source_and_bulleted_translation(self) -> None:
        brief = (
            "#### 情报 1：主题\n- 关键金句 / 结论：\n"
            "  - *A meaningful original sentence.*\n  - *有意义的原句。*\n"
            "- 证据锚点：\n  - [1:42] A meaningful original sentence.\n    *有意义的原句。*"
        )
        normalized = _normalize_brief(brief, {"episode_title": "原题"})
        self.assertIn("  - A meaningful original sentence.\n    *有意义的原句。*\n- 证据锚点：", normalized)

    def test_pairs_unindented_quote_lines(self) -> None:
        brief = (
            "#### 情报 1：主题\n- 关键金句 / 结论：\n"
            "- *A meaningful original sentence.*\n- *有意义的原句。*\n"
            "- 证据锚点：\n  - [1:42] A meaningful original sentence.\n    *有意义的原句。*"
        )
        normalized = _normalize_brief(brief, {"episode_title": "原题"})
        self.assertIn("  - A meaningful original sentence.\n    *有意义的原句。*\n- 证据锚点：", normalized)

    def test_only_retains_existing_translated_quote_from_untimed_source(self) -> None:
        brief = (
            "#### 情报 1：主题\n- 关键金句 / 结论：\n"
            "  - A meaningful original sentence.\n  - An untranslated other sentence.\n"
            "- 证据锚点：\n  - *A meaningful original sentence.*\n    *有意义的原句。*"
        )
        normalized = _normalize_brief(brief, {"episode_title": "原题"})
        self.assertIn("  - A meaningful original sentence.\n    *有意义的原句。*", normalized)
        self.assertNotIn("An untranslated other sentence.", normalized)

    def test_restores_split_publisher_metadata(self) -> None:
        brief = "#### 情报 1：主题\n- 来源与\n\n发布者：Spotify | Show | 如 transcript 中无法确认，写占位文字"
        normalized = _normalize_brief(brief, {"episode_title": "原题", "podcast_title": "Verified Show"})
        self.assertIn("- 来源与发布者：Spotify | Verified Show", normalized)
        self.assertNotIn("如 transcript", normalized)


if __name__ == "__main__":
    unittest.main()
