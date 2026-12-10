#!/usr/bin/env bash
# Boot the public Proxmox seed with QEMU/KVM on an isolated Linux host.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root"
source deploy/proxmox/defaults.sh
revision=${TACTO_TEST_REVISION:-$(git rev-parse HEAD)}
[[ $revision =~ ^[0-9a-f]{40}$ ]] || { echo 'Expected a full, fetchable git revision.' >&2; exit 2; }
[[ -r /dev/kvm && -w /dev/kvm ]] || { echo 'QEMU needs read/write access to /dev/kvm.' >&2; exit 2; }
access=${TACTO_TEST_ACCESS:-ssh-tunnel}
[[ $access == ssh-tunnel || $access == console-only ]] || { echo "Unknown test mode $access" >&2; exit 2; }
results=$(realpath -m "${1:-proxmox-results}")
mkdir -p "$results"
[[ -z $(ls -A "$results") ]] || { echo 'Use an empty results directory.' >&2; exit 2; }
work=$(mktemp -d)
ssh_port=${TACTO_TEST_SSH_PORT:-2222}
web_port=${TACTO_TEST_WEB_PORT:-16080}
vm_pid=''
tunnel_pid=''
ssh_ready=0

ssh_options=(-o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=5 -o ServerAliveInterval=15
             -o ServerAliveCountMax=2 -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR
             -o "UserKnownHostsFile=$work/known_hosts" -i "$work/id" -p "$ssh_port")
guest() { ssh "${ssh_options[@]}" tacto@127.0.0.1 "$@"; }

cleanup() {
    status=$?
    trap - EXIT
    set +e
    if [[ $ssh_ready == 1 ]]; then
        timeout 20 ssh "${ssh_options[@]}" tacto@127.0.0.1 \
          'cloud-init status --long; sudo -n systemctl --failed; sudo -n docker ps -a --format "{{.Image}} {{.Status}}"; sudo -n journalctl --no-pager -b -u cloud-final -u tacto-console -n 180; sudo -n tail -150 /run/tacto-console/Xorg.log' \
          > "$results/guest-diagnostics.log" 2>&1
    fi
    if [[ -n $tunnel_pid ]]; then kill "$tunnel_pid" 2>/dev/null; wait "$tunnel_pid" 2>/dev/null; fi
    if [[ -n $vm_pid ]]; then kill "$vm_pid" 2>/dev/null; wait "$vm_pid" 2>/dev/null; fi
    rm -rf -- "$work"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

seed_key=()
if [[ $access == ssh-tunnel ]]; then
    ssh-keygen -q -t ed25519 -N '' -C tacto-vm-ci -f "$work/id"
    seed_key=(--ssh-key "$work/id.pub")
fi
seed_revision=$revision
if [[ $access == console-only ]]; then
    # Exercise the in-place path from the actual 0.1.0 VM installed by the previous release.
    seed_revision=753b4b9da9b917bc89541dc9de7456c4e2a5444a
    git cat-file -e "${seed_revision}^{commit}"
fi
bash deploy/proxmox/build-seed.sh "${seed_key[@]}" --output "$work/seed.iso" --revision "$seed_revision"
bash deploy/proxmox/fetch-image.sh "$work/debian.qcow2"
(cd "$work" && sha512sum debian.qcow2 seed.iso) > "$results/boot-media.sha512"
qemu-img create -q -f qcow2 -F qcow2 -b "$work/debian.qcow2" "$work/root.qcow2" "${default_disk_gib}G"

# DHCP and outbound internet model a fresh bridged guest. Only SSH is exposed to
# this CI runner, on loopback. The browser must traverse the documented tunnel.
qemu-system-x86_64 -nodefaults -machine q35,accel=kvm -cpu host -smp "$default_cores" -m "$default_memory_mib" \
    -display none -device VGA -device qemu-xhci -device usb-tablet -device usb-kbd \
    -qmp "unix:$work/qmp,server=on,wait=off" -serial "file:$results/serial.log" \
    -device virtio-serial-pci -chardev "socket,id=agent,path=$work/qga,server=on,wait=off" \
    -device virtserialport,chardev=agent,name=org.qemu.guest_agent.0 \
    -device virtio-scsi-pci,id=scsi -drive "file=$work/root.qcow2,if=none,id=disk,format=qcow2" \
    -device scsi-hd,drive=disk,bus=scsi.0,bootindex=1 \
    -drive "file=$work/seed.iso,media=cdrom,readonly=on,format=raw" \
    -netdev "user,id=lan,hostfwd=tcp:127.0.0.1:$ssh_port-:22" -device virtio-net-pci,netdev=lan \
    > "$results/qemu.log" 2>&1 &
vm_pid=$!

wait_ssh() {
    local previous=${1:-} until_time=$((SECONDS + 180)) current
    while (( SECONDS < until_time )); do
        kill -0 "$vm_pid" || { cat "$results/qemu.log" >&2; return 1; }
        if current=$(guest 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null) && [[ -n $current && $current != "$previous" ]]; then
            echo "$current"
            return
        fi
        sleep 2
    done
    echo 'Guest did not boot or accept the seed SSH key.' >&2
    return 1
}

wait_guest() {
    timeout 25m ssh "${ssh_options[@]}" tacto@127.0.0.1 'sudo -n cloud-init status --wait --long'
    local guest_revision
    guest_revision=$(guest 'sudo -n cat /var/lib/tacto-manual/ready')
    [[ $guest_revision == "$revision" ]] || { echo "Readiness marker does not match $revision." >&2; return 1; }
    guest_revision=$(guest 'cat /opt/tacto/.tacto-revision')
    [[ $guest_revision == "$revision" ]] || { echo "Guest checkout does not match $revision." >&2; return 1; }
    guest 'systemctl is-active --quiet docker && sudo -n docker compose version'
    local until_time=$((SECONDS + 100))
    until guest 'sudo -n test -f /run/tacto-console/ready'; do
        (( SECONDS < until_time )) || { echo 'Native console did not become ready.' >&2; return 1; }
        sleep 2
    done
}

verify_library() {
    local label=$1 until_time=$((SECONDS + 100))
    while (( SECONDS < until_time )); do
        if guest 'cd /opt/tacto/deploy/manual && sudo -n docker compose exec -T kodi python3 -' \
           < qa/proxmox/verify-library.py > "$results/$label-library.json" 2> "$results/$label-probe.log"; then
            return
        fi
        sleep 3
    done
    cat "$results/$label-probe.log" >&2
    return 1
}

if [[ $access == console-only ]]; then
    # The unmodified default seed has no authorized key. Authenticate through
    # neither SSH nor VNC: observe the guest agent, then use the emulated tablet.
    python3 qa/proxmox/update.py "$work" "$results" "$seed_revision" "$revision"
    python3 qa/proxmox/console.py --keyless --qmp "$work/qmp" --qga "$work/qga" --revision "$seed_revision" --results "$results"
    timeout 12 ssh-keyscan -T 5 -p "$ssh_port" 127.0.0.1 > "$work/ssh-hostkeys" 2>/dev/null || true
    if [[ -s $work/ssh-hostkeys ]]; then
        echo "Default guest unexpectedly offered SSH host keys." >&2
        exit 1
    fi
    mv "$results/console-checks.json" "$results/passed.json"
    exit 0
fi

first_boot=$(wait_ssh)
ssh_ready=1
wait_guest | tee "$results/first-cloud-init.log"
verify_library first
guest 'cd /opt/tacto/deploy/manual && sudo -n docker compose port kodi 6080' > "$results/listener.txt"
grep -Fxq '127.0.0.1:6080' "$results/listener.txt"
umask 077
guest 'sudo -n cat /var/lib/tacto-manual/secrets/vnc_password' > "$work/vnc"
ssh "${ssh_options[@]}" -o ExitOnForwardFailure=yes -NT -L "127.0.0.1:$web_port:127.0.0.1:6080" tacto@127.0.0.1 &
tunnel_pid=$!
curl --silent --show-error --fail --retry 8 --retry-connrefused --max-time 10 \
    "http://127.0.0.1:$web_port/vnc.html" -o /dev/null
python3 qa/manual/smoke.py --browser-only --url "http://127.0.0.1:$web_port" \
    --results "$results/browser" --password-file "$work/vnc"
python3 qa/proxmox/console.py --qmp "$work/qmp" --qga "$work/qga" --revision "$revision" --results "$results"
kill "$tunnel_pid"
wait "$tunnel_pid" || true
tunnel_pid=''

guest 'sudo -n systemctl --no-block reboot' || true
second_boot=$(wait_ssh "$first_boot")
wait_guest | tee "$results/reboot-cloud-init.log"
verify_library reboot
cmp "$results/first-library.json" "$results/reboot-library.json"
python3 - "$results" "$revision" "$first_boot" "$second_boot" <<'PY'
import json
from pathlib import Path
import sys
directory, revision, first, second = sys.argv[1:]
(Path(directory) / "passed.json").write_text(json.dumps({
    "revision": revision, "first_boot_id": first, "second_boot_id": second,
    "guest": "Debian cloud image", "provisioner": "Proxmox NoCloud seed",
    "browser": "authenticated noVNC via SSH tunnel", "native_console": "VGA OCR and USB tablet click", "library_after_reboot": "verified"
}, indent=2) + "\n")
PY
