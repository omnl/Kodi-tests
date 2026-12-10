"""Inspect the installable skin, including its standard Kodi windows and actions."""
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from tools.package import build


PROJECT = Path(__file__).resolve().parents[1]


class SkinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        output = tempfile.TemporaryDirectory()
        cls.addClassCleanup(output.cleanup)
        version = build(PROJECT, Path(output.name))
        cls.archive = ZipFile(Path(output.name) / f"skin.tacto-{version}.zip")
        cls.addClassCleanup(cls.archive.close)

    def window(self, name):
        return ElementTree.fromstring(self.archive.read(f"skin.tacto/xml/{name}.xml"))

    def test_standard_sections_have_native_windows(self):
        for name in ("MyVideoNav", "MyMusicNav", "MyPics", "MyFavourites", "AddonBrowser", "FileBrowser",
                     "MyPVRChannels", "MyPVRGuide", "MyPVRRecordings", "SettingsCategory", "DialogSubtitles"):
            with self.subTest(window=name):
                self.assertEqual("window", self.window(name).tag)
        home = self.window("Home")
        self.assertFalse(any(action.text == "RunScript(script.tacto)" for action in home.findall("onload")))
        routes = [node.text.casefold() for node in home.iter("onclick") if node.text]
        self.assertTrue(any("activatewindow(videos," in route for route in routes))
        self.assertTrue(any("activatewindow(music," in route for route in routes))
        self.assertTrue(any("activatewindow(pictures" in route for route in routes))

    def test_native_info_preserves_metadata_and_art_controls(self):
        info = self.window("DialogVideoInfo")
        fields = ElementTree.tostring(info, encoding="unicode").casefold()
        for native in ("listitem.plot", "listitem.director", "listitem.art(fanart)", "infodialogpostervar"):
            self.assertIn(native, fields)
        self.assertIsNotNone(info.find(".//control[@id='50']"))  # Kodi's cast and crew container
        self.assertTrue(any(entry.filename.lower().endswith("/media/textures.xbt") for entry in self.archive.infolist()))

    def test_skin_configuration_provides_pin_gated_kiosk_enable(self):
        settings = self.window("SkinSettings")
        entry = settings.find(".//control[@id='19200']")
        self.assertIsNotNone(entry)
        self.assertTrue(any("runscript(script.tacto,kiosk-enable)" == (action.text or "").casefold()
                            for action in entry.findall("onclick")))
        home = self.window("Home")
        self.assertFalse(any("runscript(script.tacto,kiosk-enable)" == (el.text or "").casefold()
                             for el in home.iter("onload")))
