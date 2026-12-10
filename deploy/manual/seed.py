"""Build a frozen, indexed sample library at the final guest filesystem paths."""
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa"))
from acceptance import Kodi, MEDIA, PROFILE, RESULTS, USERDATA, expect, install, rpc, wait_for
from fixtures import configure_content, generate_media, write_xml


def main():
    USERDATA.mkdir(parents=True)
    RESULTS.mkdir()
    install()
    generate_media(MEDIA, USERDATA)
    (USERDATA / "addon_data/script.tacto/input-trace.flag").unlink()

    kodi = Kodi()
    kodi.start("skin.estuary")
    for addon in ("script.tacto", "skin.tacto"):
        rpc("Addons.SetAddonEnabled", addonid=addon, enabled=True)
        assert rpc("Addons.GetAddonDetails", addonid=addon, properties=["enabled"])["addon"]["enabled"]
    wait_for("service ready", lambda: "[script.tacto] Service monitor ready" in
             (PROFILE / "temp/kodi.log").read_text(errors="replace"))
    kodi.stop()

    configure_content(USERDATA, MEDIA)
    kodi.start("skin.tacto")
    expect(View="home", Locked="false")
    rpc("VideoLibrary.Scan", showdialogs=False)
    wait_for("sample films", lambda: len(rpc("VideoLibrary.GetMovies").get("movies", [])) == 8, 100)
    wait_for("sample episodes", lambda: len(rpc("VideoLibrary.GetEpisodes").get("episodes", [])) == 4, 100)
    wait_for("scanner finished", lambda: not rpc("XBMC.GetInfoBooleans",
             booleans=["Library.IsScanningVideo"])["Library.IsScanningVideo"])
    kodi.stop()

    # Credentials used in the disposable builder never become guest credentials.
    config = USERDATA / "guisettings.xml"
    settings = ET.parse(config).getroot()
    setting = settings.find("setting[@id='services.webserverpassword']")
    if setting is None:
        raise RuntimeError("Missing Kodi web server setting after clean shutdown")
    setting.text = ""
    write_xml(config, settings)
    subprocess.run(["tar", "-cf", str(Path.home() / "seed.tar"), "-C", str(Path.home()),
                    ".kodi/addons", ".kodi/userdata", "media"], check=True)


if __name__ == "__main__":
    main()
