import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_scheduled_report_service as service


class ScheduledReportReviewGateTests(unittest.TestCase):
    def run_fixture(self, approved_hash=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docx = root / "261211-report.docx"
            pdf = root / "261211-report.pdf"
            docx.write_bytes(b"docx fixture")
            pdf.write_bytes(b"approved PDF fixture")
            args = SimpleNamespace(
                gemini_mode="chunked", model="fixture", sleep_seconds=0,
                timeout=10, pipeline_timeout=60, require_zh_transcripts=False,
                approved_pdf_sha256=approved_hash, skip_zotero=True,
                skip_drive=True, skip_discord=True, skip_mark_seen=True,
            )

            def command_output(command, **_kwargs):
                if "scripts/run_report_pipeline.py" in command:
                    return json.dumps({"status": "done", "new_episode_count": 1,
                                       "gemini_report": str(root / "report.md"),
                                       "manifest": str(root / "manifest.json")})
                if "scripts/render_delivery_reports.py" in command:
                    return f"docx={docx}\npdf={pdf}"
                if "scripts/audit_delivery_report_format.py" in command:
                    return json.dumps({"issues": []})
                raise AssertionError(f"Unexpected command: {command}")

            with patch.object(service, "load_project_env"), patch.object(service, "progress"), \
                    patch.object(service, "run_command", side_effect=command_output), \
                    patch.object(service, "stage_external_files") as staging, \
                    patch.object(service, "archive_to_zotero") as zotero, \
                    patch.object(service, "upload_to_drive") as drive, \
                    patch.object(service, "send_to_discord") as discord, \
                    patch.dict(os.environ, {"SPOTIFY_TRANSCRIPT_BACKUP_ENABLED": "0"}):
                result = service.run_service(args)
            for delivery in (zotero, drive, discord):
                delivery.assert_not_called()
            return result, staging.call_count, service.sha256(pdf)

    def test_scheduled_run_waits_for_review(self):
        result, staging_calls, actual_hash = self.run_fixture()
        self.assertEqual(result["status"], "pending_review")
        self.assertEqual(result["review_gate"]["pdf_sha256"], actual_hash)
        self.assertEqual(staging_calls, 0)

    def test_wrong_pdf_approval_cannot_deliver(self):
        result, staging_calls, _ = self.run_fixture("0" * 64)
        self.assertEqual(result["status"], "blocked_approval_hash_mismatch")
        self.assertEqual(staging_calls, 0)

    def test_matching_pdf_approval_can_continue(self):
        actual_hash = service.hashlib.sha256(b"approved PDF fixture").hexdigest()
        result, staging_calls, _ = self.run_fixture(actual_hash)
        self.assertEqual(result["status"], "done")
        self.assertEqual(staging_calls, 1)


if __name__ == "__main__":
    unittest.main()
