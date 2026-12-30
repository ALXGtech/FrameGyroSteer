"""Standalone Linux /dev/uinput 6-axis virtual joystick for FrameGyroSteer.

Stdlib-only and completely independent of any other application.
Creates 'FGS Virtual Stick' lazily only when GYRO ON + Standalone + >=1 Joy_* axis.
"""
import os
import struct
import time

DEVICE_NAME = 'FGS Virtual Stick'
BUS_USB = 0x03
VENDOR_ID = 0x1209
PRODUCT_ID = 0x0F0E
VERSION_ID = 1

EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
SYN_REPORT = 0x00

# Dummy joystick button so systemd-udevd (60-input-id.rules) classifies this
# node as ID_INPUT_JOYSTICK=1 instead of an accelerometer.
BTN_TRIGGER = 0x120

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_ABSBIT = 0x40045567
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

ABS_MIN = -32768
ABS_MAX = 32767

AXIS_CODES = (
    ('Joy X', 0),
    ('Joy Y', 1),
    ('Joy Z', 2),
    ('Joy Rx', 3),
    ('Joy Ry', 4),
    ('Joy Rz', 5),
)
AXIS_CODE_MAP = dict(AXIS_CODES)
_EVENT_STRUCT = struct.Struct('=qqHHi')


def device_spec():
    """Return deterministic Linux uinput descriptor parameters for FGS Virtual Stick."""
    return dict(
        name=DEVICE_NAME,
        bustype=BUS_USB,
        vid=VENDOR_ID,
        pid=PRODUCT_ID,
        version=VERSION_ID,
        keys=(BTN_TRIGGER,),
        axes=tuple((code, ABS_MIN, ABS_MAX) for _, code in AXIS_CODES),
    )


def pack_uinput_user_dev(spec=None):
    """Pack Linux struct uinput_user_dev (1116 bytes)."""
    spec = device_spec() if spec is None else spec
    axes = [0] * 256
    for code, lo, hi in spec['axes']:
        axes[code] = hi
        axes[64 + code] = lo
    return struct.pack(
        '=80s4HI256i',
        spec['name'].encode('ascii'),
        spec['bustype'],
        spec['vid'],
        spec['pid'],
        spec['version'],
        0,
        *axes,
    )


def pack_event(ev_type, code, value):
    return _EVENT_STRUCT.pack(0, 0, ev_type, code, int(value))


class FgsVirtualStick:
    """Lazy 6-axis bipolar Linux uinput joystick with strict neutral cleanup."""

    def __init__(self, opener=None, ioctl=None, writer=None, closer=None):
        self._opener = opener
        self._ioctl = ioctl
        self._writer = writer
        self._closer = closer
        self.fd = None
        self.last_error = ''
        self.writes = 0
        self._last = {}
        self._next_open_try = 0.0

    @property
    def is_open(self):
        return self.fd is not None

    def _get_io(self):
        if self._opener is not None and self._ioctl is not None:
            return self._opener, self._ioctl, self._writer or os.write, self._closer or os.close
        import fcntl
        return (
            self._opener or (lambda: os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)),
            self._ioctl or fcntl.ioctl,
            self._writer or os.write,
            self._closer or os.close,
        )

    def open(self):
        if self.fd is not None:
            return True
        now = time.monotonic()
        if now < self._next_open_try:
            return False
        try:
            opener, ioctl, writer, closer = self._get_io()
            spec = device_spec()
            fd = opener()
            try:
                ioctl(fd, UI_SET_EVBIT, EV_KEY)
                for key_code in spec['keys']:
                    ioctl(fd, UI_SET_KEYBIT, key_code)
                ioctl(fd, UI_SET_EVBIT, EV_ABS)
                for axis_code, _, _ in spec['axes']:
                    ioctl(fd, UI_SET_ABSBIT, axis_code)
                desc = pack_uinput_user_dev(spec)
                if writer(fd, desc) != len(desc):
                    raise OSError('Short uinput device descriptor write')
                ioctl(fd, UI_DEV_CREATE)
            except BaseException:
                try:
                    closer(fd)
                except OSError:
                    pass
                raise
            self.fd = fd
            self._next_open_try = 0.0
            self.last_error = ''
            self._last = {}
            self.neutralize()
            return True
        except Exception as error:
            self.last_error = str(error) or type(error).__name__
            self._next_open_try = now + 1.0
            return False

    def emit(self, axes_dict):
        if self.fd is None and not self.open():
            return False
        _, _, writer, _ = self._get_io()
        chunks = []
        next_state = {}
        for wire_name, code in AXIS_CODES:
            raw = axes_dict.get(wire_name, 0) if axes_dict else 0
            val = max(ABS_MIN, min(ABS_MAX, int(raw)))
            next_state[code] = val
            if self._last.get(code) != val:
                chunks.append(pack_event(EV_ABS, code, val))
        if not chunks:
            return True
        chunks.append(pack_event(EV_SYN, SYN_REPORT, 0))
        payload = b''.join(chunks)
        try:
            if writer(self.fd, payload) != len(payload):
                raise OSError('Short uinput event write')
            self._last = next_state
            self.writes += 1
            self.last_error = ''
            return True
        except Exception as error:
            self.last_error = str(error) or type(error).__name__
            return False

    def neutralize(self):
        if self.fd is None:
            return
        _, _, writer, _ = self._get_io()
        chunks = [pack_event(EV_ABS, code, 0) for _, code in AXIS_CODES]
        chunks.append(pack_event(EV_SYN, SYN_REPORT, 0))
        payload = b''.join(chunks)
        try:
            writer(self.fd, payload)
            self._last = {code: 0 for _, code in AXIS_CODES}
            self.writes += 1
        except Exception as error:
            self.last_error = str(error) or type(error).__name__

    def close(self):
        if self.fd is None:
            return
        _, ioctl, _, closer = self._get_io()
        fd = self.fd
        try:
            self.neutralize()
        finally:
            self.fd = None
            self._last = {}
            try:
                ioctl(fd, UI_DEV_DESTROY)
            except Exception:
                pass
            try:
                closer(fd)
            except Exception:
                pass
