import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_gemini_report import check


class IntegratedReportGatesTests(unittest.TestCase):
    def _findings(self, integrated: str) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            report = root / "report.md"
            manifest.write_text(json.dumps({"episodes": []}), encoding="utf-8")
            report.write_text(
                "# 具体总结 (A concrete summary)\n"
                "## 第一部分：摘要\n正文\n"
                "## 第二部分：情报详情\n"
                "## 第三部分：跨节目专题分析\n正文\n"
                + integrated,
                encoding="utf-8",
            )
            return [finding["message"] for finding in check(report, manifest)["findings"]]

    def test_rejects_integrated_markdown_subheading(self) -> None:
        findings = self._findings(
            "## 第四部分：第二层思维\n### 内部标题\n正文\n"
            "## 第五部分：结论与战略意义\n正文\n"
        )
        self.assertTrue(any("内部小标题" in finding for finding in findings))

    def test_rejects_unsupported_fixed_prescription(self) -> None:
        findings = self._findings(
            "## 第四部分：第二层思维\n正文\n"
            "## 第五部分：结论与战略意义\n必须预留不低于百分之十五的算力，超过六个月就退出。\n"
        )
        self.assertTrue(any("固定百分比或期限" in finding for finding in findings))


if __name__ == "__main__":
    unittest.main()
