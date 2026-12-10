"""Kodi VideoLibrary adapter. Playback accepts only database movie/episode IDs."""
import json

from .navigation import Node
from .state import valid_root


class LibraryError(RuntimeError):
    pass


VIDEO_FIELDS = ["thumbnail", "art", "runtime", "resume", "playcount"]
TITLE_SORT = {"method": "label", "order": "ascending"}


def _art(row):
    art = row.get("art") or {}
    return (art.get("landscape") or art.get("poster") or art.get("thumb")
            or art.get("tvshow.poster") or row.get("thumbnail") or "")


def _subtitle(row):
    parts = []
    if row.get("year"):
        parts.append(str(row["year"]))
    if row.get("runtime"):
        parts.append("{} Min.".format(max(1, round(row["runtime"] / 60))))
    if (row.get("resume") or {}).get("position", 0) > 0:
        parts.append("Fortsetzen")
    elif row.get("playcount", 0):
        parts.append("Gesehen")
    return " · ".join(parts)


def play_windowed(node, path, resume_position, resume_total):
    """Use the library-owned file and identity; keep the touch player visible."""
    import xbmc
    import xbmcgui

    item = xbmcgui.ListItem(label=node.label, path=path, offscreen=True)
    tag = item.getVideoInfoTag()
    tag.setDbId(node.id)
    tag.setMediaType(node.kind)
    tag.setTitle(node.label)
    if resume_position > 0:
        tag.setResumePoint(resume_position, resume_total)
        item.setProperty("StartOffset", str(resume_position))
    xbmc.Player().play(path, item, windowed=True)


class Library:
    def __init__(self, execute_json_rpc, player=play_windowed):
        self.execute = execute_json_rpc
        self.player = player
        self.playing_file = ""

    def _call(self, method, **params):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        try:
            reply = json.loads(self.execute(json.dumps(request)))
        except (ValueError, TypeError, RuntimeError) as error:
            raise LibraryError("Kodi antwortet nicht auf {}.".format(method)) from error
        if not isinstance(reply, dict) or "result" not in reply or "error" in reply:
            raise LibraryError("Kodi konnte {} nicht ausführen.".format(method))
        result = reply["result"]
        if not isinstance(result, dict):
            raise LibraryError("Kodi hat ungültige Bibliotheksdaten geliefert.")
        return result

    def check_root(self, root):
        if not valid_root(root):
            raise LibraryError("Unbekannter Kiosk-Bereich.")
        if root["kind"] == "set":
            result = self._call("VideoLibrary.GetMovieSetDetails", setid=root["id"],
                                movies={"limits": {"end": 1}})
            row = result.get("setdetails", {})
            row_id = row.get("setid")
        else:
            result = self._call("VideoLibrary.GetTVShowDetails", tvshowid=root["id"])
            row = result.get("tvshowdetails", {})
            row_id = row.get("tvshowid")
        if row_id != root["id"] or row.get("label") != root["label"]:
            raise LibraryError("Der gespeicherte Kiosk-Bereich hat sich geändert.")

    def children(self, parent, root=None):
        if root:
            self.check_root(root)
            at_root = parent.kind == root["kind"] and parent.id == root["id"]
            in_season = root["kind"] == "show" and parent.kind == "season" and parent.show_id == root["id"]
            if not (at_root or in_season):
                raise LibraryError("Dieser Bereich liegt ausserhalb des Kiosks.")
        if parent.kind in ("movies", "set"):
            params = {"properties": VIDEO_FIELDS + ["year", "setid"], "sort": TITLE_SORT}
            if parent.kind == "set":
                params["filter"] = {"setid": parent.id}
            rows = self._call("VideoLibrary.GetMovies", **params).get("movies", [])
            return [Node("movie", row["movieid"], row["label"], _art(row), _subtitle(row))
                    for row in rows if parent.kind == "movies" or row.get("setid") == parent.id]
        if parent.kind == "sets":
            rows = self._call("VideoLibrary.GetMovieSets", properties=["thumbnail", "art"],
                              sort=TITLE_SORT).get("sets", [])
            return [Node("set", row["setid"], row["label"], _art(row), "Filmset") for row in rows]
        if parent.kind == "shows":
            rows = self._call("VideoLibrary.GetTVShows", properties=["thumbnail", "art", "year"],
                              sort=TITLE_SORT).get("tvshows", [])
            return [Node("show", row["tvshowid"], row["label"], _art(row), _subtitle(row)) for row in rows]
        if parent.kind == "show":
            rows = self._call("VideoLibrary.GetSeasons", tvshowid=parent.id,
                              properties=["tvshowid", "season", "episode", "art", "thumbnail"]).get("seasons", [])
            return [Node("season", row["season"], row["label"], _art(row),
                         "{} Folgen".format(row.get("episode", 0)), parent.id)
                    for row in sorted(rows, key=lambda item: item["season"])
                    if row["season"] >= 0 and row.get("tvshowid") == parent.id]
        if parent.kind == "season":
            rows = self._call("VideoLibrary.GetEpisodes", tvshowid=parent.show_id, season=parent.id,
                              properties=VIDEO_FIELDS + ["tvshowid", "season", "episode", "title"],
                              sort={"method": "episode", "order": "ascending"}).get("episodes", [])
            episodes = []
            for row in rows:
                if row.get("tvshowid") != parent.show_id or row.get("season") != parent.id:
                    continue
                subtitle = " · ".join(filter(None, ("Folge {}".format(row["episode"]), _subtitle(row))))
                episodes.append(Node("episode", row["episodeid"], row.get("title") or row["label"],
                                     _art(row), subtitle, parent.show_id))
            return episodes
        raise LibraryError("Unbekannte Bibliotheksansicht.")

    def _media_details(self, kind, media_id, playback=False):
        if type(media_id) is not int or media_id <= 0:
            raise LibraryError("Ungültiger Bibliothekseintrag.")
        extra = ["file", "resume"] if playback else []
        if kind == "movie":
            result = self._call("VideoLibrary.GetMovieDetails", movieid=media_id, properties=["setid", "set"] + extra)
            row = result.get("moviedetails", {})
        elif kind == "episode":
            result = self._call("VideoLibrary.GetEpisodeDetails", episodeid=media_id,
                                properties=["tvshowid", "showtitle", "season"] + extra)
            row = result.get("episodedetails", {})
        else:
            raise LibraryError("Dieser Eintrag ist kein Video.")
        if not isinstance(row, dict) or row.get(kind + "id") != media_id:
            raise LibraryError("Dieses Video ist nicht mehr verfügbar.")
        return row

    @staticmethod
    def _matches_root(root, kind, row):
        if not valid_root(root):
            return False
        if root["kind"] == "set" and kind == "movie":
            return row.get("setid") == root["id"] and row.get("set") == root["label"]
        return (root["kind"] == "show" and kind == "episode"
                and row.get("tvshowid") == root["id"] and row.get("showtitle") == root["label"])

    def contains_file(self, root, path):
        """Resolve a direct remote file against members of this one locked root."""
        try:
            self.check_root(root)
            if root["kind"] == "set":
                rows = self._call("VideoLibrary.GetMovies", filter={"setid": root["id"]},
                                  properties=["file", "setid"]).get("movies", [])
                parent_field = "setid"
            else:
                rows = self._call("VideoLibrary.GetEpisodes", tvshowid=root["id"],
                                  properties=["file", "tvshowid"]).get("episodes", [])
                parent_field = "tvshowid"
            return any(row.get(parent_field) == root["id"] and row.get("file") == path
                       for row in rows)
        except LibraryError:
            return False

    def permits_playback(self, root, kind, media_id):
        try:
            return self._matches_root(root, kind, self._media_details(kind, media_id))
        except LibraryError:
            return False

    def play(self, node, parent, root):
        self.playing_file = ""
        # Membership may have changed since the rows were drawn.
        row = self._media_details(node.kind, node.id, playback=True)
        if root and not self._matches_root(root, node.kind, row):
            raise LibraryError("Dieses Video liegt ausserhalb des Kiosks.")
        if parent.kind == "season":
            valid = (node.kind == "episode" and row.get("tvshowid") == parent.show_id
                     and row.get("season") == parent.id)
        elif parent.kind == "set":
            valid = node.kind == "movie" and row.get("setid") == parent.id
        else:
            valid = parent.kind == "movies" and node.kind == "movie"
        if not valid:
            raise LibraryError("Dieses Video ist nicht mehr in der Auswahl.")
        path = row.get("file")
        if not isinstance(path, str) or not path:
            raise LibraryError("Für dieses Video ist keine Datei verfügbar.")
        resume = row.get("resume") or {}
        self.player(node, path, resume.get("position", 0), resume.get("total", 0))
        self.playing_file = path
