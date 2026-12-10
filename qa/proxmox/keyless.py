"""Observe the operator's default seed over the QEMU guest-agent channel only."""
import base64
import json
import secrets
import time


def guest_exec(agent, argv, timeout=25, data=None):
    params = {"path": argv[0], "arg": argv[1:], "capture-output": True}
    if data is not None:
        params["input-data"] = base64.b64encode(data).decode("ascii")
    pid = agent.command("guest-exec", **params)["pid"]
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        state = agent.command("guest-exec-status", pid=pid)
        if state["exited"]:
            stdout = base64.b64decode(state.get("out-data", "")).decode(errors="replace")
            stderr = base64.b64decode(state.get("err-data", "")).decode(errors="replace")
            return state.get("exitcode", 255), stdout, stderr
        time.sleep(.2)
    raise TimeoutError(f"Guest did not return from {argv[0]}")


def checked(agent, argv, timeout=25):
    code, stdout, stderr = guest_exec(agent, argv, timeout)
    if code != 0:
        raise RuntimeError(f"{argv[0]} exited with {code}: {stderr} {stdout}")
    return stdout


def wait_ready(path, revision, connect):
    until = time.monotonic() + 25 * 60
    while time.monotonic() < until:
        agent = None
        try:
            agent = connect(path)
            nonce = secrets.randbits(48)
            # The agent may start after QEMU already accepted and buffered earlier
            # probes. Discard stale replies until the synchronization nonce matches.
            request = {"execute": "guest-sync-delimited", "arguments": {"id": nonce}}
            agent.stream.write(b"\xff" + json.dumps(request).encode() + b"\n")
            agent.stream.flush()
            while True:
                line = agent.stream.readline()
                if not line:
                    raise ConnectionError("guest-agent unavailable")
                if b"\xff" in line and json.loads(line.rsplit(b"\xff", 1)[1]).get("return") == nonce:
                    break
            code, data, _ = guest_exec(agent, ["/usr/bin/cat", "/var/lib/tacto-manual/ready"])
            if code == 0 and data.strip() == revision:
                return
            _, state, _ = guest_exec(agent, ["/usr/bin/cat", "/var/lib/tacto-manual/status"])
            if state.startswith("Provisioning failed"):
                raise RuntimeError(state.strip())
        except (OSError, ConnectionError, json.JSONDecodeError):
            pass  # Bridged agent services appear after the initial package install.
        finally:
            if agent is not None:
                agent.close()
        time.sleep(3)
    raise TimeoutError(f"Default seed did not report readiness for {revision}")


def verify(agent, results):
    status = checked(agent, ["/usr/bin/cloud-init", "status", "--wait", "--long"], timeout=60)
    (results / "keyless-cloud-init.log").write_text(status)
    checks = """
set -eu
test -s /run/tacto-console/ready
test ! -s /home/tacto/.ssh/authorized_keys
for unit in ssh.service ssh.socket; do
    test "$(systemctl is-enabled "$unit" || true)" = masked
    ! systemctl is-active --quiet "$unit" || exit 1
done
systemctl is-active --quiet tacto-console.service
cd /opt/tacto/deploy/manual
test "$(docker compose port kodi 6080)" = '127.0.0.1:6080'
docker compose exec -T kodi python3 - < /opt/tacto/qa/proxmox/verify-library.py
"""
    library = checked(agent, ["/bin/bash", "-ec", checks], timeout=60)
    (results / "keyless-library.json").write_text(library)


def diagnostics(path, results, connect):
    try:
        agent = connect(path)
        try:
            _, stdout, stderr = guest_exec(agent, ["/bin/bash", "-c",
                "systemctl --failed; journalctl -b --no-pager -u cloud-final -u tacto-console -n 180; "
                "tail -150 /run/tacto-console/Xorg.log"])
            (results / "guest-diagnostics.log").write_text(stdout + stderr)
        finally:
            agent.close()
    except (ValueError, OSError, RuntimeError, ConnectionError) as error:
        (results / "guest-diagnostics.log").write_text(str(error))
