import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from render_delivery_reports import report_body_lines


class ReportBodyLabelTests(unittest.TestCase):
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
