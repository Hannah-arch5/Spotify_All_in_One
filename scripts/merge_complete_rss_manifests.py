#!/usr/bin/env python3
"""Combine partial RSS manifests only when every enabled feed was fetched successfully."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def merge(paths: list[Path]) -> dict:
    manifests = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    first = manifests[0]
    for manifest in manifests[1:]:
        if (manifest["since"], manifest["until"]) != (first["since"], first["until"]):
            raise ValueError("Manifest windows differ")
        if manifest.get("marked_seen") or first.get("marked_seen"):
            raise ValueError("Cannot merge manifests that mark episodes seen")

    titles = [podcast["title"] for podcast in first["podcasts"]]
    if len(titles) != len(set(titles)):
        raise ValueError("Podcast titles are not unique")
    for manifest in manifests[1:]:
        if [podcast["title"] for podcast in manifest["podcasts"]] != titles:
            raise ValueError("Configured podcast lists differ")

    chosen = {}
    episodes = []
    for title in titles:
        candidates = [
            (path, manifest, next(p for p in manifest["podcasts"] if p["title"] == title))
            for path, manifest in zip(paths, manifests)
        ]
        successful = [item for item in candidates if item[2]["status"] in {"ok", "excluded"}]
        if not successful:
            raise ValueError(f"No successful RSS fetch for {title}")
        if len({item[2]["status"] for item in successful}) != 1:
            raise ValueError(f"Inconsistent status for {title}")
        path, manifest, podcast = successful[-1]
        chosen[title] = (str(path), podcast)
        if podcast["status"] == "excluded":
            continue
        selected = [episode for episode in manifest["new_episodes"] if episode["podcast_title"] == title]
        if len(selected) != podcast["new_count"]:
            raise ValueError(f"Episode count disagrees with feed status for {title}")
        selected_ids = {episode["guid"] for episode in selected}
        for _, older, old_podcast in successful[:-1]:
            old_ids = {
                episode["guid"] for episode in older["new_episodes"]
                if episode["podcast_title"] == title
            }
            if not old_ids.issubset(selected_ids):
                raise ValueError(f"Later successful fetch omitted an earlier episode for {title}")
        episodes.extend(selected)

    if len({episode["guid"] for episode in episodes}) != len(episodes):
        raise ValueError("Duplicate episode GUIDs across feeds")
    episodes.sort(key=lambda episode: episode["published_at"], reverse=True)
    merged = dict(first)
    merged["run_id"] = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
    merged["created_at"] = datetime.now().astimezone().isoformat()
    merged["podcasts"] = [chosen[title][1] for title in titles]
    merged["new_episodes"] = episodes
    merged["merged_from"] = [str(path) for path in paths]
    merged["feed_sources"] = {title: chosen[title][0] for title in titles}
    merged["summary"] = dict(first["summary"])
    merged["summary"]["feed_failures"] = 0
    merged["summary"]["new_episode_count"] = len(episodes)
    return merged


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifests", nargs="+", type=Path)
    args = parser.parse_args()
    if len(args.manifests) < 2:
        parser.error("At least two partial manifests are required")
    merged = merge(args.manifests)
    target = ROOT / "data" / "runs" / f"{merged['run_id']}-manifest.json"
    target.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
