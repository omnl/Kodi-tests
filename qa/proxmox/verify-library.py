"""Run inside the provisioned Kodi container. Emit the actual IDs from this boot."""
import base64
import json
from pathlib import Path
import urllib.request


def rpc(method, **params):
    password = Path("/home/runner/.tacto-rpc-password").read_text().strip()
    credential = base64.b64encode(f"tacto-qa:{password}".encode()).decode("ascii")
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request("http://127.0.0.1:8080/jsonrpc", data=payload,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Basic {credential}"})
    with urllib.request.urlopen(request, timeout=8) as response:
        reply = json.load(response)
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]


version = rpc("Application.GetProperties", properties=["version"])["version"]
assert version["major"] == 21, version
titles = {item["label"]: item["setid"] for item in rpc("VideoLibrary.GetMovieSets")["sets"]}
disney = titles["Disney"]
movies = rpc("VideoLibrary.GetMovies", filter={"setid": disney})["movies"]
assert {movie["label"] for movie in movies} == {"Moon Harbour", "Paper Boats"}, movies
bluey = next(show["tvshowid"] for show in rpc("VideoLibrary.GetTVShows")["tvshows"]
             if show["label"] == "Bluey")
seasons = rpc("VideoLibrary.GetSeasons", tvshowid=bluey, properties=["season"])["seasons"]
assert {season["season"] for season in seasons if season["season"] >= 0} == {1, 2}, seasons
episode_counts = {}
for number in (1, 2):
    episodes = rpc("VideoLibrary.GetEpisodes", tvshowid=bluey, season=number,
                   properties=["season", "tvshowid"])["episodes"]
    assert episodes and all(ep["season"] == number and ep["tvshowid"] == bluey for ep in episodes)
    episode_counts[number] = len(episodes)
view = "Window(Home).Property(Tacto.View)"
home = rpc("XBMC.GetInfoLabels", labels=[view])[view]
assert home == "home", home
print(json.dumps({"kodi": version, "home": home, "disney": disney, "movies": sorted(m["label"] for m in movies),
                  "bluey": bluey, "seasons": episode_counts}, indent=2))
