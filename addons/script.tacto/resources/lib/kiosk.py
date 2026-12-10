"""PIN interaction and synchronization with Kodi's persistent skin setting."""
from pathlib import Path

import xbmc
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
    try:
        if enable == state.enabled():
            return
        if enable:
            pin = dialog.numeric(0, "Kiosk-PIN festlegen (4–12 Ziffern)", "", True)
            if not pin:
                return
            confirmation = dialog.numeric(0, "Kiosk-PIN bestätigen", "", True)
            if not confirmation:
                return
            if confirmation != pin:
                raise ValueError("Die PIN-Eingaben stimmen nicht überein.")
            state.lock(pin)
            sync(state, home)
            xbmc.executebuiltin("ActivateWindow(home)")
        else:
            pin = dialog.numeric(0, "Kiosk entsperren", "", True)
            if not pin:
                return
            if not state.unlock(pin):
                raise ValueError("PIN abgelehnt. Nach fünf Fehlversuchen bitte 30 Sekunden warten.")
    except (StateError, ValueError) as error:
        dialog.notification("Tacto", str(error), xbmcgui.NOTIFICATION_WARNING)
    finally:
        sync(state, home)
