#!/usr/bin/env bash
# Start the documented Compose service in a unique disposable project.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
results=$(realpath -m "${1:-manual-results}")
mkdir -p "$results"
if [[ -n "$(ls -A "$results")" ]]; then echo 'Choose an empty evidence directory.' >&2; exit 2; fi
work=$(mktemp -d)
export COMPOSE_FILE="$repo/deploy/manual/compose.yaml"
export COMPOSE_PROJECT_NAME="tacto-qa-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
export TACTO_VNC_PASSWORD_FILE="$work/vnc-pass"
export TACTO_WEB_PORT="${TACTO_WEB_PORT:-6080}"
python3 -c 'import secrets; print(secrets.token_hex(4))' > "$TACTO_VNC_PASSWORD_FILE"
# The temporary directory is owner-only; allow the unprivileged display process
# to read the single bind-mounted file inside this test container.
chmod 0444 "$TACTO_VNC_PASSWORD_FILE"
cleanup() {
    docker compose logs --no-color --tail=350 > "$results/service.log" 2>&1 || true
    docker compose down --volumes --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT
docker compose up -d --build kodi
python3 "$repo/qa/manual/smoke.py" --url "http://127.0.0.1:$TACTO_WEB_PORT" \
    --password-file "$TACTO_VNC_PASSWORD_FILE" --results "$results"
