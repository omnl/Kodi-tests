import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons" / "script.tacto"))
from resources.lib.library import Library, LibraryError, play_windowed
from resources.lib.navigation import Navigator, Node
from resources.lib.state import StateError, StateStore


class KodiFixture:
    """Kodi-shaped responses, including same-name groups and an unrelated show."""
    def __init__(self):
        self.movies = [
            dict(movieid=1, setid=11, set="Disney", label="Film A", file="/movies/a.mkv",
                 resume={"position": 18.5, "total": 92.0}),
            dict(movieid=2, setid=12, set="Disney", label="Film B", file="/movies/b.mkv"),
        ]
        self.sets = [dict(setid=11, label="Disney"), dict(setid=12, label="Disney")]
        self.shows = [dict(tvshowid=21, label="Bluey"), dict(tvshowid=22, label="Andere Serie")]
        self.seasons = [dict(tvshowid=21, season=n, label="Staffel {}".format(n)) for n in (-1, 0, 1, 2)]
        self.episodes = [dict(episodeid=n, tvshowid=show_id, season=season, episode=1,
                              showtitle=show_label, label=label, file="/tv/{}.mkv".format(n))
                         for n, show_id, show_label, season, label in [
                             (30, 21, "Bluey", 0, "Special"), (31, 21, "Bluey", 1, "Spielen"),
                             (32, 21, "Bluey", 2, "Schwimmen"), (33, 22, "Andere Serie", 1, "Fremd")]]
        self.calls = []

    def execute(self, payload):
        req = json.loads(payload)
        method = req["method"].removeprefix("VideoLibrary.")
        params = req["params"]
        self.calls.append((method, params))
        partial = {
            "GetMovies": ("movies", self.movies), "GetMovieSets": ("sets", self.sets),
            "GetTVShows": ("tvshows", self.shows), "GetSeasons": ("seasons", self.seasons),
            "GetEpisodes": ("episodes", self.episodes),
        }
        detail = {
            "GetMovieDetails": ("moviedetails", self.movies, "movieid"),
            "GetMovieSetDetails": ("setdetails", self.sets, "setid"),
            "GetTVShowDetails": ("tvshowdetails", self.shows, "tvshowid"),
            "GetEpisodeDetails": ("episodedetails", self.episodes, "episodeid"),
        }
        if method in partial:
            key, rows = partial[method]
            # Deliberately return an over-broad result set. The adapter must also
            # check membership from each row before presenting a filtered list.
            return json.dumps({"result": {key: rows}})
        key, rows, id_key = detail[method]
        for row in rows:
            if row[id_key] == params[id_key]:
                return json.dumps({"result": {key: row}})
        return json.dumps({"error": {"code": -32100}})


class KioskNavigationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = StateStore(directory.name)
        self.kodi = KodiFixture()
        self.player = Mock()
        self.library = Library(self.kodi.execute, self.player)
        self.nav = Navigator(self.library, self.store)

    def enter(self, kind, id):
        row = next(row for row in self.nav.children() if (row.kind, row.id) == (kind, id))
        self.nav.activate(row)
        return row

    def lock(self, category, kind, id):
        self.enter(category, 0)
        self.enter(kind, id)
        self.assertTrue(self.nav.can_lock)
        self.nav.lock("4826")

    def test_set_root_duplicate_titles_and_one_tap_playback(self):
        self.lock("sets", "set", 11)
        self.assertFalse(self.nav.back())
        self.assertFalse(self.nav.can_lock)
        rows = self.nav.children()
        self.assertEqual(["Film A"], [x.label for x in rows])
        self.assertEqual("play", self.nav.activate(rows[0]))
        self.player.assert_called_once_with(rows[0], "/movies/a.mkv", 18.5, 92.0)
        self.assertEqual(11, self.nav.current.id)
        self.assertIn(("GetMovies", {"properties": ["thumbnail", "art", "runtime", "resume", "playcount",
                                                     "year", "setid"],
                                     "sort": {"method": "label", "order": "ascending"},
                                     "filter": {"setid": 11}}), self.kodi.calls)

    def test_show_allows_seasons_and_specials_clamps_history_across_restart(self):
        self.lock("shows", "show", 21)
        self.assertEqual([0, 1, 2], [x.id for x in self.nav.children()])
        self.enter("season", 0)
        self.enter("episode", 30)
        self.assertTrue(self.nav.back())
        self.enter("season", 2)
        self.enter("episode", 32)
        self.assertTrue(self.nav.back())
        self.assertFalse(self.nav.back())
        restored = Navigator(self.library, self.store)
        self.assertEqual((True, False, 21), (restored.locked, restored.can_back, restored.current.id))
        self.assertEqual([0, 1, 2], [x.id for x in restored.children()])

    def test_stale_or_forged_selection_cannot_open_foreign_video(self):
        self.lock("sets", "set", 11)
        row = self.nav.children()[0]
        with self.assertRaises(ValueError):
            self.nav.activate(Node("movie", 2, row.label))
        self.kodi.movies[0]["setid"] = 12
        with self.assertRaises(LibraryError):
            self.nav.activate(row)
        self.player.assert_not_called()
        self.assertEqual([], self.nav.children())

    def test_stale_episode_moved_into_different_season(self):
        self.lock("shows", "show", 21)
        self.enter("season", 1)
        row = self.nav.children()[0]
        self.kodi.episodes[1]["season"] = 2
        with self.assertRaises(LibraryError):
            self.nav.activate(row)
        self.player.assert_not_called()

    def test_daemon_video_membership_and_missing_root(self):
        self.lock("shows", "show", 21)
        root = self.store.root()
        self.assertTrue(self.library.permits_playback(root, "episode", 30))
        for kind, media_id in [("episode", 33), ("movie", 1), ("episode", 99), ("file", 31),
                               ("episode", True), ("episode", -1)]:
            self.assertFalse(self.library.permits_playback(root, kind, media_id))
        self.kodi.shows.clear()
        with self.assertRaises(LibraryError):
            self.nav.children()
        self.assertTrue(self.nav.locked)
        self.assertFalse(self.nav.back())

    def test_stale_unlocked_navigator_observes_another_interpreters_lock(self):
        stale = Navigator(self.library, self.store)
        row = stale.children()[0]
        self.lock("shows", "show", 21)
        with self.assertRaises(ValueError):
            stale.activate(row)
        self.assertEqual("show", stale.current.kind)
        self.assertFalse(stale.back())

    def test_pin_unlock_cooldown_survives_restart(self):
        self.lock("sets", "set", 11)
        self.assertNotIn("4826", [str(value) for value in json.loads(self.store.path.read_text()).values()])
        with patch("resources.lib.state.time.time", return_value=100):
            for _ in range(5):
                self.assertFalse(self.nav.unlock("0000"))
            self.nav = Navigator(self.library, self.store)
            self.assertFalse(self.nav.unlock("4826"))
        with patch("resources.lib.state.time.time", return_value=130):
            self.assertTrue(self.nav.unlock("4826"))
        self.assertFalse(self.nav.locked)
        self.assertEqual("home", self.nav.current.kind)
        self.assertEqual("home", Navigator(self.library, self.store).current.kind)

    def test_corrupt_state_does_not_enable_unlocked_navigation_or_get_replaced(self):
        for data in ["", "}{", "{}", "false", '{"version":2}']:
            with self.subTest(data=data):
                self.store.path.write_text(data)
                with self.assertRaises(StateError):
                    Navigator(self.library, self.store)
                with self.assertRaises(StateError):
                    self.nav.back()
                with self.assertRaises(StateError):
                    self.store.lock({"kind": "show", "id": 21, "label": "Bluey"}, "5555")
                self.assertEqual(data, self.store.path.read_text())

    def test_failed_atomic_replace_retains_previous_lock(self):
        self.lock("sets", "set", 11)
        previous = self.store.path.read_bytes()
        with patch("resources.lib.state.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(StateError):
                self.nav.unlock("1111")
        self.assertEqual(previous, self.store.path.read_bytes())
        self.assertTrue(self.nav.locked)

    def test_pin_format_and_invalid_scope(self):
        root = {"kind": "set", "id": 11, "label": "Disney"}
        for pin in ["", "123", "0" * 13, "٠١٢٣", 1234]:
            with self.assertRaises(ValueError):
                self.store.lock(root, pin)
        with self.assertRaises(ValueError):
            self.nav.lock("1234")
        self.assertIsNone(self.store.root())

    def test_windowed_player_carries_database_identity_and_resume_position(self):
        xbmc = Mock()
        xbmcgui = Mock()
        node = Node("episode", 31, "Spielen")
        with patch.dict(sys.modules, xbmc=xbmc, xbmcgui=xbmcgui):
            play_windowed(node, "/tv/31.mkv", 18.5, 92.0)
        item = xbmcgui.ListItem.return_value
        item.getVideoInfoTag().setDbId.assert_called_once_with(31)
        item.getVideoInfoTag().setMediaType.assert_called_once_with("episode")
        item.setProperty.assert_called_once_with("StartOffset", "18.5")
        xbmc.Player().play.assert_called_once_with("/tv/31.mkv", item, windowed=True)
