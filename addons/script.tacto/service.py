"""Restore the skin's editing lock for the active Kodi profile."""
import xbmc
import xbmcgui

from resources.lib import kiosk


def run():
    monitor = xbmc.Monitor()
    home = xbmcgui.Window(10000)
    xbmc.log("[script.tacto] Service monitor ready", xbmc.LOGINFO)
    while not monitor.abortRequested():
        if xbmc.getSkinDir() == "skin.tacto":
            kiosk.sync(kiosk.store(), home)
            if home.getProperty("Tacto.TouchHandoff") and not xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
                home.clearProperty("Tacto.TouchHandoff")
        else:
            home.clearProperty("Tacto.Guarded")
            home.clearProperty("Tacto.TouchHandoff")
        if monitor.waitForAbort(1):
            break


if __name__ == "__main__":
    run()
