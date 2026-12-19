import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from merge_complete_rss_manifests import merge


class MergeCompleteRSSManifestsTests(unittest.TestCase):
    def test_combines_disjoint_feed_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / f"{index}.json" for index in (1, 2)]
            for index, path in enumerate(paths):
                podcasts = [
                    {"title": title, "status": "ok" if position == index else "feed_error", "new_count": 1}
                    for position, title in enumerate(("A", "B"))
                ]
                episode = {
                    "podcast_title": podcasts[index]["title"],
                    "guid": str(index),
                    "published_at": f"2026-12-1{index + 6}T00:00:00+00:00",
                }
                path.write_text(json.dumps({
                    "since": "2026-12-16T07:00:00+00:00",
                    "until": "2026-12-18T07:00:00+00:00",
                    "marked_seen": False,
                    "podcasts": podcasts,
                    "new_episodes": [episode],
                    "summary": {"feed_failures": 1, "new_episode_count": 1},
                }))
            result = merge(paths)
            self.assertEqual(result["summary"]["feed_failures"], 0)
            self.assertEqual([item["guid"] for item in result["new_episodes"]], ["1", "0"])

    def test_refuses_uncovered_feed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / f"{index}.json" for index in (1, 2)]
            for path in paths:
                path.write_text(json.dumps({
                    "since": "2026-12-16T07:00:00+00:00",
                    "until": "2026-12-18T07:00:00+00:00",
                    "marked_seen": False,
                    "podcasts": [{"title": "A", "status": "feed_error"}],
                    "new_episodes": [],
                    "summary": {"feed_failures": 1},
                }))
            with self.assertRaisesRegex(ValueError, "No successful RSS fetch"):
                merge(paths)


if __name__ == "__main__":
    unittest.main()
