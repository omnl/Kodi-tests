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
        # Kodi can post its timed "keep this skin?" dialog just after Home loads.
        # Leave confirmations accessible, including when the previous skin is restored.
        monitor = xbmc.Monitor()
        if monitor.waitForAbort(0.5):
            return
        while xbmc.getCondVisibility("System.HasActiveModalDialog"):
            if xbmc.getSkinDir() != "skin.tacto" or monitor.waitForAbort(0.15):
                return
        if xbmc.getSkinDir() != "skin.tacto" or xbmcgui.getCurrentWindowId() != 10000:
            return
        window = Browser("TactoBrowser.xml", addon.getAddonInfo("path"), "Default", "720p")
        window.configure(profile)
        window.setProperty("Tacto.Surface", "true")
        try:
            window.show()
            while not window.done and not monitor.waitForAbort(1 / 30 if window.mode == "player" else 0.15):
                window.tick()
        finally:
            window.close()
            window.clean()
        if window.open_settings and not monitor.abortRequested():
            xbmc.executebuiltin("ActivateWindow(settings)")


if __name__ == "__main__":
    main()
