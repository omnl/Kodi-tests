"""Regression checks for the Kodi controls that dispatch events before Python."""
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
WINDOW = ROOT / 'addons/script.tacto/resources/skins/Default/720p/TactoPlayer.xml'


def rect(control):
    return tuple(int(control.findtext(key)) for key in ('left', 'top', 'width', 'height'))


class PlayerTouchSurface(unittest.TestCase):
    def setUp(self):
        self.window = ET.parse(WINDOW).getroot()

    def test_touch_dialog_leaves_playback_to_the_native_fullscreen_window(self):
        self.assertIsNone(self.window.find(".//control[@type='videowindow']"))
        panel = self.window.find('controls/control')
        self.assertEqual('40', panel.find('control').get('id'))
        self.assertEqual((0, 0, 1280, 720), rect(panel.find('control')))
        self.assertEqual('tacto-clear.png', panel.findtext('control/texturenofocus'))

    def test_scrub_preview_bounds_decoded_and_indexed_frames_above_the_timecode(self):
        bubble = self.window.find(".//control[@id='49']")
        self.assertIn('Tacto.Scrubbing', bubble.findtext('visible'))
        frames = bubble.find("control[@type='group']")
        self.assertIn('!String.IsEmpty(Window(Home).Property(Tacto.PreviewImage))', frames.findtext('visible'))
        image = next(c for c in frames.iter('control') if 'Tacto.PreviewImage' in c.findtext('texture', ''))
        x, y, width, height = rect(image)
        self.assertEqual((10, 9, 256, 144), (x, y, width, height))
        self.assertEqual('keep', image.findtext('aspectratio'))
        self.assertEqual(rect(image), rect(frames.find("control[@id='54']")))
        timestamp = next(c for c in bubble.iter('control') if 'Tacto.PreviewTime' in c.findtext('label', ''))
        self.assertGreaterEqual(int(timestamp.findtext('top')), y + height)
        self.assertLessEqual(int(timestamp.findtext('top')) + int(timestamp.findtext('height')), int(bubble.findtext('height')))

    def test_double_tap_surfaces_do_not_overlap_the_visible_transport(self):
        player = next(g for g in self.window.iter("control")
                      if g.find("control[@id='40']") is not None)
        children = player.findall("control")
        left = player.find("control[@id='46']")
        right = player.find("control[@id='47']")
        transport = next(c for c in children if c.find("control[@id='43']") is not None)
        self.assertLess(children.index(left), children.index(transport))
        self.assertLess(children.index(right), children.index(transport))
        left_x, _, left_width, _ = rect(left)
        right_x, _, right_width, _ = rect(right)
        self.assertEqual(0, left_x)
        self.assertEqual(1280, right_x + right_width)
        self.assertLess(left_x + left_width, right_x)
