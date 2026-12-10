#!/usr/bin/env bash
# Build a NoCloud seed from a committed Git tree. Works on Linux without PVE.
set -euo pipefail
usage() {
    echo "Usage: $0 --output SEED.iso [--ssh-key KEY.pub] [--revision GIT_REV] [--hostname HOST]"
}
root=$(git -C "$(dirname -- "$0")" rev-parse --show-toplevel)
revision=${TACTO_REVISION:-HEAD}
host=tacto-lab
key=
out=
while (($#)); do
    case "$1" in
        --ssh-key) key=${2:?missing key path}; shift 2 ;;
        --output) out=${2:?missing ISO path}; shift 2 ;;
        --revision) revision=${2:?missing Git revision}; shift 2 ;;
        --hostname) host=${2:?missing hostname}; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ -n $out && ! -e $out && ! -L $out ]] || { usage >&2; exit 2; }
[[ $host =~ ^[a-z][a-z0-9-]{0,61}[a-z0-9]$ ]] || { echo "Invalid guest hostname" >&2; exit 2; }
revision=$(git -C "$root" rev-parse --verify --end-of-options "${revision}^{commit}")
git -C "$root" cat-file -e "$revision:deploy/manual/compose.yaml"
if [[ -n $key ]]; then ssh-keygen -lf "$key" >/dev/null; fi
if command -v genisoimage >/dev/null; then
    iso=(genisoimage)
elif command -v xorriso >/dev/null; then
    iso=(xorriso -as mkisofs)
else
    echo "Install genisoimage or xorriso to make the NoCloud CD." >&2
    exit 2
fi
mkdir -p -- "$(dirname -- "$out")"
work=$(mktemp -d -- "$(dirname -- "$out")/.tacto-seed.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
seed=$work/seed
mkdir "$seed"
git -C "$root" archive --format=tar.gz --output="$seed/source.tar.gz" "$revision"
git -C "$root" show "$revision:deploy/proxmox/guest-setup.sh" > "$seed/setup.sh"
printf '%s\n' "$revision" > "$seed/revision"
(cd "$seed" && sha256sum source.tar.gz > source.sha256)
python3 - "$seed" "$host" "$key" "$revision" <<'PY'
import json
import sys
from pathlib import Path

seed, host, key, rev = sys.argv[1:]
directory = Path(seed)
keys = []
if key:
    lines = Path(key).read_text().strip().splitlines()
    fields = lines[0].split() if len(lines) == 1 else []
    if len(fields) < 2 or not fields[0].startswith(("ssh-", "ecdsa-", "sk-")):
        raise SystemExit("Provide exactly one OpenSSH public key, without authorized_keys options")
    keys.append(" ".join(fields[:2]))
config = {
    "hostname": host, "manage_etc_hosts": True, "disable_root": True, "ssh_pwauth": False,
    "users": [{"name": "tacto", "shell": "/bin/bash", "lock_passwd": True,
               "sudo": "ALL=(ALL) NOPASSWD:ALL", "ssh_authorized_keys": keys}],
    "growpart": {"mode": "auto", "devices": ["/"]}, "resize_rootfs": True,
    "runcmd": [["bash", "-euc", "mkdir -p /run/tacto-seed; "
                "mount -o ro -L cidata /run/tacto-seed; "
                "trap 'umount /run/tacto-seed' EXIT; bash /run/tacto-seed/setup.sh"]],
}
if not keys:
    config["runcmd"].insert(0, ["bash", "-ec", "systemctl mask ssh.socket ssh.service; "
                                "systemctl stop ssh.socket ssh.service || true"])
(directory / "user-data").write_text("#cloud-config\n" + json.dumps(config) + "\n")
(directory / "meta-data").write_text(json.dumps({"instance-id": f"{host}-{rev}", "local-hostname": host}) + "\n")
PY
"${iso[@]}" -quiet -volid cidata -joliet -rock -output "$work/ready.iso" "$seed"
# Preserve an already-existing seed, even when building concurrently.
chmod 0600 "$work/ready.iso"
ln -- "$work/ready.iso" "$out"
echo "Created $out for $revision"
