"""Launch the interactive Kodi display; initialize an empty persistent home once."""

import base64
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from xml.etree import ElementTree as ET


USER_HOME = Path.home()
PROFILE = USER_HOME / ".kodi"
RPC_SECRET = USER_HOME / ".tacto-rpc-password"
READY = Path("/tmp/tacto-desktop-ready")
STOP = threading.Event()


def write_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(handle.name, path)


def initialize():
    installed = USER_HOME / ".tacto-installed"
    if installed.exists():
        if not (PROFILE / "userdata/guisettings.xml").is_file() or not RPC_SECRET.is_file():
            raise RuntimeError("The initialized Tacto volume is incomplete. Restore the profile from backup.")
        return
    staging = USER_HOME / ".tacto-installing"
    if not staging.exists():
        if any((USER_HOME / name).exists() for name in (".kodi", "media", RPC_SECRET.name)):
            raise RuntimeError("This home already contains unmanaged data. Attach an empty volume for the demo.")
        staging.mkdir(mode=0o700)

    # A killed first boot can leave either destination renamed. Only install
    # missing pieces from the image-owned template and never reset a ready profile.
    subprocess.run(["tar", "-xf", "/opt/tacto/seed.tar", "-C", str(staging)], check=True)
    for name in (".kodi", "media"):
        target = USER_HOME / name
        if not target.exists():
            (staging / name).rename(target)
    if not RPC_SECRET.exists():
        write_private(RPC_SECRET, secrets.token_urlsafe(32).encode())
    config = PROFILE / "userdata/guisettings.xml"
    settings = ET.parse(config).getroot()
    password = settings.find("setting[@id='services.webserverpassword']")
    if password is None:
        raise RuntimeError("Missing Kodi RPC setting in installed template")
    password.attrib.pop("default", None)
    password.text = RPC_SECRET.read_text()
    write_private(config, ET.tostring(settings, encoding="utf-8", xml_declaration=True))
    write_private(installed, b"1\n")
    shutil.rmtree(staging)


def vnc_password():
    path = Path(os.environ.get("TACTO_VNC_PASSWORD_FILE", "/run/secrets/vnc_password"))
    data = path.read_bytes()
    value = data.removesuffix(b"\n").removesuffix(b"\r")
    if len(value) != 8 or any(not 33 <= byte <= 126 for byte in value):
        raise ValueError("VNC secret must contain exactly 8 printable ASCII characters without spaces.")
    return value


def healthy():
    if not READY.is_file():
        return False
    with socket.create_connection(("127.0.0.1", 5900), timeout=1.5) as peer:
        if not peer.makefile("rb").readline(16).startswith(b"RFB "):
            return False
    with urllib.request.urlopen("http://127.0.0.1:6080/vnc.html", timeout=1.5) as response:
        return response.status == 200


def wait_until(label, predicate, children, timeout):
    end = time.monotonic() + timeout
    while not STOP.is_set() and time.monotonic() < end:
        if any(proc.poll() is not None for proc in children):
            raise RuntimeError(f"Desktop process exited while waiting for {label}")
        if predicate():
            return
        STOP.wait(.25)
    if not STOP.is_set():
        raise RuntimeError(f"Timed out waiting for {label}")
    raise InterruptedError("Desktop stopping")


def command_ready(args):
    return subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=3).returncode == 0


def stop_kodi(kodi):
    if not kodi or kodi.poll() is not None:
        return
    try:
        request = urllib.request.Request("http://127.0.0.1:8080/jsonrpc",
                json.dumps({"jsonrpc": "2.0", "method": "Application.Quit", "id": 1}).encode(),
                {"Content-Type": "application/json", "Authorization": "Basic " +
                 base64.b64encode(b"tacto-qa:" + RPC_SECRET.read_bytes().strip()).decode()})
        with urllib.request.urlopen(request, timeout=3):
            pass
        kodi.wait(timeout=22)
    except (OSError, subprocess.TimeoutExpired):
        # Operators can disable the Kodi remote server in their saved profile.
        # SIGTERM reaches Kodi and its launcher even in that configuration.
        pass


def serve():
    os.umask(0o077)
    READY.unlink(missing_ok=True)
    password = vnc_password()
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    children = []
    kodi = None

    def spawn(args):
        process = subprocess.Popen(args, start_new_session=True)
        children.append(process)
        return process

    with (USER_HOME / ".tacto-volume.lock").open("a") as lock, tempfile.TemporaryDirectory() as temp:
        # Kodi's sqlite databases and GUI settings belong to one running guest.
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        initialize()
        # TigerVNC's filter takes one literal password on stdin, including '#' and
        # other characters x11vnc's plaintext password-list parser treats specially.
        rfb_auth = Path(temp) / "rfbauth"
        with rfb_auth.open("wb") as handle:
            subprocess.run(["tigervncpasswd", "-f"], input=password + b"\n", stdout=handle, check=True)
        del password
        os.environ["DISPLAY"] = ":99"
        auth = Path(temp) / "Xauthority"
        auth.touch(mode=0o600)
        os.environ["XAUTHORITY"] = str(auth)
        subprocess.run(["xauth", "-f", str(auth), "add", ":99", ".", secrets.token_hex(16)], check=True)
        try:
            spawn(["Xvfb", ":99", "-screen", "0", "1280x720x24", "-nolisten", "tcp",
                   "+extension", "GLX", "-auth", str(auth)])
            wait_until("X11 display", lambda: command_ready(["xdpyinfo"]), children, 20)
            kodi = spawn(["dbus-run-session", "--", "kodi", "--standalone", "--windowing=x11", "-fs"])
            wait_until("Kodi window", lambda: command_ready(["xdotool", "search", "--onlyvisible",
                                                             "--class", "kodi"]), children, 120)
            spawn(["x11vnc", "-display", ":99", "-auth", str(auth), "-localhost", "-rfbport", "5900",
                   "-forever", "-shared", "-noxdamage", "-rfbauth", str(rfb_auth)])
            spawn(["websockify", "--web=/usr/share/novnc", "0.0.0.0:6080", "127.0.0.1:5900"])
            READY.touch()
            print("Tacto browser console ready on port 6080", flush=True)
            while not STOP.wait(.5):
                if any(child.poll() is not None for child in children):
                    raise RuntimeError("A Tacto desktop process exited")
        finally:
            READY.unlink(missing_ok=True)
            stop_kodi(kodi)
            for child in reversed(children):
                if child.poll() is None:
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                    except ProcessLookupError:
                        pass


if __name__ == "__main__":
    if sys.argv[1:] == ["--health"]:
        try:
            sys.exit(0 if healthy() else 1)
        except OSError:
            sys.exit(1)
    try:
        serve()
    except InterruptedError:
        pass
