#!/usr/bin/env python3
"""Generate seek thumbnails next to local videos for Tacto's Kodi touch player."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile


def timestamp(ms):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def generate(media_path, interval=5):
    source = Path(media_path).absolute()
    if not source.is_file():
        raise ValueError(f"Keine Videodatei: {source}")
    if not 1 <= interval <= 3600:
        raise ValueError("Intervall muss zwischen 1 und 3600 Sekunden liegen.")
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "json", str(source)], capture_output=True, check=True, text=True)
    duration_ms = math.ceil(float(json.loads(probe.stdout)["format"]["duration"]) * 1000)
    if not 0 < duration_ms <= 20_000 * interval * 1000:
        raise ValueError("Videolänge unbekannt oder zu viele Einzelbilder. Grösseres Intervall wählen.")
    directory = Path(str(source) + ".tacto-frames")
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as temp_name:
        temp = Path(temp_name)
        image = temp / "frame.jpg"
        lines = ["WEBVTT", ""]
        for start in range(0, duration_ms, interval * 1000):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start / 1000),
                            "-i", str(source), "-map", "0:V:0", "-frames:v", "1",
                            "-vf", "scale=w='min(iw,384)':h=-2", "-q:v", "3", "-threads", "1",
                            "-y", str(image)], check=True)
            # Some containers have an audio tail after their final video sample.
            if not image.exists():
                break
            digest = hashlib.sha256(image.read_bytes()).hexdigest()[:24]
            name = f"frame-{digest}.jpg"
            if (directory / name).exists():
                image.unlink()
            else:
                os.replace(image, directory / name)
            end = min(start + interval * 1000, duration_ms)
            lines.extend([f"{timestamp(start)} --> {timestamp(end)}", name, ""])
        if len(lines) == 2:
            raise ValueError(f"Keine Videobilder in {source}")
        # Existing readers may still hold the previous index. Its content-addressed
        # images remain available while the replacement becomes visible atomically.
        (temp / "index.vtt").write_text("\n".join(lines), encoding="utf-8")
        os.replace(temp / "index.vtt", directory / "index.vtt")
    return directory / "index.vtt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", nargs="+", type=Path, help="Eine oder mehrere lokale Videodateien")
    parser.add_argument("--interval", type=int, default=5, help="Abstand der Einzelbilder in Sekunden (Standard 5)")
    args = parser.parse_args()
    try:
        for source in args.video:
            print(generate(source, args.interval))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Vorschau konnte nicht erstellt werden: {exc}\n")


if __name__ == "__main__":
    main()
