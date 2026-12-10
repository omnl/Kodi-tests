#!/usr/bin/env bash
# Fetch and verify the exact Debian disk shared by Proxmox and acceptance tests.
set -euo pipefail
[[ $# == 1 ]] || { echo "Usage: $0 IMAGE.qcow2" >&2; exit 2; }
target=$1
version=20260525-2489
image=debian-13-generic-amd64-${version}.qcow2
mirrors=(
    https://cloud.debian.org/images/cloud
    https://cloudfront.debian.net/cdimage/cloud
)
expected=196092d1bfb73a66f08a7e1a7c5617645d8bc1bd909d705d12c27387c087cca66d15aa09ecc1b00bf9c2e99174b61c173b388db66b58201cc70e597acff883e3
verify() {
    local actual
    actual=$(sha512sum < "$1")
    [[ ${actual%% *} == "$expected" ]] || { echo "Debian image SHA-512 mismatch: $1" >&2; return 1; }
}
if [[ -e $target ]]; then
    verify "$target"
    exit 0
fi
mkdir -p -- "$(dirname -- "$target")"
partial=$(mktemp -- "${target}.XXXXXX")
trap 'rm -f -- "$partial"' EXIT
for mirror in "${mirrors[@]}"; do
    url="$mirror/trixie/$version/$image"
    echo "Fetching Debian image from $mirror" >&2
    : > "$partial"
    if curl --fail --location --silent --show-error --proto '=https' --proto-redir '=https' \
        --retry 2 --retry-all-errors --retry-max-time 120 --connect-timeout 20 --max-time 300 \
        --speed-limit 1024 --speed-time 45 --output "$partial" "$url" && verify "$partial"; then
        # A concurrent caller can only win with a file that also passes verification.
        ln -- "$partial" "$target" || verify "$target"
        exit 0
    fi
done
echo "Unable to obtain the pinned Debian image from either mirror." >&2
exit 1
