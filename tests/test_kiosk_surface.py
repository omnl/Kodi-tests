"""Regression checks for the Kodi controls that dispatch events before Python."""
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
WINDOW = ROOT / 'addons/script.tacto/resources/skins/Default/720p/TactoBrowser.xml'


def rect(control):
    return tuple(int(control.findtext(key)) for key in ('left', 'top', 'width', 'height'))


class KioskTouchSurface(unittest.TestCase):
    def setUp(self):
        self.window = ET.parse(WINDOW).getroot()

    def test_embedded_video_intercepts_the_native_fullscreen_tap(self):
        # CGUIVideoControl sends GUI_MSG_FULLSCREEN on tap. Kodi hit-tests siblings
        # in reverse paint order. Keep the transparent input surface over all pixels.
        (group,) = [control for control in self.window.iter('control')
                    if control.find("control[@type='videowindow']") is not None]
        controls = group.findall('control')
        video = group.find("control[@type='videowindow']")
        later_buttons = [item for item in controls[controls.index(video) + 1:]
                         if item.get('type') == 'button' and item.find('visible') is None]
        self.assertIn(rect(video), [rect(item) for item in later_buttons])

    def test_native_builtins_cannot_bypass_python_policy_in_browser(self):
        # WindowXML handles native actions before invoking Python. Kiosk authorization
        # must precede navigation even when a control receives focus without a click.
        forbidden = {'onclick', 'onfocus', 'onunfocus', 'onrightclick', 'onlongclick', 'onback'}
        for element in self.window.iter():
            self.assertNotIn(element.tag.lower(), forbidden, element.text)

    def test_every_visible_entry_has_one_full_card_single_tap_target(self):
        cards = [group for group in self.window.iter('control')
                 if 'Tacto.Entry.' in group.findtext('visible', '')]
        self.assertGreater(len(cards), 1)
        for card in cards:
            with self.subTest(visibility=card.findtext('visible')):
                (button,) = card.findall("control[@type='button']")
                self.assertEqual(card.findall('control')[-1], button)
                self.assertEqual(rect(button), rect(card.find("control[@type='image']")))
                self.assertGreaterEqual(int(button.findtext('height')), 48)
                self.assertGreaterEqual(int(button.findtext('width')), 48)
