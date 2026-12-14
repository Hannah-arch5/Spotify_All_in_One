import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from import_official_audio_whisper_transcript import verified_source_id


class OfficialAudioIdentityTests(unittest.TestCase):
    def test_accepts_exact_manifest_audio(self) -> None:
        url = "https://aphid.fireside.fm/d/episode.mp3"
        episode = {"audio_url": url, "guid": "9bea3e0f-8ae1-4832-a35a-cf4fd14608e1"}
        self.assertEqual(verified_source_id(episode, url), "rss:9bea3e0f-8ae1-4832-a35a-cf4fd14608e1")

    def test_rejects_other_audio(self) -> None:
        episode = {"audio_url": "https://aphid.fireside.fm/a.mp3", "guid": "9bea3e0f-8ae1-4832-a35a-cf4fd14608e1"}
        with self.assertRaisesRegex(ValueError, "does not match"):
            verified_source_id(episode, "https://aphid.fireside.fm/b.mp3")

    def test_accepts_exact_megaphone_audio(self) -> None:
        url = "https://traffic.megaphone.fm/GLT5209042220.mp3"
        episode = {"audio_url": url, "guid": "603b6366-ed0f-11f1-9e67-e7751a0c5a42"}
        self.assertEqual(verified_source_id(episode, url), "rss:603b6366-ed0f-11f1-9e67-e7751a0c5a42")

    def test_accepts_exact_podtrac_audio(self) -> None:
        url = "https://dts.podtrac.com/redirect.mp3/traffic.libsyn.com/secure/show/episode.mp3"
        episode = {"audio_url": url, "guid": "603b6366-ed0f-11f1-9e67-e7751a0c5a42"}
        self.assertEqual(verified_source_id(episode, url), "rss:603b6366-ed0f-11f1-9e67-e7751a0c5a42")

    def test_accepts_matching_latent_space_youtube_audio(self) -> None:
        url = "https://podcast.latent.space/audio/c6005rsvdAg.m4a"
        episode = {"audio_url": url, "guid": "youtube:c6005rsvdAg", "episode_url": "https://www.youtube.com/watch?v=c6005rsvdAg"}
        self.assertEqual(verified_source_id(episode, url), "rss:youtube:c6005rsvdAg")

    def test_rejects_mismatched_latent_space_youtube_audio(self) -> None:
        url = "https://podcast.latent.space/audio/other123456.m4a"
        episode = {"audio_url": url, "guid": "youtube:c6005rsvdAg", "episode_url": "https://www.youtube.com/watch?v=c6005rsvdAg"}
        with self.assertRaisesRegex(ValueError, "does not match"):
            verified_source_id(episode, url)


if __name__ == "__main__":
    unittest.main()
