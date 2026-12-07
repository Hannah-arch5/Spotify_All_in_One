#!/usr/bin/env python3
"""Locally transcribe exact RSS audio for selected manifest episodes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
TMP = Path("/private/tmp")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--indices", type=int, nargs="+", required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    for index in args.indices:
        episode = manifest["new_episodes"][index - 1]
        audio_url = str(episode.get("audio_url") or "")
        if not audio_url.startswith("https://"):
            raise SystemExit(f"Episode {index}: missing HTTPS RSS audio URL")
        guid = str(episode.get("guid") or "")
        existing = list((ROOT / "data/transcripts/spotify_en").glob(f"*rss-audio-rss_{guid}.json"))
        if existing:
            if len(existing) != 1:
                raise SystemExit(f"Episode {index}: duplicate archived originals")
            archived = json.loads(existing[0].read_text(encoding="utf-8"))
            if (archived.get("sourceEpisodeId") != f"rss:{guid}"
                    or archived.get("transcriptUrl") != audio_url
                    or not archived.get("segments")):
                raise SystemExit(f"Episode {index}: archived original failed identity check")
            print(f"episode={index} already archived", flush=True)
            continue
        audio = TMP / f"spotify-{manifest['run_id']}-{index}.mp3"
        partial = audio.with_suffix(".mp3.part")
        raw = TMP / f"spotify-{manifest['run_id']}-{index}-whisper.json"
        print(f"episode={index} title={episode['episode_title']}", flush=True)
        if not audio.exists():
            request = Request(audio_url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=180) as source, partial.open("wb") as target:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)
            if partial.stat().st_size < 100_000:
                raise SystemExit(f"Episode {index}: audio download is too small")
            partial.replace(audio)
        if audio.stat().st_size < 100_000:
            raise SystemExit(f"Episode {index}: audio download is too small")
        if not raw.exists():
            code = (
                "import json,mlx_whisper,sys; "
                "data=mlx_whisper.transcribe(sys.argv[1], "
                "path_or_hf_repo='mlx-community/whisper-small-mlx-8bit'); "
                "json.dump(data,open(sys.argv[2],'w'),ensure_ascii=False); "
                "print(data.get('language'),len(data.get('segments',[])))"
            )
            subprocess.run(
                ["uv", "run", "--with", "mlx-whisper", "--python", "3.14", "python", "-c", code, str(audio), str(raw)],
                check=True,
                cwd=ROOT,
            )
        subprocess.run(
            [sys.executable, "scripts/import_official_audio_whisper_transcript.py", "--manifest", str(args.manifest),
             "--index", str(index), "--whisper-json", str(raw), "--source-url", audio_url],
            check=True,
            cwd=ROOT,
        )
        audio.unlink()
        raw.unlink()
        print(f"episode={index} imported", flush=True)


if __name__ == "__main__":
    main()
