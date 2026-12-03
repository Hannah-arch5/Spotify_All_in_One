import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from import_lex_official_transcript import parse_transcript


class LexTranscriptParserTests(unittest.TestCase):
    def test_parses_speaker_timestamp_and_text(self) -> None:
        html = '''
        <div class="ts-segment"><span class="ts-name">Lex Fridman</span>
        <span class="ts-timestamp"><a href="#">(00:02:42)</a></span>
        <span class="ts-text">A claim &amp; its context.</span></div>
        <div class="ts-segment"><span class="ts-name">Daniel Kokotajlo</span>
        <span class="ts-timestamp">(1:08:03)</span>
        <span class="ts-text">A second statement.</span></div>
        '''
        segments = parse_transcript(html)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]["start"], 162)
        self.assertEqual(segments[0]["text"], "A claim & its context.")
        self.assertEqual(segments[1]["start"], 4083)
        self.assertEqual(segments[1]["speaker"], "Daniel Kokotajlo")


if __name__ == "__main__":
    unittest.main()
