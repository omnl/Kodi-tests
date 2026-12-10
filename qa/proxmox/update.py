"""Migrate a real scoped 0.1.0 guest, then check native updates and recovery."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree

from console import Channel, click, kodi_rpc, wait_screen, wait_window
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


def legacy_pin(qmp):
    # Test keypad digits 4, 8, 2, 6, then Confirm.
    for x, y in [(492, 361), (640, 439), (640, 283), (788, 361), (788, 517)]:
        tap(qmp, x, y)


def configure(agent, qmp, enable):
    action = "kiosk-enable" if enable else "kiosk-disable"
    kodi_rpc(agent, "Addons.ExecuteAddon", addonid="script.tacto", params=[action], wait=False)
    for _ in range(2 if enable else 1):
        wait_window(agent, 10109)
        for key in ("3", "7", "1", "5", "ret"):
            qmp.command("send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 60})
            time.sleep(.15)
        time.sleep(.5)
    expect(agent, Guarded="true" if enable else "false")


def replace_once(source, before, after):
    text = source.read_text()
    assert text.count(before) == 1, source
    source.write_text(text.replace(before, after))


def main():
    work, results, seed, native = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    qga = work / "qga"
    keyless.wait_ready(qga, seed, Channel)
    with closing(Channel(qga)) as agent, closing(Channel(work / "qmp", qmp=True)) as qmp:
        keyless.verify(agent, results)
        wait_screen(qmp, results, "legacy", ["filmsets", "serien"])
        tap(qmp, 640, 298)
        expect(agent, View="sets")
        tap(qmp, 241, 298)
        expect(agent, View="set", Title="Disney")
        tap(qmp, 1148, 52)
        expect(agent, PinStep="new")
        legacy_pin(qmp)
        expect(agent, PinStep="confirm")
        legacy_pin(qmp)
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

    service = repo / "addons/script.tacto/service.py"
    replace_once(service, "home = xbmcgui.Window(10000)", 'home = xbmcgui.Window(10000)\n    home.setProperty("Tacto.UpdateProbe", "loaded")')
    manifests = [repo / "addons" / addon / "addon.xml" for addon in ("script.tacto", "skin.tacto")]
    old_version = ElementTree.parse(manifests[0]).getroot().attrib["version"]
    prefix, patch = old_version.rsplit(".", 1)
    new_version = f"{prefix}.{int(patch) + 1}"
    for manifest in manifests:
        tree = ElementTree.parse(manifest)
        tree.getroot().set("version", new_version)
        if manifest == manifests[1]:
            tree.getroot().set("name", "Tacto QA patch")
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

    apply(native, "update-migration.log", True, profile="console")
    with closing(Channel(qga)) as agent, closing(Channel(work / "qmp", qmp=True)) as qmp:
        wait_window(agent, 10000)
        expect(agent, Guarded="false")
        wait_screen(qmp, results, "migrated", ["movies", "music"], sidebar=True)
        assert kodi_rpc(agent, "VideoLibrary.GetMovieDetails", movieid=movie,
                        properties=["userrating"])["moviedetails"]["userrating"] == 8
        # A former movie-set lock is retired. Opt in to the new lock separately.
        configure(agent, qmp, enable=True)

    def preserved():
        with closing(Channel(qga)) as agent:
            wait_window(agent, 10000)
            expect(agent, Guarded="true", UpdateProbe="loaded")
            gui = kodi_rpc(agent, "GUI.GetProperties", properties=["skin"])
            assert gui["skin"]["name"] == "Tacto QA patch", gui
            for addon in ("skin.tacto", "script.tacto"):
                item = kodi_rpc(agent, "Addons.GetAddonDetails", addonid=addon, properties=["version"])["addon"]
                assert item["version"] == new_version, item
            details = kodi_rpc(agent, "VideoLibrary.GetMovieDetails", movieid=movie, properties=["userrating"])
            assert details["moviedetails"]["userrating"] == 8, details
            for path, revision in [("/var/lib/tacto-manual/ready", seed),
                                   ("/var/lib/tacto-manual/addons-revision", updated)]:
                assert keyless.checked(agent, ["/usr/bin/cat", path]).strip() == revision, path

    apply(updated, "update-first.log", True)
    preserved()
    apply(updated, "update-repeat.log", True)
    preserved()
    replace_once(service, "def run():", "def run():\n    return  # fixture: native kiosk service never starts")
    broken = commit("Exercise rollback after a failed service startup")
    apply(broken, "update-rollback.log", False)
    rollback = (results / "update-rollback.log").read_text()
    assert "Restoring previous Tacto" in rollback, "Broken fixture never reached guest rollback"
    preserved()

    with closing(Channel(qga)) as agent, closing(Channel(work / "qmp", qmp=True)) as qmp:
        configure(agent, qmp, enable=False)
    (results / "update.json").write_text(json.dumps({
        "legacy_seed": seed, "migration": native, "installed": updated, "rolled_back_from": broken,
        "retained_movie_rating": 8, "legacy_scope": "retired on update",
        "native_kiosk": "opt-in and original native PIN preserved across update and rollback",
        "same_revision_repeat": "passed", "native_version_before": old_version, "native_version_after": new_version,
        "runtime_probes": ["skin name", "Python service marker"],
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
