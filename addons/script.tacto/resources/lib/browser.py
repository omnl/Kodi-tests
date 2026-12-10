"""Direct-hit Kodi controls, scoped navigation, PIN entry and embedded playback."""

import time
from pathlib import Path

import xbmc
import xbmcgui

from .external_session import ExternalSession
from .library import Library, LibraryError
from .navigation import Navigator
from .player_controls import GESTURE_ABORT, GESTURE_BEGIN, GESTURE_END, GESTURE_PAN, PlayerControls, SIDE_BUTTONS
from .state import StateError, StateStore


PAGE_SIZE = 6
BACK = (9, 10, 92, 216)
LEFT_SWIPE = 511
RIGHT_SWIPE = 521
FALLBACK = {
    "movies": "film", "movie": "film", "sets": "set", "set": "set",
    "shows": "show", "show": "show", "season": "show", "episode": "show",
}
DETAIL = {
    "movies": "Alle Filme", "sets": "Sammlungen", "shows": "Alle Serien",
    "movie": "Film abspielen", "set": "Filmset öffnen", "show": "Staffeln ansehen",
    "season": "Folgen ansehen", "episode": "Folge abspielen",
}


def display(value):
    """Render library text literally, without Kodi formatting or info expressions."""
    return " ".join(str(value).split()).translate(str.maketrans({"[": "［", "]": "］", "$": "＄"}))[:512]


class Browser(xbmcgui.WindowXMLDialog):
    def configure(self, profile):
        self.home = xbmcgui.Window(10000)
        self.store = StateStore(profile)
        self.library = Library(xbmc.executeJSONRPC)
        self.player = xbmc.Player()
        self.external = ExternalSession(xbmc.executeJSONRPC)
        self.nav = None
        self.done = False
        self.open_settings = False
        self.page = 0
        self.rows = []
        self.page_history = []
        self.pan_start = None
        self.pan_end = None
        self.last_pan_page = None
        self.query = ""
        self.mode = ""
        self.pin = ""
        self.first_pin = ""
        self.pin_step = ""
        self.message = ""
        self.player_started = False
        self.started_at = 0
        self.transport_until = 0
        self.surface_check_at = time.monotonic() + 2
        self.hidden_since = None
        self.props = {}
        self.trace_inputs = (Path(profile) / "input-trace.flag").is_file()
        self.touch_player = PlayerControls(self)
        self.home.clearProperty("tacto.unlocked")

    def put(self, key, value):
        if isinstance(value, bool):
            value = "true" if value else "false"
        value = str(value)
        if self.props.get(key) == value:
            return
        self.props[key] = value
        if value == "":
            self.home.clearProperty("Tacto." + key)
        else:
            self.home.setProperty("Tacto." + key, str(value))

    def clean(self):
        # Hide all controls before clearing labels to avoid stale pictures on shutdown.
        if self.mode == "player" and self.touch_player.dragging:
            self.touch_player.finish_drag(cancel=True)
        self.mode = ""
        self.pin = self.first_pin = ""
        for key in self.props:
            self.home.clearProperty("Tacto." + key)
        if not self.open_settings:
            self.home.clearProperty("tacto.unlocked")

    def onInit(self):
        self.hidden_since = None
        self.setProperty("Tacto.Surface", "true")
        self.put("WindowId", xbmcgui.getCurrentWindowDialogId())
        self.put("Active", True)
        self.load()

    def set_mode(self, mode, view):
        if self.mode == "player" and mode != "player":
            self.touch_player.reset()
        self.mode = mode
        self.put("Mode", mode)
        # Publish View last: coordinates, labels and accessibility info are now ready.
        self.put("View", view)

    def load(self):
        try:
            self.nav = Navigator(self.library, self.store)
            self.page_history.clear()
            self.query = ""
            self.refresh(0)
        except StateError:
            self.block()

    def block(self):
        self.nav = None
        self.pin = self.first_pin = ""
        self.home.clearProperty("tacto.unlocked")
        self.put("Locked", True)
        self.clear_entries()
        self.set_mode("error", "error")

    def clear_entries(self):
        for i in range(PAGE_SIZE):
            for field in ("Entry", "Detail", "Art", "Fallback"):
                self.put("{}.{}".format(field, i), "")

    def refresh(self, page=None):
        self.message = ""
        if self.nav.locked or self.nav.current.kind == "home":
            self.query = ""
        try:
            self.rows = self.nav.children()
            if self.query:
                needle = self.query.casefold()
                self.rows = [row for row in self.rows if needle in row.label.casefold()]
        except LibraryError as exc:
            self.rows = []
            self.message = display(exc)
        self.page = min(max(0, (len(self.rows) - 1) // PAGE_SIZE), self.page if page is None else page)
        self.render()

    def render(self):
        current = self.nav.current
        locked = self.nav.locked
        self.put("Locked", locked)
        if locked:
            self.home.clearProperty("tacto.unlocked")
        else:
            self.home.setProperty("tacto.unlocked", "true")
        self.put("Title", display(current.label))
        self.put("Heading", display(current.label))
        self.put("CanBack", self.nav.can_back)
        self.put("Trail", "Kiosk" if locked else ("" if current.kind == "home" else "Mediathek"))
        admin_label = ""
        if locked:
            admin_label = "Entsperren"
        elif self.nav.can_lock:
            admin_label = "Kiosk starten"
        elif current.kind == "home":
            admin_label = "Einstellungen"
        self.put("AdminLabel", admin_label)
        count = len(self.rows)
        noun = {
            "home": ("Bereich", "Bereiche"), "movies": ("Film", "Filme"),
            "set": ("Film", "Filme"), "sets": ("Filmset", "Filmsets"),
            "shows": ("Serie", "Serien"), "show": ("Staffel", "Staffeln"),
            "season": ("Folge", "Folgen"),
        }[current.kind]
        self.put("CanSearch", not locked and current.kind != "home")
        self.put("Filtered", bool(self.query))
        self.put("Summary", ('{} Treffer für „{}“'.format(count, display(self.query)) if self.query
                             else "{} {}".format(count, noun[count != 1])))
        self.put("Empty", not self.rows)
        self.put("EmptyAction", "Suche löschen" if self.query else "Erneut laden")
        empty_message = "Keine passenden Titel gefunden." if self.query else "Dieser Bereich enthält noch keine Einträge."
        self.put("Message", self.message or empty_message)
        self.put("PinStep", "")
        self.render_page()
        self.set_mode("browse", current.kind)

    def render_page(self):
        total = max(1, (len(self.rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        for i in range(PAGE_SIZE):
            pos = self.page * PAGE_SIZE + i
            row = self.rows[pos] if pos < len(self.rows) else None
            detail = (row.subtitle or DETAIL[row.kind]) if row else ""
            self.put("Entry." + str(i), display(row.label) if row else "")
            self.put("Detail." + str(i), display(detail))
            self.put("Art." + str(i), row.art if row else "")
            self.put("Fallback." + str(i), "tacto-{}.png".format(FALLBACK[row.kind]) if row else "")
        self.put("HasPrev", self.page > 0)
        self.put("HasNext", self.page + 1 < total)
        self.put("Footer", "Seite {} von {}".format(self.page + 1, total) if total > 1 else "")
        self.put("Page", self.page + 1)

    def turn(self, direction):
        target = self.page + direction
        if 0 <= target and target * PAGE_SIZE < len(self.rows):
            self.page = target
            self.render_page()

    def activate_card(self, slot):
        index = self.page * PAGE_SIZE + slot
        if index >= len(self.rows):
            return
        row = self.rows[index]
        if self.nav.activate(row) == "play":
            self.enter_player(row.label, self.library.playing_file)
        else:
            self.page_history.append((self.page, self.query))
            self.query = ""
            self.refresh(0)

    def enter_player(self, label, media_path=None, *, started=False):
        if (started and self.mode == "player" and media_path == self.touch_player.media_path
                and self.props.get("Heading") == display(label)):
            self.player_started = True
            return
        self.started_at = time.monotonic()
        self.player_started = started
        self.touch_player.reset(media_path)
        self.clear_entries()
        self.put("Heading", display(label))
        self.show_transport()
        self.set_mode("player", "player")

    def begin_pin(self, step):
        self.pin = self.first_pin = ""
        self.pin_step = step
        self.put("PinStep", step)
        self.put("PinHeading", "Kiosk entsperren" if step == "unlock" else "Kiosk-PIN festlegen")
        self.put("PinHint", "4 bis 12 Ziffern eingeben")
        self.getControl(31).setLabel("")
        self.set_mode("pin", "pin")

    def pin_input(self, index):
        keys = ("1","2","3","4","5","6","7","8","9","delete","0","submit")
        key = keys[index]
        if key == "delete":
            self.pin = self.pin[:-1]
        elif key == "submit":
            self.submit_pin()
        elif len(self.pin) < 12:
            self.pin += key
        self.getControl(31).setLabel("• " * len(self.pin))

    def submit_pin(self):
        pin, self.pin = self.pin, ""
        if len(pin) < 4:
            self.put("PinHint", "Mindestens 4 Ziffern eingeben")
            return
        if self.pin_step == "new":
            self.first_pin = pin
            self.pin_step = "confirm"
            self.put("PinHeading", "PIN bestätigen")
            self.put("PinHint", "Die gleiche PIN erneut eingeben")
            self.put("PinStep", "confirm")
            return
        if self.pin_step == "confirm":
            if self.first_pin != pin:
                self.begin_pin("new")
                self.put("PinHint", "Die PINs waren verschieden. Bitte eine neue PIN eingeben.")
                return
            self.first_pin = ""
            self.home.clearProperty("tacto.unlocked")
            self.nav.lock(pin)
        elif not self.nav.unlock(pin):
            self.put("PinHint", "Entsperren fehlgeschlagen. Bitte erneut versuchen.")
            return
        self.page_history.clear()
        self.query = ""
        self.refresh(0)

    def search(self):
        if self.nav.locked or self.nav.current.kind == "home":
            return
        keyboard = xbmc.Keyboard(self.query, "Titel in diesem Bereich suchen")
        keyboard.doModal()
        if keyboard.isConfirmed() and not self.nav.locked:
            self.query = keyboard.getText().strip()[:128]
            self.refresh(0)

    def admin(self):
        if self.nav.locked:
            self.begin_pin("unlock")
        elif self.nav.can_lock:
            self.begin_pin("new")
        elif self.nav.current.kind == "home":
            self.open_settings = self.done = True

    def back(self):
        if self.mode == "player":
            if self.touch_player.dragging:
                self.touch_player.finish_drag(cancel=True)
                return
            self.player.stop()
            self.refresh()
        elif self.mode == "pin":
            self.pin = self.first_pin = ""
            self.refresh()
        elif self.mode == "browse" and self.nav.back():
            page, self.query = self.page_history.pop() if self.page_history else (0, "")
            self.refresh(page)

    def show_transport(self):
        self.transport_until = time.monotonic() + 5
        self.put("Transport", True)
        self.update_play_label()

    def update_play_label(self):
        self.put("PlayLabel", "Fortsetzen" if xbmc.getCondVisibility("Player.Paused") else "Pause")

    def poll_interval(self):
        if self.mode == "player" and (self.touch_player.dragging or self.touch_player.pending_side is not None
                                      or self.props.get("Transport") == "true"):
            return 1 / 30
        return 0.15

    def tick(self):
        now = time.monotonic()
        if now >= self.surface_check_at:
            self.surface_check_at = now + 0.5
            if xbmc.getSkinDir() != "skin.tacto":
                self.done = True
                return
            # A host skin reload or Dialog.Close(all) can close a Python dialog
            # without stopping its interpreter. Release the singleton for Home's retry.
            if xbmcgui.getCurrentWindowDialogId() in (-1, 0, 9999):
                if self.hidden_since is None:
                    self.hidden_since = now
                elif now - self.hidden_since > 1:
                    self.done = True
                    return
            else:
                self.hidden_since = None
        self.external.poll(self)
        if self.mode != "player":
            return
        try:
            playing = self.player.isPlayingVideo()
            if playing:
                self.player_started = True
                self.touch_player.tick()
                self.update_play_label()
                if not self.touch_player.dragging and now >= self.transport_until and not xbmc.getCondVisibility("Player.Paused"):
                    self.put("Transport", False)
            elif self.player_started or time.monotonic() - self.started_at > 15:
                failure = not self.player_started
                if failure:
                    self.player.stop()
                self.refresh()
                if failure:
                    self.put("Footer", "Wiedergabe konnte nicht gestartet werden.")
        except StateError:
            self.player.stop()
            self.block()

    def onClick(self, controlId):
        try:
            self.click(controlId)
        except StateError:
            self.block()
        except (ValueError, LibraryError) as exc:
            self.pin = self.first_pin = ""
            try:
                self.refresh()
                self.put("Footer", display(exc))
            except StateError:
                self.block()

    def click(self, control):
        if self.mode == "pin":
            if 301 <= control <= 312:
                self.pin_input(control - 301)
            elif control == 30:
                self.back()
        elif self.mode == "player":
            if control == 40:
                self.touch_player.toggle_transport()
            elif control in SIDE_BUTTONS:
                self.touch_player.side_tap(control)
            elif control == 41:
                self.back()
            elif control in (42, 48) and self.player.isPlayingVideo():
                self.player.pause()
                self.show_transport()
            elif control == 43:
                self.put("SeekInput", "slider")
                self.touch_player.slider_event()
            elif control in (44, 45):
                self.touch_player.jump(-10 if control == 44 else 10)
        elif self.mode == "error" and control == 25:
            self.load()
        elif self.mode == "browse":
            if 100 <= control < 100 + PAGE_SIZE:
                self.activate_card(control - 100)
            elif control == 20:
                self.back()
            elif control == 21:
                self.admin()
            elif control in (22, 23):
                self.turn(-1 if control == 22 else 1)
            elif control == 26:
                self.search()
            elif control in (24, 27):
                self.query = ""
                self.refresh(0)

    def page_gesture(self, action):
        # Kodi can emit a directional swipe, a series of pan events, or both.
        code = action.getId()
        if code == GESTURE_BEGIN:
            self.pan_start = self.pan_end = (action.getAmount1(), action.getAmount2())
            self.last_pan_page = None
        elif code == GESTURE_PAN and self.pan_start is not None:
            self.pan_end = (action.getAmount1(), action.getAmount2())
        elif code == GESTURE_END and self.pan_start is not None:
            dx = self.pan_end[0] - self.pan_start[0]
            dy = self.pan_end[1] - self.pan_start[1]
            self.pan_start = self.pan_end = None
            try:
                width = int(xbmc.getInfoLabel("System.ScreenWidth"))
            except (TypeError, ValueError):
                return
            if abs(dx) > max(50, width * 0.10) and abs(dx) > abs(dy) * 1.5:
                direction = 1 if dx < 0 else -1
                self.turn(direction)
                self.last_pan_page = (direction, time.monotonic())
        elif code == GESTURE_ABORT:
            self.pan_start = self.pan_end = None
        elif code in (LEFT_SWIPE, RIGHT_SWIPE):
            direction = 1 if code == LEFT_SWIPE else -1
            self.pan_start = self.pan_end = None
            if self.last_pan_page:
                previous, when = self.last_pan_page
                self.last_pan_page = None
                if previous == direction and time.monotonic() - when < 0.18:
                    return
            self.turn(direction)

    def onAction(self, action):
        code = action.getId()
        try:
            if code in BACK:
                self.back()
            elif self.mode == "player":
                self.touch_player.action(action)
            elif self.mode == "browse":
                self.page_gesture(action)
        except StateError:
            self.block()
