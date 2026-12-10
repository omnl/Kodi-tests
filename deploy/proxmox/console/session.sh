#!/usr/bin/env bash
set -euo pipefail
base=/opt/tacto/deploy/proxmox/console
run=/run/tacto-console
umask 077
rm -f "$run/ready"
install -d -m 0700 -o tacto-screen -g tacto-screen "$run/home"
export XAUTHORITY=$run/Xauthority
touch "$XAUTHORITY"
# xauth reads the cookie on stdin, outside the process arguments.
printf 'add :0 . %s\n' "$(mcookie)" | xauth -q -f "$XAUTHORITY"
tigervncpasswd -f < /var/lib/tacto-manual/secrets/vnc_password > "$run/vnc-passwd"
chgrp tacto-screen "$XAUTHORITY" "$run/vnc-passwd"
chmod 0640 "$XAUTHORITY" "$run/vnc-passwd"
# Xorg also implements sd_notify. Only the viewer may declare Kodi ready.
export TACTO_NOTIFY_SOCKET=${NOTIFY_SOCKET:?systemd notify socket is required}
unset NOTIFY_SOCKET
exec xinit "$base/viewer.sh" -- /usr/lib/xorg/Xorg :0 vt7 -keeptty -nolisten tcp \
    -auth "$XAUTHORITY" -logfile "$run/Xorg.log"
