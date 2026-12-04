"""Four-axis Gamepad ownership using the existing verified pad and watchdog."""
import errno
import json
import os
import time
from pathlib import Path
import axis_probe as axis
from runtime import Pad, save_lease

CODES = (0, 1, 3, 4, 2, 5)  # ABS_X/Y/RX/RY, ABS_Z/RZ on the verified Xbox pad.
TRIGGERS = CODES[4:]


def read(fd, code):
    import fcntl
    return axis.ABSINFO.unpack(fcntl.ioctl(fd, axis.EVIOCGABS_X+code, bytes(axis.ABSINFO.size)))


def packet(values):
    return b''.join(axis.EVENT.pack(0, 0, 3, code, value) for code, value in values.items()) + axis.EVENT.pack(0, 0, 0, 0, 0)


def write(fd, values):
    data = packet(values)
    if os.write(fd, data) != len(data):
        raise OSError('Short multi-axis Gamepad write')


class MultiPad(Pad):
    def __init__(self, lease, game_check):
        super().__init__(lease, game_check)
        self.mask = 0
        self.info = None
        self.ranges = {}
        self.trigger_blocked = False
        self.feedback = None

    def update_axes(self, mask, values):
        if not mask:
            self.release()
            self.trigger_blocked = False
            return
        permit = self.game_check()
        if not permit:
            self.release()
            self.status = 'Waiting for active Steam game'
            return
        with self.lock:
            self.heartbeat = time.monotonic()
            if self.fault:
                raise RuntimeError(self.fault)
            if not mask & 48:
                self.trigger_blocked = False
            if self.fd is None:
                if time.monotonic() < self.next_target_check:
                    return
                if self.lease.exists():
                    raise RuntimeError('Unresolved Gamepad output lease')
                try:
                    fd, info = axis.open_target(True)
                except axis.GamepadUnavailableError as error:
                    self.next_target_check = time.monotonic()+.5
                    self.status = str(error)
                    return
                self.fd, self.info = fd, info
            desired = [c for i,c in enumerate(CODES) if mask & (1 << i)]
            additions = {}
            for code in desired:
                if code not in TRIGGERS and code not in self.ranges:
                    value, lo, hi, *_ = read(self.fd, code)
                    if (lo, hi) != (-32767, 32767) or value != 0:
                        raise ValueError('Center selected stick axes; verify supported Gamepad range')
                    additions[code] = (lo,hi,0)
            if mask & 48 and not self.trigger_blocked and TRIGGERS[0] not in self.ranges:
                try:
                    pair = {}
                    for code in TRIGGERS:
                        value, lo, hi, *_ = read(self.fd, code)
                        if not 0 <= lo < hi or value != lo:
                            raise ValueError('LT/RT must both be released')
                        pair[code] = (lo,hi,lo)
                    additions.update(pair)
                except (OSError, ValueError):
                    self.trigger_blocked = True
            if self.trigger_blocked:
                desired = [c for c in desired if c not in TRIGGERS]
            if self.game_check() != permit:
                self._release()
                return
            if additions:
                new_ranges = self.ranges | additions
                save_lease(self.lease, self.info, list(new_ranges), new_ranges)
                self.ranges, self.owned = new_ranges, True
            target = {}
            for i, code in enumerate(CODES):
                if code in desired:
                    lo,hi,rest = self.ranges[code]
                    target[code] = round(lo+values[i]*(hi-lo)) if code in TRIGGERS else round(values[i]*hi*(-1 if i%2 else 1))
            removed = {c: r[2] for c,r in self.ranges.items() if c not in desired}
            packet_values = removed | target
            if packet_values and (removed or target != self.last or any(read(self.fd,c)[0] != v for c,v in target.items())):
                write(self.fd, packet_values)
                self.last = target
                self.writes += 1
            if removed:
                if any(read(self.fd,c)[0] != v for c,v in removed.items()):
                    raise RuntimeError('Gamepad channel release readback failed')
                kept = {c:r for c,r in self.ranges.items() if c in target}
                if kept:
                    save_lease(self.lease, self.info, list(kept), kept)
                else:
                    self.lease.unlink(missing_ok=True)
                self.ranges, self.owned = kept, bool(kept)
            self.mask = sum(1 << i for i,c in enumerate(CODES) if c in target)
            self.feedback = None
            if self.owned:
                feedback = {}
                for side, codes in [('Left',CODES[:2]),('Right',CODES[2:4])]:
                    if all(c in self.ranges for c in codes):
                        feedback[side] = [read(self.fd,codes[0])[0]/32767., -read(self.fd,codes[1])[0]/32767.]
                if all(c in self.ranges for c in TRIGGERS):
                    pair = [(read(self.fd,c)[0]-self.ranges[c][0])/(self.ranges[c][1]-self.ranges[c][0]) for c in TRIGGERS]
                    if all(0 <= v <= 1 for v in pair) and not all(pair):
                        feedback['trigger'] = pair
                self.feedback = (time.monotonic(), feedback)
            else:
                blocked = self.trigger_blocked
                self._release()
                self.trigger_blocked = blocked
            self.status = ('Gamepad: LT/RT unavailable; release and rearm Z' if self.trigger_blocked else
                           'Gamepad: gyro written; keep selected physical axes centered')

    def _release(self):
        try:
            if self.owned and self.fd is not None:
                target = {c: r[2] for c,r in self.ranges.items()}
                write(self.fd, target)
                self.writes += 1
                if any(read(self.fd,c)[0] != value for c,value in target.items()):
                    raise RuntimeError('Gamepad neutral readback failed')
                self.lease.unlink(missing_ok=True)
        except Exception as error:
            if (isinstance(error,OSError) and error.errno==errno.ENODEV and
                    self.info and self.info.get('sysfs')):
                try:
                    Path(self.info['sysfs']).stat()
                except FileNotFoundError:
                    # Steam destroyed the exact leased kernel device. No axis
                    # remains to neutralize; never write to its replacement.
                    self.lease.unlink(missing_ok=True)
                    self.revocations += 1
                    self.status = 'Gamepad disconnected; rearm after reconnect'
                    return
            self.fault = 'Multi-axis release failed: '+str(error)
            raise
        finally:
            if self.fd is not None:
                os.close(self.fd)
            self.fd, self.owned, self.last, self.mask = None, False, None, 0
            self.info, self.ranges, self.feedback = None, {}, None
            self.trigger_blocked = False
