"""PIN interaction and synchronization with Kodi's persistent skin setting."""
from pathlib import Path

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .state import StateError, StateStore


def store():
    return StateStore(Path(xbmcvfs.translatePath("special://profile/addon_data/script.tacto")))


def sync(state, home):
    try:
        enabled = state.enabled()
    except StateError:
        enabled = True
    if xbmc.getSkinDir() != "skin.tacto":
        return
    if xbmc.getCondVisibility("Skin.HasSetting(kioskmode)") != enabled:
        xbmc.executebuiltin("Skin.SetBool(kioskmode)" if enabled else "Skin.Reset(kioskmode)", True)
    home.setProperty("Tacto.Guarded", "true" if enabled else "false")


def configure(enable):
    if xbmc.getSkinDir() != "skin.tacto":
        return
    state = store()
    home = xbmcgui.Window(10000)
    dialog = xbmcgui.Dialog()
    text = xbmcaddon.Addon("script.tacto").getLocalizedString
    try:
        if enable == state.enabled():
            return
        if enable:
            pin = dialog.numeric(0, text(32000), "", True)
            if not pin:
                return
            confirmation = dialog.numeric(0, text(32001), "", True)
            if not confirmation:
                return
            if confirmation != pin:
                dialog.notification("Tacto", text(32003), xbmcgui.NOTIFICATION_WARNING)
                return
            state.lock(pin)
            sync(state, home)
            xbmc.executebuiltin("ActivateWindow(home)")
        else:
            pin = dialog.numeric(0, text(32002), "", True)
            if not pin:
                return
            if not state.unlock(pin):
                dialog.notification("Tacto", text(32004), xbmcgui.NOTIFICATION_WARNING)
    except ValueError:
        dialog.notification("Tacto", text(32005), xbmcgui.NOTIFICATION_WARNING)
    except StateError:
        dialog.notification("Tacto", text(32006), xbmcgui.NOTIFICATION_WARNING)
    finally:
        sync(state, home)
