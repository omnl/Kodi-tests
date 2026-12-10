#!/usr/bin/env bash
# Provision one dedicated VM on the local Proxmox VE node.
set -euo pipefail
usage() {
    cat <<'USAGE'
create-vm.sh [--ssh-key operator.pub] [--vmid 9210] [--storage local-lvm]
             [--iso-storage local] [--bridge vmbr0] [--revision HEAD]
             [--wait-seconds 1800]
Run as root in a committed checkout on a Proxmox VE 8.2+ amd64 server.
New VMs use one shared vCPU, 1536 MiB guest RAM and a 16 GiB virtual disk.
The Proxmox VM console is the default interface. --ssh-key also enables guest SSH.
USAGE
}
fail() { echo "$*" >&2; exit 1; }
vmid=9210
storage=local-lvm
iso_storage=local
bridge=vmbr0
revision=${TACTO_REVISION:-HEAD}
key=
wait_seconds=1800
while (($#)); do
    case "$1" in
        --vmid) vmid=${2:?missing VM ID}; shift 2 ;;
        --storage) storage=${2:?missing disk storage}; shift 2 ;;
        --iso-storage) iso_storage=${2:?missing ISO storage}; shift 2 ;;
        --bridge) bridge=${2:?missing bridge}; shift 2 ;;
        --revision) revision=${2:?missing revision}; shift 2 ;;
        --ssh-key) key=${2:?missing key path}; shift 2 ;;
        --wait-seconds) wait_seconds=${2:?missing seconds}; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[[ $EUID == 0 && $(uname -m) == x86_64 ]] || fail "Run on an amd64 Proxmox node as root."
[[ $vmid =~ ^[1-9][0-9]{2,8}$ && $wait_seconds =~ ^[1-9][0-9]{0,4}$ ]] || fail "Invalid VM ID or timeout."
for id in "$storage" "$iso_storage" "$bridge"; do
    [[ $id =~ ^[a-zA-Z][a-zA-Z0-9_.-]*$ ]] || fail "Invalid storage or bridge name: $id"
done
for cmd in qm pvesh pvesm ip git ssh-keygen qemu-img python3 curl sha512sum flock timeout; do
    command -v "$cmd" >/dev/null || fail "Install $cmd on the Proxmox node."
done
dir=$(cd -- "$(dirname -- "$0")" && pwd)
. "$dir/defaults.sh"
revision=$(git -C "$dir" rev-parse --verify --end-of-options "${revision}^{commit}")
fingerprint=console
seed_key=()
if [[ -n $key ]]; then
    [[ -f $key ]] || fail "SSH public key not found: $key"
    fingerprint=$(ssh-keygen -lf "$key" | awk 'NR==1 {print $2}')
    [[ -n $fingerprint ]] || fail "Cannot fingerprint SSH key"
    seed_key=(--ssh-key "$key")
fi
marker="Tacto manual lab $revision $fingerprint (${default_cores}c/${default_memory_mib}MiB/${default_disk_gib}GiB)"
# Hold the lock through readiness. Close FD 9 for helpers and Proxmox commands
# so a long-lived worker or QEMU process cannot keep the deployment locked.
lock=/run/lock/tacto-proxmox-${vmid}.lock
exec 9>>"$lock"
flock -n 9 || fail "Tacto lock busy for VM $vmid. Check the processes with: fuser -v $lock"
ip link show dev "$bridge" >/dev/null || fail "Bridge $bridge is unavailable."
for spec in "$storage:images" "$iso_storage:iso"; do
    store=${spec%:*}
    content=${spec#*:}
    pvesm status --storage "$store" --content "$content" 9>&- |
        awk -v id="$store" '$1 == id && $3 == "active" {found=1} END {exit !found}' ||
        fail "Storage $store is not active for $content on this node."
done
if config=$(qm config "$vmid" 2>/dev/null 9>&-); then
    grep -Fqx "description: $marker" <<< "$config" ||
        fail "VM $vmid already exists with another revision, resource profile, owner key or purpose. Check its configuration before proceeding."
    echo "Reusing VM $vmid created for the same revision, resource profile and operator key."
else
    # Also checks containers and VMs owned by another cluster node.
    pvesh get /cluster/nextid --vmid "$vmid" >/dev/null 9>&- ||
        fail "VM ID $vmid is already allocated in the cluster."
    cache=${TACTO_IMAGE_CACHE:-/var/cache/tacto-proxmox}
    [[ -d $cache ]] || install -d -m 0700 "$cache"
    cache=$(realpath "$cache")
    disk=$cache/debian-13-generic-amd64-20260525-2489.qcow2
    bash "$dir/fetch-image.sh" "$disk" 9>&-
    work=$(mktemp -d "$cache/work.XXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    # Import an enlarged private copy; the verified cached base remains reusable.
    cp --sparse=always --reflink=auto -- "$disk" "$work/disk.qcow2"
    qemu-img resize -f qcow2 "$work/disk.qcow2" "${default_disk_gib}G" 9>&-
    unique=$(cat /proc/sys/kernel/random/uuid)
    iso="$iso_storage:iso/tacto-$vmid-${revision:0:12}-$unique.iso"
    iso_path=$(pvesm path "$iso" 9>&-)
    bash "$dir/build-seed.sh" --revision "$revision" --hostname "tacto-$vmid" \
        "${seed_key[@]}" --output "$iso_path" 9>&-
    echo "Creating VM $vmid on $storage with seed $iso"
    if ! qm create "$vmid" --name "tacto-$vmid" --description "$marker" --tags tacto-manual \
        --machine q35 --ostype l26 --sockets 1 --cores "$default_cores" --cpuunits 50 \
        --memory "$default_memory_mib" --cpu host --agent enabled=1 \
        --scsihw virtio-scsi-single --scsi0 "$storage:0,import-from=$work/disk.qcow2" \
        --ide2 "$iso,media=cdrom" --boot order=scsi0 --net0 "virtio,bridge=$bridge" \
        --vga std --tablet 1 --serial0 socket 9>&-; then
        echo "Creation failed. Inspect qm config $vmid and seed $iso before retrying." >&2
        exit 1
    fi
fi
if ! qm status "$vmid" 9>&- | grep -Fxq 'status: running'; then
    qm start "$vmid" 9>&-
fi
guest_output() {
    timeout 15 qm guest exec "$vmid" -- "$@" 2>/dev/null 9>&- |
        python3 -c 'import json, sys
reply = json.load(sys.stdin)
if reply.get("exitcode") != 0:
    sys.exit(1)
print(reply.get("out-data", "").strip())' 2>/dev/null
}
echo "Waiting for cloud-init, the Kodi library and the browser service (up to $wait_seconds seconds)."
deadline=$((SECONDS + wait_seconds))
while ((SECONDS < deadline)); do
    if [[ $(guest_output cat /var/lib/tacto-manual/ready || true) == "$revision" ]] &&
        guest_output test -e /run/tacto-console/ready >/dev/null &&
        guest_output curl --max-time 3 -fsS -o /dev/null http://127.0.0.1:6080/vnc.html >/dev/null; then
        echo "VM $vmid ready ($revision). Open the Proxmox web interface, select VM $vmid and open Console."
        if [[ -z $key ]]; then
            exit 0
        fi
        route=$(guest_output ip -4 route get 1.1.1.1)
        guest=$(awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1);exit}}' <<< "$route")
        [[ $guest =~ ^[0-9.]+$ ]] || fail "VM ready. Get its address with: qm guest cmd $vmid network-get-interfaces"
        cat <<INFO
VM $vmid is ready at $guest ($revision).
Open a tunnel on the computer with the matching SSH private key:
  ssh -N -L 6080:127.0.0.1:6080 tacto@$guest
Open http://127.0.0.1:6080/vnc.html in its browser.
Read the VNC password in another terminal:
  ssh tacto@$guest sudo cat /var/lib/tacto-manual/secrets/vnc_password
INFO
        exit 0
    fi
    status=$(guest_output cat /var/lib/tacto-manual/status || true)
    if [[ $status == 'Provisioning failed'* ]]; then
        fail "$status. See /var/log/cloud-init-output.log inside VM $vmid."
    fi
    sleep 5
done
fail "VM $vmid did not report readiness. Check the VM console and /var/log/cloud-init-output.log. Repeat with the same ID, revision and SSH key to resume monitoring."
