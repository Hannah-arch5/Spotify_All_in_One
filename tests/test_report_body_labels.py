import sys
import unittest
from pathlib import Path

from docx import Document


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from render_delivery_reports import add_report_body, report_body_lines


class ReportBodyLabelTests(unittest.TestCase):
    def test_pagebreak_applies_to_next_heading_without_break_paragraph(self):
        doc = Document()
        add_report_body(
            doc,
            "# Title\n## 第一部分：摘要\nBody.\n<!-- pagebreak -->\n## 第二部分：详情\nMore body.\n",
        )
        heading = next(paragraph for paragraph in doc.paragraphs if paragraph.text.startswith("第二部分"))
        self.assertTrue(heading.paragraph_format.page_break_before)
        self.assertNotIn('w:type="page"', doc.element.body.xml)

    def test_summary_and_value_labels_get_separate_lines(self):
        markdown = (
            "# Title\n"
            "- 核心内容摘要：第一段。\n\n第二段。\n"
            "- 情报价值点：价值第一段。\n\n价值第二段。\n"
        )
        lines = list(report_body_lines(markdown))
        self.assertEqual(
            lines,
            [
                "- 核心内容摘要：",
                "第一段。",
                "",
                "第二段。",
                "- 情报价值点：",
                "价值第一段。",
                "",
                "价值第二段。",
            ],
        )


if __name__ == "__main__":
    unittest.main()
