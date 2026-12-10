"""Generate local test media and scanner inputs. Use only in the disposable QA profile."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


MOON_PLOT = "A lighthouse keeper follows the last boat home."
ART_PALETTES = {
    # Sky, sun, distance and foreground. Moon Harbour's gold sun also serves
    # as the independent pixel marker in the native information-dialog test.
    "Moon Harbour": ("#405979", "#e0c38b", "#2f565e", "#1a2b38"),
    "Paper Boats": ("#7bb6ba", "#fff2cf", "#377d85", "#184850"),
    "Quiet Roads": ("#c5a880", "#ffde88", "#806b61", "#473b38"),
    "Side Street": ("#b76f74", "#ffd296", "#935465", "#492c48"),
    "City Day": ("#df9c60", "#ffe9a8", "#90734b", "#51432e"),
    "Field Notes": ("#8fa67e", "#eee0a9", "#52785c", "#263f39"),
    "Open Skies": ("#799fc4", "#ffe6cd", "#527699", "#273d5d"),
    "Wild Water": ("#91b8cf", "#e4e9ff", "#4a719e", "#26364f"),
    "Bluey": ("#5b8092", "#fddeb7", "#4c677e", "#243d52"),
    "Outside Series": ("#a78fb4", "#f0cfbf", "#786182", "#44374f"),
}


def write_xml(path, root):
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def element(tag, **fields):
    root = ET.Element(tag)
    for key, value in fields.items():
        ET.SubElement(root, key).text = str(value)
    return root


def fixture_art(folder):
    title = folder.name
    sky, sun, distance, foreground = ART_PALETTES[title]
    image = Image.new("RGB", (480, 680), sky)
    draw = ImageDraw.Draw(image)
    sun_x = 98 if title == "Moon Harbour" else 18 + sum(title.encode()) % 138
    draw.ellipse((sun_x, 80, sun_x + 320, 400), fill=sun)
    draw.polygon([(0, 580), (310, 240), (480, 450), (480, 680), (0, 680)],
                 fill=distance)
    draw.polygon([(0, 672), (200, 445), (375, 552), (480, 472), (480, 680), (0, 680)],
                 fill=foreground)
    draw.rectangle((0, 555, 480, 680), fill=foreground)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 49)
    draw.multiline_text((26, 555), title.replace(" ", "\n", 1), font=font,
                        fill="#ffffff", spacing=1)
    image.save(folder / "poster.jpg", quality=90)
    backdrop = Image.new("RGB", (960, 540), sky)
    scenery = ImageDraw.Draw(backdrop)
    scenery.ellipse((640, 40, 810, 210), fill=sun)
    scenery.polygon([(0, 310), (300, 160), (510, 330), (730, 215), (960, 340),
                     (960, 540), (0, 540)], fill=distance)
    scenery.rectangle((0, 425, 960, 540), fill=foreground)
    backdrop.save(folder / "fanart.jpg", quality=90)


def generate_media(media, userdata):
    trace = userdata / "addon_data" / "script.tacto" / "input-trace.flag"
    trace.parent.mkdir(parents=True, exist_ok=True)
    trace.touch()
    media.mkdir()
    sources = ET.Element("sources")
    video = ET.SubElement(sources, "video")
    for kind in ("movies", "tvshows"):
        (media / kind).mkdir()
        source = ET.SubElement(video, "source")
        ET.SubElement(source, "name").text = kind
        ET.SubElement(source, "path", pathversion="1").text = str(media / kind) + "/"
    write_xml(userdata / "sources.xml", sources)

    clip = media / "testclip.mkv"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
        "testsrc2=size=320x180:rate=15", "-t", "90",
        "-vf", "drawbox=8:8:80:100:color=red:t=fill:enable='lt(t,45)',"
               "drawbox=8:8:80:100:color=blue:t=fill:enable='gte(t,45)'", "-c:v", "mpeg4", "-q:v", "9",
        "-threads", "1", str(clip)
    ], check=True)
    for title, movieset in [
        ("Moon Harbour", "Disney"), ("Paper Boats", "Disney"),
        ("Quiet Roads", "Other Collection"), ("Side Street", "Other Collection"),
        ("City Day", None), ("Field Notes", None), ("Open Skies", None), ("Wild Water", None)
    ]:
        folder = media / "movies" / title
        folder.mkdir()
        movie = element("movie", title=title, year=2024, premiered="2024-05-12",
                        genre="Adventure", director="Alex Rivers",
                        plot=MOON_PLOT if title == "Moon Harbour" else f"A day in the life of {title}.")
        movie.append(element("actor", name="Robin Vale", role="Harbourmaster"))
        if movieset:
            ET.SubElement(ET.SubElement(movie, "set"), "name").text = movieset
        fixture_art(folder)
        for artwork in ("poster", "fanart"):
            os.link(folder / f"{artwork}.jpg", folder / f"{title}-{artwork}.jpg")
        ET.SubElement(movie, "uniqueid", type="tacto", default="true").text = title
        write_xml(folder / f"{title}.nfo", movie)
        os.link(clip, folder / f"{title}.mkv")
    for series in ("Bluey", "Outside Series"):
        folder = media / "tvshows" / series
        folder.mkdir()
        fixture_art(folder)
        show = element("tvshow", title=series)
        ET.SubElement(show, "uniqueid", type="tacto", default="true").text = series
        write_xml(folder / "tvshow.nfo", show)
        for season, title in ((1, "Garden Game"), (2, "Summer Rain")):
            title = title if series == "Bluey" else f"Outside {season}"
            name = f"{series}.S{season:02}E01"
            episode = element("episodedetails", title=title, season=season, episode=1)
            write_xml(folder / f"{name}.nfo", episode)
            os.link(clip, folder / f"{name}.mkv")


    # Exercise the same optional index generator shipped with the release; other
    # titles deliberately have no sidecars and exercise the live-preview path.
    tools_dir = Path(__file__).resolve().parents[1] / "tools"
    generator = tools_dir / "generate_previews.py"
    if not generator.exists():
        generator = Path(__file__).with_name("generate_previews.py")
    movie = media / "movies" / "Moon Harbour" / "Moon Harbour.mkv"
    subprocess.run([sys.executable, str(generator), str(movie), "--interval", "2"], check=True)


def configure_content(userdata, media):
    # Kodi's JSON-RPC supports scanning but has no call for assigning a source's scraper.
    # Set only these two path rows after Kodi has shut down and created its own schema.
    database, = (userdata / "Database").glob("MyVideos[0-9]*.db")
    with sqlite3.connect(database) as db:
        for source in ("movies", "tvshows"):
            path = str(media / source) + "/"
            db.execute("DELETE FROM path WHERE strPath = ?", (path,))
            db.execute(
                "INSERT INTO path(strPath,strContent,strScraper,scanRecursive,"
                "useFolderNames,noUpdate,exclude) VALUES(?,?,?,?,?,?,?)",
                (path, source, "metadata.local", 1 if source == "movies" else 0, 0, 0, 0)
            )


def settings(userdata, skin):
    path = userdata / "guisettings.xml"
    root = ET.parse(path).getroot() if path.exists() else ET.Element("settings", version="2")
    # Kodi discards the entire file, including HTTP/RPC settings, if the
    # calibration container is absent on first boot (CDisplaySettings::Load).
    for tag in ("resolutions", "viewstates"):
        if root.find(tag) is None:
            ET.SubElement(root, tag)
    settings = {
        "services.esenabled": "false", "services.zeroconf": "false",
        "services.webserver": "true", "services.webserverport": "8080",
        "services.webserverusername": "tacto-qa", "services.webserverpassword": "local-fixture",
        "services.webserverauthentication": "true", "screensaver.mode": "",
        "powermanagement.displaysoff": "0",
        "lookandfeel.skin": skin, "input.enablemouse": "true",
        "videoplayer.autoplaynextitem": "",
        "videoscreen.screen": "0", "videoplayer.startfullscreen": "true"
    }
    for key, value in settings.items():
        item = root.find(f"setting[@id='{key}']")
        if item is None:
            item = ET.SubElement(root, "setting", id=key)
        item.attrib.pop("default", None)
        item.text = value
    write_xml(path, root)
