"""FGS tilt and physical right-hand controls in one standalone preview frame."""
import struct

from core import number
from multi import Engine, validate
from probe import valid_rotation


def paths(names, field):
    return tuple('/input/' + name + '/' + field for name in names.split())


PATHS = (paths('a b x y menu', 'click') + paths('a b x y menu', 'touch')
         + paths('grip bumper thumbstick trigger system', 'click')
         + paths('grip bumper thumbstick trigger system thumbrest handgrip1 handgrip2', 'touch')
         + ('/input/thumbstick/x', '/input/thumbstick/y', '/input/trigger/value', '/input/grip/value')
         + tuple('/input/capsense/'+k for k in 'ring thumbstick bumper menu system grip trigger pinky thumbrest a b x y'.split()))
# Diagnostic frames must not be accepted by a live provider as an output permit.
FRAME = struct.Struct('<4sIIIQf40f')


class StreamHand:
    def __init__(self, config):
        self.config = validate(config)
        self.engine = Engine()
        self.key = self.last = None

    def reset(self):
        self.engine.clear()
        self.key = self.last = None

    def frame(self, controls, pose, stamp_ms, scope, *, left_sample=None):
        """scope identifies a continuous observation, not proof of host focus."""
        if (not scope or len(scope) != 2 or not all(type(v) is int and 0 < v < 2**32 for v in scope)
                or type(stamp_ms) is not int or not 0 <= stamp_ms < 2**64
                or not pose.get('valid') or not pose.get('serial') or not pose.get('origin')
                or not valid_rotation(pose.get('rotation', []))):
            self.reset(); return None
        vals = [controls.get(k) for k in PATHS]
        if (any(type(v) is not bool for v in vals[:23]) or
                any(not number(v, -1 if i in (23,24) else 0, 1) for i,v in enumerate(vals) if i>=23)):
            self.reset(); return None
        key = (scope, pose['serial'], pose['origin'])
        if key != self.key or self.last is None or not 0 < stamp_ms-self.last < 100:
            self.reset()
        self.key, self.last = key, stamp_ms
        right = dict(pose, grip=controls['/input/grip/value'], click=controls['/input/grip/click'],
                     bumper=controls['/input/bumper/click'], stick_x=vals[23], stick_y=vals[24])
        samples = {'right':right}
        if left_sample is not None:
            samples['left'] = left_sample
        state = self.engine.update(self.config, samples, stamp_ms/1000.)['Right_X']
        active = state['active'] and number(state['output'], -1, 1)
        return FRAME.pack(b'FSP1', *scope, int(active), stamp_ms, state['output'] if active else 0., *vals)


def packet_values(packet):
    magic, _, _, active, _, tilt, *controls = FRAME.unpack(packet)
    if magic != b'FSP1' or active not in (0, 1):
        raise ValueError('Invalid preview frame')
    return controls, tilt if active else None
