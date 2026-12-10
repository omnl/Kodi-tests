"""Touch transport over Kodi's native fullscreen video window."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .player_controls import PlayerControls, SIDE_BUTTONS


@contextmanager
def single_player(profile):
    # Fullscreen window loads and explicit OSD actions can arrive in separate interpreters.
    profile.mkdir(parents=True, exist_ok=True)
    with (profile / "touch-player.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            yield False
        else:
            yield True


class TouchPlayer(xbmcgui.WindowXMLDialog):
    def configure(self, profile):
        self.home = xbmcgui.Window(10000)
        self.player = xbmc.Player()
        self.touch_player = PlayerControls(self)
        self.props = {}
        self.trace_inputs = (profile / "input-trace.flag").is_file()
        self.transport_until = 0
        self.done = False
        self.next_action = ""
        self.dialog_id = None

    def put(self, key, value):
        if isinstance(value, bool):
            value = "true" if value else "false"
        if self.props.get(key) == value:
            return
        self.props[key] = value
        if value:
            self.home.setProperty("Tacto." + key, str(value))
        else:
            self.home.clearProperty("Tacto." + key)

    def onInit(self):
        self.dialog_id = xbmcgui.getCurrentWindowDialogId()
        self.put("WindowId", self.dialog_id)
        self.put("View", "player")
        self.touch_player.reset(self.touch_player.current_file())
        self.show_transport()

    def show_transport(self):
        self.transport_until = time.monotonic() + 5
        self.put("Transport", True)
        self.update_play_label()

    def update_play_label(self):
        self.put("PlayLabel", xbmc.getLocalizedString(208 if xbmc.getCondVisibility("Player.Paused") else 36045))

    def tick(self):
        if (not self.player.isPlayingVideo() or xbmc.getSkinDir() != "skin.tacto" or
                not xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")):
            self.done = True
            return
        if self.dialog_id is None:
            return
        if xbmcgui.getCurrentWindowDialogId() != self.dialog_id:
            self.done = True
            return
        media = self.touch_player.current_file()
        if media != self.touch_player.media_path:
            self.touch_player.reset(media)
            self.show_transport()
        self.put("Heading", xbmc.getInfoLabel("VideoPlayer.Title"))
        self.touch_player.tick()
        self.update_play_label()
        if (not self.touch_player.dragging and time.monotonic() >= self.transport_until
                and not xbmc.getCondVisibility("Player.Paused")):
            self.put("Transport", False)

    def clean(self):
        if self.touch_player.dragging:
            self.touch_player.finish_drag(cancel=True)
        for key in self.props:
            self.home.clearProperty("Tacto." + key)

    def handoff(self, builtin):
        self.next_action = builtin
        self.home.setProperty("Tacto.TouchHandoff", "true")
        self.done = True

    def onClick(self, control):
        if control == 40:
            self.touch_player.toggle_transport()
        elif control in SIDE_BUTTONS:
            self.touch_player.side_tap(control)
        elif control == 41:
            self.player.stop()
            self.done = True
        elif control in (42, 48) and self.player.isPlayingVideo():
            self.player.pause()
            self.show_transport()
        elif control == 43:
            self.put("SeekInput", "slider")
            self.touch_player.slider_event()
        elif control in (44, 45):
            self.touch_player.jump(-10 if control == 44 else 10)
        elif control == 55:
            self.handoff("ActivateWindow(videoosd)")

    def onAction(self, action):
        code = action.getId()
        if code in (9, 10, 92):
            self.handoff("Action(Back)")
        elif code in (24, 117):
            self.handoff("ActivateWindow(videoosd)")
        elif code == 11:
            self.handoff("Action(Info)")
        else:
            self.touch_player.action(action)


def open_player():
    if xbmc.getSkinDir() != "skin.tacto":
        return
    addon = xbmcaddon.Addon()
    profile = Path(xbmcvfs.translatePath(addon.getAddonInfo("profile")))
    with single_player(profile) as acquired:
        if not acquired:
            return
        monitor = xbmc.Monitor()
        # VideoFullScreen can load before the decoder publishes its first frame.
        deadline = time.monotonic() + 5
        while not xbmc.Player().isPlayingVideo() or xbmc.getCondVisibility("System.HasActiveModalDialog"):
            if monitor.waitForAbort(.08) or time.monotonic() >= deadline:
                return
        if not xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
            return
        window = TouchPlayer("TactoPlayer.xml", addon.getAddonInfo("path"), "Default", "720p")
        window.configure(profile)
        try:
            window.show()
            while not window.done and not monitor.waitForAbort(.033 if window.props.get("Transport") == "true"
                                                               or window.touch_player.pending_side else .12):
                window.tick()
        finally:
            window.clean()
            window.close()
        if window.next_action and not monitor.abortRequested():
            # Let Kodi remove this Python dialog before sending a native player action.
            end = time.monotonic() + 1
            while xbmcgui.getCurrentWindowDialogId() == window.dialog_id and time.monotonic() < end:
                if monitor.waitForAbort(.02):
                    return
            if xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
                xbmc.executebuiltin(window.next_action)
