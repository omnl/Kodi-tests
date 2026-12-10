"""UI callback regressions; end-to-end pointer/pixel tests live in qa/acceptance.py."""
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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


def load_player(home):
    modules = {
        "xbmc": types.SimpleNamespace(executeJSONRPC=Mock(), Player=Mock, getCondVisibility=lambda _: False,
                                      getLocalizedString=lambda n: str(n)),
        "xbmcgui": types.SimpleNamespace(WindowXMLDialog=FakeWindow, Window=lambda _: home,
                                         getCurrentWindowDialogId=lambda: 13000),
        "xbmcaddon": Mock(), "xbmcvfs": Mock(),
    }
    with patch.dict(sys.modules, modules), patch.object(sys, "path", [str(SCRIPT), *sys.path]):
        return importlib.import_module("resources.lib.touch_player")


class TouchTest(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.TemporaryDirectory()
        self.addCleanup(self.store.cleanup)
        self.home = Properties()
        module = load_player(self.home)
        self.kodi = module.xbmc
        self.window = module.TouchPlayer()
        self.window.configure(Path(self.store.name))

    def prop(self, name):
        return self.home.getProperty("Tacto." + name)

    def test_seek_controls_are_gated_and_clamped_to_current_media(self):
        self.window.player.getTotalTime.return_value = 40
        self.window.player.getTime.return_value = 3
        self.window.onClick(44)
        self.window.player.seekTime.assert_not_called()
        with patch.object(self.kodi, "getCondVisibility", lambda condition: condition == "Player.SeekEnabled"):
            self.window.onClick(44)
            self.window.player.seekTime.assert_called_with(0)
            self.window.player.getTime.return_value = 37
            self.window.onClick(45)
            self.window.player.seekTime.assert_called_with(39.9)

    def playing(self, preview_image=""):
        self.window.touch_player.reset("/video.mkv")
        self.window.show_transport()
        value = [30.0]
        clock = [1.0]
        slider = Mock()
        slider.getPercent.side_effect = lambda: value[0]
        get_control = self.window.getControl
        self.window.getControl = lambda number: slider if number == 43 else get_control(number)
        player = self.window.player
        player.isPlayingVideo.return_value = True
        player.getTime.return_value = 12.0
        player.getTotalTime.return_value = 100.0
        player.getPlayingFile.return_value = "/video.mkv"
        controls = self.window.touch_player
        controls.clock = lambda: clock[0]
        controls.preview = Mock()
        controls.preview.frame.return_value = preview_image
        self.kodi.getCondVisibility = lambda name: name == "Player.SeekEnabled"
        return player, controls, value, clock

    def test_raw_drag_uses_physical_screen_coordinates_and_commits_once(self):
        player, _, _, _ = self.playing("/frames/30.jpg")
        def drag(code, x, y):
            self.window.onAction(Mock(getId=lambda: code, getAmount1=lambda: x,
                                       getAmount2=lambda: y))
        with patch.object(self.kodi, "getInfoLabel", side_effect=lambda key: (
                "1920" if key.endswith("Width") else "1080"), create=True):
            drag(501, 960, 894)
            drag(504, 519, 894)
            self.assertEqual(self.prop("PreviewPercent"), "25.00")
            # Android ends carry velocity rather than final pointer coordinates.
            drag(599, -3140, 5)
        player.seekTime.assert_called_once_with(25)

    def test_indexed_drag_uses_frame_until_one_release_seek(self):
        player, controls, percent, _ = self.playing("/frames/30.jpg")
        self.window.onClick(43)
        self.assertEqual(self.prop("PreviewTime"), "0:30")
        self.assertEqual(self.prop("PreviewKind"), "frame")
        self.assertEqual(self.prop("PreviewImage"), "/frames/30.jpg")
        percent[0] = 75
        self.window.onClick(43)
        controls.tick()
        player.seekTime.assert_not_called()
        self.window.onAction(Mock(getId=lambda: 599))
        player.seekTime.assert_called_once_with(75)
        player.pause.assert_not_called()
        self.assertEqual(self.prop("Scrubbing"), "false")
        self.assertEqual(self.prop("PreviewImage"), "")

    def test_live_drag_coalesces_updates_and_cancel_restores_position(self):
        player, controls, percent, clock = self.playing()
        self.window.onClick(43)
        self.assertEqual(self.prop("PreviewKind"), "live")
        controls.tick()
        player.seekTime.assert_called_once_with(30)
        percent[0] = 42
        self.window.onClick(43)
        controls.tick()
        player.seekTime.assert_called_once_with(30)
        clock[0] += 0.25
        controls.tick()
        player.seekTime.assert_called_with(42)
        self.window.onAction(Mock(getId=lambda: 505))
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
        self.window.onClick(43)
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
        self.window.onClick(43)
        player.getPlayingFile.return_value = "/other.mkv"
        self.window.onAction(Mock(getId=lambda: 109))
        player.seekTime.assert_not_called()
        self.assertEqual(self.prop("Scrubbing"), "false")

    def test_two_side_taps_emit_one_jump_and_no_single_toggle(self):
        player, controls, _, clock = self.playing()
        self.window.put("Transport", False)
        self.window.onClick(47)
        clock[0] += 0.12
        self.window.onClick(47)
        clock[0] += 0.6
        controls.tick()
        player.seekTime.assert_called_once_with(22)
        self.assertEqual(self.prop("Transport"), "false")
        self.assertEqual(self.prop("SeekSide"), "right")
        self.window.onClick(46)
        clock[0] += 0.51
        controls.tick()
        self.assertEqual(self.prop("Transport"), "true")
        player.seekTime.assert_called_once()

    def test_center_reveals_controls_then_pause_and_resumes_in_place(self):
        player, _, _, _ = self.playing()
        self.window.put("Transport", False)
        self.window.onClick(40)
        self.assertEqual(self.prop("Transport"), "true")
        player.pause.assert_not_called()
        self.window.onClick(48)
        self.window.onClick(48)
        self.assertEqual(player.pause.call_count, 2)
        self.assertEqual(self.prop("Transport"), "true")
        self.window.onClick(40)
        self.assertEqual(self.prop("Transport"), "false")

    def test_native_mouse_double_click_completes_first_side_tap(self):
        player, _, _, _ = self.playing()
        self.window.getFocusId = lambda: 46
        self.window.onClick(46)
        self.window.onAction(Mock(getId=lambda: 103))
        player.seekTime.assert_called_once_with(2)
        self.assertEqual(self.prop("SeekSide"), "left")

    def test_native_osd_handoff_contains_no_player_change(self):
        self.window.onClick(55)
        self.assertTrue(self.window.done)
        self.assertEqual(self.window.next_action, "ActivateWindow(videoosd)")
        self.assertEqual(self.prop("TouchHandoff"), "true")
        self.window.player.stop.assert_not_called()

    def test_back_leaves_fullscreen_without_stopping_playback(self):
        self.window.onAction(Mock(getId=lambda: 92))
        self.assertTrue(self.window.done)
        self.assertEqual(self.window.next_action, "Action(Back)")
        self.window.player.stop.assert_not_called()

    def test_paused_seek_shows_decoder_frame_after_seek_then_releases_capture(self):
        player, controls, percent, clock = self.playing()
        capture = Mock()
        capture.frame.return_value = "/temp/current-frame.png"
        self.window.onClick(43)
        controls.tick()
        controls.capture = capture
        clock[0] += .2
        controls.tick()  # decoder position still at 12, target is 30
        capture.frame.assert_not_called()
        player.getTime.return_value = 30
        clock[0] += .2
        controls.tick()
        self.assertEqual(self.prop("PreviewKind"), "live")
        self.assertEqual(self.prop("PreviewImage"), "/temp/current-frame.png")
        percent[0] = 40
        self.window.onClick(43)
        self.assertEqual(self.prop("PreviewImage"), "/temp/current-frame.png")
        controls.finish_drag()
        capture.close.assert_called_once()
        self.assertEqual(self.prop("PreviewImage"), "")

    def test_continuous_movement_shows_latest_decoded_seek_before_next_seek(self):
        player, controls, percent, clock = self.playing()
        self.window.onClick(43)
        controls.tick()  # sends seek to 30 seconds
        player.getTime.return_value = 30
        controls.capture = Mock()
        controls.capture.frame.return_value = "/temp/frame-at-30.png"
        clock[0] += .1  # moving finger is ahead of the decoder
        percent[0] = 35
        self.window.onClick(43)
        controls.tick()
        player.seekTime.assert_called_once_with(30)
        self.assertEqual(self.prop("PreviewImage"), "/temp/frame-at-30.png")
        self.assertEqual(self.prop("PreviewTime"), "0:35")

    def test_android_direct_surface_does_not_read_an_unavailable_framebuffer(self):
        player, controls, _, clock = self.playing()
        with patch.object(self.kodi, "getCondVisibility", return_value=True), \
                patch.object(self.kodi, "getInfoLabel", return_value="Surface", create=True):
            self.window.onClick(43)
            controls.tick()
            player.getTime.return_value = 30
            clock[0] += .2
            controls.tick()
        self.assertIsNone(controls.capture)
        self.assertEqual(self.prop("PreviewImage"), "")
        self.assertEqual(self.prop("PreviewTime"), "0:30")
