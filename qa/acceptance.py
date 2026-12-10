"""Exercise installed Kodi packages in a fresh 1280x720 X server. All UI input is external."""

import base64
import hashlib
import json
import shutil
import subprocess
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
from fixtures import configure_content, generate_media, settings

PROFILE = Path.home() / ".kodi"
USERDATA = PROFILE / "userdata"
MEDIA = Path.home() / "media"
RESULTS = Path.home() / "results"
PROPS = ["View", "Title", "Locked", "Page", "PinStep", "Transport", *(f"Entry.{i}" for i in range(6))]
ADMIN = (1148, 52)
BACK = (96, 52)
PIN = "4826"


def event(name, **values):
    with (RESULTS / "events.jsonl").open("a") as stream:
        print(json.dumps({"event": name, "timestamp": time.time(), **values}), file=stream)
    print(name, flush=True)


def rpc(method, **params):
    data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    auth = base64.b64encode(b"tacto-qa:local-fixture").decode()
    request = urllib.request.Request("http://127.0.0.1:8080/jsonrpc", data,
                                     {"Content-Type": "application/json", "Authorization": "Basic " + auth})
    with urllib.request.urlopen(request, timeout=5) as response:
        result = json.load(response)
    if "error" in result:
        raise RuntimeError(f"{method}: {result['error']}")
    return result["result"]


def wait_for(name, callback, seconds=20):
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        try:
            last = callback()
            if last:
                return last
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last = str(exc)
        time.sleep(0.12)
    raise AssertionError(f"Timed out: {name} (last result {last!r})")


def observe():
    labels = [f"Window(Home).Property(Tacto.{prop})" for prop in PROPS]
    values = rpc("XBMC.GetInfoLabels", labels=labels)
    return {prop: values.get(label, "") for prop, label in zip(PROPS, labels)}


def expect(**wanted):
    def match():
        state = observe()
        return state if all(state[prop] == val for prop, val in wanted.items()) else None
    try:
        state = wait_for(str(wanted), match)
    except AssertionError as exc:
        raise AssertionError(f"{exc}; observed {observe()}") from exc
    event("view", **state)
    return state


def tap(x, y):
    # Exactly one down/up pair. Regression to focus-only selection must time out.
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "mousedown", "1",
                    "sleep", ".08", "mouseup", "1"], check=True)
    time.sleep(.15)


def entries(state):
    return [state[f"Entry.{index}"] for index in range(6) if state[f"Entry.{index}"]]


def choose(label):
    index = entries(observe()).index(label)
    tap(241 + 398 * (index % 3), 298 + 208 * (index // 3))


def screenshot(name, required_word=None):
    time.sleep(.5)
    path = RESULTS / f"{name}.png"
    subprocess.run(["scrot", "-o", str(path)], check=True)
    with Image.open(path) as img:
        assert img.size == (1280, 720), img.size
        assert img.convert("L").entropy() > 0.7, f"{name}: blank or near-blank frame"
    if required_word:
        detected = subprocess.check_output(
            ["tesseract", str(path), "stdout", "--psm", "11"], text=True,
            stderr=subprocess.DEVNULL)
        (RESULTS / f"{name}.txt").write_text(detected)
        assert required_word.casefold() in detected.casefold(), (name, required_word, detected)
    event("capture", filename=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def type_pin(pin):
    for digit in pin:
        pos = "123456789x0".index(digit)
        tap((492, 640, 788)[pos % 3], (283, 361, 439, 517)[pos // 3])
    tap(788, 517)


def lock(kind):
    tap(*ADMIN)
    expect(View="pin", PinStep="new")
    type_pin(PIN)
    expect(View="pin", PinStep="confirm")
    type_pin(PIN)
    return expect(View=kind, Locked="true")


def unlock():
    tap(*ADMIN)
    expect(View="pin", PinStep="unlock")
    type_pin(PIN)
    return expect(View="home", Locked="false")


def back_key():
    subprocess.run(["xdotool", "key", "Escape"], check=True)
    time.sleep(.3)


def assert_scope(kind, title, allowed, after_restart=False):
    # Back, context tap, and a long press on the header may never expose Kodi's settings/Home.
    back_key()
    tap(*BACK)
    subprocess.run(["xdotool", "mousemove", "750", "115", "click", "3",
                    "mousedown", "1", "sleep", "1.1", "mouseup", "1"], check=True)
    time.sleep(.3)
    view = expect(View=kind, Title=title, Locked="true")
    assert set(entries(view)) == set(allowed), entries(view)
    blocked = ["Window.IsActive(settings)", "Window.IsActive(contextmenu)",
               "Window.IsActive(shutdownmenu)", "Window.IsActive(addonbrowser)"]
    active = rpc("XBMC.GetInfoBooleans", booleans=blocked)
    assert not any(active.values()), active
    suffix = "-restarted" if after_restart else ""
    screenshot(f"{kind}-restricted{suffix}", title)


def is_playing(title):
    for player in rpc("Player.GetActivePlayers"):
        if player["type"] == "video":
            item = rpc("Player.GetItem", playerid=player["playerid"], properties=["title"])["item"]
            if item.get("title") == title:
                return True
    return False


class Kodi:
    def __init__(self):
        self.proc = None
        self.run_number = 0

    def start(self, skin):
        settings(USERDATA, skin)
        self.run_number += 1
        with (RESULTS / f"kodi-process-{self.run_number}.log").open("w") as output:
            self.proc = subprocess.Popen(["kodi", "--standalone", "--windowing=x11", "-fs"],
                                         stdout=output, stderr=subprocess.STDOUT)

        def ready():
            if self.proc.poll() is not None:
                raise RuntimeError(f"Kodi exited with status {self.proc.returncode}")
            return rpc("JSONRPC.Ping") == "pong"
        wait_for("Kodi JSON-RPC", ready, seconds=100)
        version = rpc("Application.GetProperties", properties=["version"])["version"]
        assert version["major"] == 21, version
        event("kodi-start", version=version, skin=skin)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            rpc("Application.Quit")
            self.proc.wait(timeout=45)
        self.save_log()

    def save_log(self):
        logfile = PROFILE / "temp" / "kodi.log"
        if logfile.exists():
            shutil.copy(logfile, RESULTS / f"kodi-{self.run_number}.log")


def install():
    # Deliberately unpack only the release ZIPs into Kodi's add-ons directory.
    # The Kodi add-on manager performs discovery and enables their declared dependencies.
    addons = PROFILE / "addons"
    addons.mkdir(parents=True)
    for addon in ("script.tacto", "skin.tacto"):
        archive, = Path("/packages").glob(f"{addon}-*.zip")
        with ZipFile(archive) as package:
            assert all(name.split("/")[0] == addon and ".." not in Path(name).parts
                       for name in package.namelist())
            assert f"{addon}/addon.xml" in package.namelist()
            package.extractall(addons)
        event("installed-archive", archive=archive.name, sha256=hashlib.sha256(archive.read_bytes()).hexdigest())


def test(kodi):
    if PROFILE.exists():
        raise RuntimeError("Use the disposable VM runner with a fresh profile.")
    USERDATA.mkdir(parents=True)
    install()
    generate_media(MEDIA, USERDATA)
    kodi.start("skin.estuary")
    for addon in ("script.tacto", "skin.tacto"):
        rpc("Addons.SetAddonEnabled", addonid=addon, enabled=True)
        assert rpc("Addons.GetAddonDetails", addonid=addon, properties=["enabled"])["addon"]["enabled"]
    kodi.stop()

    configure_content(USERDATA, MEDIA)
    kodi.start("skin.tacto")
    expect(View="home", Locked="false")
    rpc("VideoLibrary.Scan", showdialogs=False)
    wait_for("fixture movies", lambda: len(rpc("VideoLibrary.GetMovies").get("movies", [])) == 8, 100)
    wait_for("fixture episodes", lambda: len(rpc("VideoLibrary.GetEpisodes").get("episodes", [])) == 4, 100)
    screenshot("01-home", "Film")
    tap(*ADMIN)
    wait_for("unlocked Kodi settings", lambda: rpc("XBMC.GetInfoBooleans",
             booleans=["Window.IsActive(settings)"])["Window.IsActive(settings)"])
    screenshot("01-settings")
    tap(195, 637)
    expect(View="home", Locked="false")
    choose("Filme")
    movies = expect(View="movies", Page="1")
    assert len(entries(movies)) == 6, movies
    tap(1164, 668)
    page_two = expect(View="movies", Page="2")
    assert len(entries(page_two)) == 2 and not set(entries(page_two)).intersection(entries(movies))
    tap(1032, 668)
    expect(View="movies", Page="1")
    tap(*BACK)
    expect(View="home")
    choose("Filmsets")
    expect(View="sets")
    choose("Disney")
    expect(View="set", Title="Disney")
    lock("set")
    assert_scope("set", "Disney", ["Moon Harbour", "Paper Boats"])
    choose("Moon Harbour")
    wait_for("scoped movie playback", lambda: is_playing("Moon Harbour"))
    expect(View="player")
    if observe()["Transport"] != "true":
        tap(640, 360)
    expect(View="player", Transport="true")
    tap(1140, 649)
    player_id, = [p["playerid"] for p in rpc("Player.GetActivePlayers") if p["type"] == "video"]

    def player_value(key):
        return rpc("Player.GetProperties", playerid=player_id, properties=[key])[key]

    wait_for("touch pause", lambda: player_value("speed") == 0)
    tap(640, 596)
    wait_for("touch seek to midpoint", lambda: 42 <= player_value("percentage") <= 58)
    before_skip = player_value("percentage")
    tap(914, 649)
    wait_for("touch skip forward 10 seconds", lambda: 8 < player_value("percentage") - before_skip < 14)
    tap(356, 649)
    wait_for("touch skip back 10 seconds", lambda: abs(player_value("percentage") - before_skip) < 3)
    screenshot("02-movie-playback")
    tap(135, 649)
    expect(View="set", Title="Disney", Locked="true")
    wait_for("playback stopped", lambda: not rpc("Player.GetActivePlayers"))
    outside = next(row for row in rpc("VideoLibrary.GetMovies")["movies"] if row["label"] == "Quiet Roads")
    rpc("Player.Open", item={"movieid": outside["movieid"]})
    # RPC queues the request. Allow it to launch before measuring the watchdog's final state.
    time.sleep(2)
    wait_for("guard stops unrelated movie", lambda: not rpc("Player.GetActivePlayers"), seconds=5)
    expect(View="set", Title="Disney", Locked="true")

    kodi.stop()
    kodi.start("skin.tacto")
    assert_scope("set", "Disney", ["Moon Harbour", "Paper Boats"], after_restart=True)
    tap(*ADMIN)
    expect(View="pin", PinStep="unlock")
    type_pin("1111")
    # Wrong code may leave the pad open for a retry or close it.
    if observe()["View"] == "pin":
        tap(*BACK)
    expect(View="set", Title="Disney", Locked="true")
    unlock()
    choose("Serien")
    expect(View="shows")
    choose("Bluey")
    state = expect(View="show", Title="Bluey")
    seasons = entries(state)
    assert len(seasons) == 2, seasons
    lock("show")
    assert_scope("show", "Bluey", seasons)
    for season, episode in zip(seasons, ("Garden Game", "Summer Rain")):
        choose(season)
        state = expect(View="season", Locked="true")
        assert entries(state) == [episode], state
        screenshot("03-season-" + episode.split()[0].lower(), episode.split()[0])
        choose(episode)
        wait_for("scoped episode playback", lambda: is_playing(episode))
        expect(View="player")
        back_key()
        expect(View="season", Locked="true")
        tap(*BACK)
        expect(View="show", Title="Bluey", Locked="true")
    kodi.stop()
    kodi.start("skin.tacto")
    assert_scope("show", "Bluey", seasons, after_restart=True)
    unlock()
    kodi.stop()
    skin_errors = [line for logfile in RESULTS.glob("kodi-[0-9]*.log")
                   for line in logfile.read_text(errors="replace").splitlines()
                   if "Unable to load window XML" in line and "/skin.tacto/" in line]
    assert not skin_errors, "\n".join(skin_errors)
    (RESULTS / "passed.json").write_text(json.dumps({
        "status": "passed", "display": "X11 1280x720", "input": "XTest pointer",
        "scopes": ["Disney", "Bluey"], "kodi_major": 21,
        "screenshots": sorted(path.name for path in RESULTS.glob("*.png"))
    }, indent=2))


if __name__ == "__main__":
    RESULTS.mkdir()
    kodi = Kodi()
    try:
        test(kodi)
    except Exception:
        traceback.print_exc()
        kodi.save_log()
        # Preserve pixels even on blank-screen and RPC failures.
        subprocess.run(["scrot", "-o", str(RESULTS / "failure.png")], check=False)
        raise
