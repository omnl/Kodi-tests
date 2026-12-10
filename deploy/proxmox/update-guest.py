#!/usr/bin/env python3
"""Apply a packaged Tacto pair to the existing test VM's Kodi home."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from xml.etree import ElementTree
from zipfile import ZipFile

ADDONS = ("script.tacto", "skin.tacto")
STATE = Path("/var/lib/tacto-manual")
MANUAL = Path("/opt/tacto/deploy/manual")
COMPOSE = ("docker", "compose", "-f", str(MANUAL / "compose.yaml"))
CONSOLE = "tacto-console.service"


def run(*args):
    return subprocess.run(args, cwd=MANUAL, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def packages(directory):
    entries = {}
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ((script\.tacto|skin\.tacto)-(\d+\.\d+\.\d+)\.zip)", line)
        if not match:
            raise ValueError("Unexpected checksum entry")
        digest, name, addon, version = match.groups()
        path = directory / name
        if addon in entries or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Invalid checksum for {addon}")
        with ZipFile(path) as archive:
            for member in archive.namelist():
                parts = member.split("/")
                if len(parts) < 2 or parts[0] != addon or any(p in ("", ".", "..") for p in parts):
                    raise ValueError(f"Unexpected package path in {name}")
            manifest = ElementTree.fromstring(archive.read(f"{addon}/addon.xml"))
            if manifest.get("id") != addon or manifest.get("version") != version:
                raise ValueError(f"Invalid add-on manifest in {name}")
        entries[addon] = (path, version)
    if set(entries) != set(ADDONS) or entries[ADDONS[0]][1] != entries[ADDONS[1]][1]:
        raise ValueError("Both matching Tacto packages are required")
    return entries


def rpc(method, **params):
    output = run(*COMPOSE, "exec", "-T", "kodi", "python3", "/opt/tacto/demo/rpc.py", method, json.dumps(params))
    return json.loads(output)["result"]


def native_kodi(versions):
    # The 0.1 release used a separate library window and a per-collection lock.
    return tuple(map(int, versions["script.tacto"].split("."))) >= (0, 2, 0)


def wait_for_tacto(versions=None, locked=None):
    end = time.monotonic() + 55
    guarded = "Window(Home).Property(Tacto.Guarded)"
    while time.monotonic() < end:
        try:
            gui = rpc("GUI.GetProperties", properties=["skin"])
            enabled = {}
            for addon in ADDONS:
                item = rpc("Addons.GetAddonDetails", addonid=addon, properties=["version", "enabled"])["addon"]
                if item["enabled"]:
                    enabled[addon] = item["version"]
            if set(enabled) == set(ADDONS) and gui["skin"]["id"] == "skin.tacto":
                if native_kodi(enabled):
                    guard = rpc("XBMC.GetInfoLabels", labels=[guarded])[guarded]
                    kiosk_setting = "Skin.HasSetting(kioskmode)"
                    setting = rpc("XBMC.GetInfoBooleans", booleans=[kiosk_setting])[kiosk_setting]
                    ready = guard == ("true" if setting else "false")
                else:
                    view = "Window(Home).Property(Tacto.View)"
                    old_lock = "Window(Home).Property(Tacto.Locked)"
                    props = rpc("XBMC.GetInfoLabels", labels=[view, old_lock, guarded])
                    guard = props[guarded]
                    ready = guard in ("true", "false") and guard == props[old_lock] and props[view] not in ("", "error")
                if ready and (versions is None or enabled == versions) and (locked is None or guard == locked):
                    return enabled, guard
        except (subprocess.CalledProcessError, ValueError, KeyError):
            pass
        time.sleep(1)
    raise RuntimeError("Kodi did not report the expected Tacto versions, active skin and kiosk state")


def stop():
    run("systemctl", "stop", CONSOLE)
    run(*COMPOSE, "stop", "kodi")


def start(versions=None, locked=None):
    # Verify Kodi and its guard before reopening the graphical console.
    run(*COMPOSE, "up", "-d", "--no-build", "--no-recreate", "--wait", "--wait-timeout", "150", "kodi")
    wait_for_tacto(versions, locked)
    run("systemctl", "start", CONSOLE)


def exchange(left, right):
    # Debian Linux renameat2(RENAME_EXCHANGE) activates both add-ons together.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(left), -100, os.fsencode(right), 2):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(left))


def write_atomic(path, value):
    temp = path.with_suffix(".new")
    temp.write_text(value + "\n")
    temp.replace(path)


def recover(home, work):
    committed = work / "committed"
    journal = work / "snapshot.json"
    if committed.exists():
        write_atomic(STATE / "addons-revision", committed.read_text().strip())
    else:
        if journal.exists():
            print("Restoring previous Tacto packages and Kodi settings", flush=True)
            before = json.loads(journal.read_text())
            stop()
            addons = home / ".kodi/addons"
            userdata = home / ".kodi/userdata"
            if addons.stat().st_ino != before["addons_inode"]:
                exchange(addons, work / "addons")
            if userdata.stat().st_ino != before["userdata_backup_inode"]:
                exchange(userdata, work / "userdata")
            start(before["versions"], before["locked"])
        else:
            # Interrupted during staging, before either live directory was changed.
            start()
    # Removing an unfinished tree is retryable once this journal is gone.
    journal.unlink(missing_ok=True)
    shutil.rmtree(work)


def update(revision):
    base = (MANUAL.parents[1] / ".tacto-revision").read_text().strip()
    if not re.fullmatch("[a-f0-9]{40}", base) or (STATE / "ready").read_text().strip() != base:
        raise RuntimeError("Expected an initialized Tacto test VM")
    entries = packages(Path(__file__).resolve().parent)
    container = run(*COMPOSE, "ps", "-a", "-q", "kodi")
    mounts = json.loads(run("docker", "inspect", "-f", "{{json .Mounts}}", container))
    mount, = [m for m in mounts if m["Destination"] == "/home/runner" and m["Type"] == "volume"]
    home = Path(mount["Source"])
    addons, userdata = home / ".kodi/addons", home / ".kodi/userdata"
    if any(p.resolve() != p or not p.is_dir() for p in (home, addons, userdata)):
        raise ValueError("Expected the provisioned Kodi volume and profile directories")
    work = home / ".tacto-addon-update"
    if work.exists() or work.is_symlink():
        if work.is_symlink() or work.stat().st_uid != 0 or not work.is_dir():
            raise RuntimeError("Unexpected add-on update workspace")
        recover(home, work)
    versions, locked = wait_for_tacto()
    work.mkdir(mode=0o700)
    try:
        stop()
        # Keep the media outside the checkpoint. Reflinks and hard links keep the
        # temporary disk use small on installations with a larger library.
        run("cp", "-a", "--reflink=auto", userdata, work / "userdata")
        run("cp", "-al", addons, work / "addons")
        for addon, (path, _) in entries.items():
            old = addons / addon
            if not old.is_dir() or old.is_symlink():
                raise ValueError(f"Expected installed add-on directory {addon}")
            dest = work / "addons" / addon
            shutil.rmtree(dest)
            with ZipFile(path) as archive:
                archive.extractall(work / "addons")
            owner = old.stat()
            run("chown", "-R", f"{owner.st_uid}:{owner.st_gid}", dest)
        write_atomic(work / "snapshot.json", json.dumps({"versions": versions, "locked": locked,
                     "addons_inode": addons.stat().st_ino, "userdata_backup_inode": (work / "userdata").stat().st_ino}))
        exchange(addons, work / "addons")
        target = {addon: value[1] for addon, value in entries.items()}
        # Each generation owns a different kiosk preference. A legacy Disney
        # scope must never switch on the optional global settings lock.
        expected_lock = locked if native_kodi(versions) == native_kodi(target) else None
        start(target, expected_lock)
        write_atomic(work / "committed", revision)
    except BaseException:
        recover(home, work)
        raise
    recover(home, work)
    print(f"Tacto {entries[ADDONS[0]][1]} active at {revision}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{40}", args.revision):
        parser.error("Expected a full Git commit ID")
    with (STATE / "addons-update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        update(args.revision)
