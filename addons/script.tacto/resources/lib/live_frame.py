"""Expose Kodi's BGRA decoder capture as a small, short-lived skin texture."""
import math
from pathlib import Path
import struct
import tempfile
import zlib


def png_chunk(name, data):
    return (struct.pack(">I", len(data)) + name + data
            + struct.pack(">I", zlib.crc32(name + data)))


def frame_png(width, height, bgra):
    # PNG truecolour deliberately ignores decoder alpha (some renderers return zero).
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    stride = width * 3
    rows = b"".join(b"\0" + rgb[i:i + stride] for i in range(0, len(rgb), stride))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(rows, level=1)) + png_chunk(b"IEND", b""))


class LiveFrame:
    def __init__(self, capture, directory):
        # Preserve display aspect for non-square pixels, portrait and scope titles.
        ratio = capture.getAspectRatio()
        if not math.isfinite(ratio) or ratio <= 0:
            ratio = 16 / 9
        self.width = max(1, min(256, round(144 * ratio)))
        self.height = max(1, min(144, round(self.width / ratio)))
        capture.capture(self.width, self.height)
        self.capture = capture
        self.temp = tempfile.TemporaryDirectory(prefix="tacto-seek-", dir=directory)
        self.previous = None
        self.serial = 0

    def frame(self):
        # Kodi continuously captures until this RenderCapture object is released.
        # A short wait keeps mouse and touch processing responsive while a seek lands.
        pixels = self.capture.getImage(5)
        if len(pixels) != self.width * self.height * 4:
            return None
        if pixels == self.previous:
            return None
        self.previous = bytes(pixels)
        self.serial += 1
        root = Path(self.temp.name)
        target = root / f"{self.serial}.png"
        target.write_bytes(frame_png(self.width, self.height, self.previous))
        # Use a fresh filename to invalidate the GUI texture, retaining two prior
        # frames while Kodi's loader completes. The directory is private per drag.
        if self.serial > 3:
            (root / f"{self.serial - 3}.png").unlink()
        return str(target)

    def close(self):
        self.capture = None
        self.temp.cleanup()
