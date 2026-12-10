#!/usr/bin/env bash
# Execute on a disposable Linux VM with Docker.
set -euo pipefail
qa_dir="$(cd "$(dirname "$0")" && pwd)"
archives="$(realpath "${1:-dist}")"
output="${2:-qa-results}"
mkdir -p "$output"
if [[ -n "$(ls -A "$output")" ]]; then
    echo "Choose an empty output directory so previous screenshots cannot be mistaken for this run." >&2
    exit 2
fi
docker build --iidfile "$output/image.id" "$qa_dir" 2>&1 | tee "$output/image-build.log"
image_id="$(cat "$output/image.id")"
# Kodi starts network services only with a usable non-loopback interface.
# An unconnected internal bridge provides one without publishing any ports or external route.
network="tacto-qa-$$"
docker network create --internal "$network" >/dev/null
trap 'docker network rm "$network" >/dev/null' EXIT
generator="$(realpath "$qa_dir/../tools/generate_previews.py")"
container="$(docker create --network "$network" --shm-size=512m \
    -v "$archives:/packages:ro" -v "$generator:/opt/tacto-qa/generate_previews.py:ro" "$image_id")"
trap 'docker rm -f "$container" >/dev/null; docker network rm "$network" >/dev/null' EXIT
docker start -a "$container" || true
status="$(docker inspect --format '{{.State.ExitCode}}' "$container")"
docker logs "$container" >"$output/console.log" 2>&1
docker cp "$container:/home/runner/results/." "$output/" || { cat "$output/console.log"; exit 1; }
if [[ "$status" != 0 ]]; then exit "$status"; fi
test -s "$output/passed.json"
