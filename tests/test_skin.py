"""Check the native Kodi windows that remain available outside the Python dialog."""
import unittest
from pathlib import Path
from xml.etree import ElementTree


PROJECT = Path(__file__).resolve().parents[1]
WINDOWS = PROJECT / "addons/skin.tacto/xml"


def parse_window(name):
    return ElementTree.parse(WINDOWS / (name + ".xml")).getroot()


class SkinTest(unittest.TestCase):
    def test_startup_and_home_offer_only_the_guarded_library(self):
        self.assertEqual("ReplaceWindow(Home)", parse_window("Startup").findtext("onload"))
        home = parse_window("Home")
        self.assertEqual("RunScript(script.tacto)", home.findtext("onload"))
        self.assertEqual("!System.HasActiveModalDialog", home.find("onload").get("condition"))
        actions = [element.get("value") for element in home.findall(".//param[@name='action']")]
        self.assertEqual(["RunScript(script.tacto)"], actions)
        self.assertFalse(home.findall(".//onclick"))

    def test_settings_are_hidden_until_the_browser_verified_an_unlocked_profile(self):
        includes = parse_window("Includes")
        check = includes.findtext("expression[@name='TactoAdmin']")
        self.assertIn("String.IsEqual(Window(Home).Property(tacto.unlocked),true)", check)
        self.assertIn("!String.IsEqual(Window(Home).Property(Tacto.Guarded),true)", check)
        for name in ("Settings", "SettingsCategory"):
            window = parse_window(name)
            gated = window.find("controls/control[visible='$EXP[TactoAdmin]']")
            self.assertIsNotNone(gated, name)
            window.find("controls").remove(gated)
            # Leaving a directly requested settings window is always allowed.
            other = window.findall(".//param[@name='action']")
            self.assertTrue(all(p.get("value") in {"Back", "ReplaceWindow(Home)"} for p in other))
            self.assertFalse(window.findall(".//control[@type='grouplist']"))

    def test_both_seek_bars_expose_a_single_large_seek_target_only_for_seekable_media(self):
        xml = PROJECT / "addons/script.tacto/resources/skins/Default/720p/TactoBrowser.xml"
        for window in (ElementTree.parse(xml).getroot(), parse_window("VideoOSD")):
            sliders = window.findall(".//control[@type='slider']")
            self.assertEqual(1, len(sliders))
            slider = sliders[0]
            self.assertEqual("seek", slider.findtext("action"))
            self.assertEqual("Player.SeekEnabled", slider.findtext("visible"))
            self.assertGreaterEqual(int(slider.findtext("height")), 48)
            self.assertGreaterEqual(int(slider.findtext("width")), 512)

    def test_confirmation_dialog_supplies_kodi_core_control_ids(self):
        # Kodi reuses DialogConfirm.xml when enabling a skin and for OK/progress.
        dialog = parse_window("DialogConfirm")
        labels = {c.get("id") for c in dialog.iter("control") if c.get("id")}
        self.assertTrue({"1", "9", "20"} <= labels)
        supplied_ids = {p.get("value") for p in dialog.findall(".//param[@name='id']")}
        self.assertEqual({"10", "11", "12"}, supplied_ids)
