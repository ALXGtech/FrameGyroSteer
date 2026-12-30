"""One physical activation edge detector per hand, per-channel ownership and per-hand neutral/filters."""
from copy import deepcopy

from core import number
from hand_owner import resolve_owner
from multi import ALL_AXES, MOTION_AXES, axis_state, project_axis, relative_rotation, short_axis
from probe import valid_rotation


def _channel(axis_name):
    return 'Z' if axis_name in ('Left_Z', 'Right_Z') else axis_name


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
    return short_axis(name)


_NORMAL_DT_MAX = .1
_HITCH_DT_MAX = .5


class HandEngine:
    def __init__(self):
        self.last = self.mode = self.snapshot = None
        self.channel_owners = {}
        self.references = {}
        self.filters = {}
        self.signatures = {}
        self.armed = set()  # Released buttons, not latched outputs.
        self.events = []
        self._suspended = {}

    def _emit(self, kind, **fields):
        self.events.append(dict(kind=kind, **fields))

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
        self.events = []
        last = self.last
        dt = 0. if self.last is None else now - self.last
        mode_changed = self.mode != config['output_mode']
        if mode_changed or not (0. < dt <= _HITCH_DT_MAX) or (dt > _NORMAL_DT_MAX and not self.channel_owners):
            if self.channel_owners:
                reason = 'mode_changed' if mode_changed else 'dt_gap'
                self._emit('steer_dropped', reason=reason, owners=dict(self.channel_owners),
                           dt_ms=round(dt * 1000., 2), old_mode=self.mode, new_mode=config['output_mode'])
            self.armed.clear()
            self.channel_owners.clear()
            self.references.clear()
            self.filters.clear()
            self._suspended.clear()
        elif dt > _NORMAL_DT_MAX:
            # Preserve active ownership and neutral across brief hitches (<= 0.5 s),
            # matching schema 4 Route.update while clearing filters and arming state.
            self._emit('steer_dt_hitch', owners=dict(self.channel_owners), dt_ms=round(dt * 1000., 2))
            self.armed.clear()
            self.filters.clear()
        self.last, self.mode = now, config['output_mode']

        assigned, assigned_motion, channels, present, poses, reasons = {}, {}, {}, {}, {}, {}
        eligible, needs_calibration, releases = set(), set(), set()
        release_reasons = {}
        edges = []
        previous_owners = dict(self.channel_owners)
        for hand, route in config['routes'].items():
            sample = samples.get(hand, {})
            assigned[hand] = [name for c in 'XYZ' if (name := route['axes'][c])]
            assigned_motion[hand] = {name: c for c in 'XYZ' if (name := route['axes'][c])}
            channels[hand] = {_channel(name) for name in assigned[hand]}
            present[hand] = _presence(sample)
            poses[hand] = present[hand] is True and _pose(sample)
            fixed = route['neutral_mode'] == 'calibrated'
            saved = config['hands'][hand]['calibration'] if fixed else None
            serial = sample.get('serial')
            # Compare values, not config object identity (callers may edit in place).
            signature = (serial, route['activation'], route['grip_mode'], fixed,
                         assigned[hand], saved)
            if self.signatures.get(hand) != signature:
                old_sig = self.signatures.get(hand)
                if hand in previous_owners.values():
                    fields = ('serial', 'activation', 'grip_mode', 'fixed', 'assigned', 'calibration')
                    changed = ([f for f, o, n in zip(fields, old_sig, signature) if o != n]
                               if old_sig else list(fields))
                    self._emit('steer_dropped', hand=hand, reason='signature_changed', changed=changed,
                               serial=serial, old_serial=old_sig[0] if old_sig else None,
                               diag=sample.get('diag'))
                self.signatures[hand] = deepcopy(signature)
                self.armed.discard(hand)
                for ch, owner_hand in list(previous_owners.items()):
                    if owner_hand == hand:
                        del previous_owners[ch]

            was_active = hand in previous_owners.values()
            usable = (gyro_on and hand != calibrating and assigned[hand] and
                      present[hand] is True and serial)
            if fixed and (not saved or saved['serial'] != serial or
                          (poses[hand] and saved['origin'] != sample['origin'])):
                needs_calibration.add(hand)
                usable = False
            rel_mismatch = False
            if was_active and poses[hand] and (hand not in self.references or
                                               relative_rotation(self.references[hand], sample) is None):
                rel_mismatch = True
                usable = False

            value, click = _control(route, sample)
            controls = (sample.get('controls_valid', sample.get('valid')) is True and
                        number(value, 0., 1.) and type(click) is bool)
            if not usable:
                if was_active:
                    why = []
                    if not gyro_on:
                        why.append('gyro_off')
                    if hand == calibrating:
                        why.append('calibrating')
                    if not assigned[hand]:
                        why.append('unassigned')
                    if present[hand] is not True:
                        why.append('not_present')
                    if not serial:
                        why.append('no_serial')
                    if hand in needs_calibration:
                        why.append('needs_calibration')
                    if rel_mismatch:
                        why.append('no_reference' if hand not in self.references else 'origin_or_basis_mismatch')
                    ref = self.references.get(hand)
                    ref_basis = ref.get('tracking_basis') if ref else None
                    sample_basis = sample.get('tracking_basis')
                    self._emit('steer_dropped', hand=hand, reason='+'.join(why) or 'unusable',
                               present=present[hand], pose=poses[hand], serial=serial,
                               ref_origin=ref.get('origin') if ref else None,
                               sample_origin=sample.get('origin'),
                               ref_basis_id=ref_basis[0] if ref_basis else None,
                               sample_basis_id=sample_basis[0] if sample_basis else None,
                               diag=sample.get('diag'))
                    for ch, owner_hand in list(previous_owners.items()):
                        if owner_hand == hand:
                            del previous_owners[ch]
                    was_active = False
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
            released, edge = self._button(hand, controls and usable and (poses[hand] or was_active),
                                          value, click)
            if released and route['grip_mode'] == 'hold':
                releases.add(hand)
                if was_active:
                    release_reasons[hand] = ('hold_released', dict(
                        activation=route['activation'], value=value, click=click, controls=controls))
            at = sample.get('press_at')
            if edge and (at is None or (last is not None and number(at, last, now) and at > last)):
                if was_active and route['grip_mode'] == 'toggle':
                    releases.add(hand)
                    release_reasons[hand] = ('toggle_edge_release', dict(
                        activation=route['activation'], value=value, click=click, controls=controls))
                elif hand in eligible:
                    edges.append((hand, at))

        # Compare optional source timestamps only if all presses in this poll
        # have a trustworthy time in the current monotonic poll interval.
        if any(at is None for _, at in edges):
            edges = [(hand, now) for hand, _ in edges]

        retained_active = set(previous_owners.values())
        old_filters = self.filters
        new_owners = {}
        all_channels = set(previous_owners) | {ch for chs in channels.values() for ch in chs}
        for ch in all_channels:
            prev = previous_owners.get(ch)
            ch_edges = [(h, at) for h, at in edges if ch in channels[h]]
            retainable = eligible | ({prev} if prev else set())
            winner = resolve_owner(prev, ch_edges, retainable, releases)
            if winner is not None:
                new_owners[ch] = winner

        new_active = set(new_owners.values())
        for ch in sorted(all_channels):
            prev = previous_owners.get(ch)
            winner = new_owners.get(ch)
            if prev and winner and winner != prev:
                self._emit('steer_handover', channel=ch, from_hand=prev, to_hand=winner)
        for hand in sorted(retained_active - new_active):
            reason, detail = release_reasons.get(hand, ('owner_lost', {}))
            self._emit('steer_dropped', hand=hand, reason=reason, **detail)
        for hand in sorted(new_active - retained_active):
            owned_chs = sorted(ch for ch, h in new_owners.items() if h == hand)
            route = config['routes'][hand]
            self._emit('steer_acquired', hand=hand, channels=owned_chs,
                       activation=route['activation'], grip_mode=route['grip_mode'],
                       neutral_mode=route['neutral_mode'])
        new_references = {}
        new_filters = {}
        for hand in new_active:
            if hand in retained_active and hand in self.references:
                owned_axes = {a for a in assigned[hand] if new_owners.get(_channel(a)) == hand}
                new_references[hand] = self.references[hand]
                new_filters[hand] = {a: f for a, f in old_filters.get(hand, {}).items() if a in owned_axes}
            else:
                # Carry the last delivered (filtered) angle on any shared axis taken over
                # from another eligible, unreleased hand.
                carry = {}
                if config['routes'][hand]['neutral_mode'] == 'grip':
                    for axis_name in assigned[hand]:
                        ch = _channel(axis_name)
                        if new_owners.get(ch) != hand:
                            continue
                        prev = previous_owners.get(ch)
                        if (prev and prev != hand and prev in eligible and prev not in releases and
                                axis_name in old_filters.get(prev, {})):
                            carry[axis_name] = old_filters[prev][axis_name][1]
                sample = samples[hand]
                anchor = (config['hands'][hand]['calibration'] if
                          config['routes'][hand]['neutral_mode'] == 'calibrated' else sample)
                base_anchor = {k: v for k, v in anchor.items() if k != 'diag'}
                ref = deepcopy(dict(base_anchor, tracking_basis=sample.get('tracking_basis')))
                ref['offsets'] = carry
                new_references[hand] = ref
                new_filters[hand] = {}
        self.channel_owners = new_owners
        self.references = new_references
        self.filters = new_filters

        rotations = {}
        for hand in new_active:
            rot = relative_rotation(self.references[hand], samples[hand]) if hand in eligible else None
            if rot is None:
                self.filters[hand].clear()
            rotations[hand] = rot

        states = {}
        eval_axes = [name for name in ALL_AXES if name in config['axes']]
        for name in eval_axes:
            ch = _channel(name)
            ch_owner = new_owners.get(ch)
            if ch_owner and name in assigned[ch_owner]:
                source = ch_owner
            else:
                source = next((h for h in assigned if name in assigned[h]), None)
            state = axis_state(name, source, samples, poses.get(source, False), reasons.get(source, 'Unassigned'))
            if source == ch_owner and rotations.get(source) is not None and name in assigned[source]:
                project_axis(state, name, config['axes'][name], rotations[source],
                             self.references[source], self.filters[source], dt,
                             motion=assigned_motion[source].get(name))
            states[name] = state

        for h in list(self._suspended):
            if h not in new_active:
                del self._suspended[h]
        for hand in sorted(new_active):
            owned_axes = [a for a in assigned[hand] if new_owners.get(_channel(a)) == hand]
            inactive_axes = [a for a in owned_axes if not states[a]['active']]
            if inactive_axes:
                if not poses[hand]:
                    s_reason = 'pose_invalid'
                elif hand not in eligible:
                    s_reason = 'controls_invalid'
                elif rotations.get(hand) is None:
                    s_reason = 'relative_rotation_none'
                else:
                    s_reason = 'project:' + str(states[inactive_axes[0]]['reason'])
                if self._suspended.get(hand) != s_reason:
                    self._suspended[hand] = s_reason
                    self._emit('steer_suspended', hand=hand, reason=s_reason, axes=inactive_axes,
                               present=present[hand], pose=poses[hand],
                               diag=samples.get(hand, {}).get('diag'))
            elif hand in self._suspended:
                prev_reason = self._suspended.pop(hand)
                self._emit('steer_resumed', hand=hand, after=prev_reason)

        owners = [h for h in ('left', 'right') if h in new_active]
        owner = owners[0] if len(owners) == 1 else None
        self.snapshot = dict(gyro_on=gyro_on, owner=owner, owners=owners, present=present, eligible=eligible,
                             needs_calibration=needs_calibration,
                             assigned={h: list(map(_label, names)) for h, names in assigned.items()},
                             live_axes=[_label(n) for n, state in states.items() if state['active']])
        return states
