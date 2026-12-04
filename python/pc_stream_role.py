"""Classify and qualify a logical hand against recent physical poses."""
import math


def role_reason(serial, valid, metres, degrees):
    if serial != 'fgsstream-right':
        return 'physical-role' if serial else 'unassigned'
    if not valid:
        return 'tracking'
    if not math.isfinite(metres) or metres >= .08:
        return 'translation'
    if not math.isfinite(degrees) or degrees >= 18.:
        return 'rotation'
    return ''


def errors(a, b):
    distance = math.sqrt(sum((a[i][3]-b[i][3])**2 for i in range(3)))
    trace = sum(a[i][j]*b[i][j] for i in range(3) for j in range(3))
    return distance, math.degrees(math.acos(max(-1., min(1., (trace-1.)/2.))))


def best_pair(history, mirror, now_ms):
    pairs = [(errors(m, mirror), now_ms-t) for t,m in history if 0 <= now_ms-t < 120]
    return min(pairs, key=lambda p: max(p[0][0]/.08, p[0][1]/18.),
               default=((math.inf, math.inf), None))


class Stable:
    def __init__(self):
        self.since = self.last = None
        self.ready = False

    def update(self, now_ms, reason, released):
        if self.last is not None and not 0 < now_ms-self.last < 120:
            reason = 'source-gap'
        self.last = now_ms
        if reason:
            was_ready = self.ready
            self.since = None
            self.ready = False
            return reason if was_ready else 'stock'
        if self.since is None:
            self.since = now_ms
        if released and now_ms-self.since >= 250:
            self.ready = True
        return 'ready' if self.ready else 'stock'
