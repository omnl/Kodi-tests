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

from PIL import Image, ImageOps, ImageStat
from fixtures import configure_content, generate_media, settings

PROFILE = Path.home() / ".kodi"
USERDATA = PROFILE / "userdata"
MEDIA = Path.home() / "media"
RESULTS = Path.home() / "results"
PROPS = [
    "View", "Title", "Heading", "Locked", "Page", "PinStep", "Transport",
    "Scrubbing", "PreviewKind", "PreviewTime", "PreviewPercent", "PreviewImage", "SeekFeedback", "SeekSide", "SeekInput",
    *(f"Entry.{i}" for i in range(6))
]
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


def is_playing(title, expected_file=None):
    for player in rpc("Player.GetActivePlayers"):
        if player["type"] == "video":
            item = rpc("Player.GetItem", playerid=player["playerid"], properties=["title", "file"])["item"]
            if expected_file:
                return item.get("file") == expected_file
            return item.get("title") == title
    return False


def start_external(kind, title, by_file=False):
    collection = "Movies" if kind == "movie" else "Episodes"
    result = rpc("VideoLibrary.Get" + collection, properties=["title", "file"])
    row, = [row for row in result[collection.lower()] if row.get("title") == title]
    item = {"file": row["file"]} if by_file else {kind + "id": row[kind + "id"]}
    rpc("Player.Open", item=item)
    return row["file"]


def external_player(kind, title, locked, by_file=False):
    filename = start_external(kind, title, by_file=by_file)
    wait_for("external media identity " + title, lambda: is_playing(title, filename))
    # The guard can take an observation tick to reject an item. Verify the allowed
    # replacement remains playing and is titled in the actual touch transport.
    expect(View="player", Heading=title, Locked=locked)
    time.sleep(.8)
    assert is_playing(title, filename), title


def show_transport():
    if observe()["Transport"] != "true":
        tap(640, 360)
    return expect(View="player", Transport="true")


def double_tap(x, y):
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "mousedown", "1", "sleep", ".04",
                    "mouseup", "1", "sleep", ".09", "mousedown", "1", "sleep", ".04",
                    "mouseup", "1"], check=True)


def assert_preview_pixels(name, state, channel):
    # Sample two different decoder positions inside the moving thumbnail. Using
    # its encoded color marker excludes overlays, generic posters and stale frames.
    x = round(max(42, min(962, 52 + 1176 * float(state["PreviewPercent"]) / 100 - 138)))
    with Image.open(RESULTS / (name + ".png")) as image:
        patch = image.convert("RGB").crop((x + 36, 409, x + 52, 425))
        channels = ImageStat.Stat(patch).mean
        others = [value for index, value in enumerate(channels) if index != channel]
        assert channels[channel] > 140 and channels[channel] > max(others) + 65, (name, channels)
        # Isolate just the caption: the image border above it can otherwise be
        # interpreted as extra digits even when the time is visibly correct.
        timestamp = image.crop((x + 70, 529, x + 206, 567)).convert("L")
        timestamp = timestamp.resize((408, 114))
        timestamp = timestamp.point(lambda px: 0 if px > 165 else 255)
        timestamp = ImageOps.expand(timestamp, border=15, fill=255)
        # Keep the pixel-level observation alongside the full frame.
        crop = RESULTS / (name + "-time.png")
        timestamp.save(crop)
    read = subprocess.check_output(["tesseract", str(crop), "stdout", "--psm", "7",
                                    "-c", "tessedit_char_whitelist=0123456789:"],
                                   stderr=subprocess.DEVNULL, text=True).strip()
    assert read.replace(" ", "") == state["PreviewTime"], (name, read, state["PreviewTime"])


def capture_held_preview(name, fraction, kind, channel):
    # XTest can finish sending motion before Kodi drains its queue. Only compare
    # pixels against an observation from the final pointer position that stayed
    # constant on both sides of capture. OCR still has to match to the second.
    fields = ("View", "Scrubbing", "PreviewKind", "PreviewImage", "PreviewPercent", "PreviewTime")
    last_visual_mismatch = None

    def capture_if_settled():
        nonlocal last_visual_mismatch
        state = observe()
        if state["View"] != "player" or state["Scrubbing"] != "true" or state["PreviewKind"] != kind:
            return None
        if not state["PreviewTime"] or not state["PreviewPercent"] or (kind == "frame" and not state["PreviewImage"]):
            return None
        if abs(float(state["PreviewPercent"]) - 100 * fraction) > .25:
            return None
        screenshot(name)
        after = observe()
        if any(state[field] != after[field] for field in fields):
            return None
        # Kodi can report the new seek position while the video plane still
        # displays the previous decoded frame. Keep the pointer held until both
        # the movie marker and its visible caption match this observation.
        try:
            assert_preview_pixels(name, state, channel)
        except AssertionError as mismatch:
            last_visual_mismatch = str(mismatch)
            return None
        return state

    try:
        return wait_for(f"rendered {kind} preview at {100 * fraction:.0f}%", capture_if_settled, 15)
    except AssertionError as error:
        raise AssertionError(f"{error}; last visual mismatch {last_visual_mismatch}") from error


def drag_timeline(start, end):
    command = ["xdotool"]
    for step in range(1, 13):
        x = round(start + (end - start) * step / 12)
        command.extend(["mousemove", str(x), "596", "sleep", ".045"])
    subprocess.run(command, check=True)


def test_scrub(player_value):
    before = player_value("percentage")
    previous_frame = None
    previous_x = 640
    subprocess.run(["xdotool", "mousemove", "640", "596", "sleep", ".12", "mousedown", "1",
                    "sleep", ".12"], check=True)
    try:
        for fraction, channel in ((.30, 0), (.70, 2)):
            x = round(52 + 1176 * fraction)
            drag_timeline(previous_x, x)
            previous_x = x

            name = f"scrub-{round(fraction * 100)}"
            state = capture_held_preview(name, fraction, "frame", channel)
            assert previous_frame != state["PreviewImage"], state
            previous_frame = state["PreviewImage"]
            seconds = sum(int(part) * 60**exponent for exponent, part in
                          enumerate(reversed(state["PreviewTime"].split(":"))))
            assert abs(seconds - 90 * fraction) < 3, state
            assert abs(player_value("percentage") - before) <= 1, "Position changed before release"
            event("held-scrub-frame", position=seconds, percent=state["PreviewPercent"])
    except Exception:
        event("scrub-failure-before-release", **observe())
        screenshot("scrub-failure-before-release")
        raise
    finally:
        subprocess.run(["xdotool", "mouseup", "1"], check=True)
    expect(View="player", Scrubbing="false")
    wait_for("release commits target", lambda: 66 <= player_value("percentage") <= 74)
    assert player_value("speed") == 0, "Scrubbing resumed paused playback"


def test_live_preview(player_value):
    # Without an index, the moving thumbnail uses Kodi's own video decoder.
    tap(1140, 649)
    wait_for("pause before live scrub", lambda: player_value("speed") == 0)
    previous_x = 640
    subprocess.run(["xdotool", "mousemove", "640", "596", "sleep", ".12", "mousedown", "1",
                    "sleep", ".12"], check=True)
    try:
        for x, fraction, channel in ((405, .30, 0), (875, .70, 2)):
            drag_timeline(previous_x, x)
            previous_x = x
            expect(View="player", Scrubbing="true", PreviewKind="live")
            wait_for("live preview seek", lambda: abs(player_value("percentage") - fraction * 100) < 4)
            name = f"live-scrub-{round(fraction * 100)}"
            capture_held_preview(name, fraction, "live", channel)
    except Exception:
        event("scrub-failure-before-release", **observe())
        screenshot("scrub-failure-before-release")
        raise
    finally:
        subprocess.run(["xdotool", "mouseup", "1"], check=True)
    expect(View="player", Scrubbing="false")
    wait_for("release live target", lambda: 66 <= player_value("percentage") <= 74)
    assert player_value("speed") == 0

    # When the user starts a drag during playback, only the duration of the
    # live preview is paused. The prior test covers an already-paused session.
    tap(1140, 649)
    wait_for("unpause before live drag", lambda: player_value("speed") == 1)
    subprocess.run(["xdotool", "mousemove", "875", "596", "sleep", ".12", "mousedown", "1",
                    "sleep", ".12"], check=True)
    try:
        drag_timeline(875, 405)
        expect(View="player", Scrubbing="true", PreviewKind="live")
        wait_for("running stream pauses only during preview", lambda: player_value("speed") == 0)
        wait_for("running preview at target", lambda: 26 < player_value("percentage") < 34)
        held = capture_held_preview("live-scrub-playing", .30, "live", 0)
        event("running-scrub-held", position=held["PreviewTime"])
    finally:
        subprocess.run(["xdotool", "mouseup", "1"], check=True)
    expect(View="player", Scrubbing="false")
    wait_for("running stream resumes at target", lambda: player_value("speed") == 1 and
             26 < player_value("percentage") < 38)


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
    # Enabling the service spawns an independent Python interpreter. A fixture
    # restart before that interpreter has registered its abort monitor can race
    # Kodi's process shutdown, even after SetAddonEnabled acknowledges success.
    log = PROFILE / "temp" / "kodi.log"
    wait_for("enabled service has registered its shutdown monitor", lambda:
             "[script.tacto] Service monitor ready" in log.read_text(errors="replace"))
    kodi.stop()

    configure_content(USERDATA, MEDIA)
    kodi.start("skin.tacto")
    expect(View="home", Locked="false")
    rpc("VideoLibrary.Scan", showdialogs=False)
    wait_for("fixture movies", lambda: len(rpc("VideoLibrary.GetMovies").get("movies", [])) == 8, 100)
    wait_for("fixture episodes", lambda: len(rpc("VideoLibrary.GetEpisodes").get("episodes", [])) == 4, 100)
    screenshot("01-home", "Film")
    external_player("movie", "Quiet Roads", "false")
    show_transport()
    screenshot("external-unlocked", "Quiet")
    back_key()
    expect(View="home", Locked="false")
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
    show_transport()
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
    test_scrub(player_value)
    before_double_tap = player_value("percentage")
    double_tap(1010, 310)
    wait_for("double tap right +10 seconds", lambda: 8 < player_value("percentage") - before_double_tap < 14)
    double_tap(260, 310)
    wait_for("double tap left -10 seconds", lambda: abs(player_value("percentage") - before_double_tap) < 3)
    show_transport()
    screenshot("02-movie-playback")
    external_player("movie", "Paper Boats", "true", by_file=True)
    show_transport()
    screenshot("external-set-replacement", "Paper")
    test_live_preview(player_value)
    show_transport()
    tap(135, 649)
    expect(View="set", Title="Disney", Locked="true")
    wait_for("playback stopped", lambda: not rpc("Player.GetActivePlayers"))
    external_player("movie", "Moon Harbour", "true")
    start_external("movie", "Quiet Roads")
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
        if episode == "Garden Game":
            external_player("episode", "Summer Rain", "true")
            show_transport()
            screenshot("external-episode-replacement", "Summer")
        back_key()
        expect(View="season", Title=season, Locked="true")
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
