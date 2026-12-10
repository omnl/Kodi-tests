"""Read WebVTT seek thumbnails adjacent to a library-verified video file."""
from bisect import bisect_right
import math
import os
import re
import threading


INDEX_LIMIT = 2 * 1024 * 1024
MAX_CUES = 20_000
STAMP = re.compile(r"(?:(\d{2,}):)?([0-5]\d):([0-5]\d)\.(\d{3})")
# Only a sibling JPEG may be referenced. No remote URL or traversal in cue text.
FRAME = re.compile(r"[a-zA-Z0-9_-]{1,100}\.jpe?g", re.IGNORECASE)


def milliseconds(stamp):
    match = STAMP.fullmatch(stamp)
    if not match:
        raise ValueError("Ungültiger WebVTT-Zeitstempel")
    hours, minutes, seconds, ms = match.groups()
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(ms)


def parse_index(data, filenames):
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n[ \t]*\n", text.strip())
    if not blocks or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", blocks[0].split("\n")[0]):
        raise ValueError("WebVTT-Kopf fehlt")
    if len(blocks) > MAX_CUES + 1:
        raise ValueError("Vorschau enthält zu viele Einträge")
    starts, cues = [], []
    for block in blocks[1:]:
        lines = block.strip().splitlines()
        if not lines or lines[0].split(maxsplit=1)[0] == "NOTE":
            continue
        if "-->" not in lines[0]:
            lines = lines[1:]  # optional WebVTT cue identifier
        if len(lines) != 2 or not FRAME.fullmatch(lines[1]):
            continue
        bounds = lines[0].split("-->")
        if len(bounds) != 2:
            continue
        start, end = (milliseconds(value.strip()) for value in bounds)
        if start >= end or (cues and start < cues[-1][0]):
            raise ValueError("Ungültiger WebVTT-Zeitraum")
        if lines[1] in filenames:
            starts.append(start)
            cues.append((end, lines[1]))
    return tuple(starts), tuple(cues)


class MediaPreview:
    """frame(seconds) does no Kodi, filesystem or network I/O during dragging."""

    def __init__(self, media_path):
        self._track = ((), ())
        self._directory = ""
        if not isinstance(media_path, str) or not media_path or media_path.endswith(("/", "\\")):
            return
        scheme = re.match(r"^([a-z][a-z0-9+.-]*)://", media_path, flags=re.I)
        if scheme:
            if scheme[1].lower() not in ("smb", "nfs", "special", "file") or any(c in media_path for c in "?|#"):
                return
            self._directory = media_path + ".tacto-frames/"
            # Network-share lookups can block. Publish a complete immutable index
            # only after VFS has returned. Playback and scrubbing stay responsive.
            threading.Thread(target=self._load_vfs, daemon=True, name="TactoSeekIndex").start()
        elif os.path.isabs(media_path):
            self._directory = media_path + ".tacto-frames" + os.sep
            try:
                with open(self._directory + "index.vtt", "rb") as handle:
                    data = handle.read(INDEX_LIMIT + 1)
                if len(data) <= INDEX_LIMIT:
                    self._track = parse_index(data, set(os.listdir(self._directory)))
            except (OSError, ValueError):
                pass

    def _load_vfs(self):
        import xbmcvfs
        try:
            handle = xbmcvfs.File(self._directory + "index.vtt")
            try:
                data = bytes(handle.readBytes(INDEX_LIMIT + 1))
            finally:
                handle.close()
            if 0 < len(data) <= INDEX_LIMIT:
                _, files = xbmcvfs.listdir(self._directory)
                self._track = parse_index(data, set(files))
        except (OSError, RuntimeError, ValueError, TypeError):
            pass

    def frame(self, seconds):
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
            return ""
        position = round(seconds * 1000)
        starts, cues = self._track
        index = bisect_right(starts, position) - 1
        if index < 0:
            return ""
        end, name = cues[index]
        if position < end or (index == len(cues) - 1 and position == end):
            return self._directory + name
        return ""
