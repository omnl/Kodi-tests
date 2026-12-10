"""UI callback regressions; end-to-end pointer/pixel tests live in qa/acceptance.py."""
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

SCRIPT = Path(__file__).resolve().parents[1] / "addons" / "script.tacto"


class Properties:
    def __init__(self):
        self.values = {}

    def getProperty(self, key):
        return self.values.get(key.lower(), "")

    def setProperty(self, key, value):
        self.values[key.lower()] = value

    def clearProperty(self, key):
        self.values.pop(key.lower(), None)


class FakeWindow(Properties):
    def getControl(self, control_id):
        return Mock()


def load_browser(home):
    modules = {
        "xbmc": types.SimpleNamespace(executeJSONRPC=Mock(), Player=Mock, getCondVisibility=lambda _: False),
        "xbmcgui": types.SimpleNamespace(WindowXMLDialog=FakeWindow, Window=lambda _: home,
                                         getCurrentWindowDialogId=lambda: 13000),
    }
    with patch.dict(sys.modules, modules), patch.object(sys, "path", [str(SCRIPT), *sys.path]):
        return (importlib.import_module("resources.lib.browser"),
                importlib.import_module("resources.lib.navigation").Node)


class TouchTest(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.TemporaryDirectory()
        self.addCleanup(self.store.cleanup)
        self.home = Properties()
        module, node = load_browser(self.home)
        self.kodi = module.xbmc
        self.browser = module.Browser()
        self.browser.configure(self.store.name)
        show = node("show", 8, "Bluey")
        season = node("season", 1, "Staffel 1", show_id=8)
        episode = node("episode", 12, "Folge 1", show_id=8)
        self.browser.library = Mock()
        self.browser.library.children.side_effect = lambda parent, root: {
            "shows": [show], "show": [season], "season": [episode],
            "movies": [node("movie", i + 1, "Film {}".format(i + 1)) for i in range(7)],
        }[parent.kind]
        self.browser.onInit()

    def prop(self, name):
        return self.home.getProperty("Tacto." + name)

    def enter(self, pin):
        for digit in pin:
            self.browser.onClick(301 + "123456789x0".index(digit))
        self.browser.onClick(312)

    def test_direct_cards_without_prior_focus_and_paging(self):
        self.assertEqual(self.prop("Entry.0"), "Filme")
        self.browser.onClick(100)
        self.assertEqual(self.prop("View"), "movies")
        self.browser.onClick(23)
        self.assertEqual(self.prop("Entry.0"), "Film 7")
        self.assertEqual(self.prop("Entry.1"), "")
        self.browser.onClick(105)
        self.browser.library.play.assert_not_called()

    def test_pin_scope_children_and_player_return(self):
        for control in (102, 100, 21):
            self.browser.onClick(control)
        self.assertEqual(self.prop("PinStep"), "new")
        self.enter("1234")
        self.assertEqual(self.prop("PinStep"), "confirm")
        self.enter("1234")
        self.assertEqual(self.prop("Locked"), "true")
        self.assertEqual(self.prop("unlocked"), "")
        self.browser.onClick(20)
        self.assertEqual(self.prop("View"), "show")
        self.browser.onClick(100)
        self.browser.onClick(100)
        self.browser.library.play.assert_called_once()
        self.assertEqual(self.prop("View"), "player")
        self.browser.onClick(41)
        self.assertEqual(self.prop("View"), "season")
        self.browser.onClick(20)
        self.assertEqual(self.prop("Title"), "Bluey")
        self.browser.onClick(21)
        self.enter("9999")
        self.assertEqual(self.prop("View"), "pin")
        self.assertFalse(any("9999" in value for value in self.home.values.values()))
        self.enter("1234")
        self.assertEqual(self.prop("View"), "home")
        self.assertEqual(self.prop("Locked"), "false")

    def test_corrupt_state_blocks_every_control(self):
        (Path(self.store.name) / "kiosk.json").write_text("broken")
        self.browser.onClick(100)
        self.assertEqual(self.prop("View"), "error")
        for control in (21, 20, 100, 25):
            self.browser.onClick(control)
        self.assertFalse(self.browser.open_settings)
        self.assertEqual(self.prop("View"), "error")
        self.assertEqual(self.prop("Locked"), "true")

    def test_local_title_search_clear_no_matches_and_cancel(self):
        self.browser.onClick(100)
        keyboard = Mock()
        keyboard.isConfirmed.return_value = True
        with patch.object(self.kodi, "Keyboard", return_value=keyboard, create=True):
            keyboard.getText.return_value = "  fIlM 7 "
            self.browser.onClick(26)
            self.assertEqual(self.prop("Entry.0"), "Film 7")
            self.assertEqual(self.prop("Entry.1"), "")
            keyboard.isConfirmed.return_value = False
            self.browser.onClick(26)
            self.assertEqual(self.prop("Entry.0"), "Film 7")
            keyboard.isConfirmed.return_value = True
            keyboard.getText.return_value = "absent"
            self.browser.onClick(26)
            self.assertEqual(self.prop("Empty"), "true")
            self.browser.onClick(24)
            self.assertEqual(self.prop("Entry.0"), "Film 1")
            self.assertEqual(self.prop("Filtered"), "false")

    def test_search_context_returns_on_back_and_clears_when_locked(self):
        self.browser.onClick(102)
        keyboard = Mock()
        keyboard.isConfirmed.return_value = True
        keyboard.getText.return_value = "Blue"
        with patch.object(self.kodi, "Keyboard", return_value=keyboard, create=True) as constructor:
            self.browser.onClick(26)
            self.browser.onClick(100)
            self.assertEqual(self.prop("Filtered"), "false")
            self.browser.onClick(20)
            self.assertEqual(self.prop("Filtered"), "true")
            self.browser.onClick(100)
            self.browser.onClick(21)
            self.enter("1234")
            self.enter("1234")
            self.assertEqual(self.prop("CanSearch"), "false")
            self.browser.onClick(26)
            constructor.assert_called_once()

    def test_seek_controls_are_gated_and_clamped_to_current_media(self):
        self.browser.mode = "player"
        self.browser.player.getTotalTime.return_value = 40
        self.browser.player.getTime.return_value = 3
        self.browser.onClick(44)
        self.browser.player.seekTime.assert_not_called()
        with patch.object(self.kodi, "getCondVisibility", lambda condition: condition == "Player.SeekEnabled"):
            self.browser.onClick(44)
            self.browser.player.seekTime.assert_called_with(0)
            self.browser.player.getTime.return_value = 37
            self.browser.onClick(45)
            self.browser.player.seekTime.assert_called_with(39.9)

    def test_click_regions_match_external_pointer_coordinates(self):
        xml = ElementTree.parse(SCRIPT / "resources/skins/Default/720p/TactoBrowser.xml")
        for i in range(6):
            button = xml.find(".//control[@type='button'][@id='{}']".format(100 + i))
            x,y,w,h = [int(button.findtext(field)) for field in ("left", "top", "width", "height")]
            self.assertLess(x, 241 + 398 * (i % 3))
            self.assertLess(241 + 398 * (i % 3), x + w)
            self.assertLess(y, 298 + 208 * (i // 3))
            self.assertLess(298 + 208 * (i // 3), y + h)
