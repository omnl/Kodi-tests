#!/usr/bin/env bash
# Invoked by the shipped cloud-init seed inside the disposable Debian guest.
set -euo pipefail
seed=/run/tacto-seed
app=/opt/tacto
state=/var/lib/tacto-manual
umask 022
install -d -m 0755 "$state"
echo 'Provisioning started' > "$state/status"
trap 'echo "Provisioning failed at line $LINENO" > "$state/status"' ERR
cd "$seed"
sha256sum --strict -c source.sha256
revision=$(cat revision)
[[ $revision =~ ^[a-f0-9]{40}$ ]]
# Re-running the identical cloud seed preserves the secret, profile and source.
if [[ -e $app ]]; then
    [[ ! -L $app && $(cat "$app/.tacto-revision") == "$revision" ]] || {
        echo "Unexpected checkout under $app" >&2; exit 1;
    }
else
    stage=$(mktemp -d /opt/tacto-setup.XXXXXX)
    trap 'rm -rf -- "$stage"' EXIT
    tar --extract --gzip --no-same-owner --file="$seed/source.tar.gz" --directory="$stage"
    echo "$revision" > "$stage/.tacto-revision"
    chmod 0755 "$stage"
    mv -T "$stage" "$app"
fi
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 update
apt-get -o Acquire::Retries=3 -o DPkg::Lock::Timeout=180 install -y --no-install-recommends \
    qemu-guest-agent ca-certificates curl docker.io docker-cli docker-compose docker-buildx
# QEMU without the virtio guest-agent channel still supports SSH-based acceptance.
if [[ -e /dev/virtio-ports/org.qemu.guest_agent.0 ]]; then
    systemctl start qemu-guest-agent
fi
systemctl enable --now docker
install -d -m 0700 "$state/secrets"
secret=$state/secrets/vnc_password
python3 - "$secret" <<'PY'
import os
import re
import secrets
import string
import sys
import tempfile
from pathlib import Path

secret = Path(sys.argv[1])
if not secret.exists():
    with tempfile.NamedTemporaryFile(mode="w", dir=secret.parent, delete=False) as stream:
        stream.write("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8)) + "\n")
    os.replace(stream.name, secret)
if not re.fullmatch(r"[A-Za-z0-9]{8}", secret.read_text().strip()):
    raise SystemExit("Invalid existing VNC secret")
os.chmod(secret, 0o444)  # Container UID can read the bind-mounted file. Parent is root-only.
PY
cd "$app/deploy/manual"
printf 'TACTO_VNC_PASSWORD_FILE=%s\n' "$secret" > .env
if ! docker compose -f compose.yaml up --build -d --wait; then
    echo "Provisioning failed during Docker build or Kodi readiness" > "$state/status"
    container=$(docker compose -f compose.yaml ps -a -q kodi || true)
    if [[ -n $container ]]; then
        # Restrict diagnostics to service output and health; full inspect includes container settings.
        {
            echo 'Docker health:'
            docker inspect --format '{{json .State.Health}}' "$container" || true
            echo 'Service log:'
            docker logs --tail 70 "$container" 2>&1 || true
            echo 'Kodi log:'
            docker exec "$container" tail -n 70 /home/runner/.kodi/temp/kodi.log 2>&1 || true
        } | python3 -c 'import re, sys
from pathlib import Path
password = Path(sys.argv[1]).read_text().strip()
sensitive = re.compile(r"authorization|webserverpassword|xauth.*(add|generate)|://[^/\s]*:[^/\s]*@", re.I)
for line in sys.stdin:
    if sensitive.search(line):
        print("[credential-related output omitted]")
    else:
        print(line.replace(password, "[redacted]")[:3500].rstrip())
' "$secret"
    fi
    exit 1
fi
curl --silent --show-error --fail --retry 10 --retry-connrefused --retry-delay 2 \
    --output /dev/null http://127.0.0.1:6080/vnc.html
bash "$app/deploy/proxmox/console/install.sh"
echo "$revision" > "$state/ready"
echo 'Ready' > "$state/status"
