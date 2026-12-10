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

    def playing(self, preview_image=""):
        self.browser.enter_player("Bluey", "/video.mkv", started=True)
        value = [30.0]
        clock = [1.0]
        slider = Mock()
        slider.getPercent.side_effect = lambda: value[0]
        get_control = self.browser.getControl
        self.browser.getControl = lambda number: slider if number == 43 else get_control(number)
        player = self.browser.player
        player.isPlayingVideo.return_value = True
        player.getTime.return_value = 12.0
        player.getTotalTime.return_value = 100.0
        player.getPlayingFile.return_value = "/video.mkv"
        controls = self.browser.touch_player
        controls.clock = lambda: clock[0]
        controls.preview = Mock()
        controls.preview.frame.return_value = preview_image
        self.kodi.getCondVisibility = lambda name: name == "Player.SeekEnabled"
        return player, controls, value, clock

    def test_raw_drag_uses_physical_screen_coordinates_and_commits_once(self):
        player, _, _, _ = self.playing("/frames/30.jpg")
        def drag(code, x, y):
            self.browser.onAction(Mock(getId=lambda: code, getAmount1=lambda: x,
                                       getAmount2=lambda: y))
        with patch.object(self.kodi, "getInfoLabel", side_effect=lambda key: (
                "1920" if key.endswith("Width") else "1080"), create=True):
            drag(501, 960, 894)
            drag(504, 519, 894)
            self.assertEqual(self.prop("PreviewPercent"), "25.00")
            # Android ends carry velocity rather than final pointer coordinates.
            drag(599, -3140, 5)
        player.seekTime.assert_called_once_with(25)

    def test_native_swipe_and_pan_end_only_change_one_page(self):
        self.browser.onClick(100)
        def action(code, x=0, y=0):
            self.browser.onAction(Mock(getId=lambda: code, getAmount1=lambda: x,
                                       getAmount2=lambda: y))
        with patch.object(self.kodi, "getInfoLabel", return_value="1280", create=True), \
                patch.object(self.browser, "turn") as turn:
            action(501, 800, 360)
            action(504, 440, 365)
            action(599)
            action(511)
            turn.assert_called_once_with(1)
            turn.reset_mock()
            action(501, 300, 355)
            action(504, 795, 355)
            action(521)
            action(599)
            turn.assert_called_once_with(-1)

    def test_indexed_drag_uses_frame_until_one_release_seek(self):
        player, controls, percent, _ = self.playing("/frames/30.jpg")
        self.browser.onClick(43)
        self.assertEqual(self.prop("PreviewTime"), "0:30")
        self.assertEqual(self.prop("PreviewKind"), "frame")
        self.assertEqual(self.prop("PreviewImage"), "/frames/30.jpg")
        percent[0] = 75
        self.browser.onClick(43)
        controls.tick()
        player.seekTime.assert_not_called()
        self.browser.onAction(Mock(getId=lambda: 599))
        player.seekTime.assert_called_once_with(75)
        player.pause.assert_not_called()
        self.assertEqual(self.prop("Scrubbing"), "false")
        self.assertEqual(self.prop("PreviewImage"), "")

    def test_live_drag_coalesces_updates_and_cancel_restores_position(self):
        player, controls, percent, clock = self.playing()
        self.browser.onClick(43)
        self.assertEqual(self.prop("PreviewKind"), "live")
        controls.tick()
        player.seekTime.assert_called_once_with(30)
        percent[0] = 42
        self.browser.onClick(43)
        controls.tick()
        player.seekTime.assert_called_once_with(30)
        clock[0] += 0.25
        controls.tick()
        player.seekTime.assert_called_with(42)
        self.browser.onAction(Mock(getId=lambda: 505))
        player.seekTime.assert_called_with(12)
        player.pause.assert_not_called()
        self.assertEqual(self.prop("Scrubbing"), "false")

    def live_pause_fixture(self, initial_speed, pause_supported=True):
        player, controls, _, _ = self.playing()
        speed = [initial_speed]
        commands = []
        def rpc(method, **params):
            if method == "Player.GetActivePlayers":
                return [{"type": "video", "playerid": 1}]
            if method == "Player.PlayPause":
                commands.append(params["play"])
                if not pause_supported:
                    return None
                speed[0] = int(params["play"])
            return {"speed": speed[0]}
        controls.player_rpc = rpc
        self.browser.onClick(43)
        controls.tick()
        return player, controls, commands

    def test_live_drag_resumes_only_its_own_confirmed_pause_on_release_or_cancel(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                player, controls, commands = self.live_pause_fixture(1)
                self.assertEqual(commands, [False])
                controls.finish_drag(cancel=cancel)
                self.assertEqual(commands, [False, True])
                player.seekTime.assert_called_with(12.0 if cancel else 30.0)

    def test_originally_paused_live_drag_stays_paused(self):
        _, controls, commands = self.live_pause_fixture(0)
        controls.finish_drag()
        self.assertEqual(commands, [])

    def test_refused_live_pause_never_arms_resume(self):
        _, controls, commands = self.live_pause_fixture(1, pause_supported=False)
        controls.finish_drag()
        self.assertEqual(commands, [False])

    def test_live_drag_cannot_resume_replaced_or_stopped_stream(self):
        for path, playing in (("/other.mkv", True), ("/video.mkv", False)):
            with self.subTest(path=path, playing=playing):
                player, controls, commands = self.live_pause_fixture(1)
                player.reset_mock()
                player.getPlayingFile.return_value = path
                player.isPlayingVideo.return_value = playing
                controls.finish_drag()
                self.assertEqual(commands, [False])
                player.seekTime.assert_not_called()

    def test_replaced_stream_discards_drag_without_seeking_to_obsolete_target(self):
        player, _, _, _ = self.playing()
        self.browser.onClick(43)
        player.getPlayingFile.return_value = "/other.mkv"
        self.browser.onAction(Mock(getId=lambda: 109))
        player.seekTime.assert_not_called()
        self.assertEqual(self.prop("Scrubbing"), "false")

    def test_two_side_taps_emit_one_jump_and_no_single_toggle(self):
        player, controls, _, clock = self.playing()
        self.browser.put("Transport", False)
        self.browser.onClick(47)
        clock[0] += 0.12
        self.browser.onClick(47)
        clock[0] += 0.6
        controls.tick()
        player.seekTime.assert_called_once_with(22)
        self.assertEqual(self.prop("Transport"), "false")
        self.assertEqual(self.prop("SeekSide"), "right")
        self.browser.onClick(46)
        clock[0] += 0.51
        controls.tick()
        self.assertEqual(self.prop("Transport"), "true")
        player.seekTime.assert_called_once()

    def test_center_reveals_controls_then_pause_and_resumes_in_place(self):
        player, _, _, _ = self.playing()
        self.browser.put("Transport", False)
        self.browser.onClick(40)
        self.assertEqual(self.prop("Transport"), "true")
        player.pause.assert_not_called()
        self.browser.onClick(48)
        self.browser.onClick(48)
        self.assertEqual(player.pause.call_count, 2)
        self.assertEqual(self.prop("Transport"), "true")
        self.browser.onClick(40)
        self.assertEqual(self.prop("Transport"), "false")

    def test_native_mouse_double_click_completes_first_side_tap(self):
        player, _, _, _ = self.playing()
        self.browser.getFocusId = lambda: 46
        self.browser.onClick(46)
        self.browser.onAction(Mock(getId=lambda: 103))
        player.seekTime.assert_called_once_with(2)
        self.assertEqual(self.prop("SeekSide"), "left")

    def test_click_regions_match_external_pointer_coordinates(self):
        xml = ElementTree.parse(SCRIPT / "resources/skins/Default/720p/TactoBrowser.xml")
        for i in range(6):
            button = xml.find(".//control[@type='button'][@id='{}']".format(100 + i))
            x,y,w,h = [int(button.findtext(field)) for field in ("left", "top", "width", "height")]
            self.assertLess(x, 241 + 398 * (i % 3))
            self.assertLess(241 + 398 * (i % 3), x + w)
            self.assertLess(y, 298 + 208 * (i // 3))
            self.assertLess(298 + 208 * (i // 3), y + h)
