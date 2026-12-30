"""Motion outputs shared by legacy stick routes and exclusive v5 hand routes."""
import copy
import math
from core import Grip, angle_degrees, defaults as old_defaults, validate as old_validate, response, quaternion, matrix, number

AXES = ('Left_X', 'Left_Y', 'Right_X', 'Right_Y')
Z_AXES = ('Left_Z', 'Right_Z')
MOTION_AXES = AXES + Z_AXES
JOY_AXES = ('Joy_X', 'Joy_Y', 'Joy_Z', 'Joy_Rx', 'Joy_Ry', 'Joy_Rz')
ALL_AXES = MOTION_AXES + JOY_AXES
JOY_WIRE_NAMES = {
    'Joy_X': 'Joy X',
    'Joy_Y': 'Joy Y',
    'Joy_Z': 'Joy Z',
    'Joy_Rx': 'Joy Rx',
    'Joy_Ry': 'Joy Ry',
    'Joy_Rz': 'Joy Rz',
}
FIELDS = ('angle_range_deg', 'input_deadzone_deg', 'anti_deadzone', 'smoothing_ms', 'base_preset', 'points')


def short_axis(name):
    if name in JOY_AXES:
        return 'J' + name.split('_', 1)[1]
    return name[0] + name[-1]


def default_joy_axis():
    h = old_defaults()['hands']['left']
    return dict({k: copy.deepcopy(h[k]) for k in FIELDS}, inverted=False, curve_smooth=False)


def validate_axis_tuning(name, a, version=4):
    fields = set(FIELDS) | {'enabled'} | ({'inverted'} if version >= 3 else set())
    if version == 4:
        fields.add('curve_smooth')
    if (not isinstance(a, dict) or set(a) != fields or type(a['enabled']) is not bool or
            type(a.get('inverted', False)) is not bool or type(a.get('curve_smooth', False)) is not bool):
        raise ValueError('Invalid axis fields: '+name)
    trial = old_defaults()
    trial['hands']['left'].update({k: a[k] for k in set(FIELDS) | {'enabled'}})
    try:
        old_validate(trial)
    except ValueError as error:
        raise ValueError(name+': '+str(error)) from error


def migrate(config):
    version = config.get('schema_version')
    if version in (4, 5):
        return copy.deepcopy(validate(config))
    if version == 3:
        c = copy.deepcopy(validate(config))
        c['schema_version'] = 4
        for axis in c['axes'].values():
            axis['curve_smooth'] = False
        return validate(c)
    c = copy.deepcopy(validate(config) if version == 2 else migrate_v1(config))
    c['schema_version'] = 3
    for key in Z_AXES:
        h = old_defaults()['hands']['left']
        c['axes'][key] = dict({k: h[k] for k in FIELDS}, angle_range_deg=45., enabled=False)
    for axis in c['axes'].values():
        axis['inverted'] = False
    for route in c['sticks'].values():
        route['activation'] = 'grip'
    return migrate(c)


def migrate_v1(config):
    c = copy.deepcopy(old_validate(config))
    source = next((s for s, h in c['hands'].items() if h['enabled']), c['selected_hand'])
    original = c['hands'][source]
    c['schema_version'] = 2
    c['axes'] = {}
    for name in AXES:
        h = original if name == 'Left_X' else old_defaults()['hands']['left']
        c['axes'][name] = {k: copy.deepcopy(h[k]) for k in FIELDS}
        c['axes'][name]['enabled'] = name == 'Left_X' and original['enabled']
    c['sticks'] = {name: dict(source=source if name == 'Left' else 'right',
                              grip_mode=original['grip_mode'], neutral_mode=original['neutral_mode'])
                   for name in ('Left', 'Right')}
    return validate(c)


def validate(config):
    if isinstance(config, dict) and config.get('schema_version') == 5:
        from hand_config import validate_v5
        return validate_v5(config)
    if not isinstance(config, dict) or set(config) != {'schema_version', 'selected_hand', 'hands', 'output_mode', 'axes', 'sticks'}:
        raise ValueError('Unexpected four-axis configuration fields')
    version = config['schema_version']
    if type(version) is not int or version not in (2, 3, 4):
        raise ValueError('Unsupported four-axis configuration version')
    legacy = {k: copy.deepcopy(config[k]) for k in ('selected_hand', 'hands', 'output_mode')}
    legacy['schema_version'] = 1
    old_validate(legacy)
    if not isinstance(config['axes'], dict) or set(config['axes']) != set(MOTION_AXES if version >= 3 else AXES):
        raise ValueError('Unexpected motion axes')
    if not isinstance(config['sticks'], dict) or set(config['sticks']) != {'Left', 'Right'}:
        raise ValueError('Expected two stick routes')
    for name, route in config['sticks'].items():
        fields = {'source', 'grip_mode', 'neutral_mode'} | ({'activation'} if version >= 3 else set())
        if (not isinstance(route, dict) or set(route) != fields or
                route['source'] not in ('left', 'right') or route['grip_mode'] not in ('hold', 'toggle') or
                route['neutral_mode'] not in ('grip', 'calibrated') or route.get('activation', 'grip') not in ('grip', 'bumper')):
            raise ValueError('Invalid single-source route: '+name)
    for name, a in config['axes'].items():
        validate_axis_tuning(name, a, version)
    if version >= 3 and all(config['axes'][a]['enabled'] for a in Z_AXES):
        raise ValueError('LT/RT is already in use by the other Z axis')
    return config


class Calibration2:
    def __init__(self, now):
        self.start = now
        self.last = None
        self.first = None
        self.total = [0.] * 4
        self.heading = [0.] * 3
        self.progress = 0.
        self.count = 0
        self.identity = None

    def update(self, now, rotation, right, identity=None):
        if identity is not None:
            if not all(identity) or self.identity not in (None, identity):
                raise ValueError('Calibration failed: tracking identity changed')
            self.identity = identity
        from probe import valid_rotation
        if not valid_rotation(rotation):
            raise ValueError('Calibration failed: tracking lost')
        q = quaternion(rotation)
        dot = sum(a*b for a, b in zip(q, self.first)) if self.first else 1.
        if self.last is not None and (now < self.last or now-self.last > .1):
            raise ValueError('Calibration failed: sample gap')
        if math.degrees(2*math.acos(min(1., abs(dot)))) > 2:
            raise ValueError('Calibration failed: hand moved; retry (2 s)')
        if self.first is None:
            self.first = q
        self.last = now
        self.count += 1
        self.total = [a+b*(1 if dot >= 0 else -1) for a, b in zip(self.total, q)]
        self.heading = [a+b for a, b in zip(self.heading, right)]
        self.progress = min(1., max(0., (now-self.start)/2))
        if self.progress == 1:
            length = math.hypot(self.heading[0], self.heading[2])
            if self.count < 30 or length <= .1:
                raise ValueError('Calibration failed: insufficient stable data')
            return dict(rotation=matrix(self.total), right=[self.heading[0]/length, 0., self.heading[2]/length])


def yaw_degrees(rotation, neutral, right):
    # Extract twist about standing vertical from the relative rotation quaternion.
    relative = [sum(rotation[i*3+k]*neutral[j*3+k] for k in range(3)) for i in range(3) for j in range(3)]
    w, _, y, _ = quaternion(relative)
    if math.hypot(w, y) < .1:
        raise ValueError('Yaw unavailable at this tilt')
    return math.remainder(-math.degrees(2*math.atan2(y, w)), 360.)


def axis_response(hand, angle):
    return response(hand, angle) * (-1 if hand.get('inverted') else 1)


def output_sample(states):
    mask = sum(1 << i for i, a in enumerate(AXES) if states[a]['active'])
    values = [states[a]['output'] or 0. for a in AXES]
    for a in Z_AXES:
        state = states.get(a)
        if state and state['active']:
            z = state['output']
            return mask | 48, values + [max(0., -z), max(0., z)]
    return mask, values


def joy_output_sample(states):
    """Return signed 16-bit (-32768..32767) values keyed by wire axis name for present JOY_AXES."""
    out = {}
    if not isinstance(states, dict):
        return out
    for name in JOY_AXES:
        state = states.get(name)
        if state is None:
            continue
        val = state.get('output') if state.get('active') else 0.
        if val is None or not math.isfinite(val):
            val = 0.
        clamped = max(-1., min(1., float(val)))
        raw = int(round(clamped * (32768 if clamped < 0 else 32767)))
        out[JOY_WIRE_NAMES[name]] = max(-32768, min(32767, raw))
    return out


def calibration_required(saved, sample):
    return not saved or bool(sample and sample.get('valid') and
                             any(saved[k] != sample.get(k) for k in ('serial','origin')))


def multiply_rotation(a, b):
    return [a[i]*b[j]+a[i+1]*b[j+3]+a[i+2]*b[j+6] for i in (0,3,6) for j in (0,1,2)]


def relative_rotation(reference, sample):
    old, new = reference.get('tracking_basis'), sample.get('tracking_basis')
    if not old or not new:
        return sample['rotation'] if not old and not new and reference['origin']==sample['origin'] else None
    if old[0]!=new[0]:
        return None
    if old[1]==new[1]:
        return sample['rotation']
    transpose = [new[1][j] for j in (0,3,6,1,4,7,2,5,8)]
    return multiply_rotation(multiply_rotation(old[1],transpose),sample['rotation'])


class Route:
    def __init__(self):
        self.latch = Grip()
        self.signature = self.last = None
        self.saved_anchor = None
        self.clear()

    def clear(self):
        self.latch.clear()
        self.reference = None
        self.filters = {}
        self.participants = set()
        self.suspended = False

    def update(self, route, sample, saved, now, enabled):
        src, mode, neutral = (route[k] for k in ('source', 'grip_mode', 'neutral_mode'))
        button = route.get('activation', 'grip')
        valid = bool(sample.get('valid'))
        signature = (src, mode, neutral, button, sample.get('serial'), sample.get('origin'), saved if neutral == 'calibrated' else None)
        dt = 0. if self.last is None else now-self.last
        same = (self.signature and signature[:4]==self.signature[:4] and signature[6]==self.signature[6]
                and (signature[4]==self.signature[4] or not valid and not signature[4]))
        if not same or not enabled or self.last is not None and dt<=0:
            self.clear()
        elif self.reference and valid and relative_rotation(self.reference,sample) is None:
            self.clear()
        if valid or not self.reference:
            self.signature = signature
        self.last = now
        ready = bool(enabled and valid)
        label = 'Grip' if button == 'grip' else 'LB' if src == 'left' else 'RB'
        reason = f'{label}: {mode}' if ready else 'Bring controller into view' if enabled else 'Emulation off'
        if button == 'bumper':
            pressed = sample.get('bumper')
            value, click = (float(pressed) if type(pressed) is bool else None), False
        else:
            value, click = sample.get('grip'), sample.get('click')
        if neutral=='calibrated' and ready:
            if not calibration_required(saved,sample):
                self.saved_anchor = (saved,dict(saved,tracking_basis=sample.get('tracking_basis')))
            anchor = (self.saved_anchor[1] if self.saved_anchor and self.saved_anchor[0]==saved
                      and sample.get('serial')==saved['serial'] else None)
            ready = bool(anchor and relative_rotation(anchor,sample) is not None)
            if not ready and not self.reference:
                reason = 'Calibrate this hand'
            elif self.reference:
                ready = True  # The locked reference already passed the frame and identity checks.
        else:
            anchor = None
        if ready and value is None:
            reason = f'Waiting for {label} input'
        if self.reference and self.latch.active:
            self.participants.intersection_update(enabled)
            if mode=='hold' and (ready or sample.get('controls_valid')) and number(value,0,1) and value<=.1:
                self.clear()
                self.latch.released = True
                return False, dt, reason
            if not ready or not number(value,0,1) or type(click) is not bool:
                if mode=='toggle' and sample.get('controls_valid') and signature[4] and number(value,0,1) and type(click) is bool:
                    if self.suspended and 0 < dt <= .1 and self.latch.released and value>=.2 and not click:
                        self.clear()
                        return False, dt, reason
                    self.latch.released = value<=.1
                self.suspended = True
                self.filters.clear()
                return False, dt, reason
            if self.suspended or dt>.1:
                self.suspended = False
                self.filters.clear()
                self.latch.released = value<=.1
                return True, dt, reason
            # Clicking a Grip already engaged does not create an edge or discard its neutral.
            if click:
                return True, dt, reason
        elif dt>.1:
            self.clear()
        active, edge = self.latch.update(value, click, ready, mode)
        if edge:
            self.reference = copy.deepcopy(anchor if neutral == 'calibrated' else sample)
            self.filters.clear()
            self.participants = set(enabled)
        elif not active:
            self.reference = None
            self.filters.clear()
            self.participants.clear()
        self.participants.intersection_update(enabled)
        return active, dt, reason


def axis_state(name, source, samples, valid, reason):
    side, component = name.lower().split('_')
    return dict(valid=valid, active=False, reason=reason, angle=None, raw_angle=None,
                output=None, source=source, physical=samples.get(side, {}).get('stick_'+component))


def project_axis(state, name, tuning, rotation, reference, filters, dt, motion=None):
    component = motion if motion is not None else name[-1]
    basis = reference['right']
    if component == 'Y':
        basis = [basis[2], 0., -basis[0]]
    project = yaw_degrees if component == 'Z' else angle_degrees
    try:
        raw = project(rotation, reference['rotation'], basis)
        if 'offsets' in reference:
            raw += reference['offsets'].get(name, 0.)
        previous = filters.get(name)
        if previous is not None:
            raw += round((previous[0]-raw)/360)*360
        angle = raw if previous is None or not tuning['smoothing_ms'] else previous[1]-math.expm1(-dt/(tuning['smoothing_ms']/1000))*(raw-previous[1])
        filters[name] = (raw, angle)
        state.update(active=True, angle=angle, raw_angle=raw, output=axis_response(tuning, angle), reason='Live tilt')
    except ValueError as error:
        filters.pop(name, None)
        state.update(reason=str(error))


class Engine:
    def __init__(self):
        self.routes = {a: Route() for a in ('Left', 'Right')}
        self._hands = None

    def clear(self):
        self._hands = None
        for route in self.routes.values():
            route.clear()

    def hand_snapshot(self):
        """Independent dashboard facts from the last v5 poll, or None after clear/legacy."""
        return copy.deepcopy(self._hands.snapshot) if self._hands else None

    def update(self, config, samples, now, calibrating=None, *, gyro_on=True):
        if config['schema_version'] == 5:
            if self._hands is None:
                from hand_engine import HandEngine
                self.clear()
                self._hands = HandEngine()
            return self._hands.update(config, samples, now, calibrating, gyro_on)
        self._hands = None
        result = {}
        for stick, engine in self.routes.items():
            route = config['sticks'][stick]
            source = route['source']
            sample = samples.get(source, {})
            names = [a for a in config['axes'] if a.startswith(stick+'_')]
            saved = config['hands'][source]['calibration']
            enabled = [a for a in names if gyro_on and source != calibrating and config['axes'][a]['enabled']]
            active, dt, reason = engine.update(route, sample, saved, now, enabled)
            rotation = relative_rotation(engine.reference,sample) if active else None
            for name in names:
                state = axis_state(name, source, samples, bool(sample.get('valid')), reason)
                if rotation is not None and name in engine.participants:
                    project_axis(state, name, config['axes'][name], rotation, engine.reference, engine.filters, dt)
                else:
                    engine.filters.pop(name, None)
                result[name] = state
        return result
