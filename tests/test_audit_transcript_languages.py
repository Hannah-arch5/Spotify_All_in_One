import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from audit_transcript_languages import _score


class ChineseTranscriptIdentityTests(unittest.TestCase):
    def test_rejects_unrelated_spotify_id_when_source_id_exists(self) -> None:
        episode = {"episode_title": "JRE MMA Show #190", "podcast_title": "The Joe Rogan Experience",
                   "transcript": {"source_episode_id": "rss:current-guid"}}
        transcript = {"episode_title": "JRE MMA Show #186", "podcast_name": "The Joe Rogan Experience",
                      "spotify_episode_id": "different-episode"}
        self.assertEqual(_score(episode, transcript), 0.0)

    def test_accepts_matching_source_id(self) -> None:
        episode = {"transcript": {"source_episode_id": "rss:current-guid"}}
        transcript = {"source_episode_id": "rss:current-guid"}
        self.assertEqual(_score(episode, transcript), 1.0)

    def test_falls_back_only_when_candidate_has_no_id(self) -> None:
        episode = {"episode_title": "Exact title", "podcast_title": "Exact show",
                   "transcript": {"source_episode_id": "rss:current-guid"}}
        transcript = {"episode_title": "Exact title", "podcast_name": "Exact show"}
        self.assertEqual(_score(episode, transcript), 1.0)


if __name__ == "__main__":
    unittest.main()
