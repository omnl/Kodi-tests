"""Follow Kodi's active video, including playback initiated by a JSON-RPC client."""

import json
import time

from .library import LibraryError
from .state import StateError


def current_video(execute):
    # Kodi numbers player instances. Query the active video player instead of
    # assuming a player ID or inferring a file from the last touch selection.
    def call(method, params):
        reply = json.loads(execute(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params
        })))
        if "result" not in reply:
            raise LibraryError(f"Kodi could not read {method}")
        return reply["result"]

    for player in call("Player.GetActivePlayers", {}):
        if player["type"] == "video":
            result = call("Player.GetItem", {"playerid": player["playerid"], "properties": ["file", "title"]})
            item = result.get("item", {})
            if item.get("file") or item.get("label") or item.get("id") is not None:
                return item
    return None


def in_scope(library, root, item):
    """A file-based Player.Open can arrive without a Kodi database ID."""
    if not root:
        return False
    kind, media_id = item.get("type"), item.get("id")
    if kind in ("movie", "episode") and type(media_id) is int and media_id > 0:
        return library.permits_playback(root, kind, media_id)
    path = item.get("file")
    if not isinstance(path, str) or not path:
        return False
    return library.contains_file(root, path)


class ExternalSession:
    def __init__(self, execute):
        self.execute = execute
        self.next_poll = 0
        self.active = None

    def poll(self, surface):
        now = time.monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + 0.4
        if surface.mode not in ("browse", "player") or not surface.player.isPlayingVideo():
            self.active = None
            return
        try:
            item = current_video(self.execute)
            if not item:
                return
            # A Kodi videodb:// item or plugin URL can resolve to a different
            # playing path. Bind gestures and frame indexes to the actual decoder.
            path = surface.player.getPlayingFile()
            if not isinstance(path, str) or not path:
                path = item.get("file")
            root = surface.store.root()
            identity = ((root["kind"], root["id"], root["label"]) if root else None,
                        item.get("type"), item.get("id"), path, item.get("title"))
            if self.active == identity and surface.mode == "player":
                return
            if root and not in_scope(surface.library, root, item):
                self.active = None
                return
            already_open = (self.active is None and surface.mode == "player" and
                            path and surface.touch_player.media_path == path)
            self.active = identity
            if already_open:
                return
            label = item.get("title") or item.get("label") or "Video"
            surface.enter_player(label, path, started=True)
        except StateError:
            surface.player.stop()
            surface.block()
        except (LibraryError, RuntimeError, ValueError, TypeError, KeyError):
            # Player.GetItem can race with a remote Player.Stop/Player.Open.
            self.active = None
