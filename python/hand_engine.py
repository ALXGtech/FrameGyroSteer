"""One physical activation edge detector per hand, one neutral and filter bank per owner."""
from copy import deepcopy

from core import number
from hand_owner import resolve_owner
from multi import MOTION_AXES, axis_state, project_axis, relative_rotation
from probe import valid_rotation


def _presence(sample):
    for field in ('present', 'connected'):
        if field in sample:
            return sample[field] if type(sample[field]) is bool else None
    return True if sample.get('serial') else None


def _rotation(value):
    return (isinstance(value, (list, tuple)) and len(value) == 9 and
            all(number(x, -1.01, 1.01) for x in value) and valid_rotation(value))


def _pose(sample):
    right = sample.get('right')
    basis = sample.get('tracking_basis')
    return (sample.get('valid') is True and bool(sample.get('origin')) and
            _rotation(sample.get('rotation')) and isinstance(right, (list, tuple)) and
            len(right) == 3 and all(number(x, -1., 1.) for x in right) and
            abs(right[1]) < .001 and abs(sum(x*x for x in right)-1.) < .02 and
            (basis is None or (isinstance(basis, (tuple, list)) and len(basis) == 2 and
                               bool(basis[0]) and _rotation(basis[1]))))


def _control(route, sample):
    if route['activation'] == 'bumper':
        value = sample.get('bumper')
        return (float(value), False) if type(value) is bool else (None, False)
    return sample.get('grip'), sample.get('click')


def _label(name):
    return name[0] + name[-1]


class HandEngine:
    def __init__(self):
        self.last = self.mode = self.owner = self.reference = self.snapshot = None
        self.filters = {}
        self.signatures = {}
        self.armed = set()  # Released buttons, not latched outputs.

    def _button(self, hand, enabled, value, click):
        """Return (release level, fresh press), consuming even an ignored press."""
        if not enabled:
            self.armed.discard(hand)
        elif value <= .1 and not click:
            self.armed.add(hand)
            return True, False
        elif value >= .2 or click:
            edge = hand in self.armed and not click
            self.armed.discard(hand)
            return False, edge
        return False, False

    def update(self, config, samples, now, calibrating, gyro_on):
        last = self.last
        dt = 0. if self.last is None else now - self.last
        if not 0 < dt <= .1 or self.mode != config['output_mode']:
            self.armed.clear()
            self.owner = self.reference = None
            self.filters.clear()
        self.last, self.mode = now, config['output_mode']

        assigned, present, poses, reasons = {}, {}, {}, {}
        eligible, needs_calibration, releases = set(), set(), set()
        edges = []
        previous = self.owner
        for hand, route in config['routes'].items():
            sample = samples.get(hand, {})
            assigned[hand] = [name for c in 'XYZ' if (name := route['axes'][c])]
            present[hand] = _presence(sample)
            poses[hand] = present[hand] is True and _pose(sample)
            fixed = route['neutral_mode'] == 'calibrated'
            saved = config['hands'][hand]['calibration'] if fixed else None
            serial = sample.get('serial')
            # Compare values, not config object identity (callers may edit in place).
            signature = (serial, route['activation'], route['grip_mode'], fixed,
                         assigned[hand], saved)
            if self.signatures.get(hand) != signature:
                self.signatures[hand] = deepcopy(signature)
                self.armed.discard(hand)
                if previous == hand:
                    previous = None

            usable = (gyro_on and hand != calibrating and assigned[hand] and
                      present[hand] is True and serial)
            if fixed and (not saved or saved['serial'] != serial or
                          (poses[hand] and saved['origin'] != sample['origin'])):
                needs_calibration.add(hand)
                usable = False
            if previous == hand and poses[hand] and relative_rotation(self.reference, sample) is None:
                usable = False

            value, click = _control(route, sample)
            controls = (sample.get('controls_valid', sample.get('valid')) is True and
                        number(value, 0., 1.) and type(click) is bool)
            if not usable:
                if previous == hand:
                    previous = None
                self.armed.discard(hand)
            if usable and poses[hand] and controls:
                eligible.add(hand)
            if hand in eligible:
                reasons[hand] = route['activation'].title() + ': ' + route['grip_mode']
            elif hand in needs_calibration:
                reasons[hand] = 'Calibrate this hand'
            elif not gyro_on or not assigned[hand]:
                reasons[hand] = 'Emulation off'
            else:
                reasons[hand] = 'Bring controller into view' if not poses[hand] else 'Waiting for input'

            # While pose is suspended a known owner can still release, but
            # neither hand can acquire from an invalid or already-held level.
            released, edge = self._button(hand, controls and usable and (poses[hand] or hand == previous),
                                          value, click)
            if released and route['grip_mode'] == 'hold':
                releases.add(hand)
            at = sample.get('press_at')
            if edge and (at is None or (last is not None and number(at, last, now) and at > last)):
                if previous == hand and route['grip_mode'] == 'toggle':
                    releases.add(hand)
                elif hand in eligible:
                    edges.append((hand, at))

        # Compare optional source timestamps only if all presses in this poll
        # have a trustworthy time in the current monotonic poll interval.
        if any(at is None for _, at in edges):
            edges = [(hand, now) for hand, _ in edges]
        retainable = eligible | ({previous} if previous else set())
        owner = resolve_owner(previous, edges, retainable, releases)
        if owner != self.owner:
            # Carry the last delivered (filtered) angle, never a pending raw target.
            carry = {}
            if (owner and previous in eligible and previous not in releases and
                    config['routes'][owner]['neutral_mode'] == 'grip'):
                carry = {a:self.filters[a][1] for a in assigned[owner] if a in self.filters}
            self.filters.clear()
            self.reference = None
            if owner:
                sample = samples[owner]
                anchor = (config['hands'][owner]['calibration'] if
                          config['routes'][owner]['neutral_mode'] == 'calibrated' else sample)
                self.reference = deepcopy(dict(anchor, tracking_basis=sample.get('tracking_basis')))
                self.reference['offsets'] = carry
            self.owner = owner

        rotation = relative_rotation(self.reference, samples[owner]) if owner in eligible else None
        if rotation is None:
            self.filters.clear()
        states = {}
        for name in MOTION_AXES:
            source = owner if owner and name in assigned[owner] else next(
                (h for h in assigned if name in assigned[h]), None)
            state = axis_state(name, source, samples, poses.get(source, False), reasons.get(source, 'Unassigned'))
            if rotation is not None and source == owner:
                project_axis(state, name, config['axes'][name], rotation, self.reference, self.filters, dt)
            states[name] = state
        self.snapshot = dict(gyro_on=gyro_on, owner=owner, present=present, eligible=eligible,
                             needs_calibration=needs_calibration,
                             assigned={h: list(map(_label, names)) for h, names in assigned.items()},
                             live_axes=[_label(n) for n, state in states.items() if state['active']])
        return states
