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
# Run openbox itself, never openbox-session (which would load desktop autostart).
# The only client uses the guest X socket and Kodi's private network namespace.
as_screen=(setpriv --reuid=tacto-screen --regid=tacto-screen --clear-groups
    --no-new-privs --bounding-set=-all -- env -i PATH=/usr/bin:/bin HOME="$run/home"
    LANG=C.UTF-8 DISPLAY="$DISPLAY" XAUTHORITY="$XAUTHORITY")
"${as_screen[@]}" openbox --sm-disable --config-file /opt/tacto/deploy/proxmox/console/openbox.xml &
wm=$!
# Do not race the WM's acquisition of the EWMH root properties.
for attempt in {1..60}; do
    kill -0 "$wm"
    if xprop -root _NET_SUPPORTING_WM_CHECK | grep -q 'window id # 0x'; then break; fi
    sleep .1
done
xprop -root _NET_SUPPORTING_WM_CHECK | grep -q 'window id # 0x'
nsenter --target "$pid" --net -- "${as_screen[@]}" \
    xtigervncviewer -FullScreen -MenuKey= -FullScreenSystemKeys -Shared -RemoteResize=0 \
    -AlertOnFatalError=0 -ReconnectOnError=0 -SendClipboard=0 -AcceptClipboard=0 \
    -SecurityTypes=VncAuth -passwd "$run/vnc-passwd" 127.0.0.1::5900 2>"$run/viewer.log" &
viewer=$!
# The server sends a pixel format only after VNC authentication. The WM's
# current active window then attests that this client is mapped fullscreen.
for attempt in {1..80}; do
    kill -0 "$wm" 2>/dev/null && kill -0 "$viewer" 2>/dev/null || break
    if grep -Fq 'Using pixel format' "$run/viewer.log"; then
        window=$(xdotool getactivewindow 2>/dev/null || true)
        if [[ -n $window ]] &&
           xprop -id "$window" _NET_WM_STATE 2>/dev/null | grep -q '_NET_WM_STATE_FULLSCREEN' &&
           xdotool getwindowgeometry "$window" 2>/dev/null | grep -Fq 'Geometry: 1280x720'; then
            printf '1280x720 on %s\n' "$output" > "$run/ready"
            NOTIFY_SOCKET="$TACTO_NOTIFY_SOCKET" systemd-notify --ready --status="Kodi on virtual VGA $output (1280x720)"
            wait "$viewer"
            exit
        fi
    fi
    sleep 0.25
done
echo 'Viewer failed to authenticate and present fullscreen on virtual VGA:' >&2
tail -40 "$run/viewer.log" >&2 || true
xrandr --current >&2 || true
xprop -root _NET_SUPPORTING_WM_CHECK _NET_ACTIVE_WINDOW _NET_CLIENT_LIST >&2 || true
xwininfo -root -tree >&2 || true
exit 1
