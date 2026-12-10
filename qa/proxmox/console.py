"""Test real QEMU guest-agent access and click the Tacto session on virtual VGA."""
import argparse
from contextlib import closing
import csv
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

from PIL import Image
import keyless


class Channel:
    def __init__(self, path, qmp=False):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(15)
        self.socket.connect(str(path))
        self.stream = self.socket.makefile("rwb")
        if qmp:
            assert "QMP" in json.loads(self.stream.readline())
            self.command("qmp_capabilities")

    def command(self, name, **args):
        data = {"execute": name}
        if args:
            data["arguments"] = args
        self.stream.write(json.dumps(data).encode() + b"\n")
        self.stream.flush()
        while True:
            line = self.stream.readline()
            if not line:
                raise ConnectionError(f"QEMU disconnected during {name}")
            result = json.loads(line)
            if "event" in result:
                continue
            if "error" in result:
                raise RuntimeError(f"{name}: {result['error']}")
            return result["return"]

    def close(self):
        self.stream.close()
        self.socket.close()


def check_guest(agent, revision):
    agent.command("guest-ping")
    assert keyless.checked(agent, ["/usr/bin/cat", "/var/lib/tacto-manual/ready"]).strip() == revision
    interfaces = agent.command("guest-network-get-interfaces")
    assert any(ip["ip-address-type"] == "ipv4" and not ip["ip-address"].startswith("127.")
               for interface in interfaces for ip in interface.get("ip-addresses", ()))


def read_guest_capacity(agent):
    probe = """
import json, os
from pathlib import Path
mem = dict((row.split(':')[0], int(row.split()[1])) for row in Path('/proc/meminfo').read_text().splitlines())
root = os.statvfs('/')
print(json.dumps({
    'online_cpus': os.sysconf('SC_NPROCESSORS_ONLN'),
    'usable_memory_kib': mem['MemTotal'], 'available_memory_kib': mem['MemAvailable'],
    'swap_total_kib': mem['SwapTotal'], 'swap_free_kib': mem['SwapFree'],
    'virtual_disk_bytes': int(Path('/sys/block/sda/size').read_text()) * 512,
    'root_free_bytes': root.f_bavail * root.f_frsize,
}))
"""
    return json.loads(keyless.checked(agent, ["/usr/bin/python3", "-c", probe]))


def kodi_rpc(agent, method, **params):
    return json.loads(keyless.checked(agent, [
        "/usr/bin/docker", "compose", "--project-directory", "/opt/tacto/deploy/manual", "exec", "-T",
        "kodi", "python3", "/opt/tacto/demo/rpc.py", method, json.dumps(params),
    ]))["result"]


def seconds(stamp):
    return stamp["hours"] * 3600 + stamp["minutes"] * 60 + stamp["seconds"] + stamp["milliseconds"] / 1000


def verify_playback(agent, qmp, results):
    # Playback is started with a pointer on the actual GUI. Use Kodi to verify
    # the selected file and that the decoder clock advances while the VM runs.
    deadline = time.monotonic() + 45
    first = None
    while time.monotonic() < deadline:
        videos = [p for p in kodi_rpc(agent, "Player.GetActivePlayers") if p["type"] == "video"]
        if videos:
            player = videos[0]["playerid"]
            item = kodi_rpc(agent, "Player.GetItem", playerid=player, properties=["title"])["item"]
            if item.get("title") == "Moon Harbour":
                props = kodi_rpc(agent, "Player.GetProperties", playerid=player,
                                 properties=["speed", "time", "totaltime"])
                duration = seconds(props["totaltime"])
                current = seconds(props["time"])
                if props["speed"] == 1 and 89 <= duration <= 91:
                    if first is None:
                        first = current
                    elif current >= first + 3:
                        result = {"title": item["title"], "duration_seconds": duration,
                                  "first_seconds": first, "later_seconds": current,
                                  "guest_during_playback": read_guest_capacity(agent)}
                        (results / "playback.json").write_text(json.dumps(result, indent=2) + "\n")
                        with tempfile.TemporaryDirectory(dir=results) as temp:
                            raw = Path(temp) / "playing.ppm"
                            qmp.command("screendump", filename=str(raw))
                            with Image.open(raw) as frame:
                                frame.save(results / "console-playing.png")
                        kodi_rpc(agent, "Player.Stop", playerid=player)
                        return
        time.sleep(1)
    raise TimeoutError(f"Clicked Moon Harbour, but video did not advance by 3 seconds; first sample={first}")


def wait_screen(qmp, directory, stem, terms):
    deadline = time.monotonic() + 75
    words = {}
    ocr_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        raw = Path(temp) / "screen.ppm"
        image = directory / f"console-{stem}.png"
        while time.monotonic() < deadline:
            qmp.command("screendump", filename=str(raw))
            with Image.open(raw) as frame:
                size = frame.size
                frame.save(image)
            # QEMU and OCR share a hosted CPU. Keep the original screen deadline
            # and retry a slow read of the display without sending another click.
            try:
                output = subprocess.check_output(
                    ["tesseract", str(image), "stdout", "--psm", "11", "tsv"],
                    stderr=subprocess.DEVNULL, timeout=min(20, max(1, deadline - time.monotonic())),
                    env=ocr_env, text=True,
                )
            except subprocess.TimeoutExpired:
                continue
            (directory / f"console-{stem}.tsv").write_text(output)
            words = {}
            for row in csv.DictReader(io.StringIO(output), delimiter="\t"):
                if row["text"]:
                    words[row["text"].casefold()] = (int(row["left"]) + int(row["width"]) // 2,
                                                    int(row["top"]) + int(row["height"]) // 2)
            if all(term in words for term in terms):
                return size, words
            time.sleep(1)
    raise TimeoutError(f"Native guest console never displayed {terms}. Last OCR: {list(words)}")


def click(qmp, size, point):
    def events(*items):
        qmp.command("input-send-event", events=list(items))
    x, y = [round(pixel * 32767 / (length - 1)) for pixel, length in zip(point, size)]
    events({"type": "abs", "data": {"axis": "x", "value": x}},
           {"type": "abs", "data": {"axis": "y", "value": y}})
    events({"type": "btn", "data": {"button": "left", "down": True}})
    time.sleep(.08)
    events({"type": "btn", "data": {"button": "left", "down": False}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keyless", action="store_true")
    parser.add_argument("--qmp", required=True, type=Path)
    parser.add_argument("--qga", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--results", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.keyless:
            keyless.wait_ready(args.qga, args.revision, Channel)
        with closing(Channel(args.qmp, qmp=True)) as qmp, closing(Channel(args.qga)) as agent:
            if args.keyless:
                keyless.verify(agent, args.results)
            check_guest(agent, args.revision)
            capacity = read_guest_capacity(agent)
            capacity["assigned_memory_bytes"] = qmp.command("query-memory-size-summary")["base-memory"]
            (args.results / "capacity.json").write_text(json.dumps(capacity, indent=2) + "\n")
            assert capacity["online_cpus"] == 1 and len(qmp.command("query-cpus-fast")) == 1, capacity
            assert capacity["assigned_memory_bytes"] == 1536 * 1024**2, capacity
            assert capacity["virtual_disk_bytes"] == 16 * 1024**3, capacity
            size, words = wait_screen(qmp, args.results, "home", ["filmsets", "serien"])
            click(qmp, size, words["filmsets"])
            size, words = wait_screen(qmp, args.results, "sets", ["disney", "filmsets"])
            click(qmp, size, words["disney"])
            size, words = wait_screen(qmp, args.results, "disney", ["moon", "harbour", "paper"])
            click(qmp, size, words["moon"])
            verify_playback(agent, qmp, args.results)
            wait_screen(qmp, args.results, "after-playback", ["moon", "harbour", "paper"])
            qmp.command("send-key", keys=[{"type": "qcode", "data": "esc"}])
            wait_screen(qmp, args.results, "back-to-sets", ["disney", "filmsets"])
            qmp.command("send-key", keys=[{"type": "qcode", "data": "esc"}])
            wait_screen(qmp, args.results, "return", ["filmsets", "serien"])
    except Exception:
        if args.keyless:
            keyless.diagnostics(args.qga, args.results, Channel)
        raise
    if args.keyless:
        (args.results / "console-checks.json").write_text(json.dumps({"revision": args.revision,
            "ssh_keys": "none", "ssh_units": "masked and inactive",
            "native_console": "VGA OCR and USB tablet click", "library": "verified"}, indent=2) + "\n")


if __name__ == "__main__":
    main()
