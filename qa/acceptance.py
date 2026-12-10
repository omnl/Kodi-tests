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
from fixtures import MOON_PLOT, configure_content, generate_media, settings

PROFILE = Path.home() / ".kodi"
USERDATA = PROFILE / "userdata"
MEDIA = Path.home() / "media"
RESULTS = Path.home() / "results"
PROPS = [
    "View", "Guarded", "Transport", "Scrubbing", "PreviewKind", "PreviewTime",
    "PreviewPercent", "PreviewImage", "SeekFeedback", "SeekSide", "SeekInput",
]
PIN = "4826"
HEADER_ACTION = (1247, 33)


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


def screenshot(name, required_word=None, label_box=None):
    time.sleep(.5)
    path = RESULTS / f"{name}.png"
    subprocess.run(["scrot", "-o", str(path)], check=True)
    with Image.open(path) as img:
        assert img.size == (1280, 720), img.size
        assert img.convert("L").entropy() > 0.7, f"{name}: blank or near-blank frame"
    if required_word:
        source = path
        if label_box:
            # Full-screen sparse-text OCR can skip small labels in a settings
            # row. Read that rendered label in isolation at text-line scale.
            with Image.open(path) as image:
                region = image.crop(label_box).convert("L")
            region = region.resize((region.width * 3, region.height * 3))
            region = region.point(lambda value: 0 if value > 138 else 255)
            source = RESULTS / f"{name}-label.png"
            region.save(source)
        detected = subprocess.check_output(
            ["tesseract", str(source), "stdout", "--psm", "7" if label_box else "11"], text=True,
            stderr=subprocess.DEVNULL)
        (RESULTS / f"{name}.txt").write_text(detected)
        assert required_word.casefold() in detected.casefold(), (name, required_word, detected)
    event("capture", filename=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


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
        rgb = image.convert("RGB")
        # The decoder marker can be the same colour in the fullscreen frame.
        # Verify the preview is actually framed at the finger's position.
        for offset, y in ((5, 450), (25, 550)):
            border = rgb.getpixel((x + offset, y))
            assert max(abs(a - b) for a, b in zip(border, (27, 39, 51))) <= 12, (name, "card", border)
        patch = rgb.crop((x + 36, 409, x + 52, 425))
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
        if not all(state[field] for field in ("PreviewTime", "PreviewPercent", "PreviewImage")):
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


def active(condition):
    return rpc("XBMC.GetInfoBooleans", booleans=[condition])[condition]


def label(name):
    return rpc("XBMC.GetInfoLabels", labels=[name])[name]


def native_window(name, *parameters):
    target = {"window": name}
    if parameters:
        target["parameters"] = list(parameters)
    rpc("GUI.ActivateWindow", **target)
    wait_for(name, lambda: active(f"Window.IsActive({name})"))


def expect_native_home():
    wait_for("native Tacto home", lambda: active("Window.IsActive(home)") and
             rpc("Settings.GetSettingValue", setting="lookandfeel.skin")["value"] == "skin.tacto" and
             label("Window(Home).Property(Tacto.Guarded)") in ("false", "true"))


def provision(kodi):
    install()
    generate_media(MEDIA, USERDATA)
    kodi.start("skin.estuary")
    for addon in ("script.tacto", "skin.tacto"):
        rpc("Addons.SetAddonEnabled", addonid=addon, enabled=True)
        assert rpc("Addons.GetAddonDetails", addonid=addon, properties=["enabled"])["addon"]["enabled"]
    log = PROFILE / "temp/kodi.log"
    wait_for("started Tacto service", lambda: "[script.tacto] Service monitor ready" in
             log.read_text(errors="replace"))
    kodi.stop()
    configure_content(USERDATA, MEDIA)
    kodi.start("skin.tacto")
    expect_native_home()
    assert not active("Skin.HasSetting(kioskmode)")
    rpc("VideoLibrary.Scan", showdialogs=False)
    wait_for("sample films", lambda: len(rpc("VideoLibrary.GetMovies").get("movies", [])) == 8, 100)
    wait_for("sample episodes", lambda: len(rpc("VideoLibrary.GetEpisodes").get("episodes", [])) == 4, 100)
    wait_for("completed library scan", lambda: not active("Library.IsScanningVideo"))
    # Estuary chooses the home widgets when the window XML is loaded. Boot
    # the now-indexed profile just as the operator's provisioned VM will.
    kodi.stop()
    kodi.start("skin.tacto")
    expect_native_home()
    wait_for("populated native posters on home", lambda: active("Integer.IsGreater(Container(5200).NumItems,0)")
             and label("Container(5200).ListItem.Art(poster)"), 35)


def test_movie_information():
    movies = rpc("VideoLibrary.GetMovies", properties=["year", "plot", "cast", "genre", "director", "art"])["movies"]
    movie, = [row for row in movies if row["label"] == "Moon Harbour"]
    assert movie["year"] == 2024 and movie["plot"] == MOON_PLOT, movie
    assert "Adventure" in movie["genre"] and "Alex Rivers" in movie["director"], movie
    assert any(actor["name"] == "Robin Vale" for actor in movie["cast"]), movie
    assert all(movie["art"].get(key) for key in ("poster", "fanart")), movie
    native_window("videos", "videodb://movies/titles/")
    wait_for("native movie list", lambda: active("Container.Content(movies)"))
    # The stock list starts at its remembered entry, possibly the parent folder.
    for _ in range(len(movies) + 2):
        previous = label("ListItem.Label")
        if previous == movie["label"]:
            break
        rpc("Input.Down")
        wait_for("next native list item", lambda: label("ListItem.Label") != previous)
    assert label("ListItem.Title") == movie["label"], label("ListItem.Label")
    screenshot("02-native-movie-list", "Harbour")
    rpc("Input.ContextMenu")
    wait_for("standard context menu", lambda: active("Window.IsActive(contextmenu)"))
    rpc("Input.Back")
    wait_for("close native context menu", lambda: not active("Window.IsActive(contextmenu)"))
    wait_for("native information button", lambda: active("Control.IsVisible(19203)"))
    tap(*HEADER_ACTION)
    wait_for("native video info", lambda: active("Window.IsActive(movieinformation)"))
    assert label("ListItem.Plot") == MOON_PLOT
    assert label("ListItem.Art(poster)") and label("Window(home).Property(infobackground)")
    screenshot("03-movie-information", "lighthouse")
    # The fixture poster includes a gold sun. Measure its actual presentation
    # at the left of the film information dialog, after the artwork loader runs.
    with Image.open(RESULTS / "03-movie-information.png") as image:
        poster = image.convert("RGB").crop((50, 110, 385, 610)).resize((84, 125))
        sun = sum(abs(r - 224) < 22 and abs(g - 195) < 22 and abs(b - 139) < 22
                  for r, g, b in poster.getdata())
        assert sun > 150, f"Missing fixture poster on screen ({sun} matching pixels)"
    event("native-metadata", title=movie["label"], year=movie["year"], artwork=sorted(movie["art"]))
    rpc("Input.Back")
    wait_for("return to films", lambda: active("Container.Content(movies)") and
             not active("Window.IsActive(movieinformation)"))
    shows = rpc("VideoLibrary.GetTVShows")["tvshows"]
    show = next(row for row in shows if row["label"] == "Bluey")
    native_window("videos", f"videodb://tvshows/titles/{show['tvshowid']}/")
    wait_for("native season browser", lambda: active("Container.Content(seasons)"))
    screenshot("04-tv-seasons")
    native_window("home")


def test_player():
    start_external("movie", "Moon Harbour")
    wait_for("movie started through JSON-RPC", lambda: is_playing("Moon Harbour"))
    expect(View="player")
    show_transport()
    player_id, = [p["playerid"] for p in rpc("Player.GetActivePlayers") if p["type"] == "video"]

    def player_value(key):
        return rpc("Player.GetProperties", playerid=player_id, properties=[key])[key]

    tap(1140, 649)
    wait_for("pause icon", lambda: player_value("speed") == 0)
    test_scrub(player_value)
    before = player_value("percentage")
    double_tap(1010, 310)
    wait_for("double tap right", lambda: 8 < player_value("percentage") - before < 14)
    double_tap(260, 310)
    wait_for("double tap left", lambda: abs(player_value("percentage") - before) < 3)
    show_transport()
    screenshot("05-touch-player")
    tap(1193, 61)
    wait_for("native video options", lambda: active("Window.IsActive(videoosd)"))
    screenshot("05-native-player-options")
    rpc("Player.Stop", playerid=player_id)
    wait_for("playback stopped", lambda: not rpc("Player.GetActivePlayers"))
    start_external("movie", "Paper Boats", by_file=True)
    wait_for("playing second movie", lambda: is_playing("Paper Boats", str(MEDIA / "movies/Paper Boats/Paper Boats.mkv")))
    expect(View="player")
    show_transport()
    test_live_preview(player_value)
    rpc("Player.Stop", playerid=player_id)
    # The RPC player can disappear before Kodi finishes closing its fullscreen
    # window and the touch dialog. Let the original Home window resume input
    # before sending the next independent window command.
    home_since = None

    def home_has_input():
        nonlocal home_since
        conditions = ["Window.IsActive(home)", "Window.IsVisible(fullscreenvideo)", "Window.IsVisible(videoosd)",
                      "System.HasActiveModalDialog", "Control.IsVisible(9000)"]
        gui = rpc("XBMC.GetInfoBooleans", booleans=conditions)
        if (gui[conditions[0]] and gui[conditions[4]] and not any(gui[k] for k in conditions[1:4])
                and not rpc("Player.GetActivePlayers") and not label("Window(Home).Property(Tacto.View)")):
            now = time.monotonic()
            if home_since is None:
                home_since = now
            return now - home_since >= .6
        home_since = None
        return False

    wait_for("native Home received input again after fullscreen playback", home_has_input)


def enter_pin(pin):
    wait_for("numeric PIN dialog", lambda: active("Window.IsVisible(numericinput)"))
    subprocess.run(["xdotool", "key", "--clearmodifiers", "--delay", "120", *pin, "Return"], check=True)
    time.sleep(.5)


def test_kiosk(kodi):
    native_window("skinsettings")
    wait_for("kiosk setting in General", lambda: active("Control.IsVisible(19200)"))
    screenshot("06-skin-settings", "Kiosk", label_box=(320, 90, 530, 137))
    tap(780, 115)
    enter_pin(PIN)
    enter_pin(PIN)
    wait_for("kiosk enabled", lambda: active("Skin.HasSetting(kioskmode)") and observe()["Guarded"] == "true")
    native_window("home")
    wait_for("top unlock icon", lambda: active("Control.IsVisible(19201)"))
    screenshot("07-kiosk-home")
    # The kiosk protects editing. Navigation and playback in other sections
    # still work, including standard external Player.Open calls.
    native_window("videos", "videodb://tvshows/titles/")
    wait_for("TV library with kiosk on", lambda: active("Container.Content(tvshows)"))
    rpc("GUI.ActivateWindow", window="skinsettings")
    wait_for("kiosk closes editing settings", lambda: active("Window.IsActive(home)") and
             not active("Window.IsActive(skinsettings)"))
    start_external("episode", "Summer Rain")
    wait_for("episode in kiosk", lambda: is_playing("Summer Rain"))
    time.sleep(2)
    assert is_playing("Summer Rain")
    player_id, = [p["playerid"] for p in rpc("Player.GetActivePlayers") if p["type"] == "video"]
    rpc("Player.Stop", playerid=player_id)
    wait_for("episode stopped", lambda: not rpc("Player.GetActivePlayers"))
    kodi.stop()
    kodi.start("skin.tacto")
    expect_native_home()
    wait_for("persisted kiosk", lambda: active("Skin.HasSetting(kioskmode)") and active("Control.IsVisible(19201)"))
    tap(*HEADER_ACTION)
    enter_pin("1111")
    wait_for("wrong PIN returned to browser", lambda: not active("Window.IsVisible(numericinput)"))
    assert active("Skin.HasSetting(kioskmode)")
    tap(*HEADER_ACTION)
    enter_pin(PIN)
    wait_for("kiosk unlocked", lambda: not active("Skin.HasSetting(kioskmode)") and observe()["Guarded"] == "false")
    native_window("settings")
    screenshot("08-native-settings")


def test(kodi):
    if PROFILE.exists():
        raise RuntimeError("Use the disposable VM runner with a fresh profile.")
    USERDATA.mkdir(parents=True)
    provision(kodi)
    screenshot("01-native-home")
    failures = []
    for name, scenario in (("library", test_movie_information), ("player", test_player),
                           ("kiosk", lambda: test_kiosk(kodi))):
        try:
            scenario()
        except Exception as error:
            failures.append(f"{name}: {error}")
            traceback.print_exc()
            subprocess.run(["scrot", "-o", str(RESULTS / f"failure-{name}.png")], check=False)
            # A failed touch or an open native dialog in one scenario must not
            # hide independent playback or kiosk regressions in the same build.
            for player in rpc("Player.GetActivePlayers"):
                rpc("Player.Stop", playerid=player["playerid"])
            kodi.stop()
            kodi.start("skin.tacto")
            expect_native_home()
    kodi.stop()
    if failures:
        raise AssertionError("\n".join(failures))
    errors = [line for path in RESULTS.glob("kodi-[0-9]*.log")
              for line in path.read_text(errors="replace").splitlines()
              if "Unable to load window XML" in line and "skin.tacto" in line]
    assert not errors, "\n".join(errors)
    (RESULTS / "passed.json").write_text(json.dumps({
        "display": "X11 1280x720", "input": "XTest and native Kodi actions", "kodi_major": 21,
        "checks": ["native home", "metadata and poster", "fanart", "TV seasons", "native context menu",
                   "external playback", "double tap", "indexed and live scrub", "optional PIN kiosk"],
        "screenshots": sorted(path.name for path in RESULTS.glob("*.png")),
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
