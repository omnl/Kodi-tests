#!/usr/bin/env bash
# Install the VM-local graphical client after the Kodi container is healthy.
set -euo pipefail
base=/opt/tacto/deploy/proxmox/console
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
    xserver-xorg-core xserver-xorg-input-libinput xserver-xorg-video-vesa \
    xserver-xorg-video-fbdev xinit xauth x11-utils x11-xserver-utils xdotool openbox \
    tigervnc-viewer tigervnc-tools
if ! getent passwd tacto-screen >/dev/null; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin tacto-screen
fi
install -D -m 0644 "$base/tacto-console.service" /etc/systemd/system/tacto-console.service
install -D -m 0644 "$base/40-tacto-display.conf" /etc/X11/xorg.conf.d/40-tacto-display.conf
systemctl daemon-reload
# Type=notify completes only after a full-size viewer window is mapped.
systemctl enable --now tacto-console.service
test -s /run/tacto-console/ready
