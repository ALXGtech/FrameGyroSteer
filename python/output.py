"""One expiring contribution, consumed after ordinary game input has been read."""
import math
import os
from pathlib import Path
import stat
import struct
import tempfile
import time

MODES = {'gamepad': 1, 'frame_controller': 2}
LABELS = {'gamepad': 'Gamepad Left Stick', 'frame_controller': 'Frame Controller Left Stick'}
RECORD = struct.Struct('<4sIIIQd')


def read_native_feedback(directory, pid, now_ms=None):
    if type(pid) is not int or pid <= 0:
        return {}
    now_ms = time.time_ns()//1_000_000 if now_ms is None else now_ms
    result = {}
    for i, name in enumerate(('Left','Right','trigger')):
        try:
            flags = os.O_RDONLY | getattr(os,'O_NONBLOCK',0) | getattr(os,'O_NOFOLLOW',0)
            fd = os.open(Path(directory)/f'feedback-{pid}-{i}.txt',flags)
            try:
                meta = os.fstat(fd)
                if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= 96:
                    continue
                magic, owner, stamp, x, y = os.read(fd,97).split()
            finally:
                os.close(fd)
            if magic != b'FGF1' or int(owner)!=pid or not 0 <= now_ms-int(stamp) <= 250:
                continue
            pair = [float(x),float(y)]
            if all((0 if i==2 else -1) <= v <= 1 for v in pair):
                result[name] = pair
        except (OSError,ValueError,OverflowError):
            pass
    return result


class Publisher:
    def __init__(self, path):
        self.path = Path(path)
        self.owned = False
        self.writes = 0
        self.mode = 'gamepad'
        self.status = 'Ready on next Grip'
        self.sequence = 0

    def _write(self, active, value):
        data = RECORD.pack(b'FGS1', 1, MODES[self.mode], int(active),
                           time.time_ns() // 1_000_000, value)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='.output-', delete=False) as f:
                name = Path(f.name)
                f.write(data)
            # The Android consumer runs under a different uid in Lepton.
            os.chmod(name, 0o644)
            os.replace(name, self.path)
            self.writes += 1
        finally:
            if name is not None:
                name.unlink(missing_ok=True)

    def update(self, active, value, mode):
        if mode not in MODES or not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError('Invalid output contribution')
        if mode != self.mode:
            self.release()
            self.mode = mode
        if active:
            self._write(True, value)
            self.owned = True
            self.status = LABELS[mode] + ': gyro published'
        else:
            self._write(False, 0.)
            self.owned = False
            self.status = 'Ready on next Grip'

    def release(self):
        if self.owned:
            self._write(False, 0.)
            self.owned = False
        self.status = 'Ready on next Grip'

    def update_axes(self, mask, values, mode):
        triggers = len(values) == 6
        if (mode not in MODES or type(mask) is not int or not 0 <= mask <= (63 if triggers else 15) or
                len(values) not in (4, 6) or any(not math.isfinite(v) or not -1 <= v <= 1 for v in values) or
                triggers and ((mask & 48) != 48 or min(values[4:]) < 0 or all(values[4:]))):
            raise ValueError('Invalid axis contribution')
        self.mode = mode
        self.sequence += 1
        data = struct.pack('<4sIIIQQ6d' if triggers else '<4sIIIQQ4d', b'FGS1', 3 if triggers else 2, MODES[mode], mask,
                           time.time_ns()//1_000_000, self.sequence, *values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        name = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='.output-', delete=False) as f:
                name = Path(f.name)
                f.write(data)
            os.chmod(name, 0o644)
            os.replace(name, self.path)
            self.writes += 1
        finally:
            if name is not None:
                name.unlink(missing_ok=True)
        self.owned = bool(mask)
        self.status = 'Frame Controller: gyro published (game delivery unverified)'
