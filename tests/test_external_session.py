import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons" / "script.tacto"))
from resources.lib.external_session import ExternalSession, current_video, in_scope
from resources.lib.library import Library
from test_domain import KodiFixture


class RemoteVideoTests(unittest.TestCase):
    def test_player_id_comes_from_active_video(self):
        requests = []
        def execute(raw):
            req = json.loads(raw)
            requests.append(req)
            payload = ([{"playerid": 0, "type": "audio"}, {"playerid": 6, "type": "video"}]
                       if req["method"] == "Player.GetActivePlayers" else {"item": {"file": "/one.mp4"}})
            return json.dumps({"result": payload})

        self.assertEqual(current_video(execute), {"file": "/one.mp4"})
        self.assertEqual(requests[1]["params"]["playerid"], 6)

    def test_unknown_file_needs_exact_membership_of_set_or_show(self):
        lib = Library(KodiFixture().execute)
        for scope, ok, denied in [
            ({"kind": "set", "id": 11, "label": "Disney"}, "/movies/a.mkv", "/movies/b.mkv"),
            ({"kind": "show", "id": 21, "label": "Bluey"}, "/tv/31.mkv", "/tv/33.mkv")
        ]:
            with self.subTest(scope=scope):
                self.assertTrue(in_scope(lib, scope, {"type": "unknown", "file": ok}))
                self.assertFalse(in_scope(lib, scope, {"file": denied}))
                self.assertFalse(in_scope(lib, scope, {"file": ok + ".bak"}))

    def test_external_replacement_is_adopted_once_without_restarting_media(self):
        surface = Mock(mode="browse")
        surface.player.isPlayingVideo.return_value = True
        surface.store.root.return_value = None
        session = ExternalSession(Mock())
        item = {"file": "/remote/A", "title": "A"}
        with patch("resources.lib.external_session.current_video", return_value=item):
            for index in range(3):
                if index == 2:
                    item.update(file="/remote/B", title="B")
                session.next_poll = 0
                session.poll(surface)
                surface.mode = "player"
        self.assertEqual([call.args for call in surface.enter_player.call_args_list],
                         [("A", "/remote/A"), ("B", "/remote/B")])
        surface.player.play.assert_not_called()
        surface.player.stop.assert_not_called()

    def test_foreign_remote_item_never_enters_touch_player(self):
        surface = Mock(mode="browse")
        surface.store.root.return_value = {"kind": "set", "id": 11, "label": "Disney"}
        surface.player.isPlayingVideo.return_value = True
        surface.library.permits_playback.return_value = False
        session = ExternalSession(Mock())
        with patch("resources.lib.external_session.current_video",
                   return_value={"type": "movie", "id": 2, "file": "/movies/b.mkv"}):
            session.poll(surface)
        surface.enter_player.assert_not_called()
