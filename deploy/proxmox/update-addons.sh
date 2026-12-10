#!/usr/bin/env bash
# Update the add-ons in an existing manual test VM through the guest agent.
set -euo pipefail
usage() { echo 'Usage: update-addons.sh [--vmid 9210] [--revision HEAD]'; }
fail() { echo "$*" >&2; exit 1; }
vmid=9210
revision=${TACTO_REVISION:-HEAD}
while (($#)); do
    case "$1" in
        --vmid) vmid=${2:?missing VM ID}; shift 2 ;;
        --revision) revision=${2:?missing Git revision}; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ $vmid =~ ^[1-9][0-9]{2,8}$ ]] || fail 'Invalid VM ID.'
[[ $EUID == 0 ]] || fail 'Run this command in the Proxmox node shell as root.'
dir=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$dir" rev-parse --show-toplevel)
revision=$(git -C "$repo" rev-parse --verify --end-of-options "${revision}^{commit}")
# Keep this lock in the caller while Proxmox and package helpers run.
lock=/run/lock/tacto-proxmox-${vmid}.lock
exec 9>>"$lock"
flock -n 9 || fail "Tacto lock busy for VM $vmid. Check the processes with: fuser -v $lock"

# Both shipped installer profiles record the seed revision in the description.
config=$(qm config "$vmid" 9>&-)
description=$(sed -n 's/^description: //p' <<< "$config")
marker='^Tacto manual lab ([0-9a-f]{40}) (console|SHA256:[A-Za-z0-9+/]+=*)( \([0-9]+c/[0-9]+MiB/[0-9]+GiB\))?$'
[[ $description =~ $marker ]] || fail "VM $vmid does not have a Tacto installer marker."
base=${BASH_REMATCH[1]}
[[ $(qm status "$vmid" 9>&-) == 'status: running' ]] || fail "Start Tacto VM $vmid and wait for Kodi, then retry."

guest_exec() {
    local pass_stdin=$1
    shift
    qm guest exec "$vmid" --timeout 0 --pass-stdin "$pass_stdin" -- "$@" 9>&- |
        python3 -c 'import json, sys
r = json.load(sys.stdin)
sys.stdout.write(r.get("out-data", ""))
sys.stderr.write(r.get("err-data", ""))
if r.get("exited") != 1 or r.get("exitcode") != 0:
    sys.exit("Guest command failed: exit=%s, signal=%s" % (r.get("exitcode"), r.get("signal")))'
}
installed_base=$(guest_exec 0 cat /var/lib/tacto-manual/ready)
[[ $installed_base == "$base" ]] || fail "VM $vmid has not reported readiness for its original seed."

work=$(mktemp -d)
pending=''
cleanup() {
    if [[ -n $pending ]]; then guest_exec 0 rm -rf -- "$pending" >&2 || true; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
mkdir "$work/src" "$work/packages"
git -C "$repo" archive "$revision" addons tools/package.py LICENSE 9>&- | tar -xf - -C "$work/src"
python3 "$work/src/tools/package.py" --output "$work/packages" 9>&-
cp -- "$dir/update-guest.py" "$work/packages/"
tar -czf "$work/update.tar.gz" -C "$work/packages" .
digest=$(sha256sum "$work/update.tar.gz" | cut -d ' ' -f 1)
# qm limits --pass-stdin to 1 MiB. Use independent, 4-byte-aligned Base64 chunks.
base64 -w0 "$work/update.tar.gz" | split -b 512K -d -a 6 - "$work/chunk-"
stage=$(guest_exec 0 mktemp -d /tmp/tacto-update.XXXXXXXXXX)
[[ $stage =~ ^/tmp/tacto-update\.[a-zA-Z0-9]{10}$ ]] || fail 'Unexpected guest staging path.'
pending=$stage
for chunk in "$work"/chunk-*; do
    guest_exec 1 sh -ec 'base64 -d >> "$1/bundle"' sh "$stage" < "$chunk"
done
# Once handed over, the guest cleans up even if the host terminal disconnects.
pending=''
guest_exec 0 sh -ec '
    cd "$1"
    trap '\''rm -rf -- "$1"'\'' EXIT
    printf "%s  bundle\n" "$2" | sha256sum --strict -c -
    tar -xzf bundle
    python3 ./update-guest.py "$3"
' sh "$stage" "$digest" "$revision"
echo "Tacto add-ons updated on VM $vmid to commit $revision."
