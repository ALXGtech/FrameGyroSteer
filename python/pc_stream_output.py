"""Frame-side PC Streaming producer. The receiver owns lease expiry."""
import argparse
from collections import deque
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import secrets
import signal
import stat
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/'pylib')]
from multi import calibration_required
from pc_stream_role import Stable, best_pair, role_reason
from stream_hand_trial import HAND, LEASE_MS, MS, PERMIT, ManualProfile, checked_pose, mailbox, open_source, require

GRIP_CLICK, BUMPER, RX, RY, GRIP, TILT, ACTIVE = 14, 15, 27, 28, 30, 44, 45


def source_profile(config):
    """The shared OpenVR Source initializes a legacy RX-only diagnostic wrapper.

    V5 pair ticks use its physical reader, never its wrapper or wrapper tuning.
    Stock checks can also use this inert wrapper without accepting gyro edges.
    """
    if config['schema_version'] != 5:
        return config
    from core import defaults
    from multi import migrate
    stock = migrate(defaults())
    for axis in stock['axes'].values():
        axis['enabled'] = False
    return stock


def records(data, epoch, witness_ms, ready):
    row = list(HAND.unpack(data))
    if row[:3] != [b'FGH1',1,epoch]:
        raise ValueError('wrong source epoch')
    row[:2] = [b'FGD2',2]
    if not ready or row[RX] or row[RY]:
        row[TILT:ACTIVE+1] = [0.,0]
    return HAND.pack(*row), PERMIT.pack(b'FGM2',2,epoch,witness_ms)


def check_times(previous, current, now):
    require(0 < current[0] <= current[1] <= now and all(now-t < LEASE_MS for t in current),
            'stale source frame or producer permit')
    if previous is not None:
        require(all(0 < new-old < LEASE_MS for old,new in zip(previous,current)), 'source or permit sample gap')


def desktop(row):
    """Legacy Desktop diagnostic only; the manual producer never calls this."""
    key, id_ = row['selected_remote_desktop_key'], row['active_frame_id']
    matches = [d for d in row['remote_desktops'] if d['key']==key and d['id']==id_ and d['visible'] is True]
    require(key and row['matching_remote_frames']==1 and len(matches)==1, 'Desktop is not selected and visible')
    return id_, key


class Permit:
    """Atomic replacements under the producer's existing mailbox lock."""
    def __init__(self, dir_fd):
        self.dir = dir_fd
        self.fd = None

    def own_entry(self):
        try:
            s = os.stat('permit', dir_fd=self.dir, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return self.fd is not None and os.path.samestat(os.fstat(self.fd), s)

    def publish(self, data):
        tmp = '.permit-'+secrets.token_hex(12)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.dir)
        try:
            os.fchmod(fd, 0o600)
            require(os.write(fd, data)==len(data), 'short permit write')
            if self.fd is None:
                # No overwrite, even if another owner creates permit concurrently.
                os.link(tmp, 'permit', src_dir_fd=self.dir, dst_dir_fd=self.dir)
                os.unlink(tmp, dir_fd=self.dir)
            else:
                require(self.own_entry(), 'permit replaced')
                os.replace(tmp, 'permit', src_dir_fd=self.dir, dst_dir_fd=self.dir)
                os.close(self.fd)
            self.fd, fd = fd, None
        finally:
            if fd is not None:
                os.close(fd)
                with suppress(FileNotFoundError):
                    os.unlink(tmp, dir_fd=self.dir)

    def close(self):
        if self.fd is not None:
            try:
                if self.own_entry():
                    os.unlink('permit', dir_fd=self.dir)
            finally:
                os.close(self.fd)
                self.fd = None


def role(src):
    s, vr = src.system, src.vr
    index = s.getTrackedDeviceIndexForControllerRole(vr.TrackedControllerRole_RightHand)
    serial = (s.getStringTrackedDeviceProperty(index,vr.Prop_SerialNumber_String)
              if 0 <= index < vr.k_unMaxTrackedDeviceCount and s.isTrackedDeviceConnected(index) else None)
    return index, serial


def matrix(p):
    return tuple(tuple(float(x) for x in row) for row in p.mDeviceToAbsoluteTracking.m)


class Status:
    ACTIVE_INTERVAL_MS = 33
    IDLE_INTERVAL_MS = 200

    def __init__(self, path, owner):
        self.path, self.owner, self.last, self.key = path, owner, 0, None

    def write(self, state, reason='', **fields):
        now = time.monotonic_ns()//MS
        if not self.due(now, state, reason):
            return
        row=dict(state=state,reason=reason,stamp_ms=now,owner=self.owner,**fields)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='.status-', delete=False) as f:
            try:
                f.write(json.dumps(row,allow_nan=False).encode()); f.close()
                os.replace(f.name,self.path)
            finally:
                with suppress(FileNotFoundError): os.unlink(f.name)
        self.key,self.last=(state,reason),now

    def due(self, now, state, reason=''):
        interval = self.ACTIVE_INTERVAL_MS if state == 'Tilt active' else self.IDLE_INTERVAL_MS
        return self.key != (state, reason) or now - self.last >= interval


class Journal:
    """Frame journal JSON. Sample sustained activity at 500 ms by default (0: transitions only).

    FGS_PC_STREAM_SAMPLE_MS sets the interval (minimum 50 ms when enabled); FGS_PC_STREAM_LOG selects comma-separated
    lifecycle, input, output categories (all by default; off disables all).
    """
    def __init__(self):
        categories = {'lifecycle', 'input', 'output'}
        selected = os.getenv('FGS_PC_STREAM_LOG', 'all').lower().strip()
        self.categories = categories if selected == 'all' else categories & {v.strip() for v in selected.split(',')}
        try:
            interval = int(os.getenv('FGS_PC_STREAM_SAMPLE_MS', '500'))
        except ValueError:
            interval = 500
        self.interval = 0 if interval == 0 else max(50, interval) if interval > 0 else 500
        self.last_failure = None

    def write(self, category, event, **fields):
        if category in self.categories:
            try:
                print(json.dumps(dict(category=category, event=event, stamp_ms=time.monotonic_ns()//MS,
                                      **fields), allow_nan=False), flush=True)
            except OSError:
                self.categories = set()

    def failed(self, event, stage, reason, *, frames=0, **fields):
        key = stage, reason
        if frames or key != self.last_failure:
            self.write('lifecycle', event, stage=stage, reason=reason, frames=frames, **fields)
            self.last_failure = key


def grip_level(value):
    return 2 if value >= .2 else 1 if value > .1 else 0


class Activity:
    def __init__(self, interval):
        self.interval, self.key, self.last = interval, None, 0

    def trigger(self, now, row, tilt, label, serial):
        grip, click, bumper = tilt
        # Classify gestures, never compare continuously changing analog values for transitions.
        key = (grip_level(row[GRIP]), bool(row[GRIP_CLICK]), bool(row[BUMPER]), grip_level(grip), bool(click),
               bool(bumper), bool(row[RX]), bool(row[RY]), bool(row[ACTIVE]), label, serial)
        trigger = ('transition' if key != self.key else
                   'sample' if any(key[:-2]) and self.interval and now-self.last >= self.interval else None)
        if trigger:
            self.key, self.last = key, now
        return trigger


def input_fields(src, row):
    side = src.route['source']
    tilt = src.left_controls if side == 'left' else (row[GRIP], bool(row[GRIP_CLICK]), bool(row[BUMPER]))
    grip, click, bumper = tilt or (None, None, None)
    reason = None
    if not src.tilt_enabled:
        reason = 'Right_X disabled'
    elif not row[ACTIVE]:
        identity = src.left_identity if side == 'left' else src.identity
        saved = src.hand.config['hands'][side]['calibration']
        if src.route['neutral_mode'] == 'calibrated' and calibration_required(
                saved, dict(valid=True, serial=identity[0][0], origin=src.identity[2])):
            reason = 'Calibrate this hand'
        else:
            reason = 'Activation inactive or tilt projection unavailable'
    return dict(grip=row[GRIP], grip_click=bool(row[GRIP_CLICK]), bumper=bool(row[BUMPER]),
                tilt_source=side, tilt_grip=grip, tilt_grip_click=click, tilt_bumper=bumper,
                tilt_input_reason=None if tilt else 'Left source not sampled with Right_X disabled',
                activation=src.route['activation'], grip_mode=src.route['grip_mode'],
                physical_rx=row[RX], physical_ry=row[RY], calculated_active=bool(row[ACTIVE]),
                calculated_rx=row[TILT] if row[ACTIVE] else None, calculated_rx_reason=reason)


def role_readback(src):
    try:
        values = src.components(0x600000000, ['/user/hand/right/input/thumbstick/x'])
        if len(values) != 1:
            return None, 'Incomplete role RX batch'
        entry = values[0]
        rx = entry.get('scalar')
        if type(rx) in (float, int) and -1 <= rx <= 1:
            return rx, None
        return None, f'Invalid role RX scalar (batch={entry.get("batch")}, error={entry.get("error")})'
    except Exception as error:
        # Optional Frame-side observation, never a publication gate.
        return None, str(error) or type(error).__name__


class RoleFault(RuntimeError):
    pass


def epoch_failure(frames, error):
    if frames and not isinstance(error,RoleFault):
        return RoleFault(f'Output stopped: {error or type(error).__name__}. Toggle OFF/ON to retry.')
    return error


def run_epoch(src, box, status, enabled, stock_only, *, journal=None, profile_changed=None):
    epoch = time.monotonic_ns()
    permit, stable, history = Permit(box.fd), Stable(), deque(maxlen=24)
    previous = owned_index = None
    frames = 0
    activity = Activity(journal.interval) if journal and journal.categories & {'input', 'output'} else None
    next_profile_check = epoch//MS + 500
    stage, reason, row, serial, sent_rx = 'verify', 'PC Streaming OFF', None, None, None
    failure = None
    try:
        dev, index, _, link = src.guard()
        stage = 'role'
        require(role(src)==(index,dev[0]), 'waiting for physical right role')
        while enabled():
            row = serial = sent_rx = None
            begin = time.monotonic_ns()//MS
            if profile_changed is not None and begin >= next_profile_check:
                stage = 'profile'
                if profile_changed():
                    reason = 'profile changed; rearming'
                    break
                next_profile_check = begin + 500
            stage = 'source'
            data = src.frame(epoch,begin)
            sample = HAND.unpack(data)
            require(sample[:4] == (b'FGH1', 1, epoch, begin), 'wrong source epoch or timestamp')
            row = sample
            stage = 'role'
            mirror,serial = role(src)
            src.system.getDeviceToAbsoluteTrackingPose(src.vr.TrackingUniverseStanding,0.,src.poses)
            checked_pose(src.poses[index],src.vr,'physical right role reference')
            now = time.monotonic_ns()//MS
            history.append((now,matrix(src.poses[index])))
            valid, distance, degrees, age = False, math.inf, math.inf, None
            if serial=='fgsstream-right':
                try:
                    checked_pose(src.poses[mirror],src.vr,'logical right role')
                    valid = True
                    (distance,degrees),age = best_pair(history,matrix(src.poses[mirror]),now)
                except RuntimeError:
                    pass
            problem = role_reason(serial,valid,distance,degrees)
            if serial not in (None,dev[0],'fgsstream-right'):
                raise RoleFault(f'unexpected right controller: index={mirror}, serial={serial}')
            if owned_index is not None and mirror != owned_index:
                raise RoleFault('owned right role tracked index changed')
            state = stable.update(now,problem,True)
            if state not in ('stock','ready') or (state=='stock' and now-epoch//MS>=2300):
                raise RoleFault(f'{problem or state}: index={mirror}, valid={valid}, distance={distance:.4f}, angle={degrees:.2f}, age={age}')
            ready = owned_index is not None and not stock_only
            if state=='ready' and owned_index is None:
                # Discard activation history gathered before this epoch owned the role.
                src.hand.reset()
                owned_index = mirror
            witness = now
            hand, witness_data = records(data,epoch,witness,ready)
            actual = HAND.unpack(hand)
            def authorize():
                require(enabled(), 'PC Streaming OFF')
                check_times(previous,(begin,witness),time.monotonic_ns()//MS)
            stage = 'permit'
            authorize()
            permit.publish(witness_data)
            stage = 'publish'
            box.publish(hand,authorize)
            previous = begin,witness
            frames+=1
            sent_rx = actual[TILT] if actual[ACTIVE] else row[RX]
            stage = 'status'
            if journal and frames == 1 and 'lifecycle' in journal.categories:
                journal.last_failure = None
                journal.write('lifecycle', 'epoch_start', epoch=epoch, vrlink_pid=link, right_serial=dev[0],
                              tilt_source=src.route['source'], rx_enabled=src.tilt_enabled, stock_only=stock_only)
            label = ('Acquiring' if state=='stock' else 'Sending RX' if actual[ACTIVE]
                     else 'Physical stick' if row[RX] or row[RY] else 'Ready')
            trigger = None
            if activity is not None and journal.categories & {'input', 'output'}:
                tilt = src.left_controls or (row[GRIP], row[GRIP_CLICK], row[BUMPER])
                trigger = activity.trigger(now, row, tilt, label, serial)
            status_due = status.due(now, label)
            output_log = trigger and 'output' in journal.categories
            if status_due or output_log:
                rx, rx_reason = role_readback(src) if serial else (None, 'right role unassigned')
                pose_status = dict(distance=distance if math.isfinite(distance) else None,
                                   degrees=degrees if math.isfinite(degrees) else None, pose_age_ms=age)
            if trigger and 'input' in journal.categories:
                journal.write('input', 'preview', epoch=epoch, source_ms=begin, trigger=trigger, **input_fields(src, row))
            if output_log:
                journal.write('output', 'published_rx', epoch=epoch, source_ms=begin, permit_ms=witness,
                              trigger=trigger, state=label, role=serial, role_index=mirror, sent_rx=sent_rx,
                              sent_active=bool(actual[ACTIVE]), role_rx=rx, role_rx_reason=rx_reason,
                              stock_reason=None if actual[ACTIVE] else 'physical stick' if row[RX] or row[RY]
                              else 'stock check' if stock_only else 'role acquiring' if not ready else 'tilt inactive',
                              **pose_status)
            if status_due:
                status.write(label,epoch=epoch,frames=frames,role=serial,stock_rx=row[RX],grip=row[GRIP],
                             sent_rx=sent_rx,role_rx=rx,**pose_status)
            if stock_only and state=='ready':
                reason = 'stock check complete'
                return index, dev[0]
            time.sleep(.006)
    except Exception as error:
        failure = epoch_failure(frames,error)
        if failure is error:
            raise
        raise failure from error
    finally:
        try:
            permit.close()
        except OSError as error:
            if failure is None:
                stage, failure = 'cleanup', error
            raise
        finally:
            if journal and 'lifecycle' in journal.categories:
                if failure is None:
                    journal.write('lifecycle', 'epoch_stop', epoch=epoch, frames=frames, stage=stage, reason=reason)
                else:
                    reason = str(failure) or type(failure).__name__
                    info = input_fields(src, row) if row is not None else {'input_missing_reason': reason}
                    journal.failed('epoch_stop', stage, reason, epoch=epoch, frames=frames, role=serial, sent_rx=sent_rx,
                                   sent_rx_reason='frame not published' if sent_rx is None else None,
                                   role_rx=None, role_rx_reason='no role sample on stop', **info)


class _GenerationProfile(ManualProfile):
    def __init__(self, path, config_dir, hand_routes):
        super().__init__(path)
        self.config_dir = Path(config_dir)
        self.hand_routes = hand_routes

    def read(self, entry):
        from settings import require_generation
        config = super().read(entry)
        require_generation(config, self.hand_routes)
        return config


class _PreviewProfile(_GenerationProfile):

    @staticmethod
    def check(entry):
        ManualProfile.check(entry)
        if os.name == 'posix':
            require(stat.S_IMODE(entry.st_mode) == 0o600, 'Expected private PC Streaming preview file')


class _WorkingProfile:
    def __init__(self, durable, preview):
        self.durable, self.preview = durable, preview
        self.source = None

    def selected(self):
        try:
            self.preview.path.lstat()
        except FileNotFoundError:
            return self.durable
        return self.preview  # Present but invalid is an error, not a fallback.

    def load(self):
        source = self.selected()
        config = source.load()
        self.source = source
        return config

    def changed(self):
        source = self.selected()
        return source is not self.source or source.changed()


def working_profile(config_dir, preview_path=None):
    from profile_library import pc_profile_path
    from settings import config_location
    root, hand_routes = config_location(config_dir)
    durable = _GenerationProfile(pc_profile_path(root), root, hand_routes)
    if preview_path is None:
        return durable
    return _WorkingProfile(durable, _PreviewProfile(preview_path, root, hand_routes))


def _run_working_pair(profile, status, enabled, runtime, journal):
    from pc_stream_pair import run_pair
    source = profile.source

    def read_config():
        if profile.selected() is source:
            try:
                config = source.load()
            except (OSError, RuntimeError, ValueError):
                if profile.selected() is source:
                    raise
            else:
                if profile.selected() is source:
                    return config
        # Release the lease on a preview/durable switch even if the layouts match.
        return None

    return run_pair(read_config, status, enabled, runtime, journal)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(stock_check=False)
    args=parser.parse_args()
    require(sys.platform.startswith('linux'), 'Frame Linux required')
    runtime=Path(os.environ['XDG_RUNTIME_DIR']); ui=runtime/'fgs-pc-ui'; marker=ui/'selected'
    s=ui.lstat(); require(stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o700,
                          'expected private panel directory')
    owner=marker.read_text(encoding='ascii'); stop=False
    def halt(*_):
        nonlocal stop
        stop=True
    def enabled():
        try: return not stop and marker.read_text(encoding='ascii')==owner
        except OSError: return False
    signal.signal(signal.SIGTERM,halt); signal.signal(signal.SIGINT,halt)
    status=Status(ui/'status.json',owner)
    journal=Journal()
    journal.write('lifecycle','on',owner=owner,stock_only=args.stock_check)
    profile=working_profile(Path.home()/'Documents/FrameGyroSteer', ui/'preview.json')
    from pc_stream_pair import RESELECT, use_pair
    while enabled():
        stage = 'profile'
        try:
            saved = profile.load()
            if not args.stock_check and not use_pair(saved):
                status.write('Waiting','Enable an axis')
                time.sleep(.25)
                continue
            if not args.stock_check:
                journal.write('lifecycle','pair_selected')
                result = _run_working_pair(profile,status,enabled,runtime,journal)
                if result != RESELECT:
                    journal.write('lifecycle','pair_stopped',result=result)
                    return result
                continue
            stage = 'open source'
            with open_source(saved=source_profile(saved)) as src:
                stage = 'open mailbox'
                with mailbox(runtime) as box:
                    stage = 'epoch'
                    result=run_epoch(src,box,status,enabled,args.stock_check,journal=journal,
                                     profile_changed=profile.changed)
                    stage = 'close mailbox'
                if args.stock_check and result is not None:
                    stage = 'stock restoration'
                    for _ in range(40):
                        if role(src)==result:
                            journal.write('lifecycle','stock_check_pass',
                                          reason='PASS: stable stock-only role and physical restoration')
                            return 0
                        time.sleep(.05)
                    raise RoleFault('physical role not restored within 2 seconds')
        except RoleFault as error:
            if stage != 'epoch': journal.failed('fault',stage,str(error))
            status.write('Fault',str(error))
            return 1
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            reason = str(error) or type(error).__name__
            if stage != 'epoch': journal.failed('waiting',stage,reason,input_missing_reason=reason)
            status.write('Waiting',reason)
            if args.stock_check: return 1
        if enabled(): time.sleep(.25)
    status.write('OFF')
    journal.write('lifecycle','off',reason='producer stopped' if stop else 'PC Streaming selection withdrawn')
    return 0


if __name__=='__main__':
    sys.exit(main())
