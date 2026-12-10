#!/usr/bin/env bash
# Exercise Proxmox command construction, collision and reuse without a cluster.
set -euo pipefail
(( EUID == 0 )) || { echo 'Run in a disposable Linux CI job as root.' >&2; exit 2; }
root=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
vmid=$((70000000 + $$))
trap 'rm -rf -- "$work"; rm -f -- "/run/lock/tacto-proxmox-$vmid.lock"' EXIT
mkdir "$work/bin"
export PATH="$work/bin:$PATH"
export TACTO_IMAGE_CACHE="$work/image-cache"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$root"
export REVISION
REVISION=$(git -C "$root" rev-parse HEAD)
export CALLS="$work/calls"
cat > "$work/bin/pve-double" <<'MOCK'
#!/usr/bin/env bash
set -eu
tool=${0##*/}
printf '%s %s\n' "$tool" "$*" >> "$CALLS"
case "$tool $1" in
    "ip link") exit 0 ;;
    "pvesm status") printf '%s dir active 100 20 80 20%%\n' "$3" ;;
    "qm config")
        case "$SCENARIO" in
            foreign) echo 'description: VM owned by another operator' ;;
            allocated|new) exit 1 ;;
            old_profile) echo "description: Tacto manual lab $REVISION console" ;;
            ready) echo "description: Tacto manual lab $REVISION console (1c/1536MiB/16GiB)" ;;
            *) exit 90 ;;
        esac ;;
    "pvesh get") [[ $SCENARIO != allocated ]] ;;
    "pvesm path") printf '%s/seed.iso\n' "$TEST_WORK" ;;
    "qemu-img resize"|"qm create"|"qm start") [[ $SCENARIO == new ]] ;;
    "qm status")
        if [[ $SCENARIO == new ]]; then echo 'status: stopped'; else echo 'status: running'; fi ;;
    "qm guest")
        case "${*:5}" in
            "cat /var/lib/tacto-manual/ready") printf '{"exitcode":0,"out-data":"%s"}\n' "$REVISION" ;;
            "test -e /run/tacto-console/ready"|"curl --max-time 3 -fsS -o /dev/null http://127.0.0.1:6080/vnc.html") echo '{"exitcode":0}' ;;
            *) exit 91 ;;
        esac ;;
    *) echo "Unexpected provisioning operation: $tool $*" >&2; exit 91 ;;
esac
MOCK
chmod +x "$work/bin/pve-double"
for command in qm pvesh pvesm ip qemu-img curl; do ln -s pve-double "$work/bin/$command"; done
for scenario in foreign allocated old_profile ready; do
    export SCENARIO=$scenario
    : > "$CALLS"
    if bash "$root/deploy/proxmox/create-vm.sh" --vmid "$vmid" --wait-seconds 3 > "$work/output" 2>&1; then
        [[ $scenario == ready ]] || { cat "$work/output" >&2; exit 1; }
        grep -q 'open Console' "$work/output"
    else
        case "$scenario" in
            foreign|old_profile) grep -q 'already exists with another' "$work/output" ;;
            allocated) grep -q 'already allocated' "$work/output" ;;
            *) cat "$work/output" >&2; exit 1 ;;
        esac
    fi
    if grep -Eq '^(qm (create|start|stop|set|destroy)|curl |qemu-img )' "$CALLS"; then
        cat "$CALLS" >&2; exit 1
    fi
    echo "PVE command case passed: $scenario"
done

# Isolate the first-create CLI from downloads. The full QEMU workflow exercises
# the real seed, cloud image and disk with the same hardware defaults.
mkdir "$work/installer"
cp "$root/deploy/proxmox/"{create-vm.sh,defaults.sh} "$work/installer/"
printf '%s\n' 'touch -- "$1"' > "$work/installer/fetch-image.sh"
printf '%s\n' 'touch -- "${!#}"' > "$work/installer/build-seed.sh"
export TEST_WORK="$work" SCENARIO=new
export GIT_DIR
GIT_DIR=$(git -C "$root" rev-parse --absolute-git-dir)
: > "$CALLS"
bash "$work/installer/create-vm.sh" --vmid "$vmid" --wait-seconds 3 > "$work/output"
grep -q 'open Console' "$work/output"
grep -Eq '^qemu-img resize -f qcow2 .* 16G$' "$CALLS"
grep -Eq "^qm create $vmid .* --sockets 1 --cores 1 --cpuunits 50 --memory 1536 " "$CALLS"
grep -Fxq "qm start $vmid" "$CALLS"
echo 'PVE command case passed: small guest creation'
