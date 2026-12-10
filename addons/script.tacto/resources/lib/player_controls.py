"""Touch input for the embedded video surface. Times are seconds on the current media."""
import json
import math
import time

import xbmc

from .live_frame import LiveFrame
from .preview import MediaPreview

# Mouse actions sent by X11 and touch gestures sent by Kodi's Android input driver.
LEFT_CLICK = 100
DOUBLE_CLICK = 103
MOUSE_DRAG = 106
DRAG_END = 109
GESTURE_BEGIN = 501
GESTURE_PAN = 504
GESTURE_ABORT = 505
GESTURE_END = 599
SIDE_BUTTONS = {46: -10, 47: 10}
# Match Kodi Omega's native MOUSE_DOUBLE_CLICK_LENGTH so a deferred single tap
# cannot toggle the controls before a valid second pointer event.
DOUBLE_TAP_SECONDS = 0.50
LIVE_PREVIEW_INTERVAL = 0.22
FRAME_INTERVAL = 0.15


def timestamp(seconds):
    hours, rest = divmod(int(max(0, seconds)), 3600)
    minutes, seconds = divmod(rest, 60)
    return (f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}")


def safe_target(seconds, duration):
    return min(max(0.0, seconds), max(0.0, duration - 0.1))


class PlayerControls:
    def __init__(self, view, clock=time.monotonic):
        self.view = view
        self.clock = clock
        self.preview = None
        self.pending_side = None
        self.tap_deadline = 0
        self.feedback_until = 0
        self.drag_origin = None
        self.drag_file = None
        self.target = 0.0
        self.duration = 0.0
        self.live_last = None
        self.live_due = 0.0
        self.last_percent = None
        self.kind = ""
        self.last_slider_sync = 0.0
        self.capture_events = set()
        self.capture = None
        self.capture_due = 0.0
        self.media_path = None
        self.viewport = None
        self.raw_drag = False
        self.reported_error = False
        self.pause_attempted = False
        self.paused_player = None

    def trace(self, message):
        if self.view.trace_inputs:
            xbmc.log("[Tacto input] " + message, xbmc.LOGINFO)

    @property
    def dragging(self):
        return self.drag_origin is not None

    def reset(self, media_path=None):
        # A stream can be replaced over JSON-RPC mid-drag. Never seek a replacement.
        self.media_path = media_path
        self.preview = MediaPreview(media_path) if media_path else None
        self.pending_side = None
        self.feedback_until = 0
        self.clear_drag()
        self.view.put("SeekFeedback", "")
        self.view.put("SeekSide", "")

    def clear_drag(self):
        if self.capture is not None:
            self.capture.close()
            self.capture = None
        self.capture_due = 0.0
        self.capture_events.clear()
        self.drag_origin = self.drag_file = None
        self.kind = ""
        self.last_percent = None
        self.live_last = None
        self.viewport = None
        self.raw_drag = False
        self.paused_player = None
        self.pause_attempted = False
        self.view.put("Scrubbing", False)
        for key in ("PreviewTime", "PreviewImage", "PreviewKind", "PreviewPercent"):
            self.view.put(key, "")

    def toggle_transport(self):
        self.pending_side = None
        if self.view.home.getProperty("Tacto.Transport") == "true":
            self.view.put("Transport", False)
        else:
            self.view.show_transport()

    def side_tap(self, control, native_double=False):
        now = self.clock()
        if native_double or (self.pending_side == control and now <= self.tap_deadline):
            self.pending_side = None
            self.jump(SIDE_BUTTONS[control])
        else:
            self.pending_side = control
            self.tap_deadline = now + DOUBLE_TAP_SECONDS

    def jump(self, delta):
        player = self.view.player
        if not xbmc.getCondVisibility("Player.SeekEnabled"):
            return
        try:
            duration = player.getTotalTime()
            if not math.isfinite(duration) or duration <= 0:
                return
            player.seekTime(safe_target(player.getTime() + delta, duration))
        except RuntimeError:
            return
        self.view.put("SeekSide", "left" if delta < 0 else "right")
        self.view.put("SeekFeedback", "−10 s" if delta < 0 else "+10 s")
        self.feedback_until = self.clock() + 0.85
        # Double-tap works with the transport hidden. Explicit buttons retain controls.
        self.view.transport_until = self.clock() + 5

    def current_file(self):
        try:
            return self.view.player.getPlayingFile()
        except RuntimeError:
            return None

    @staticmethod
    def player_rpc(method, **params):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        try:
            return json.loads(xbmc.executeJSONRPC(json.dumps(request))).get("result")
        except (RuntimeError, ValueError, TypeError, AttributeError):
            return None

    def pause_live_preview(self):
        if self.pause_attempted:
            return
        self.pause_attempted = True
        for player in self.player_rpc("Player.GetActivePlayers") or ():
            if player.get("type") != "video":
                continue
            player_id = player["playerid"]
            properties = self.player_rpc("Player.GetProperties", playerid=player_id, properties=["speed"]) or {}
            if properties.get("speed") != 1 or self.current_file() != self.drag_file:
                return
            result = self.player_rpc("Player.PlayPause", playerid=player_id, play=False) or {}
            if result.get("speed") == 0:
                self.paused_player = player_id
            return

    def restore_live_playback(self):
        # Kodi reuses player IDs. Confirm the stream and its state immediately
        # before releasing a pause that this gesture actually acquired.
        player_id, self.paused_player = self.paused_player, None
        if player_id is None or not self.view.player.isPlayingVideo() or self.current_file() != self.drag_file:
            return
        properties = self.player_rpc("Player.GetProperties", playerid=player_id, properties=["speed"]) or {}
        if properties.get("speed") == 0 and self.current_file() == self.drag_file:
            self.player_rpc("Player.PlayPause", playerid=player_id, play=True)

    def begin_drag(self):
        player = self.view.player
        if not xbmc.getCondVisibility("Player.SeekEnabled") or not player.isPlayingVideo():
            return False
        self.duration = player.getTotalTime()
        if self.duration <= 0 or not math.isfinite(self.duration):
            return False
        self.drag_file = self.current_file()
        if not self.drag_file or self.media_path and self.drag_file != self.media_path:
            self.trace("drag rejected: missing or changed decoder identity")
            return False
        self.capture_supported = not (xbmc.getCondVisibility("System.Platform.Android") and
                                      xbmc.getInfoLabel("Player.Process(pixformat)").casefold() == "surface")
        self.drag_origin = player.getTime()
        self.pending_side = None
        self.live_due = 0
        self.live_last = None
        return True

    def slider_event(self):
        if self.view.trace_inputs:
            self.trace("onClick 43 percent={} dragging={} raw={}".format(
                self.view.getControl(43).getPercent(), self.dragging, self.raw_drag))
        if not self.raw_drag:
            self.move_slider()

    def move_slider(self, pct=None):
        try:
            if not self.dragging and not self.begin_drag():
                return
            if self.current_file() != self.drag_file:
                self.clear_drag()
                return
            if pct is None:
                pct = float(self.view.getControl(43).getPercent())
            if not math.isfinite(pct):
                return
            pct = min(100, max(0, pct))
            if pct == self.last_percent:
                return
            self.last_percent = pct
            self.target = safe_target(self.duration * pct / 100, self.duration)
            image = self.preview.frame(self.target) if self.preview else ""
            if image or self.kind != "live":
                self.view.put("PreviewImage", image)
            self.kind = "frame" if image else "live"
            self.view.put("PreviewTime", timestamp(self.target))
            self.view.put("PreviewPercent", f"{pct:.2f}")
            self.view.put("PreviewKind", self.kind)
            self.view.getControl(49).setPosition(round(min(962, max(42, 52 + 1176 * pct / 100 - 138))), 374)
            self.view.getControl(51).setPercent(pct)
            self.view.put("Scrubbing", True)
            self.trace("preview {} percent={:.2f} time={:.2f}".format(self.kind, pct, self.target))
            self.view.show_transport()
        except RuntimeError as error:
            if not self.reported_error:
                xbmc.log("[Tacto] Seek preview unavailable: {}".format(error), xbmc.LOGWARNING)
                self.reported_error = True
            self.finish_drag(cancel=True)

    def finish_drag(self, cancel=False):
        if not self.dragging:
            return
        self.trace("finish cancel={} target={:.2f}".format(cancel, self.target))
        try:
            if (self.view.player.isPlayingVideo() and self.current_file() == self.drag_file
                    and xbmc.getCondVisibility("Player.SeekEnabled")):
                if not cancel:
                    self.view.player.seekTime(self.target)
                elif self.live_last is not None:
                    self.view.player.seekTime(self.drag_origin)
        except RuntimeError:
            pass  # Playback ended during a pointer sequence.
        finally:
            self.restore_live_playback()
            self.clear_drag()
            self.view.show_transport()

    def pointer_drag(self, action):
        # WindowXML delivers the original physical pointer coordinates after native
        # hit testing. The slider may emit only its initial GUI_MSG_CLICKED on some
        # backends. Track raw drag/pan events as well, including outside the rail.
        if self.view.home.getProperty("Tacto.Transport") != "true":
            return
        if self.viewport is None:
            try:
                self.viewport = (max(1, int(xbmc.getInfoLabel("System.ScreenWidth"))),
                                 max(1, int(xbmc.getInfoLabel("System.ScreenHeight"))))
            except (ValueError, TypeError):
                return
        x = 1280 * action.getAmount1() / self.viewport[0]
        y = 720 * action.getAmount2() / self.viewport[1]
        if self.dragging or (52 <= x <= 1228 and 570 <= y <= 622):
            pct = min(100, max(0, 100 * (x - 52) / 1176))
            self.view.put("SeekInput", "pointer-{}".format(action.getId()))
            self.move_slider(pct)
            if self.dragging:
                self.raw_drag = True
                self.view.getControl(43).setPercent(pct)

    def action(self, action):
        code = action.getId()
        if self.view.trace_inputs and code in (LEFT_CLICK, DOUBLE_CLICK, MOUSE_DRAG, DRAG_END,
                                              GESTURE_BEGIN, GESTURE_PAN, GESTURE_END, GESTURE_ABORT):
            self.trace("action {} ({:.1f},{:.1f}) dragging={}".format(
                code, action.getAmount1(), action.getAmount2(), self.dragging))
        if code in (MOUSE_DRAG, GESTURE_BEGIN, GESTURE_PAN):
            self.pointer_drag(action)
        elif code == DOUBLE_CLICK:
            try:
                control = self.view.getFocusId()
            except RuntimeError:
                control = None
            if control in SIDE_BUTTONS or self.pending_side in SIDE_BUTTONS:
                self.side_tap(control if control in SIDE_BUTTONS else self.pending_side, native_double=True)
        elif self.dragging:
            if code == GESTURE_ABORT:
                self.finish_drag(cancel=True)
            elif code in (LEFT_CLICK, DRAG_END, GESTURE_END, 1, 2, 3, 4, 7, 104, 105):
                # The native slider reports the final percentage via GUI_MSG_CLICKED
                # before WindowXML queues the release action. A tap is also a release.
                self.finish_drag()

    def tick(self):
        now = self.clock()
        if self.pending_side is not None and now > self.tap_deadline:
            self.toggle_transport()
        if self.feedback_until and now >= self.feedback_until:
            self.feedback_until = 0
            self.view.put("SeekFeedback", "")
            self.view.put("SeekSide", "")
        if self.dragging:
            if self.current_file() != self.drag_file:
                self.clear_drag()
            elif self.kind == "live" and now >= self.live_due and self.target != self.live_last:
                # Decode a real frame for an ordinary file with no storyboard. Only
                # one target per interval reaches the decoder. Pause the soundtrack
                # during this drag, retaining ownership only after Kodi confirms it.
                try:
                    self.pause_live_preview()
                    if self.current_file() != self.drag_file:
                        self.clear_drag()
                        return
                    self.view.player.seekTime(self.target)
                    self.live_last = self.target
                    self.live_due = now + LIVE_PREVIEW_INTERVAL
                    self.capture_due = now + .06
                except RuntimeError:
                    self.finish_drag(cancel=True)
            elif self.kind == "live" and self.live_last is not None and now >= self.capture_due:
                self.capture_due = now + FRAME_INTERVAL
                self.capture_frame()
        elif now >= self.last_slider_sync and self.view.home.getProperty("Tacto.Transport") == "true":
            self.last_slider_sync = now + 0.2
            try:
                total = self.view.player.getTotalTime()
                if total > 0:
                    self.view.getControl(43).setPercent(100 * self.view.player.getTime() / total)
            except RuntimeError:
                pass

    def trace_capture(self, event, position, detail=""):
        if self.view.trace_inputs and event not in self.capture_events:
            self.capture_events.add(event)
            self.trace(f"live capture {event}: pointer={self.target:.2f}, seek={self.live_last:.2f}, "
                       f"decoder={position:.2f} {detail}")

    def capture_frame(self):
        position = 0.0
        try:
            # The finger can move before the coalesced seek catches up. Show the
            # most recent decoded target during the gesture, including in motion.
            position = self.view.player.getTime()
            if not self.capture_supported:
                # MediaCodec Surface decodes outside the GUI framebuffer. Kodi 21
                # implements this renderer's capture as a no-op. Never read it.
                self.trace_capture("unavailable-surface", position)
                return
            if abs(position - self.live_last) > 1.5:
                self.trace_capture("waiting-for-seek", position)
                return
            if self.capture is None:
                import xbmcvfs
                self.capture = LiveFrame(xbmc.RenderCapture(), xbmcvfs.translatePath("special://temp/"))
            path = self.capture.frame()
            if path and self.current_file() == self.drag_file:
                self.view.put("PreviewImage", path)
                self.trace_capture("published-frame", position)
            elif not self.capture.serial:
                self.trace_capture("waiting-for-renderer", position)
        except (OSError, RuntimeError, ValueError) as error:
            self.trace_capture("error", position, type(error).__name__)
            if not self.reported_error:
                xbmc.log(f"[Tacto] Decoder preview is unavailable: {error}", xbmc.LOGWARNING)
                self.reported_error = True
