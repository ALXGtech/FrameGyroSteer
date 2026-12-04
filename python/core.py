"""Hardware-free steering state and the response shared by output and graph."""
import copy
import math

from probe import valid_rotation
from curve_rounding import rounded_value

POWERS = {'linear': 1, 'wide': 2/3, 'aggressive': .5, 'relaxed': 1.75}
PRESETS = tuple(POWERS)


def base(name, x):
    return x ** POWERS[name]


def reset_curve(hand, preset):
    hand['base_preset'] = preset
    hand['points'] = [[0., 0.], [.5, base(preset, .5)], [1., 1.]]


def defaults():
    hand = dict(enabled=False, grip_mode='hold', neutral_mode='grip',
                angle_range_deg=90., input_deadzone_deg=0., anti_deadzone=0.,
                smoothing_ms=0., calibration=None)
    reset_curve(hand, 'linear')
    config = dict(schema_version=1, selected_hand='left', output_mode='gamepad',
                  hands={s: copy.deepcopy(hand) for s in ('left', 'right')})
    config['hands']['left']['enabled'] = True
    return config


def number(x, lo, hi):
    return type(x) in (int, float) and math.isfinite(x) and lo <= x <= hi


def validate(config):
    if isinstance(config, dict) and config.get('schema_version') == 5:
        from hand_config import validate_v5
        return validate_v5(config)
    if isinstance(config, dict) and config.get('schema_version') in (2, 3, 4):
        from multi import validate as validate_multi
        return validate_multi(config)
    if isinstance(config, dict) and set(config) == {'schema_version', 'selected_hand', 'hands'}:
        config = dict(config, output_mode='gamepad')
    if not isinstance(config, dict) or set(config) != {'schema_version', 'selected_hand', 'hands', 'output_mode'}:
        raise ValueError('Unexpected configuration fields')
    if config['output_mode'] not in ('gamepad', 'frame_controller'):
        raise ValueError('Invalid output mode')
    if type(config['schema_version']) is not int or config['schema_version'] != 1:
        raise ValueError('Unsupported configuration version')
    if config['selected_hand'] not in ('left', 'right'):
        raise ValueError('Invalid selected hand')
    if not isinstance(config['hands'], dict) or set(config['hands']) != {'left', 'right'}:
        raise ValueError('Expected left and right settings')
    keys = set(defaults()['hands']['left'])
    for h in config['hands'].values():
        if not isinstance(h, dict) or set(h) != keys:
            raise ValueError('Unexpected hand settings')
        if type(h['enabled']) is not bool or h['grip_mode'] not in ('hold', 'toggle'):
            raise ValueError('Invalid activation settings')
        if h['neutral_mode'] not in ('grip', 'calibrated') or h['base_preset'] not in PRESETS:
            raise ValueError('Invalid neutral mode or preset')
        for key, lo, hi in [('angle_range_deg', 1, 120), ('input_deadzone_deg', 0, 120),
                            ('anti_deadzone', 0, 1), ('smoothing_ms', 0, 200)]:
            if not number(h[key], lo, hi):
                raise ValueError('Invalid ' + key)
        if h['input_deadzone_deg'] >= h['angle_range_deg']:
            raise ValueError('Input deadzone must be below angle range')
        points = h['points']
        if not isinstance(points, list) or not 2 <= len(points) <= 32:
            raise ValueError('Expected 2..32 curve points')
        last = -1.
        for p in points:
            if (not isinstance(p, list) or len(p) != 2
                    or not all(number(v, 0, 1) for v in p) or p[0] - last < .00009999):
                raise ValueError('Invalid or overlapping curve points')
            last = p[0]
        if points[0] != [0, 0] or points[-1] != [1, 1]:
            raise ValueError('Curve anchors must stay at zero and full scale')
        cal = h['calibration']
        if cal is not None:
            if (not isinstance(cal, dict) or set(cal) != {'rotation', 'right', 'serial', 'origin'}
                    or not isinstance(cal['rotation'], list) or not valid_rotation(cal['rotation'])
                    or not isinstance(cal['right'], list) or len(cal['right']) != 3
                    or not all(number(v, -1, 1) for v in cal['right'])
                    or abs(sum(v*v for v in cal['right']) - 1) > .01
                    or abs(cal['right'][1]) > .001
                    or not all(isinstance(cal[k], str) and 0 < len(cal[k]) <= 256
                               for k in ('serial', 'origin'))):
                raise ValueError('Invalid calibration')
    if sum(h['enabled'] for h in config['hands'].values()) > 1:
        raise ValueError('Disable the other hand first')
    return config


def axis_config(config):
    """Detached editor/runtime config. Never send a hand route through v1 migration."""
    if config.get('schema_version') == 5:
        return copy.deepcopy(validate(config))
    from multi import migrate
    return migrate(config)


def enabled_axes(config):
    """Ordered union of assigned outputs; two hands can address the same output."""
    from multi import MOTION_AXES
    if config.get('schema_version') == 5:
        assigned = {out for route in config['routes'].values() for out in route['axes'].values()}
    else:
        assigned = {out for out, tuning in config['axes'].items() if tuning['enabled']}
    return [out for out in MOTION_AXES if out in assigned]


def curve(hand, u):
    u = max(0., min(1., u))
    points = hand['points']
    if hand.get('curve_smooth'):
        rounded = rounded_value(POWERS[hand['base_preset']], points, u)
        if rounded is not None:
            return rounded
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if u <= x1:
            b = hand['base_preset']
            t = (base(b, u) - base(b, x0)) / (base(b, x1) - base(b, x0))
            return y0 + t * (y1 - y0)
    return 1.


def response(hand, angle):
    if not math.isfinite(angle):
        raise ValueError('Invalid angle')
    u = max(0., min(1., (abs(angle) - hand['input_deadzone_deg']) /
                         (hand['angle_range_deg'] - hand['input_deadzone_deg'])))
    c = curve(hand, u)
    return math.copysign(hand['anti_deadzone'] + (1 - hand['anti_deadzone']) * c, angle) if c > 0 else 0.


class Grip:
    def __init__(self):
        self.clear()

    def clear(self):
        self.active = False
        self.released = False

    def update(self, value, click, valid, mode):
        if not valid or type(click) is not bool or click or not number(value, 0, 1):
            self.clear()
            return False, False
        if value <= .1:
            self.released = True
            if mode == 'hold':
                self.active = False
        elif value >= .2 and self.released:
            self.released = False
            self.active = not self.active if mode == 'toggle' else True
            return self.active, self.active
        return self.active, False


def angle_degrees(rotation, neutral, right):
    if not valid_rotation(rotation) or not valid_rotation(neutral):
        raise ValueError('Invalid tracking pose')
    local = neutral[3:6]
    up = [sum(rotation[i*3+j] * local[j] for j in range(3)) for i in range(3)]
    lateral = sum(up[i] * right[i] for i in range(3))
    if math.hypot(lateral, up[1]) <= .1:
        raise ValueError('Bring controller upright')
    return math.degrees(math.atan2(lateral, up[1]))


def quaternion(r):
    # Largest component avoids cancellation near a 180-degree rotation.
    candidates = [1+r[0]+r[4]+r[8], 1+r[0]-r[4]-r[8],
                  1-r[0]+r[4]-r[8], 1-r[0]-r[4]+r[8]]
    i = max(range(4), key=candidates.__getitem__)
    v = math.sqrt(max(0., candidates[i])) / 2
    d = 4*v
    return ([v, (r[7]-r[5])/d, (r[2]-r[6])/d, (r[3]-r[1])/d] if i == 0 else
            [(r[7]-r[5])/d, v, (r[1]+r[3])/d, (r[2]+r[6])/d] if i == 1 else
            [(r[2]-r[6])/d, (r[1]+r[3])/d, v, (r[5]+r[7])/d] if i == 2 else
            [(r[3]-r[1])/d, (r[2]+r[6])/d, (r[5]+r[7])/d, v])


def matrix(q):
    length = math.sqrt(sum(v*v for v in q))
    w, x, y, z = [v/length for v in q]
    return [1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w),
            2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w),
            2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]


class Calibration:
    def __init__(self):
        self.start = self.last = None
        self.first = None
        self.total = [0.] * 4
        self.heading = [0.] * 3
        self.progress = 0.

    def update(self, now, rotation, right):
        if not valid_rotation(rotation):
            raise ValueError('Tracking lost during calibration')
        q = quaternion(rotation)
        dot = sum(a*b for a, b in zip(q, self.first)) if self.first else 1.
        moved = math.degrees(2*math.acos(min(1., abs(dot)))) > 2
        if self.start is None or now-self.last > .1 or moved:
            self.start, self.first = now, q
            self.total, self.heading = [0.]*4, [0.]*3
            dot = 1.
        self.last = now
        self.total = [a + b*(1 if dot >= 0 else -1) for a, b in zip(self.total, q)]
        self.heading = [a+b for a, b in zip(self.heading, right)]
        self.progress = min(1., (now-self.start)/3)
        if self.progress >= 1:
            length = math.hypot(self.heading[0], self.heading[2])
            if length <= .1:
                raise ValueError('Invalid reference heading')
            return {'rotation': matrix(self.total),
                    'right': [self.heading[0]/length, 0., self.heading[2]/length]}
        return None
