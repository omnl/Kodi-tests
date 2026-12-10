"""Run the production monitor's policy and a complete iteration with simulated Kodi APIs."""
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

ADDON = Path(__file__).resolve().parents[1] / "addons" / "script.tacto"


def load_service():
    spec = importlib.util.spec_from_file_location("tacto_guard_for_tests", ADDON / "service.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, xbmc=Mock(), xbmcgui=Mock(), xbmcvfs=Mock()), \
            patch.object(sys, "path", [str(ADDON)] + sys.path):
        spec.loader.exec_module(module)
    return module


class PlaybackGuardTests(unittest.TestCase):
    def setUp(self):
        self.service = load_service()
        self.root = {"kind": "show", "id": 18, "label": "Bluey"}
        self.library = Mock()
        self.active = [{"type": "video", "playerid": 1}]
        self.item = {"type": "episode", "id": 53}
        self.stopped = []
        self.rpc = Mock(side_effect=self.dispatch)
        self.service.rpc = self.rpc

    def dispatch(self, method, params=None):
        if method == "Player.GetActivePlayers":
            return self.active
        if method == "Player.GetItem":
            return {"item": self.item}
        if method == "Player.Stop":
            self.stopped.append(params["playerid"])
            return "OK"
        self.fail(method)

    def guard(self, approval=None, now=0):
        return self.service.protect_playback(self.root, self.library, approval, now)

    def test_cache_requires_same_active_id_and_expires(self):
        self.library.permits_playback.side_effect = [True, False]
        approval = self.guard(now=10)
        self.assertIsNotNone(approval)
        self.assertEqual(approval, self.guard(approval, 10.5))
        self.library.permits_playback.assert_called_once_with(self.root, "episode", 53)
        self.assertIsNone(self.guard(approval, 12.1))
        self.assertEqual([1], self.stopped)
        self.assertEqual(3, self.rpc.call_args_list.count(call("Player.GetItem", {"playerid": 1, "properties": ["file"]})))

    def test_switch_to_foreign_media_expires_existing_approval_immediately(self):
        self.library.permits_playback.side_effect = [True, False]
        approval = self.guard()
        self.item["id"] = 99
        self.assertIsNone(self.guard(approval, .5))
        self.assertEqual([1], self.stopped)

    def test_renamed_root_rechecks_item_even_with_same_library_ids(self):
        self.library.permits_playback.side_effect = [True, False]
        approval = self.guard()
        self.root = dict(self.root, label="Andere Serie")
        self.assertIsNone(self.guard(approval, .1))
        self.assertEqual([1], self.stopped)

    def test_new_playback_after_idle_rechecks_membership(self):
        self.library.permits_playback.side_effect = [True, False]
        approval = self.guard()
        self.active = []
        approval = self.guard(approval, .1)
        self.assertIsNone(approval)
        self.active = [{"type": "video", "playerid": 1}]
        self.assertIsNone(self.guard(approval, .2))
        self.assertEqual([1], self.stopped)

    def test_missing_or_corrupt_policy_stops_all_players(self):
        self.root = None
        self.active.append({"type": "audio", "playerid": 0})
        self.assertIsNone(self.guard())
        self.assertEqual([1, 0], self.stopped)
        self.library.permits_playback.assert_not_called()

    def test_picture_and_audio_are_never_admitted_in_video_scope(self):
        self.active = [{"type": "audio", "playerid": 0}, {"type": "picture", "playerid": 2}]
        self.guard()
        self.assertEqual([0, 2], self.stopped)
        self.library.permits_playback.assert_not_called()

    def test_unidentified_video_is_rejected(self):
        self.item = {"type": "unknown"}
        self.library.permits_playback.return_value = False
        self.assertIsNone(self.guard())
        self.library.permits_playback.assert_not_called()
        self.library.contains_file.assert_not_called()
        self.assertEqual([1], self.stopped)

    def test_transient_get_item_during_player_open_does_not_stop_an_allowed_video(self):
        monitor = Mock()
        def metadata_arrives(_seconds):
            self.item = {"type": "episode", "id": 53}
            return False
        self.item = {}
        monitor.waitForAbort.side_effect = metadata_arrives
        self.library.permits_playback.return_value = True
        self.assertIsNotNone(self.service.protect_playback(self.root, self.library, None, 0, monitor))
        self.assertEqual([], self.stopped)

    def test_unapproved_remote_start_is_stopped_after_fresh_confirmation(self):
        monitor = Mock()
        monitor.waitForAbort.return_value = False
        self.library.permits_playback.return_value = False
        self.assertIsNone(self.service.protect_playback(self.root, self.library, None, 0, monitor))
        self.assertEqual([1], self.stopped)
        self.assertEqual(2, self.library.permits_playback.call_count)

    def test_monitor_uses_native_player_stop_when_rpc_returns_malformed_data(self):
        monitor = self.service.xbmc.Monitor.return_value
        monitor.abortRequested.return_value = False
        monitor.waitForAbort.side_effect = lambda seconds: seconds != 0.4
        self.service.xbmc.getSkinDir.return_value = "skin.tacto"
        self.service.xbmcgui.getCurrentWindowId.return_value = self.service.HOME
        self.service.xbmcgui.getCurrentWindowDialogId.return_value = -1
        store = Mock()
        store.root.return_value = self.root
        with patch.object(self.service, "StateStore", return_value=store):
            for active, item in [(None, {}), (19, {}), ([None], {}), (self.active, None)]:
                with self.subTest(active=active, item=item):
                    self.active, self.item = active, item
                    player = self.service.xbmc.Player.return_value
                    player.reset_mock()
                    self.service.run()
                    player.stop.assert_called_once_with()
