"""Pack owned Frame controller parts and FGS axis contributions into FGD3."""
import math
import struct

from core import number
from stream_hand_frame import PATHS, paths


RIGHT_PATHS = PATHS
LEFT_PATHS = (paths('dpad_down dpad_right dpad_left dpad_up view','click') +
              paths('dpad_down dpad_right dpad_left dpad_up view','touch') +
              PATHS[10:36] + ('/input/capsense/dpad',))
HEADER = struct.Struct('<4sIQQII')
PART = struct.Struct('<40f3fI3d4d3d3d')


def destinations(config):
    if config.get('schema_version') == 5:
        enabled = {axis for route in config['routes'].values() for axis in route['axes'].values() if axis}
    elif 'axes' in config:
        enabled = {k for k,v in config['axes'].items() if v['enabled']}
    else:
        return 1 if any(h.get('enabled') for h in config.get('hands', {}).values()) else 0
    if enabled & {'Left_Z','Right_Z'}:
        return 3
    return (int(bool(enabled & {'Left_X','Left_Y'})) |
            (int(bool(enabled & {'Right_X','Right_Y'})) << 1))


def joy_destinations(config):
    from multi import JOY_AXES
    if config.get('schema_version') == 5:
        enabled = {axis for route in config['routes'].values() for axis in route['axes'].values() if axis}
    else:
        enabled = set()
    return [axis for axis in JOY_AXES if axis in enabled]


def compose_pair(session, stamp_ms, mask, physical, output):
    from multi import JOY_AXES
    sides = ('left','right')
    if mask not in (1,2,3) or set(physical)!={s for i,s in enumerate(sides) if mask & 1<<i}:
        raise ValueError('Invalid controller destinations')
    active = {k:v['output'] for k,v in output.items() if v['active'] and k not in JOY_AXES}
    if any(k not in {f'{s.title()}_{d}' for s in sides for d in 'XYZ'} or not number(v,-1,1)
           for k,v in active.items()):
        raise ValueError('Invalid gyro contribution')
    yaw = [active[k] for k in ('Left_Z','Right_Z') if k in active]
    if len(yaw)>1 or yaw and mask!=3:
        raise ValueError('Yaw requires one route and both destinations')
    chunks = [HEADER.pack(b'FGD3',3,session,stamp_ms,mask,0)]
    for i,(side,names) in enumerate(zip(sides,(LEFT_PATHS,RIGHT_PATHS))):
        axes = tuple(side.title()+'_'+c for c in 'XY')
        if not mask & 1<<i:
            if active.keys() & set(axes):
                raise ValueError('Missing gyro destination')
            chunks.append(bytes(PART.size)); continue
        controls,*pose = physical[side]
        stock = [controls[k] for k in names]
        if any(type(v) is not bool for v in stock[:23]) or any(
                not number(v,-1 if n in (23,24) else 0,1) for n,v in enumerate(stock[23:],23)):
            raise ValueError('Invalid physical controller values')
        if tuple(map(len,pose))!=(3,4,3,3) or not all(math.isfinite(v) for vec in pose for v in vec):
            raise ValueError('Invalid physical pose')
        channels = int(axes[0] in active) | (2 if axes[1] in active else 0) | (4 if yaw else 0)
        trigger = max(0.,yaw[0]*(-1 if i==0 else 1)) if yaw else 0.
        stock += [0.]*(40-len(stock))
        chunks.append(PART.pack(*stock,*(active.get(k,0.) for k in axes),trigger,channels,
                                *(v for vec in pose for v in vec)))
    return b''.join(chunks)
