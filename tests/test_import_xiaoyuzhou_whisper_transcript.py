import unittest

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from import_xiaoyuzhou_whisper_transcript import normalize_segments, parse_duration, xiaoyuzhou_id


class XiaoyuzhouWhisperImportTests(unittest.TestCase):
    def test_identity_and_duration_parsing(self):
        self.assertEqual(
            xiaoyuzhou_id("https://www.xiaoyuzhoufm.com/episode/6af5debf14d01a26f8a900ac?utm_source=rss"),
            "6af5debf14d01a26f8a900ac",
        )
        self.assertEqual(parse_duration("06:27:27"), 23247.0)

    def test_rejects_partial_transcript(self):
        payload = {"segments": [{"start": index, "end": index + 1, "text": "完整内容" * 10} for index in range(20)]}
        with self.assertRaisesRegex(ValueError, "below 95%"):
            normalize_segments(payload, 1000)

    def test_clamps_subsecond_whisper_timestamp_jitter_only(self):
        payload = {"segments": [
            {"start": index * 2.0, "end": index * 2.0 + 1.0, "text": "complete source words " * 3}
            for index in range(20)
        ]}
        payload["segments"][10]["end"] = payload["segments"][10]["start"] - 0.12
        payload["segments"][11]["start"] = payload["segments"][10]["start"] - 0.12
        segments = normalize_segments(payload, 40)
        self.assertEqual(segments[10]["end"], segments[10]["start"])
        self.assertEqual(segments[11]["start"], segments[10]["start"])
        self.assertEqual(segments[11]["text"], payload["segments"][11]["text"].strip())
        payload["segments"][11]["start"] = payload["segments"][10]["start"] - 1
        with self.assertRaisesRegex(ValueError, "not monotonic"):
            normalize_segments(payload, 40)

    def test_explicit_tail_trim_preserves_duration_gate(self):
        payload = {"segments": [
            {"start": index * 49, "end": (index + 1) * 49, "text": "完整内容" * 10}
            for index in range(20)
        ] + [{"start": 995, "end": 1000, "text": "重复幻听"}]}
        segments = normalize_segments(payload, 1000, 980)
        self.assertEqual(len(segments), 20)
        self.assertEqual(segments[-1]["end"], 980)
        with self.assertRaisesRegex(ValueError, "cannot split"):
            normalize_segments(payload, 1000, 975)
        with self.assertRaisesRegex(ValueError, "within the episode duration"):
            normalize_segments(payload, 1000, 1001)


if __name__ == "__main__":
    unittest.main()
