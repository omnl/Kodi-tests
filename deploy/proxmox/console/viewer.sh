#!/usr/bin/env bash
# xinit invokes this on the guest VGA. The RFB client only needs Kodi's loopback.
set -euo pipefail
run=/run/tacto-console
cd /opt/tacto/deploy/manual
output=$(xrandr --query | awk '$2 == "connected" && !out {out=$1} END {print out}')
[[ -n $output ]] || { echo 'No guest display connected' >&2; exit 1; }
if ! xrandr --output "$output" --mode 1280x720; then
    xrandr --newmode Tacto-720p 74.25 1280 1390 1430 1650 720 725 730 750 +hsync +vsync
    xrandr --addmode "$output" Tacto-720p
    xrandr --output "$output" --mode Tacto-720p
fi
xset s off
# A reboot may start Xorg just before Docker has restored this container.
for attempt in {1..90}; do
    container=$(docker compose -f compose.yaml ps -q kodi)
    if [[ -n $container ]] && [[ $(docker inspect -f '{{.State.Health.Status}}' "$container") == healthy ]]; then
        break
    fi
    sleep 1
done
[[ -n $container ]]
pid=$(docker inspect -f '{{.State.Pid}}' "$container")
[[ $pid =~ ^[1-9][0-9]*$ ]]
# Keep the guest mount namespace (the real X socket and its cookie) and join
# only the container network. Drop UID, groups and capabilities before VNC.
nsenter --target "$pid" --net -- \
    setpriv --reuid=tacto-screen --regid=tacto-screen --clear-groups --no-new-privs \
    --bounding-set=-all -- env -i PATH=/usr/bin:/bin HOME="$run/home" LANG=C.UTF-8 \
    DISPLAY="$DISPLAY" XAUTHORITY="$XAUTHORITY" \
    xtigervncviewer -FullScreen -geometry 1280x720+0+0 -MenuKey= \
    -FullScreenSystemKeys -Shared -RemoteResize=0 -AlertOnFatalError=0 -ReconnectOnError=0 \
    -SendClipboard=0 -AcceptClipboard=0 -SecurityTypes=VncAuth \
    -passwd "$run/vnc-passwd" 127.0.0.1::5900 &
viewer=$!
for attempt in {1..80}; do
    kill -0 "$viewer" 2>/dev/null || { wait "$viewer"; exit 1; }
    windows=$(xdotool search --onlyvisible --class '^vncviewer$' || true)
    for window in $windows; do
        if xdotool getwindowgeometry "$window" | grep -Fq 'Geometry: 1280x720'; then
            xdotool windowfocus "$window"
            printf '1280x720 on %s\n' "$output" > "$run/ready"
            systemd-notify --ready --status="Kodi on virtual VGA $output (1280x720)"
            wait "$viewer"
            exit
        fi
    done
    sleep 0.25
done
echo 'TigerVNC failed to map its fullscreen Kodi window' >&2
kill "$viewer" || true
exit 1
