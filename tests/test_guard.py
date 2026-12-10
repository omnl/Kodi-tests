"""The UI lock only controls Kodi's skin setting. It never stops a player."""
import importlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "addons/script.tacto"


class NativeKioskTests(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.TemporaryDirectory()
        self.addCleanup(self.profile.cleanup)
        self.xbmc, self.gui, self.vfs = Mock(), Mock(), Mock()
        self.vfs.translatePath.return_value = self.profile.name
        self.xbmc.getSkinDir.return_value = "skin.tacto"
        self.xbmc.getCondVisibility.return_value = False
        with patch.dict(sys.modules, {"xbmc": self.xbmc, "xbmcaddon": Mock(), "xbmcgui": self.gui, "xbmcvfs": self.vfs}), \
                patch.object(sys, "path", [str(SCRIPT), *sys.path]):
            self.kiosk = importlib.import_module("resources.lib.kiosk")
        self.dialog = self.gui.Dialog.return_value
        self.home = self.gui.Window.return_value

    def test_cancel_mismatch_and_correct_enable_then_unlock(self):
        self.dialog.numeric.side_effect = ["", "1234", "4321", "1234", "1234", "9999", "1234"]
        self.kiosk.configure(True)
        self.assertFalse(self.kiosk.store().enabled())
        self.kiosk.configure(True)
        self.assertFalse(self.kiosk.store().enabled())
        self.kiosk.configure(True)
        self.assertTrue(self.kiosk.store().enabled())
        self.xbmc.executebuiltin.assert_any_call("Skin.SetBool(kioskmode)", True)
        self.xbmc.getCondVisibility.return_value = True
        self.kiosk.configure(False)
        self.assertTrue(self.kiosk.store().enabled())
        self.kiosk.configure(False)
        self.assertFalse(self.kiosk.store().enabled())
        self.xbmc.executebuiltin.assert_any_call("Skin.Reset(kioskmode)", True)
        self.xbmc.Player.assert_not_called()
        self.xbmc.executeJSONRPC.assert_not_called()
        self.assertTrue(all(call.args[-1] is True for call in self.dialog.numeric.call_args_list))

    def test_pin_lock_does_not_modify_other_skins(self):
        self.xbmc.getSkinDir.return_value = "skin.estuary"
        self.kiosk.configure(True)
        self.kiosk.sync(self.kiosk.store(), self.home)
        self.dialog.numeric.assert_not_called()
        self.xbmc.executebuiltin.assert_not_called()
        self.home.setProperty.assert_not_called()


class PlaybackHandoffTests(unittest.TestCase):
    def setUp(self):
        self.xbmc = Mock()
        self.xbmc.Monitor = object
        self.xbmc.getSkinDir.return_value = "skin.tacto"
        self.visible, self.native_dialog = True, False
        self.xbmc.getCondVisibility.side_effect = lambda condition: (
            self.native_dialog if condition.startswith("System.HasActiveModalDialog") else self.visible)
        self.props = {"Tacto.TouchHandoff": "true"}
        self.home = Mock()
        self.home.getProperty.side_effect = lambda key: self.props.get(key, "")
        self.home.clearProperty.side_effect = lambda key: self.props.pop(key, None)
        with patch.dict(sys.modules, {"xbmc": self.xbmc, "xbmcgui": Mock(),
                                      "xbmcvfs": Mock(), "xbmcaddon": Mock()}), \
                patch.object(sys, "path", [str(SCRIPT), *sys.path]):
            self.monitor = importlib.import_module("service").SkinMonitor(self.home)

    def test_stop_then_new_fullscreen_video_reopens_controls_once_after_native_dialog(self):
        self.monitor.onNotification("xbmc", "Player.OnStop", "{}")
        self.monitor.onNotification("xbmc", "Player.OnAVStart", "{}")
        self.assertNotIn("Tacto.TouchHandoff", self.props)
        self.native_dialog = True
        self.monitor.handle_start()
        self.xbmc.executebuiltin.assert_not_called()
        self.native_dialog = False
        self.monitor.handle_start()
        self.monitor.handle_start()
        self.xbmc.executebuiltin.assert_called_once_with("RunScript(script.tacto,player)")

    def test_seek_resume_and_windowed_video_do_not_interrupt_native_controls(self):
        for method in ("Player.OnResume", "Player.OnSeek", "Player.OnAVChange"):
            self.monitor.onNotification("xbmc", method, "{}")
            self.monitor.handle_start()
        self.assertEqual("true", self.props["Tacto.TouchHandoff"])
        self.visible = False
        self.monitor.onNotification("xbmc", "Player.OnAVStart", "{}")
        self.monitor.handle_start()
        self.xbmc.executebuiltin.assert_not_called()
