import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from generate_chunked_gemini_report import _minute_retry_delay, _normalize_brief_layout, _reflow_prose_paragraphs, _section, _standalone_field
from assemble_gemini_report_from_briefs import _normalize_brief


class GeminiBriefLayoutTests(unittest.TestCase):
    def test_italic_source_quote_is_restored_to_upright(self) -> None:
        brief = (
            "#### 情报 4：标题\n"
            "- 关键金句 / 结论：\n"
            "  *This is a meaningful original quote.*\n"
            "  *这是一句有意义的原文。*\n"
            "- 证据锚点：\n"
            "  - [1:00] This is a meaningful original quote.\n"
        )
        normalized = _normalize_brief(brief, {"index": 4, "episode_title": "Source title", "podcast_title": "Show"})
        self.assertIn("  - This is a meaningful original quote.\n    *这是一句有意义的原文。*", normalized)

    def test_only_short_per_minute_quota_retries(self) -> None:
        minute = {"error": {"details": [
            {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
            {"retryDelay": "17s"},
        ]}}
        self.assertEqual(_minute_retry_delay(json.dumps(minute)), 19.0)
        daily = {"error": {"details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}
        self.assertIsNone(_minute_retry_delay(json.dumps(daily)))

    def test_recovers_missing_bullets_without_changing_prose(self) -> None:
        brief = "核心内容摘要：社会\n\n群体。\n情报价值点：有价值。\n- 关键金句 / 结论：\n"
        normalized = _normalize_brief_layout(brief)
        self.assertIn("- 核心内容摘要：社会群体。", normalized)
        self.assertEqual(_section(normalized, "核心内容摘要", "情报价值点"), "社会群体。")
        self.assertEqual(_section(normalized, "情报价值点", "关键金句 / 结论"), "有价值。")

    def test_flattens_indented_field_labels(self) -> None:
        brief = "- 核心内容摘要：摘要。\n  - 情报价值点：价值。\n  - 关键金句 / 结论：\n"
        normalized = _normalize_brief_layout(brief)
        self.assertEqual(_section(normalized, "情报价值点", "关键金句 / 结论"), "价值。")

    def test_recovers_abbreviated_key_quote_label(self) -> None:
        brief = "- 情报价值点：价值。\n- 关键金/结论：\n  - Source quote.\n"
        normalized = _normalize_brief_layout(brief)
        self.assertEqual(_section(normalized, "情报价值点", "关键金句 / 结论"), "价值。")
        self.assertIn("- 关键金句 / 结论：", normalized)

    def test_targeted_field_accepts_optional_bullet(self) -> None:
        self.assertEqual(_standalone_field("情报价值点：两段内容。", "情报价值点"), "两段内容。")
        self.assertEqual(_standalone_field("- **情报价值点：** 两段内容。", "情报价值点"), "两段内容。")
        self.assertEqual(_standalone_field("- 情G报价值点：两段内容。", "情报价值点"), "两段内容。")
        self.assertEqual(_standalone_field("- 核心内容\n\n摘要：完整内容。", "核心内容摘要"), "完整内容。")

    def test_targeted_field_preserves_colon_led_prose(self) -> None:
        response = "- 情报价值点：对于企业：先核对真实证据。\n\n例如：再比较实际约束。\n- 核心内容摘要：其他字段。"
        self.assertEqual(
            _standalone_field(response, "情报价值点"),
            "对于企业：先核对真实证据。\n\n例如：再比较实际约束。",
        )

    def test_targeted_field_can_be_absent_without_corrupting_other_fields(self) -> None:
        self.assertEqual(_standalone_field("- 核心内容摘要：已有摘要。", "情报价值点"), "")

    def test_reflows_long_single_paragraph_without_rewriting_sentences(self) -> None:
        summary = "".join(f"第{i}个论点解释了该节目中的因果关系和具体限制。" * 5 for i in range(1, 9))
        value = "".join("这项判断适用于有明确边界的组织决策，并需要核对原始证据。" for _ in range(12))
        brief = f"- 核心内容摘要：{summary}\n- 情报价值点：{value}\n- 关键金句 / 结论：\n"
        formatted = _reflow_prose_paragraphs(brief)
        self.assertEqual(_section(formatted, "核心内容摘要", "情报价值点").replace("\n", ""), summary)
        self.assertEqual(_section(formatted, "情报价值点", "关键金句 / 结论").replace("\n", ""), value)
        self.assertEqual(len(_section(formatted, "核心内容摘要", "情报价值点").split("\n\n")), 4)
        self.assertEqual(len(_section(formatted, "情报价值点", "关键金句 / 结论").split("\n\n")), 2)

    def test_merges_extra_paragraph_without_changing_summary_words(self) -> None:
        parts = ["这段说明节目中的具体机制与限制。" * 12 for _ in range(5)]
        summary = "\n\n".join(parts)
        brief = f"- 核心内容摘要：{summary}\n- 情报价值点：价值。\n- 关键金句 / 结论：\n"
        formatted = _reflow_prose_paragraphs(brief)
        revised = _section(formatted, "核心内容摘要", "情报价值点")
        self.assertEqual(revised.replace("\n", ""), summary.replace("\n", ""))
        self.assertEqual(len(revised.split("\n\n")), 4)

    def test_splits_two_paragraph_summary_without_changing_words(self) -> None:
        parts = ["这个案例说明长期决策必须核对证据边界。" * 22, "另一项机制说明执行结果仍需持续验证。" * 22]
        summary = "\n\n".join(parts)
        brief = f"- 核心内容摘要：{summary}\n- 情报价值点：价值。\n- 关键金句 / 结论：\n"
        formatted = _reflow_prose_paragraphs(brief)
        revised = _section(formatted, "核心内容摘要", "情报价值点")
        self.assertEqual(revised.replace("\n", ""), summary.replace("\n", ""))
        self.assertEqual(len(revised.split("\n\n")), 3)


if __name__ == "__main__":
    unittest.main()
