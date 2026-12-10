"""Build a frozen, indexed sample library at the final guest filesystem paths."""
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa"))
from acceptance import Kodi, RESULTS, USERDATA, provision
from fixtures import write_xml


def main():
    USERDATA.mkdir(parents=True)
    RESULTS.mkdir()
    kodi = Kodi()
    provision(kodi)
    kodi.stop()
    (USERDATA / "addon_data/script.tacto/input-trace.flag").unlink(missing_ok=True)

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
