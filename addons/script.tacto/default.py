"""Entry point for the Tacto touch surface."""

import errno
import os
from contextlib import contextmanager
from pathlib import Path

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.browser import Browser


@contextmanager
def single_surface(directory):
    """Hold a per-profile OS lock across Kodi's independent script interpreters."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "surface.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            yield False
        else:
            yield True


def main():
    addon = xbmcaddon.Addon()
    profile = Path(xbmcvfs.translatePath(addon.getAddonInfo("profile")))
    with single_surface(profile) as acquired:
        if not acquired:
            return
        window = Browser("TactoBrowser.xml", addon.getAddonInfo("path"), "Default", "720p")
        window.configure(profile)
        monitor = xbmc.Monitor()
        try:
            window.show()
            while not window.done and not monitor.waitForAbort(0.15):
                window.tick()
        finally:
            window.close()
            window.clean()
        if window.open_settings and not monitor.abortRequested():
            xbmc.executebuiltin("ActivateWindow(settings)")


if __name__ == "__main__":
    main()
