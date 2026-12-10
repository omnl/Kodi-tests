"""Test real QEMU guest-agent access and click the Tacto session on virtual VGA."""
import argparse
import base64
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


def guest_agent(path, revision):
    agent = Channel(path)
    try:
        agent.command("guest-ping")
        command = agent.command("guest-exec", **{
            "path": "/usr/bin/cat", "arg": ["/var/lib/tacto-manual/ready"], "capture-output": True
        })
        for _ in range(40):
            state = agent.command("guest-exec-status", pid=command["pid"])
            if state["exited"]:
                assert state["exitcode"] == 0, state
                assert base64.b64decode(state["out-data"]).decode().strip() == revision
                break
            time.sleep(.25)
        else:
            raise TimeoutError("QEMU guest-agent did not return the deployment marker")
        interfaces = agent.command("guest-network-get-interfaces")
        assert any(ip["ip-address-type"] == "ipv4" and not ip["ip-address"].startswith("127.")
                   for interface in interfaces for ip in interface.get("ip-addresses", ()))
    finally:
        agent.close()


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
    if args.keyless:
        import keyless
        try:
            keyless.wait_ready(args.qga, args.revision, Channel)
            agent = Channel(args.qga)
            try:
                keyless.verify(agent, args.results)
            finally:
                agent.close()
        except Exception:
            keyless.diagnostics(args.qga, args.results, Channel)
            raise
    guest_agent(args.qga, args.revision)
    qmp = Channel(args.qmp, qmp=True)
    try:
        size, words = wait_screen(qmp, args.results, "home", ["filmsets", "serien"])
        click(qmp, size, words["filmsets"])
        wait_screen(qmp, args.results, "sets", ["disney"])
        qmp.command("send-key", keys=[{"type": "qcode", "data": "esc"}])
        wait_screen(qmp, args.results, "return", ["filmsets", "serien"])
    except Exception:
        if args.keyless:
            keyless.diagnostics(args.qga, args.results, Channel)
        raise
    finally:
        qmp.close()
    if args.keyless:
        (args.results / "console-checks.json").write_text(json.dumps({"revision": args.revision,
            "ssh_keys": "none", "ssh_units": "masked and inactive",
            "native_console": "VGA OCR and USB tablet click", "library": "verified"}, indent=2) + "\n")


if __name__ == "__main__":
    main()
