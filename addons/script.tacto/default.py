"""Skin actions. Kodi owns the media library, navigation and playback queue."""
import sys


def main(args):
    if args in (["kiosk-enable"], ["kiosk-disable"]):
        from resources.lib.kiosk import configure

        configure(args[0] == "kiosk-enable")
    elif args == ["player"]:
        from resources.lib.touch_player import open_player

        open_player()


if __name__ == "__main__":
    main(sys.argv[1:])
