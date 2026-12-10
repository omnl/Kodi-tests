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
container="$(docker create --network none --shm-size=512m -v "$archives:/packages:ro" "$image_id")"
trap 'docker rm -f "$container" >/dev/null' EXIT
docker start -a "$container" || true
status="$(docker inspect --format '{{.State.ExitCode}}' "$container")"
docker logs "$container" >"$output/console.log" 2>&1
docker cp "$container:/home/runner/results/." "$output/" || { cat "$output/console.log"; exit 1; }
if [[ "$status" != 0 ]]; then exit "$status"; fi
test -s "$output/passed.json"
