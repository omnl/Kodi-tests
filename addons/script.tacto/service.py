"""Restore the scoped touch surface and verify active media on the Tacto skin."""

import json
import time

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib.external_session import in_scope
from resources.lib.library import Library
from resources.lib.state import StateError, StateStore


HOME = 10000
NO_DIALOG = {-1, 0, 9999}


def rpc(method, params=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "result" not in response:
        raise RuntimeError(f"Kodi rejected {method}")
    return response["result"]


def inspect_players(root, library, approval, now):
    """Cache positive membership briefly while still checking the active item ID."""
    denied = []
    players = rpc("Player.GetActivePlayers")
    if not isinstance(players, list):
        raise ValueError("Invalid Kodi player list")
    if not players:
        return None, []
    for player in players:
        player_id = player["playerid"]
        allowed = False
        if root and player["type"] == "video":
            item = rpc("Player.GetItem", {"playerid": player_id, "properties": ["file"]}).get("item", {})
            identity = (root["kind"], root["id"], root["label"], item.get("type"), item.get("id"), item.get("file"))
            if approval is not None and approval[0] == identity and now < approval[1]:
                allowed = True
            elif in_scope(library, root, item):
                allowed = True
                approval = (identity, now + 2.0)
        if not allowed:
            denied.append(player_id)
            approval = None
    return approval, denied


def protect_playback(root, library, approval, now, monitor=None):
    # GetActivePlayers may report the new player before GetItem has its metadata.
    # Confirm a denial against fresh Kodi state before acting on that player ID.
    # A second invalid response is handled by the caller's fail-closed stop.
    transient_errors = (RuntimeError, KeyError, TypeError, AttributeError, ValueError)
    try:
        approval, denied = inspect_players(root, library, approval, now)
    except transient_errors:
        if monitor is None:
            raise
        denied = None
    if monitor is not None and (denied is None or denied):
        if monitor.waitForAbort(0.4):
            return None
        approval, denied = inspect_players(root, library, None, time.monotonic())
    for player_id in denied:
        xbmc.log(f"[script.tacto] Stopping player {player_id} outside the kiosk scope", xbmc.LOGINFO)
        rpc("Player.Stop", {"playerid": player_id})
    return approval


def is_surface(dialog):
    if dialog in NO_DIALOG:
        return False
    try:
        return xbmcgui.Window(dialog).getProperty("Tacto.Surface") == "true"
    except RuntimeError:
        return False


def run():
    monitor = xbmc.Monitor()
    home = None
    library = Library(xbmc.executeJSONRPC)
    next_launch = 0.0
    next_player_check = 0.0
    approval = None
    store = None
    profile = None
    previous_error = None
    previous_skin = None
    xbmc.log("[script.tacto] Service monitor ready", xbmc.LOGINFO)
    while not monitor.abortRequested():
        try:
            skin = xbmc.getSkinDir()
            if skin == "skin.tacto":
                if home is None:
                    home = xbmcgui.Window(HOME)
                directory = xbmcvfs.translatePath("special://profile/addon_data/script.tacto")
                if directory != profile or store is None:
                    store = StateStore(directory)
                    profile = directory
                    approval = None
                try:
                    root = store.root()
                    guarded = root is not None
                except (OSError, StateError):
                    root = None
                    guarded = True
                now = time.monotonic()
                home.setProperty("Tacto.Guarded", "true" if guarded else "false")
                dialog = xbmcgui.getCurrentWindowDialogId()
                if guarded:
                    home.clearProperty("tacto.unlocked")
                    if now >= next_player_check:
                        next_player_check = now + 0.5
                        try:
                            approval = protect_playback(root, library, approval, now, monitor)
                        except (RuntimeError, KeyError, TypeError, AttributeError, ValueError):
                            approval = None
                            xbmc.Player().stop()
                    if dialog not in NO_DIALOG and not is_surface(dialog):
                        # A foreign dialog above the locked UI must not accept input.
                        xbmc.executebuiltin(f"Dialog.Close({int(dialog)},true)")
                    elif dialog in NO_DIALOG and xbmcgui.getCurrentWindowId() != HOME:
                        xbmc.executebuiltin("ActivateWindow(home)")
                else:
                    approval = None
                # Player.Open may bring Kodi's native fullscreen window forward.
                # Switching windows keeps the running decoder, queue and position.
                if (not guarded and dialog in NO_DIALOG and
                        xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")):
                    xbmc.executebuiltin("ActivateWindow(home)")
                # Home is an inert launcher. Recover an interrupted UI script here.
                if dialog in NO_DIALOG and xbmcgui.getCurrentWindowId() == HOME and now >= next_launch:
                    next_launch = now + 2.0
                    xbmc.executebuiltin("RunScript(script.tacto)")
            elif home is not None:
                home.clearProperty("Tacto.Guarded")
                home.clearProperty("tacto.unlocked")
                home = None
                approval = None
            previous_skin = skin
            previous_error = None
        except Exception as error:
            # A transient profile switch or a disappearing dialog must not kill the service.
            if previous_error != str(error):
                xbmc.log(f"[script.tacto] Guard could not read Kodi state: {error}", xbmc.LOGERROR)
                previous_error = str(error)
            if home is not None and not monitor.abortRequested():
                home.setProperty("Tacto.Guarded", "true")
                home.clearProperty("tacto.unlocked")
        if monitor.waitForAbort(0.25 if previous_skin == "skin.tacto" else 1.0):
            break


if __name__ == "__main__":
    run()
