"""Frame-only FGD3 producer. One stock/gyro pair and one common lease."""
from collections import deque
from contextlib import ExitStack, closing, contextmanager, suppress
from copy import deepcopy
import math
import os
import secrets
import stat
import struct
import time

from core import number, quaternion
from multi import JOY_AXES, joy_output_sample, migrate, relative_rotation, short_axis
from pc_stream_mix import LEFT_PATHS, RIGHT_PATHS, destinations, joy_destinations, compose_pair
from pc_stream_output import Permit, RoleFault, check_times, epoch_failure, matrix, source_profile
from pc_stream_role import Stable, best_pair, role_reason
from stream_hand_trial import (LEASE_MS, MS, PERMIT, TILT_PATHS, InventoryStale, Mailbox, TrackingLost,
                               TrackingOriginChanged, checked_pose, mailbox, open_source,
                               physical, require, signature)


SIDES = ('left', 'right')
PATHS = dict(zip(SIDES, (LEFT_PATHS, RIGHT_PATHS)))
STICK_PATHS = ('/input/thumbstick/x', '/input/thumbstick/y')
ANALOG_PATHS = (*STICK_PATHS, '/input/trigger/value')
HEADER = struct.Struct('<4sIQQII')
RECORD = struct.Struct('<40f3fI3d4d3d3d')
PAIR_SIZE = HEADER.size + 2*RECORD.size
RESELECT = 2
RECOVERY_WINDOW_MS = 10_000
RECOVERY_LIMIT = 3
POSE_RETRY_MS = 45  # From the last fresh frame, not per missed poll.


class PhysicalPoseGap(TrackingLost):
    pass


def physical_pose(p, vr, label):
    try:
        return checked_pose(p, vr, label)
    except TrackingLost as error:
        raise PhysicalPoseGap(str(error)) from error


class PairInterrupted(RuntimeError):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.details = details
        self.frames = 0


class RenewEpoch(PairInterrupted):
    """Release output ownership; keep the OpenVR client and inventory pump."""


class HandTimeline:
    """Session timeline. Never needs a user marker. Times are Frame monotonic ms."""
    def __init__(self, journal):
        self.log = journal
        self.buttons = {}
        self.recent = deque(maxlen=64)
        self.roles = {}
        self.missing = {}
        self.inventory_ref = self.devices = None
        self.button_epoch = None

    def context(self, now):
        return [row for row in self.recent if 0 <= now-row['sample_ms'] <= 5000]

    def inventory(self, devices):
        if 'lifecycle' not in self.log.categories or self.inventory_ref is devices:
            return
        self.inventory_ref = devices
        current = {d.get('serial_number'): (d.get('side'),d.get('device_path'),d.get('is_connected'))
                   for d in devices if d.get('controller_type')=='frame_controller' and d.get('serial_number')}
        if self.devices != current:
            now = time.monotonic_ns()//MS
            self.log.write('lifecycle','hand_inventory',sample_ms=now,previous=self.devices,current=current,
                           recent_buttons=self.context(now))
            self.devices = current

    def poll(self, epoch, now, stock, samples, roles, system):
        # Only values already acquired for this frame. No extra input polling.
        if 'input' in self.log.categories:
            if epoch != self.button_epoch:
                self.buttons.clear()  # First sample is a baseline, not an observed press.
                self.button_epoch = epoch
            for side, sample in samples.items():
                if not sample.get('controls_valid', sample.get('valid')):
                    self.buttons.pop(side, None)
                    continue
                values = stock[side][0] if side in stock else {}
                held = {key[7:-6] for key,value in values.items() if value is True and key.endswith('/click')}
                old = self.buttons.get(side)
                if sample['bumper']: held.add('bumper')
                if sample['click']: held.add('grip')
                if sample['grip'] >= .2 or (old and 'grip_value' in old and sample['grip'] > .1):
                    held.add('grip_value')
                if old is None:
                    self.log.write('input','hand_button_baseline',epoch=epoch,sample_ms=now,side=side,held=sorted(held))
                else:
                    for button in sorted(old ^ held):
                        row = dict(sample_ms=now,side=side,serial=sample['serial'],button=button,down=button in held)
                        self.recent.append(row)
                        self.log.write('input','hand_button',epoch=epoch,**row)
                self.buttons[side] = held
        if 'lifecycle' not in self.log.categories:
            return
        for side, current in roles.items():
            previous = self.roles.get(side)
            if previous == current:
                continue
            owned = 'fgsstream-'+side
            fields = dict(epoch=epoch,sample_ms=now,side=side,current=current,previous=previous,
                          physical_serial=samples.get(side,{}).get('serial'))
            event = 'hand_role'
            if previous and previous[1]==owned and current[1]!=owned:
                event = 'hand_role_lost'
                self.missing[side]=now
                try:
                    fields['previous_index_connected']=bool(system.isTrackedDeviceConnected(previous[0]))
                except Exception:
                    fields['previous_index_connected']=None
                fields['recent_buttons']=self.context(now)
                fields['held']={s:sorted(v) for s,v in self.buttons.items()}
            elif current[1]==owned and side in self.missing:
                event='hand_role_returned'
                fields['gap_ms']=now-self.missing.pop(side)
            self.log.write('lifecycle',event,**fields)
            self.roles[side]=current


def use_pair(config):
    """All gyro routes use v3 continuity; stock-only diagnostics stay v2."""
    return bool(destinations(config))


def layout(config):
    mask = destinations(config)
    if config.get('schema_version') == 5:
        sources = {side for side, route in config['routes'].items() if any(route['axes'].values())}
    else:
        active = {axis.split('_')[0] for axis, row in config['axes'].items() if row['enabled']}
        sources = {config['sticks'][stick]['source'] for stick in active}
    required = tuple(side for i, side in enumerate(SIDES) if side in sources or mask & (1 << i))
    return mask, required


class PairMailbox(Mailbox):
    """Same path, lock and inode ownership as v2, with the v3 record size."""
    def publish(self, data, authorize):
        self.check_path()
        require(len(data) == PAIR_SIZE, 'Incomplete pair write')
        tmp = '.hand-' + secrets.token_hex(12)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.fd)
        try:
            os.fchmod(fd, 0o600)
            require(os.write(fd, data) == PAIR_SIZE, 'Incomplete pair write')
            self.check_hand()
            s = os.fstat(fd)
            require(s.st_nlink == 1 and s.st_size == PAIR_SIZE and stat.S_IMODE(s.st_mode) == 0o600
                    and signature(s) == signature(self.entry(tmp)), 'Temporary pair changed')
            authorize()
            os.replace(tmp, 'hand', src_dir_fd=self.fd, dst_dir_fd=self.fd)
            if self.hand_fd is not None:
                os.close(self.hand_fd)
            self.hand_fd, fd = fd, None
            self.hand_snapshot = signature(os.fstat(self.hand_fd))
        finally:
            if fd is not None:
                os.close(fd)
                with suppress(FileNotFoundError):
                    os.unlink(tmp, dir_fd=self.fd)


@contextmanager
def pair_mailbox(runtime):
    with mailbox(runtime) as lock, closing(PairMailbox(lock.fd, lock.path)) as box:
        yield box


def components(src, root, paths, side):
    values = src.components(root, paths)
    require(len(values) == len(paths), f'Incomplete physical {side} component batch')
    controls = {}
    for path, row in zip(paths, values):
        boolean = path.endswith(('/click', '/touch'))
        v = row.get('boolean' if boolean else 'scalar')
        valid = type(v) is bool if boolean else number(v, -1 if path in STICK_PATHS else 0, 1)
        require(valid, f'Invalid physical {side} component: {path}')
        controls[path] = v
    return controls


def logical_role(src, side):
    vr, system = src.vr, src.system
    role = getattr(vr, f'TrackedControllerRole_{side.title()}Hand')
    index = system.getTrackedDeviceIndexForControllerRole(role)
    serial = (system.getStringTrackedDeviceProperty(index, vr.Prop_SerialNumber_String)
              if 0 <= index < vr.k_unMaxTrackedDeviceCount and system.isTrackedDeviceConnected(index) else None)
    return index, serial


class PairSource:
    def __init__(self, src, mask, required, anchor, timeline=None, *, hand_routes=False):
        self.timeline = timeline
        self.src, self.required = src, required
        self.targets = tuple(side for i, side in enumerate(SIDES) if mask & (1 << i))
        self.optional = set(required).difference(self.targets) if hand_routes else set()
        self.hand_routes = hand_routes
        self.identity = None
        self.space = getattr(src,'tracking_space',None)
        self.anchor = anchor

    def guard(self, frame=None):
        src = self.src
        link = src.stream_pid()
        if self.anchor.setdefault('link', link) != link:
            raise RoleFault('Output stopped: vrlink.client identity changed. Toggle OFF/ON to retry.')
        origin = frame[1][0] if frame else src.origin()
        if frame and self.anchor.setdefault('tracking_runtime',origin)!=origin:
            raise RoleFault('Output stopped: tracking runtime changed. Toggle OFF/ON to retry.')
        require(origin, 'Missing tracking origin')
        devices = src.devices()
        if self.hand_routes:
            self.present = {s: any(d.get('is_connected') is True and d.get('side') == s and
                                   d.get('controller_type') == 'frame_controller' and
                                   d.get('device_path', '').startswith('/devices/cv/') for d in devices) for s in SIDES}
        if self.timeline:
            self.timeline.inventory(devices)
        hands = {}
        for side in self.required:
            try:
                dev = physical(devices, None, side)
                index = src.tracked_index(dev[0], side)
            except (RuntimeError, KeyError, ValueError):
                if side in self.optional:
                    continue
                raise
            if self.anchor.setdefault(side, dev) != dev:
                if side in self.optional:
                    continue  # Do not adopt a replacement controller during this ON.
                raise RoleFault(f'Output stopped: Physical {side} serial, path or container changed. Toggle OFF/ON to retry.')
            hands[side] = dev, index
        identity = {s:h for s,h in hands.items() if s not in self.optional}, origin, link
        require(self.identity in (None, identity), 'Physical hand, tracking origin or vrlink.client identity changed')
        self.identity = identity
        return hands, origin

    def read(self, config):
        def tracking_frame():
            try:
                return self.space.read()
            except ValueError as error:
                raise PairInterrupted(str(error)) from error
        frame = tracking_frame() if self.space else None
        hands, origin = self.guard(frame)
        origin, basis = frame or (origin, None)
        src = self.src
        vr, poses = src.vr, src.poses
        stock = {}
        for side, (dev, _) in hands.items():
            try:
                stock[side] = components(src, dev[1], PATHS[side] if side in self.targets else TILT_PATHS, side)
            except (OSError, RuntimeError, ValueError):
                if side not in self.optional:
                    raise
        roles = {side: logical_role(src, side) for side in self.targets}
        src.system.getDeviceToAbsoluteTrackingPose(vr.TrackingUniverseStanding, 0., poses)
        if frame:
            after = tracking_frame()
            if after[1][0]!=basis[0] or max(abs(a-b) for a,b in zip(basis[1],after[1][1])) > .0001:
                raise PairInterrupted('Tracking transform changed during pose sampling')
        witness = time.monotonic_ns()//MS
        heading = None
        if self.hand_routes:
            needs_heading = any(config['routes'][s]['neutral_mode'] == 'grip' and
                                any(config['routes'][s]['axes'].values()) for s in stock)
        else:
            needs_heading = any(route['neutral_mode'] == 'grip' and any(config['axes'][f'{stick}_{a}']['enabled']
                                for a in 'XYZ') for stick,route in config['sticks'].items())
        if needs_heading:
            try:
                hmd, _ = checked_pose(poses[vr.k_unTrackedDeviceIndex_Hmd], vr, 'HMD standing pose')
                length = math.hypot(hmd[0], hmd[6])
                require(length > .1, 'Undefined HMD standing heading')
                heading = [hmd[0]/length, 0., hmd[6]/length]
            except RuntimeError:
                if not self.hand_routes:
                    raise
        samples, standing, mirrors = {}, {}, {}
        for side, (dev, index) in hands.items():
            if side not in stock:
                continue
            try:
                rotation, _ = physical_pose(poses[index], vr, f'physical {side} standing pose')
            except RuntimeError:
                if side not in self.optional:
                    raise
                rotation = None
            controls = stock[side]
            right = heading
            if self.hand_routes and config['routes'][side]['neutral_mode'] == 'calibrated':
                saved = config['hands'][side]['calibration']
                right = saved['right'] if saved else None
            samples[side] = dict(valid=rotation is not None, controls_valid=True, rotation=rotation, right=right,
                                 origin=origin, serial=dev[0], tracking_basis=basis,
                                 grip=controls[TILT_PATHS[0]], click=controls[TILT_PATHS[1]],
                                 bumper=controls[TILT_PATHS[2]], stick_x=controls.get(STICK_PATHS[0]),
                                 stick_y=controls.get(STICK_PATHS[1]), trigger=controls.get(ANALOG_PATHS[2]))
            if side in self.targets and not frame:
                standing[side] = matrix(poses[index])
                mirror, serial = roles[side]
                mirrors[side] = None
                if serial == 'fgsstream-'+side:
                    with suppress(RuntimeError):
                        checked_pose(poses[mirror], vr, f'logical {side} standing pose')
                        mirrors[side] = matrix(poses[mirror])
        src.system.getDeviceToAbsoluteTrackingPose(vr.TrackingUniverseRawAndUncalibrated, 0., poses)
        records = {}
        for side in self.targets:
            raw = poses[hands[side][1]]
            rotation, xyz = physical_pose(raw, vr, f'physical {side} raw pose')
            if frame:
                # Role history must not span inconsistent standing coordinates.
                standing[side] = matrix(raw)
                mirror, serial = roles[side]
                mirrors[side] = None
                if serial == 'fgsstream-'+side:
                    with suppress(RuntimeError):
                        checked_pose(poses[mirror],vr,f'logical {side} raw pose')
                        mirrors[side] = matrix(poses[mirror])
            velocity, angular = tuple(raw.vVelocity.v), tuple(raw.vAngularVelocity.v)
            require(all(map(math.isfinite, (*velocity, *angular))), f'Invalid physical {side} raw velocity')
            q = quaternion(rotation)
            norm = math.hypot(*q)
            records[side] = stock[side], xyz, tuple(v/norm for v in q), velocity, angular
        after, _ = self.guard(frame)
        if self.hand_routes:
            for side in SIDES:
                if side not in samples or after.get(side) != hands.get(side):
                    samples[side] = dict(valid=False, present=self.present[side])
        return records, samples, standing, roles, mirrors, witness


class PairRoles:
    def __init__(self, targets):
        self.stable = {side: Stable() for side in targets}
        self.history = {side: deque(maxlen=24) for side in targets}
        self.indices = {}
        self.blocked = {}
        self.established = False
        self.no_owner_since = None

    def observe(self, hands, standing, roles, mirrors, now, first):
        ready = True
        blocked = {}
        for side, (idx, serial) in roles.items():
            dev, physical_index = hands[side]
            owned = 'fgsstream-'+side
            if first:
                if (idx, serial) != (physical_index, dev[0]) and serial in (None, owned):
                    raise RenewEpoch(f'Waiting for physical {side} role')
                require((idx, serial) == (physical_index, dev[0]), f'Waiting for physical {side} role')
            require(serial in (None, dev[0], owned), f'Unexpected {side} controller: index={idx}, serial={serial}')
            require(serial != dev[0] or idx == physical_index, f'Physical {side} role index changed')
            if self.indices.get(side) != idx:
                self.stable[side] = Stable()
                self.history[side].clear()
                self.indices[side] = idx
            self.history[side].append((now, standing[side]))
            distance = degrees = age = None
            if serial == owned:
                m = mirrors[side]
                (distance, degrees), age = (best_pair(self.history[side], m, now) if m is not None
                                            else ((math.inf, math.inf), None))
                # Both owned identities use the existing v2 alignment tolerances.
                problem = role_reason('fgsstream-right', m is not None, distance, degrees)
            else:
                problem = 'physical-role' if serial else 'unassigned'
            state = self.stable[side].update(now, problem, True)
            if state != 'ready':
                blocked[side] = problem or 'qualifying'
            ready &= state == 'ready'
        self.blocked = blocked
        self.established |= ready
        # A revoked native epoch cannot reacquire either role. Restart only if
        # *no* destination is owned for a sustained interval, never for drift.
        if self.established and not any(s == 'fgsstream-'+k for k, (_,s) in roles.items()):
            if self.no_owner_since is None:
                self.no_owner_since = now
            if now-self.no_owner_since >= 250:
                raise RenewEpoch('All PC Streaming roles unassigned or returned to stock',
                                 observed=roles, unowned_ms=now-self.no_owner_since)
        else:
            self.no_owner_since = None
        return self.established


def role_readback(src, roles):
    results = {}
    for side, (_, serial) in roles.items():
        if serial != 'fgsstream-'+side:
            continue
        try:
            rows = src.components(0x600000000, ['/user/hand/'+side+p for p in ANALOG_PATHS])
            require(len(rows) == len(ANALOG_PATHS), 'Incomplete role analog batch')
            values = [row.get('scalar') for row in rows]
            require(all(number(v, 0 if i == 2 else -1, 1) for i, v in enumerate(values)), 'Invalid role analog batch')
            results[side] = dict(zip(('x', 'y', 'trigger'), values))
        except Exception as error:
            results[side] = dict(reason=str(error) or type(error).__name__)
    return results


def restore_routes(engine, suspended, config, samples, now):
    """Restore intent, then let Engine project a fresh pose on this frame."""
    restored = []
    for stick, old in suspended.items():
        route = config['sticks'][stick]
        side, mode, neutral, button = (route[k] for k in ('source','grip_mode','neutral_mode','activation'))
        sample = samples.get(side,{})
        saved = config['hands'][side]['calibration'] if neutral=='calibrated' else None
        identity = side, mode, neutral, button, sample.get('serial')
        if not sample.get('valid') or old.signature[:5]!=identity or not old.reference:
            continue
        origin = sample['origin']
        if neutral=='calibrated' and (not saved or saved!=old.signature[6]):
            continue
        if relative_rotation(old.reference,sample) is None:
            continue
        if button=='bumper':
            pressed = sample.get('bumper')
            value = float(pressed) if type(pressed) is bool else None
        else:
            value = sample.get('grip') if type(sample.get('click')) is bool else None
        if not number(value,0,1) or mode=='hold' and value<=.1:
            continue
        participants = {axis for axis in old.participants if config['axes'][axis]['enabled']}
        if not participants:
            continue
        target = engine.routes[stick]
        target.reference = deepcopy(old.reference)
        target.saved_anchor = deepcopy(old.saved_anchor)
        target.participants = participants
        target.latch.active, target.latch.released = True, value<=.1
        target.signature, target.last = (*identity,origin,saved), now-.001
        restored.append(stick)
    return restored


def observe_suspended(suspended, config, samples):
    for stick, old in tuple(suspended.items()):
        route = config['sticks'][stick]
        side, mode, neutral, button = (route[k] for k in ('source','grip_mode','neutral_mode','activation'))
        sample = samples.get(side,{})
        if old.signature[:5] != (side,mode,neutral,button,sample.get('serial')):
            del suspended[stick]
            continue
        value = (float(sample['bumper']) if type(sample.get('bumper')) is bool else None) if button=='bumper' else sample.get('grip')
        if not number(value,0,1):
            continue
        if mode=='hold' and value<=.1 or mode=='toggle' and not old.suspended and old.latch.released and value>=.2:
            del suspended[stick]
            continue
        if old.suspended or value<=.1:
            old.latch.released = value<=.1
        old.suspended = False


def _refresh_pc_bridge(pc_bridge, *, check_interval_s=0.5):
    now_m = time.monotonic()
    pc_bridge.maybe_reload_config(now_m, check_interval_s=check_interval_s)
    online = pc_bridge.status_dict()['online']
    pc_bridge.poll_status(now_m, interval_s=2.0 if online else 10.0)
    return pc_bridge.status_dict()


def run_epoch(source, box, status, enabled, config, read_config, anchor, suspended, journal=None, timeline=None,
              pc_bridge=None):
    session = time.monotonic_ns()
    mask, required = layout(config)
    hand_routes = config['schema_version'] == 5
    if hand_routes:
        suspended.clear()  # V5 ownership always starts with a fresh activation edge.
    src = PairSource(source, mask, required, anchor, timeline, hand_routes=hand_routes)
    roles = PairRoles(src.targets)
    # open_source builds a StreamHand with an Engine. Use that same Engine
    # directly with the unmodified profile, never the v2-only frame wrapper.
    engine = source.hand.engine
    engine.clear()
    permit = Permit(box.fd)
    previous = None
    frames = 0
    ready = False
    logged = None
    logged_at = 0
    last_owned = {}
    next_profile = session//MS + 500
    owned_bridge = False
    try:
        while enabled():
            if time.monotonic_ns()//MS >= next_profile:
                if read_config is not None:
                    new = read_config()
                    if (new is None or not use_pair(new) or layout(new) != (mask, required) or
                            new['schema_version'] != config['schema_version']):
                        return new  # Drop the whole lease before changing membership.
                    if hand_routes and new != config:
                        engine.clear()
                    config = new
                if pc_bridge is not None:
                    pc_bridge.maybe_reload_config(time.monotonic(), check_interval_s=0.0)
                next_profile = time.monotonic_ns()//MS + 500
            stamp = time.monotonic_ns()//MS
            try:
                stock, samples, standing, observed, mirrors, witness = src.read(config)
            except PhysicalPoseGap:
                if not ready or time.monotonic_ns()//MS-previous[0] >= POSE_RETRY_MS:
                    raise
                # Never renew the permit or present an old pose as fresh.
                time.sleep(.006)
                continue
            if timeline:
                timeline.poll(session,witness,stock,samples,observed,source.system)
            acquired = roles.observe(src.identity[0], standing, observed, mirrors, witness, not frames)
            if journal and 'lifecycle' in journal.categories and roles.no_owner_since == witness:
                # First bad poll, before releasing the permit. Distinguish a
                # role reassignment from the native devices going offline.
                journal.write('lifecycle','pair_roles_missing',epoch=session,roles=observed,
                              mirror_connected={s:source.system.isTrackedDeviceConnected(i)
                                                for s,i in last_owned.items()},
                              sample_gap_ms=witness-previous[1] if previous else None)
            for side,(index,serial) in observed.items():
                if serial == 'fgsstream-'+side:
                    last_owned[side] = index
            if not acquired and witness-session//MS >= 2300:
                raise PairInterrupted('Timed out acquiring all PC Streaming roles')
            # No activation edges are accepted during stock acquisition.
            had_suspended = bool(suspended)
            if suspended:
                observe_suspended(suspended,config,samples)
            resumed = restore_routes(engine,suspended,config,samples,stamp/1000.) if ready and suspended else []
            output = engine.update(config, samples, stamp/1000.) if ready else {}
            if hand_routes and not ready:
                engine.update(config, samples, stamp/1000., gyro_on=False)
            if roles.blocked and ready:
                # Stock controls come from pinned physical devices. Only the
                # gyro contribution depends on its logical destination(s).
                for axis, row in output.items():
                    if axis in JOY_AXES:
                        continue
                    stick, channel = axis.split('_')
                    if channel == 'Z' or stick.lower() in roles.blocked:
                        output[axis] = dict(row, active=False, output=None, reason='Waiting for controller role')
            # Non-blocking Virtual Joy UDP stream alongside VRLink (never interrupts compose_pair).
            joy_cfg = joy_destinations(config)
            if joy_cfg:
                if pc_bridge is None:
                    from fgs_pc_bridge import FgsPcBridgeClient
                    pc_bridge = FgsPcBridgeClient()
                    owned_bridge = True
                now_m = time.monotonic()
                if ready:
                    pc_bridge.send_axes(joy_output_sample(output), active=True, now=now_m)
                else:
                    pc_bridge.disarm()
                    online = pc_bridge.status_dict()['online']
                    pc_bridge.poll_status(now_m, interval_s=2.0 if online else 10.0)
            elif pc_bridge is not None:
                pc_bridge.disarm()
            data = compose_pair(session, stamp, mask, stock, output)
            require(len(data) == PAIR_SIZE and HEADER.unpack_from(data) == (b'FGD3', 3, session, stamp, mask, 0),
                    'Invalid FGD3 pair envelope')

            def authorize():
                require(enabled(), 'PC Streaming OFF')
                now = time.monotonic_ns()//MS
                check_times(previous, (stamp, witness), now)
                require(previous is None or now-previous[0] < LEASE_MS, 'Previous pair lease expired')

            authorize()
            permit.publish(PERMIT.pack(b'FGM3', 3, session, witness))

            def commit():
                require(permit.own_entry(), 'Permit replaced')
                authorize()

            box.publish(data, commit)
            previous = stamp, witness
            frames += 1
            if ready and had_suspended:
                suspended.clear()
                if journal: journal.write('lifecycle','pair_resumed',epoch=session,routes=resumed)
            ready = acquired
            label = ('Acquiring' if not ready else 'Tilt active' if any(row['active'] for row in output.values())
                     else 'Ready')
            due = status.due(witness, label)
            if journal and journal.categories & {'input','output'}:
                key = (label,tuple((k,v['active']) for k,v in output.items()))
                log = key != logged or (journal.interval and witness-logged_at >= journal.interval)
            else:
                log = False
            if due or log:
                input_fields = ('grip', 'click', 'bumper', 'stick_x', 'stick_y', 'trigger', 'serial')
                inputs={side:{k: row.get(k) for k in input_fields} for side,row in samples.items()}
                readback=role_readback(source,observed)
                if due:
                    fields = {}
                    if hand_routes:
                        facts = engine.hand_snapshot()
                        for key in ('eligible', 'needs_calibration'):
                            facts[key] = sorted(facts[key])
                        facts['live_axes'] = [short_axis(k) for k,row in output.items() if row['active']]
                        fields.update(config=config, dashboard_status=facts)
                    if pc_bridge is not None and joy_cfg:
                        fields['pc_bridge'] = pc_bridge.status_dict()
                    status.write(label,epoch=session,frames=frames,mask=mask,
                                 roles={side: serial for side,(_,serial) in observed.items()},
                                 inputs=inputs,calculated=output,role_readback=readback,role_wait=roles.blocked,**fields)
                if log:
                    journal.write('input','pair_calculated',epoch=session,inputs=inputs,calculated=output)
                    journal.write('output','pair_published',epoch=session,stage=label,mask=mask,role_readback=readback)
                    logged,logged_at=key,witness
            time.sleep(.006)
    except (PairInterrupted, TrackingLost, TrackingOriginChanged) as error:
        if not hand_routes and ready and not suspended:
            suspended.update({stick:deepcopy(route) for stick,route in engine.routes.items()
                              if route.latch.active and route.participants})
        for route in suspended.values():
            route.suspended = True
        interrupted = (error if isinstance(error,PairInterrupted) else
                       RenewEpoch(str(error)) if isinstance(error,InventoryStale) else PairInterrupted(str(error)))
        interrupted.frames = frames
        interrupted.details['epoch'] = session
        if interrupted is error:
            raise
        raise interrupted from error
    except Exception as error:
        failure = epoch_failure(frames, error)
        if failure is error:
            raise
        raise failure from error
    finally:
        if pc_bridge is not None:
            if owned_bridge:
                pc_bridge.close()
            else:
                pc_bridge.disarm()
        try:
            permit.close()
        except OSError as error:
            raise RoleFault(f'Permit cleanup failed: {error}. Toggle OFF/ON to retry.') from error


def run_pair(config, status, enabled, runtime, journal=None):
    """Run on the Frame worker. Config is a mapping or a live profile loader.

    Returns 0 on OFF, 1 on a latched fault (do not retry for this ON), or
    RESELECT when the current config belongs to the legacy v2 producer.
    """
    with ExitStack() as connection:
        return _run_pair(config, status, enabled, runtime, journal, connection)


def _run_pair(config, status, enabled, runtime, journal, connection):
    def load():
        saved = config()
        return migrate(saved) if saved is not None else None

    read_config = load if callable(config) else None
    src = None
    current = None
    anchor, failures, suspended = {}, deque(), {}
    timeline = HandTimeline(journal) if journal and journal.categories & {'lifecycle','input'} else None
    recovering = False
    pc_bridge = None
    try:
        while enabled():
            try:
                if current is None:
                    current = read_config() if read_config else migrate(config)
                if current is None or not use_pair(current):
                    return RESELECT
                if joy_destinations(current):
                    if pc_bridge is None:
                        from fgs_pc_bridge import FgsPcBridgeClient
                        pc_bridge = FgsPcBridgeClient()
                    _refresh_pc_bridge(pc_bridge)
                elif pc_bridge is not None:
                    pc_bridge.close()
                    pc_bridge = None
                if src is None:
                    src = connection.enter_context(open_source(saved=source_profile(current), live_origin=True))
                with pair_mailbox(runtime) as box:
                    current = run_epoch(src, box, status, enabled, current, read_config, anchor, suspended,
                                        journal, timeline, pc_bridge=pc_bridge)
                    suspended.clear()  # OFF or an intentional layout/profile transition.
                connection.close()
                src = None
            except PairInterrupted as error:
                if not isinstance(error, RenewEpoch):
                    connection.close()
                    src = None
                if enabled():
                    reason = str(error)
                    retry_at = 0
                    if error.frames:
                        now = time.monotonic_ns()//MS
                        while failures and now-failures[0] >= RECOVERY_WINDOW_MS:
                            failures.popleft()
                        if len(failures) >= RECOVERY_LIMIT:
                            retry_at = failures[0]+RECOVERY_WINDOW_MS
                            reason = f'Pausing retries after repeated interruptions: {reason}'
                            failures.popleft()
                        failures.append(now)
                        recovering = True
                        if journal: journal.failed('pair_recovering','pair',reason,frames=error.frames,**error.details)
                    extra = ({'pc_bridge': _refresh_pc_bridge(pc_bridge)}
                             if (pc_bridge is not None and current is not None and joy_destinations(current)) else {})
                    status.write('Recovering' if recovering else 'Waiting', reason, **extra)
                    current = None
                    time.sleep(.10)
                    while enabled() and time.monotonic_ns()//MS < retry_at:
                        time.sleep(.10)
            except RoleFault as error:
                if enabled():
                    if journal: journal.failed('pair_fault','pair',str(error))
                    status.write('Fault', str(error))
                    return 1
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                connection.close()
                src = None
                if enabled():
                    extra = ({'pc_bridge': _refresh_pc_bridge(pc_bridge)}
                             if (pc_bridge is not None and current is not None and joy_destinations(current)) else {})
                    status.write('Recovering' if recovering else 'Waiting', str(error) or type(error).__name__, **extra)
                    current = None
                    time.sleep(.25)
    finally:
        if pc_bridge is not None:
            pc_bridge.close()
    status.write('OFF')
    return 0
