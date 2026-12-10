"""Launch the interactive Kodi display; initialize an empty persistent home once."""

import base64
import fcntl
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from xml.etree import ElementTree as ET

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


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


class ProbeError(RuntimeError):
    """A specific failed check that is safe to report in Docker health logs."""


def check_rfb_listener(path):
    # The Linux AF_UNIX table sets SO_ACCEPTCON on a listening stream socket.
    # A filesystem socket node alone can outlive a stopped server. Opening it as
    # a probe, however, consumes TigerVNC authentication attempts for real clients.
    for row in Path("/proc/net/unix").read_text().splitlines()[1:]:
        fields = row.split(maxsplit=7)
        if (len(fields) == 8 and fields[7] == str(path) and fields[4] == "0001"
                and int(fields[3], 16) & 0x10000):
            return True
    raise ProbeError("TigerVNC Unix socket is not listening")


def check_web_page():
    # Use a direct connection even when the guest has a host HTTP proxy.
    client = http.client.HTTPConnection("127.0.0.1", 6080, timeout=1.5)
    try:
        client.request("GET", "/vnc.html")
        page = client.getresponse()
        if page.status != 200 or b"novnc" not in page.read(65536).lower():
            raise ProbeError(f"noVNC client page is unavailable (HTTP {page.status})")
    except (OSError, http.client.HTTPException) as exc:
        raise ProbeError(f"noVNC HTTP request failed: {exc}") from exc
    finally:
        client.close()
    return True


def check_websocket_on_boot():
    # Check the complete path just once after both listeners report ready.
    # Routine health checks never open an RFB authentication session.
    try:
        with connect("ws://127.0.0.1:6080/websockify", proxy=None, compression=None,
                     open_timeout=8, close_timeout=.2) as ws:
            greeting = ws.recv(timeout=8)
            if not isinstance(greeting, bytes) or not greeting.startswith(b"RFB "):
                raise ProbeError("noVNC WebSocket did not forward the TigerVNC greeting")
    except (OSError, WebSocketException) as exc:
        raise ProbeError(f"noVNC WebSocket to TigerVNC failed: {exc}") from exc


def check_health():
    if not READY.is_file():
        raise ProbeError("Desktop startup not complete; see container startup stage")
    # The supervisor removes this marker when a child exits, and recreates it
    # only after a fresh boot handshake. The socket name is unique to this boot.
    check_rfb_listener(READY.read_text())
    check_web_page()


def wait_until(label, predicate, children, timeout):
    end = time.monotonic() + timeout
    last_error = None
    print(f"Waiting for {label}", flush=True)
    while not STOP.is_set() and time.monotonic() < end:
        if any(proc.poll() is not None for proc in children):
            raise RuntimeError(f"Desktop process exited while waiting for {label}")
        try:
            if predicate():
                return
        except (OSError, ProbeError) as exc:
            last_error = str(exc)
        STOP.wait(.25)
    if not STOP.is_set():
        detail = f" ({last_error})" if last_error else ""
        raise RuntimeError(f"Timed out waiting for {label}{detail}")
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
        # The password filter reads a single literal password from stdin.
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
            # noVNC uses the runner-private socket. The Proxmox graphical-console
            # viewer enters this network namespace and uses the loopback listener.
            rfb_socket = Path(temp) / "desktop.rfb"
            spawn(["X0tigervnc", "-display", ":99", "-interface", "127.0.0.1", "-UseIPv6=0",
                   "-rfbport", "5900", "-rfbunixpath",
                   str(rfb_socket), "-SecurityTypes", "VncAuth", "-PasswordFile", str(rfb_auth),
                   "-AlwaysShared", "-AcceptSetDesktopSize=0"])
            wait_until("TigerVNC RFB socket", lambda: check_rfb_listener(rfb_socket), children, 30)
            spawn(["websockify", "--web=/usr/share/novnc", "--unix-target", str(rfb_socket),
                   "0.0.0.0:6080"])
            wait_until("noVNC web client", check_web_page, children, 45)
            check_websocket_on_boot()
            write_private(READY, str(rfb_socket).encode())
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
            check_health()
        except (ProbeError, OSError) as exc:
            print(exc, file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    try:
        serve()
    except InterruptedError:
        pass
