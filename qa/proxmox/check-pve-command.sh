#!/usr/bin/env bash
# Exercise collision and reuse paths without touching a PVE cluster.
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
            allocated) exit 1 ;;
            ready) echo "description: Tacto manual lab $REVISION console" ;;
            *) exit 90 ;;
        esac ;;
    "pvesh get") [[ $SCENARIO != allocated ]] ;;
    "qm status") echo 'status: running' ;;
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
for scenario in foreign allocated ready; do
    export SCENARIO=$scenario
    : > "$CALLS"
    if bash "$root/deploy/proxmox/create-vm.sh" --vmid "$vmid" --wait-seconds 3 > "$work/output" 2>&1; then
        [[ $scenario == ready ]] || { cat "$work/output" >&2; exit 1; }
        grep -q 'open Console' "$work/output"
    else
        case "$scenario" in
            foreign) grep -q 'already exists with another' "$work/output" ;;
            allocated) grep -q 'already allocated' "$work/output" ;;
            *) cat "$work/output" >&2; exit 1 ;;
        esac
    fi
    if grep -Eq '^(qm (create|start|stop|set|destroy)|curl |qemu-img )' "$CALLS"; then
        cat "$CALLS" >&2; exit 1
    fi
    echo "PVE command case passed: $scenario"
done
