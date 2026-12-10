"""Synchronize the skin editing lock and handle a new video in an open fullscreen window."""
import xbmc
import xbmcgui

from resources.lib import kiosk


class SkinMonitor(xbmc.Monitor):
    def __init__(self, home):
        super().__init__()
        self.home = home
        self.fullscreen_start = False

    def onNotification(self, sender, method, data):
        if method not in ("Player.OnAVStart", "Player.OnStop"):
            return
        # The native OSD handoff belongs to one playback. Stop/Open can complete
        # between monitor ticks, even with no intermediate window transition.
        self.home.clearProperty("Tacto.TouchHandoff")
        self.fullscreen_start = (method == "Player.OnAVStart" and xbmc.getSkinDir() == "skin.tacto"
                                 and xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"))

    def handle_start(self):
        if not self.fullscreen_start:
            return
        if (not xbmc.getCondVisibility("Window.IsActive(fullscreenvideo) + Player.HasVideo + "
                                       "!VideoPlayer.Content(livetv) + !VideoPlayer.HasMenu + !Player.IsRemote")
                or self.home.getProperty("Tacto.TouchHandoff") or self.home.getProperty("Tacto.View") == "player"):
            self.fullscreen_start = False
            return
        # Keep native modal dialogs, including audio/subtitle selection, interactive.
        if xbmc.getCondVisibility("System.HasActiveModalDialog | Window.IsActive(videoosd)"):
            return
        self.fullscreen_start = False
        xbmc.executebuiltin("RunScript(script.tacto,player)")


def run():
    home = xbmcgui.Window(10000)
    monitor = SkinMonitor(home)
    xbmc.log("[script.tacto] Service monitor ready", xbmc.LOGINFO)
    while not monitor.abortRequested():
        if xbmc.getSkinDir() == "skin.tacto":
            kiosk.sync(kiosk.store(), home)
            monitor.handle_start()
        else:
            monitor.fullscreen_start = False
            home.clearProperty("Tacto.Guarded")
            home.clearProperty("Tacto.TouchHandoff")
        if monitor.waitForAbort(.2 if monitor.fullscreen_start else 1):
            break


if __name__ == "__main__":
    run()
