"""Frame identity, cue boundaries, unsupported paths, real FFmpeg frames."""
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "addons" / "script.tacto"), str(ROOT / "tools")]
from generate_previews import generate
from resources.lib.live_frame import LiveFrame
from resources.lib.preview import MediaPreview, parse_index


INDEX = (b"WEBVTT\n\nintro\n00:00:00.000 --> 00:00:02.000\na.jpg\n\n"
         b"00:02.000 --> 00:04.500\nb.jpg\n")


class MediaPreviewTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.video = Path(directory.name) / "Film Ä.mkv"
        self.folder = Path(str(self.video) + ".tacto-frames")
        self.folder.mkdir()
        (self.folder / "a.jpg").touch()
        (self.folder / "b.jpg").touch()
        (self.folder / "index.vtt").write_bytes(INDEX)

    def test_vtt_boundaries_and_absent_tracks(self):
        preview = MediaPreview(str(self.video))
        for position in (0, .5, 1.999):
            self.assertEqual(str(self.folder / "a.jpg"), preview.frame(position))
        for position in (2, 4.499, 4.5):
            self.assertEqual(str(self.folder / "b.jpg"), preview.frame(position))
        for position in (-1, math.inf, math.nan, 4.501, None):
            self.assertEqual("", preview.frame(position))
        (self.folder / "a.jpg").unlink()
        self.assertEqual("", MediaPreview(str(self.video)).frame(1))
        (self.folder / "index.vtt").write_text("bad header")
        self.assertEqual("", MediaPreview(str(self.video)).frame(2))

    def test_index_rejects_traversal_remote_and_sprite_links(self):
        for target in ("../outside.jpg", "/outside.jpg", "https://remote/a.jpg",
                       "%2e%2e/outside.jpg", "foreign.jpg#xywh=0,0,40,40"):
            data = INDEX.replace(b"a.jpg", target.encode())
            starts, cues = parse_index(data, {"b.jpg", target})
            self.assertEqual((2000,), starts)
            self.assertEqual(((4500, "b.jpg"),), cues)

    def test_unsupported_and_credentialled_streams_never_probe_other_urls(self):
        with patch("resources.lib.preview.threading.Thread") as thread:
            for path in ("plugin://example/item", "https://media.example/asset?id=7",
                         "smb://host/share/file.mkv|options", "stack://a , b", "",
                         "content://media/12", None, "relative/path"):
                self.assertEqual("", MediaPreview(path).frame(1))
            thread.assert_not_called()

    def test_smb_uses_sibling_index_only_and_closes_vfs_handle(self):
        vfs = Mock()
        vfs.File.return_value.readBytes.return_value = bytearray(INDEX)
        vfs.listdir.return_value = ([], ["b.jpg", "a.jpg"])
        uri = "smb://files/library/S01E01.mkv"
        with patch.dict(sys.modules, xbmcvfs=vfs), patch("resources.lib.preview.threading.Thread") as thread:
            thread.side_effect = lambda target, **kwargs: Mock(start=target)
            preview = MediaPreview(uri)
        self.assertEqual(uri + ".tacto-frames/b.jpg", preview.frame(2))
        vfs.File.assert_called_once_with(uri + ".tacto-frames/index.vtt")
        vfs.File.return_value.close.assert_called_once_with()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg und FFprobe erforderlich")
    def test_generator_preserves_actual_red_and_blue_source_frames(self):
        # All verification goes through the user's CLI format and Kodi's real reader.
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x48:r=8:d=2",
                        "-f", "lavfi", "-i", "color=c=blue:s=64x48:r=8:d=2",
                        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "mpeg4",
                        "-threads", "1", str(self.video)], check=True)
        generate(self.video, interval=1)
        preview = MediaPreview(str(self.video))

        def rgb_at(seconds):
            path = preview.frame(seconds)
            self.assertTrue(Path(path).is_file(), path)
            result = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "scale=1:1",
                                     "-frames:v", "1", "-pix_fmt", "rgb24", "-threads", "1",
                                     "-f", "rawvideo", "-"], check=True, capture_output=True)
            return tuple(result.stdout)

        red, green, blue = rgb_at(.5)
        self.assertGreater(red, max(green, blue) + 150)
        red, green, blue = rgb_at(3)
        self.assertGreater(blue, max(red, green) + 150)
        self.assertNotEqual(preview.frame(.5), preview.frame(3))

class DecoderFrameTest(unittest.TestCase):
    def test_render_capture_pixels_aspect_duplicate_and_cleanup(self):
        import struct
        import zlib

        capture = Mock()
        capture.getAspectRatio.return_value = 1.0
        with tempfile.TemporaryDirectory() as temp:
            frames = LiveFrame(capture, temp)
            capture.capture.assert_called_once_with(144, 144)
            capture.getImage.return_value = bytearray()
            self.assertIsNone(frames.frame())
            for value in range(5):
                # BGRA with a zero alpha channel, as returned by some hardware.
                capture.getImage.return_value = bytearray((value, 31, 175, 0)) * (144 * 144)
                path = Path(frames.frame())
                png = path.read_bytes()
                self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                start = png.index(b"IDAT")
                length, = struct.unpack(">I", png[start-4:start])
                row = zlib.decompress(png[start+4:start+4+length])
                self.assertEqual(row[:4], bytes((0, 175, 31, value)))
                self.assertIsNone(frames.frame())
            self.assertEqual(len(list(path.parent.glob("*.png"))), 3)
            frames.close()
            self.assertFalse(path.parent.exists())
