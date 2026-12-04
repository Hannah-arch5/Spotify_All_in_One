import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from generate_chunked_gemini_report import _normalize_brief_layout, _reflow_prose_paragraphs, _section, _standalone_field


class GeminiBriefLayoutTests(unittest.TestCase):
    def test_recovers_missing_bullets_without_changing_prose(self) -> None:
        brief = "核心内容摘要：社会\n\n群体。\n情报价值点：有价值。\n- 关键金句 / 结论：\n"
        normalized = _normalize_brief_layout(brief)
        self.assertIn("- 核心内容摘要：社会群体。", normalized)
        self.assertEqual(_section(normalized, "核心内容摘要", "情报价值点"), "社会群体。")
        self.assertEqual(_section(normalized, "情报价值点", "关键金句 / 结论"), "有价值。")

    def test_targeted_field_accepts_optional_bullet(self) -> None:
        self.assertEqual(_standalone_field("情报价值点：两段内容。", "情报价值点"), "两段内容。")

    def test_targeted_field_preserves_colon_led_prose(self) -> None:
        response = "- 情报价值点：对于企业：先核对真实证据。\n\n例如：再比较实际约束。\n- 核心内容摘要：其他字段。"
        self.assertEqual(
            _standalone_field(response, "情报价值点"),
            "对于企业：先核对真实证据。\n\n例如：再比较实际约束。",
        )

    def test_reflows_long_single_paragraph_without_rewriting_sentences(self) -> None:
        summary = "".join(f"第{i}个论点解释了该节目中的因果关系和具体限制。" * 5 for i in range(1, 9))
        value = "".join("这项判断适用于有明确边界的组织决策，并需要核对原始证据。" for _ in range(12))
        brief = f"- 核心内容摘要：{summary}\n- 情报价值点：{value}\n- 关键金句 / 结论：\n"
        formatted = _reflow_prose_paragraphs(brief)
        self.assertEqual(_section(formatted, "核心内容摘要", "情报价值点").replace("\n", ""), summary)
        self.assertEqual(_section(formatted, "情报价值点", "关键金句 / 结论").replace("\n", ""), value)
        self.assertEqual(len(_section(formatted, "核心内容摘要", "情报价值点").split("\n\n")), 4)
        self.assertEqual(len(_section(formatted, "情报价值点", "关键金句 / 结论").split("\n\n")), 2)


if __name__ == "__main__":
    unittest.main()
