"""Steam's modal overlay keyboard, editing one request-scoped UTF-8 draft."""
from codecs import getincrementaldecoder
from ctypes import ArgumentError
from itertools import count
from secrets import randbits
from time import monotonic


# Keep Steam's uint64 cookie separate from the panel's per-instance request ID.
_cookies = count((1 << 52) | (randbits(24) << 28))
KEYBOARD_TIMEOUT = 120.
GLOBAL_CLOSE_GRACE = .25


class OverlayKeyboard:
    def __init__(self, vr, overlay, handle, result, *, preview=None, clock=monotonic):
        self.vr, self.overlay, self.handle, self.result = vr, overlay, handle, result
        self.clock = clock
        self.preview = preview or (lambda request, text: None)
        self.pending = None
        self.deadline = self.closed_at = None
        self.initial = self.draft = ''
        self.decoder = getincrementaldecoder('utf-8')(errors='replace')

    def show(self, request, initial, prompt='Template name', draft_limit=60):
        self.cancel()
        cookie = next(_cookies)
        try:
            # PyOpenVR takes Python str and handles UTF-8 encoding in this wrapper.
            self.overlay.showKeyboardForOverlay(self.handle, self.vr.k_EGamepadTextInputModeNormal,
                                                self.vr.k_EGamepadTextInputLineModeSingleLine,
                                                self.vr.KeyboardFlag_Modal | self.vr.KeyboardFlag_Minimal,
                                                prompt, 256, initial, cookie)
        except (self.vr.OpenVRError, ArgumentError, AttributeError, TypeError, ValueError) as error:
            self.result(request, error=f'System keyboard unavailable: {error}')
        else:
            self.pending = (request, cookie)
            self.initial = self.draft = initial
            self.limit = draft_limit
            self.decoder.reset()
            self.deadline = self.clock() + KEYBOARD_TIMEOUT
            self.closed_at = None

    def cancel(self):
        if self.pending is not None:
            self.pending = None
            try:
                self.overlay.hideKeyboard()
            except self.vr.OpenVRError as error:
                print(f'System keyboard cleanup: {error}', flush=True)

    def _input(self, data):
        data = data.split(b'\0', 1)[0]
        if data.startswith(b'\x1b'):
            if data == b'\x1b':
                request, _ = self.pending
                self.cancel()
                self.result(request)
            return
        previous = self.draft
        for ch in self.decoder.decode(data):
            if ch in ('\b', '\x7f'):
                self.draft = self.draft[:-1]
            elif ch.isprintable() and len(self.draft) < self.limit:
                self.draft += ch
        if self.draft != previous:
            self.preview(self.pending[0], self.draft)

    def event(self, event, *, global_queue=False):
        """Consume scoped report(s) from OpenVR's overlay or system queue."""
        vr, kind = self.vr, event.eventType
        global_close = getattr(vr, 'VREvent_KeyboardClosed_Global', None)
        if kind not in (vr.VREvent_KeyboardCharInput, vr.VREvent_KeyboardDone, vr.VREvent_KeyboardClosed, global_close):
            return False
        data = event.data.keyboard
        if self.pending is None or data.uUserValue != self.pending[1]:
            return True
        # Older PyOpenVR structures did not have overlayHandle. The overlay's
        # own event queue and the cookie are still checked in that case.
        if getattr(data, 'overlayHandle', 0) not in (0, self.handle):
            return True
        if kind == vr.VREvent_KeyboardCharInput:
            # OpenVR can mirror the same character onto the global queue.
            if not global_queue:
                self._input(bytes(data.cNewInput))
            return True
        if kind in (vr.VREvent_KeyboardClosed, global_close):
            # The same completion can be split across queues. Give a qualified
            # Done time to arrive before treating Closed as cancel.
            overlay_scoped = not global_queue and kind != global_close
            if (overlay_scoped or getattr(data, 'overlayHandle', 0) == self.handle) and self.closed_at is None:
                self.closed_at = self.clock() + GLOBAL_CLOSE_GRACE
            return True
        request, _ = self.pending
        self.pending = None
        self.result(request, self.draft)
        return True

    def poll_global(self, system, event):
        """IVRSystem.pollNextEvent fills event in place and returns bool."""
        for _ in range(128):
            if self.pending is None or not system.pollNextEvent(event):
                break
            self.event(event, global_queue=True)
        if self.pending is not None:
            now = self.clock()
            closed = self.closed_at is not None and now >= self.closed_at
            if closed or now >= self.deadline:
                request, _ = self.pending
                self.pending = None
                if closed:
                    if self.draft != self.initial:
                        self.result(request, self.draft)
                    else:
                        self.result(request)
                else:
                    # Do not hide the global keyboard after an unqualified
                    # close: another overlay could now own it.
                    self.result(request, error='System keyboard timed out; open it again')
