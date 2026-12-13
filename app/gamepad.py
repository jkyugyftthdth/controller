"""Virtual Xbox 360 controller via ViGEmBus (vgamepad). Same interface as Keyboard."""
import queue
import threading
import time

import vgamepad as vg

B = vg.XUSB_BUTTON
MIN_PRESS = 0.04   # a button stays down at least this long (s) so the game polls it
MIN_GAP = 0.03     # and stays up at least this long between taps, so fast mashing gives separate presses
# Phone key -> Xbox button. Triggers (acc = RT, brk = LT) and the sticks are analog and handled in apply().
BUTTONS = {
    "a": B.XUSB_GAMEPAD_A, "b": B.XUSB_GAMEPAD_B, "x": B.XUSB_GAMEPAD_X, "y": B.XUSB_GAMEPAD_Y,
    "lb": B.XUSB_GAMEPAD_LEFT_SHOULDER, "rb": B.XUSB_GAMEPAD_RIGHT_SHOULDER,
    "up": B.XUSB_GAMEPAD_DPAD_UP, "down": B.XUSB_GAMEPAD_DPAD_DOWN,
    "left": B.XUSB_GAMEPAD_DPAD_LEFT, "right": B.XUSB_GAMEPAD_DPAD_RIGHT,
    "start": B.XUSB_GAMEPAD_START, "back": B.XUSB_GAMEPAD_BACK, "guide": B.XUSB_GAMEPAD_GUIDE,
    "l3": B.XUSB_GAMEPAD_LEFT_THUMB, "r3": B.XUSB_GAMEPAD_RIGHT_THUMB,
    # old names, kept so an older cached phone page still works
    "hb": B.XUSB_GAMEPAD_A, "rw": B.XUSB_GAMEPAD_Y, "nt": B.XUSB_GAMEPAD_X,
}


def _num(v, default=0.0) -> float:
    try:
        return max(-1.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


def _axes(v):
    """[x, y] from the phone -> two floats in -1..1 (y positive = up)."""
    if isinstance(v, (list, tuple)) and len(v) == 2:
        return _num(v[0]), _num(v[1])
    return 0.0, 0.0


class Gamepad:
    name = "Virtual Xbox controller"

    def __init__(self):
        self.pad = vg.VX360Gamepad()  # raises if the ViGEmBus driver is not installed
        self._lock = threading.RLock()
        self._q: queue.Queue = queue.Queue(maxsize=256)
        self._down: set = set()       # buttons currently pressed on the virtual pad
        self._changed: dict = {}      # button -> time of its last press/release
        self.reset()
        threading.Thread(target=self._worker, daemon=True).start()

    def apply(self, s: dict) -> None:
        """Called for every state message from the phone; applied in order by the worker so no tap is lost."""
        keys = {k for k in s.get("k", []) if isinstance(k, str)}
        tilt = _num(s.get("st", 0))
        lx, ly = _axes(s.get("ls"))
        rx, ry = _axes(s.get("rs"))
        if abs(lx) < 0.02:      # tilt steers unless the on-screen left stick is being used
            lx = tilt
        state = ({BUTTONS[k] for k in keys if k in BUTTONS}, lx, ly, rx, ry,
                 1.0 if "acc" in keys else 0.0, 1.0 if "brk" in keys else 0.0)
        try:
            self._q.put_nowait(state)
        except queue.Full:
            try:
                self._q.get_nowait()   # drop the oldest, keep the newest
            except queue.Empty:
                pass
            self._q.put_nowait(state)

    def _worker(self) -> None:
        while True:
            down, lx, ly, rx, ry, rt, lt = self._q.get()
            # a button may not change again until it was held / released long enough
            for btn in down ^ self._down:
                wait = (MIN_PRESS if btn in self._down else MIN_GAP) - (time.monotonic() - self._changed.get(btn, 0.0))
                if wait > 0:
                    time.sleep(wait)
            with self._lock:
                self.pad.left_joystick_float(x_value_float=lx, y_value_float=ly)
                self.pad.right_joystick_float(x_value_float=rx, y_value_float=ry)
                self.pad.right_trigger_float(value_float=rt)
                self.pad.left_trigger_float(value_float=lt)
                now = time.monotonic()
                for btn in set(BUTTONS.values()):
                    if btn in down and btn not in self._down:
                        self.pad.press_button(button=btn)
                        self._changed[btn] = now
                    elif btn not in down and btn in self._down:
                        self.pad.release_button(button=btn)
                        self._changed[btn] = now
                self._down = set(down)
                self.pad.update()

    def reset(self) -> None:
        with self._lock:
            while True:               # forget queued states so nothing re-presses after a reset
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break
            self._down = set()
            self.pad.reset()
            self.pad.update()
