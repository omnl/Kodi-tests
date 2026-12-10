"""Exercise the operator's updater on the already running, locked console-only VM."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree

from console import Channel, click, kodi_rpc, wait_screen
import keyless


def expect(agent, **expected):
    labels = {f"Window(Home).Property(Tacto.{name})": value for name, value in expected.items()}
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        actual = kodi_rpc(agent, "XBMC.GetInfoLabels", labels=list(labels))
        if actual == labels:
            return
        time.sleep(.4)
    raise AssertionError(f"Expected Kodi labels {labels!r}, got {actual!r}")


def tap(qmp, x, y):
    click(qmp, (1280, 720), (x, y))
    time.sleep(.2)


def pin(qmp):
    # Test keypad digits 4, 8, 2, 6, then Confirm.
    for x, y in [(492, 361), (640, 439), (640, 283), (788, 361), (788, 517)]:
        tap(qmp, x, y)


def replace_once(source, before, after):
    text = source.read_text()
    assert text.count(before) == 1, source
    source.write_text(text.replace(before, after))


def main():
    work, results, seed = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    qga = work / "qga"
    with closing(Channel(qga)) as agent, closing(Channel(work / "qmp", qmp=True)) as qmp:
        tap(qmp, 640, 298)
        expect(agent, View="sets")
        tap(qmp, 241, 298)
        expect(agent, View="set", Title="Disney")
        tap(qmp, 1148, 52)
        expect(agent, PinStep="new")
        pin(qmp)
        expect(agent, PinStep="confirm")
        pin(qmp)
        expect(agent, View="set", Locked="true", Guarded="true", Trail="Kiosk")
        movies = kodi_rpc(agent, "VideoLibrary.GetMovies")["movies"]
        movie = next(item["movieid"] for item in movies if item["label"] == "Moon Harbour")
        kodi_rpc(agent, "VideoLibrary.SetMovieDetails", movieid=movie, userrating=8)

    # Two unpublished commits in a temporary checkout simulate the next patch
    # release and a broken development build with that same version.
    repo = work / "update-repo"
    subprocess.run(["git", "clone", "-q", "--local", ".", str(repo)], check=True)
    def commit(message):
        subprocess.run(["git", "-c", "user.name=CI", "-c", "user.email=qa@localhost",
                        "commit", "-qam", message], cwd=repo, check=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    skin = repo / "addons/skin.tacto/xml/Home.xml"
    replace_once(skin, "<controls>", "<onload>SetProperty(Tacto.UpdateSkin,loaded,home)</onload>\n  <controls>")
    script = repo / "addons/script.tacto/resources/lib/browser.py"
    replace_once(script, 'self.put("Trail", "Kiosk" if locked', 'self.put("Trail", "Kiosk Update" if locked')
    manifests = [repo / "addons" / addon / "addon.xml" for addon in ("script.tacto", "skin.tacto")]
    old_version = ElementTree.parse(manifests[0]).getroot().attrib["version"]
    prefix, patch = old_version.rsplit(".", 1)
    new_version = f"{prefix}.{int(patch) + 1}"
    for manifest in manifests:
        tree = ElementTree.parse(manifest)
        tree.getroot().set("version", new_version)
        if manifest == manifests[1]:
            tree.find("requires/import[@addon='script.tacto']").set("version", new_version)
        tree.write(manifest, encoding="utf-8", xml_declaration=True)
    updated = commit("Exercise a new add-on version")
    (work / "qm").symlink_to(Path(__file__).with_name("qm-test").resolve())

    def apply(revision, log, success, profile="console (1c/1536MiB/16GiB)"):
        env = [f"TACTO_TEST_PROFILE={profile}", f"PATH={work}:{os.environ['PATH']}", f"TACTO_QGA={qga}", f"TACTO_SEED={seed}",
               "GIT_CONFIG_COUNT=1", "GIT_CONFIG_KEY_0=safe.directory", f"GIT_CONFIG_VALUE_0={repo}"]
        cmd = ["sudo", "-n", "env", *env, "bash", str(repo / "deploy/proxmox/update-addons.sh"),
               "--revision", revision]
        with (results / log).open("w") as stream:
            result = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT, timeout=660)
        if (result.returncode == 0) != success:
            raise RuntimeError((results / log).read_text()[-3500:])

    def preserved():
        with closing(Channel(qga)) as agent:
            expect(agent, View="set", Title="Disney", Locked="true", Guarded="true", Trail="Kiosk Update",
                   UpdateSkin="loaded")
            for addon in ("skin.tacto", "script.tacto"):
                item = kodi_rpc(agent, "Addons.GetAddonDetails", addonid=addon, properties=["version"])["addon"]
                assert item["version"] == new_version, item
            details = kodi_rpc(agent, "VideoLibrary.GetMovieDetails", movieid=movie, properties=["userrating"])
            assert details["moviedetails"]["userrating"] == 8, details
            for path, revision in [("/var/lib/tacto-manual/ready", seed),
                                   ("/var/lib/tacto-manual/addons-revision", updated)]:
                assert keyless.checked(agent, ["/usr/bin/cat", path]).strip() == revision, path

    apply(updated, "update-first.log", True, profile="console")
    preserved()
    with closing(Channel(work / "qmp", qmp=True)) as qmp:
        wait_screen(qmp, results, "updated", ["update", "disney", "moon", "paper"])
    apply(updated, "update-repeat.log", True)
    preserved()
    service = repo / "addons/script.tacto/service.py"
    replace_once(service, "def run():", "def run():\n    return  # fixture: guard never starts")
    broken = commit("Exercise rollback after a failed guard startup")
    apply(broken, "update-rollback.log", False)
    rollback = (results / "update-rollback.log").read_text()
    assert "Restoring previous Tacto" in rollback, "Broken fixture never reached guest rollback"
    preserved()

    with closing(Channel(qga)) as agent, closing(Channel(work / "qmp", qmp=True)) as qmp:
        tap(qmp, 1148, 52)
        expect(agent, PinStep="unlock")
        pin(qmp)
        expect(agent, View="home", Locked="false")
    (results / "update.json").write_text(json.dumps({
        "seed": seed, "installed": updated, "rolled_back_from": broken, "retained_movie_rating": 8,
        "kiosk": "Disney lock persisted, original PIN unlocked", "same_revision_repeat": "passed",
        "version_before": old_version, "version_after": new_version,
        "runtime_probes": ["skin Home.xml", "Python browser label"],
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
