"""Native sources and the sole game-axis writer. Import is hardware-free."""
import copy
from typing import NamedTuple
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import threading
import time
import urllib.request

import axis_probe as axis
from core import Calibration, Grip, angle_degrees, axis_config, number, response, validate
from grip_steer import steer_packet
from probe import valid_rotation, web_update
from output import Publisher, read_native_feedback
from steam_state import GameMonitor


class CalibrationTarget(NamedTuple):
    side: str
    serial: str
    origin: str
    version: int
    revision: int
    epoch: int


def fresh_hand_frame(data, now):
    stamp = data.get('sample_time')
    return type(stamp) in (int, float) and 0 <= now-stamp < .25


def calibration_target(data, side, now):
    identity = data.get('calibration_identity', {}).get(side, {})
    present = data.get('dashboard_status', {}).get('present', {}).get(side)
    if (not fresh_hand_frame(data, now) or present is not True
            or identity.get('valid') is not True or not identity.get('serial') or not identity.get('origin')):
        raise ValueError('Checking '+side+' controller tracking')
    return CalibrationTarget(side, identity['serial'], identity['origin'], data['version'],
                             data['profile_revision'], data['epoch'])


def merge_components(state, update):
    for key, value in update.items():
        if key == '/input/grip/value' and not number(value, 0, 1):
            raise ValueError('Invalid Grip value')
        if key in ('/input/grip/click', '/input/bumper/click') and type(value) is not bool:
            raise ValueError('Invalid raw button value')
        if key in ('/input/thumbstick/x', '/input/thumbstick/y') and not number(value, -1, 1):
            raise ValueError('Invalid stick value')
    state.update(update)


def boot_id():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


def save_lease(path, info, axes=None, ranges=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='ascii') as f:
        record = dict(boot=boot_id(), sysfs=info['sysfs'], identity=info['identity'], name=info['name'])
        if axes is not None:
            record['axes'] = axes
        if ranges is not None:
            record['ranges'] = ranges
        json.dump(record, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def cleanup_lease(path):
    path = Path(path)
    if not path.exists():
        return
    record = json.loads(path.read_text())
    if record['boot'] != boot_id() or not Path(record['sysfs']).exists():
        path.unlink()
        return
    fd, info = axis.open_target(True)
    try:
        if (info['sysfs'] != record['sysfs'] or list(info['identity']) != record['identity']
                or info['name'] != record['name']):
            raise RuntimeError('Cleanup refused: leased device identity changed')
        if 'axes' in record:
            from multi_runtime import CODES, TRIGGERS, read, write
            if (not isinstance(record['axes'], list) or not record['axes'] or
                    len(set(record['axes'])) != len(record['axes']) or any(type(c) is not int or c not in CODES for c in record['axes'])):
                raise ValueError('Invalid multi-axis output lease')
            ranges = record.get('ranges')
            if ranges is not None and (not isinstance(ranges, dict) or set(ranges) != {str(c) for c in record['axes']}):
                raise ValueError('Invalid leased ranges')
            target = {}
            for code in record['axes']:
                bounds = ranges[str(code)] if ranges is not None else [-32767,32767,0]
                if (not isinstance(bounds,list) or len(bounds)!=3 or any(type(n) is not int for n in bounds) or
                        (not 0 <= bounds[0] == bounds[2] < bounds[1] if code in TRIGGERS else bounds != [-32767,32767,0])):
                    raise ValueError('Invalid leased axis range')
                if read(fd, code)[1:3] != tuple(bounds[:2]):
                    raise ValueError('Cleanup axis range changed')
                target[code] = bounds[2]
            write(fd, target)
            if any(read(fd,c)[0] != value for c,value in target.items()):
                raise RuntimeError('Multi-axis neutral cleanup failed')
        else:
            if os.write(fd, steer_packet(0)) != 48:
                raise OSError('Short cleanup write')
            if axis.read_axis(fd)[0] != 0:
                raise RuntimeError('Neutral cleanup readback failed')
        path.unlink()
    finally:
        os.close(fd)


class Pad:
    def __init__(self, lease, game_check=None):
        self.lease = Path(lease)
        self.fd = None
        self.owned = False
        self.last = None
        self.writes = 0
        self.game_check = game_check
        self.status = 'Waiting for active Steam game (no menu output)'
        self.lock = threading.RLock()
        self.serial = 0
        self.revocations = 0
        self.fault = ''
        self.heartbeat = time.monotonic()
        self.next_target_check = 0.
        self.watchdog_stop = threading.Event()
        self.watchdog = threading.Thread(target=self.watch, name='gamepad-watchdog', daemon=True)

    def start_watchdog(self):
        self.watchdog.start()

    def stop_watchdog(self):
        self.watchdog_stop.set()
        if self.watchdog.ident is not None:
            self.watchdog.join(1)

    def watch(self):
        while True:
            time.sleep(.05)
            with self.lock:
                if self.watchdog_stop.is_set() and not self.owned:
                    return
                try:
                    if self.owned and (self.watchdog_stop.is_set() or time.monotonic()-self.heartbeat >= .5 or
                                       self.game_check is None or not self.game_check()):
                        self.revocations += 1
                        self.release()
                except Exception as error:
                    self.fault = 'Watchdog release failed: '+str(error)
                    self.status = 'Watchdog release failed: '+str(error)

    def update(self, active, value):
        if active and self.fault:
            raise RuntimeError(self.fault)
        if not active:
            self.release()
            return
        permit = self.game_check() if self.game_check is not None else ()
        if not permit:
            self.release()
            self.status = 'Waiting for active Steam game (no menu output)'
            return
        with self.lock:
            self.heartbeat = time.monotonic()
            serial, acquire = self.serial, self.fd is None
        if acquire:
            if time.monotonic() < self.next_target_check:
                return
            if self.lease.exists():
                raise RuntimeError('Unresolved output lease; restart for recovery')
            try:
                fd, info = axis.open_target(True)
            except axis.GamepadUnavailableError as error:
                self.next_target_check = time.monotonic()+.5
                self.status = str(error)
                return
            try:
                if axis.read_axis(fd)[0] != 0:
                    raise ValueError('Center the physical steering stick')
                save_lease(self.lease, info)
            except BaseException:
                os.close(fd)
                raise
            with self.lock:
                if serial != self.serial or self.game_check() != permit or time.monotonic()-self.heartbeat >= .5:
                    os.close(fd)
                    self.lease.unlink(missing_ok=True)
                    return
                self.fd, self.owned = fd, True
        with self.lock:
            if self.fd is None or self.game_check is None or self.game_check() != permit or time.monotonic()-self.heartbeat >= .5:
                self.release()
                return
            if value != self.last or axis.read_axis(self.fd)[0] != value:
                if self.game_check() != permit or time.monotonic()-self.heartbeat >= .5:
                    self.release()
                    return
                if os.write(self.fd, steer_packet(value)) != 48:
                    raise OSError('Short gamepad write')
                self.writes += 1
                self.last = value
            self.status = 'Output ready: Left Stick X'

    def release(self):
        with self.lock:
            self.serial += 1
            self._release()

    def _release(self):
        try:
            if self.owned and self.fd is not None:
                if os.write(self.fd, steer_packet(0)) != 48:
                    raise OSError('Short neutral write')
                self.writes += 1
                if axis.read_axis(self.fd)[0] != 0:
                    raise RuntimeError('Neutral readback failed')
                self.lease.unlink(missing_ok=True)
        except Exception as error:
            self.fault = 'Gamepad neutralization failed: '+str(error)
            raise
        if self.fd is not None:
            os.close(self.fd)
        self.fd, self.owned, self.last = None, False, None


class Outputs:
    def __init__(self, lease, game_check=None):
        self.legacy = Pad(lease, game_check)
        self.native = Publisher(Path.home()/'Documents/FrameGyroSteer/output.bin')
        self.mode = 'gamepad'
        self.status = self.legacy.status

    @property
    def writes(self):
        return self.legacy.writes + self.native.writes

    def release(self):
        (self.native if self.mode == 'frame_controller' else self.legacy).release()
        if self.mode == 'gamepad' and self.legacy.fault:
            raise RuntimeError(self.legacy.fault)
        if self.mode == 'gamepad' and self.legacy.lease.exists():
            raise RuntimeError('Unresolved Gamepad output lease; restart for recovery')

    def update(self, active, value, mode):
        if mode != self.mode:
            self.release()
            self.mode = mode
        if mode == 'frame_controller':
            self.native.update(active, value, mode)
            self.status = self.native.status
        else:
            self.legacy.update(active, int(round(value*32767)))
            self.status = self.legacy.status

    def update_axes(self, mask, values, mode):
        if mode != self.mode:
            self.release()
            self.mode = mode
        if mode == 'frame_controller':
            self.native.update_axes(mask, values, mode)
            self.status = self.native.status
        else:
            self.legacy.update_axes(mask, values)
            self.status = self.legacy.status


class Controller:
    def __init__(self):
        self.grip = Grip()
        self.reference = None
        self.last_time = None
        self.last_angle = None
        self.filtered = None
        self.signature = None

    def clear(self):
        self.grip.clear()
        self.reference = self.filtered = self.last_angle = None

    def update(self, hand, sample, now, enabled):
        signature = (hand['grip_mode'], hand['neutral_mode'], hand['enabled'],
                     sample.get('serial'), sample.get('origin'))
        dt = now-self.last_time if self.last_time is not None else 0.
        self.last_time = now
        if signature != self.signature or dt <= 0 or dt > .1:
            self.clear()
            self.signature = signature
        valid = bool(sample.get('valid'))
        reason = ('Enable the utility' if not enabled else 'Enable this hand' if not hand['enabled'] else
                  'Bring controller into view' if not valid else
                  'Squeeze and hold Grip (no click)' if hand['grip_mode'] == 'hold' else 'Squeeze Grip once (no click)')
        good = valid and enabled and hand['enabled']
        saved = hand['calibration']
        if good and hand['neutral_mode'] == 'calibrated':
            if not saved or saved['serial'] != sample.get('serial') or saved['origin'] != sample.get('origin'):
                good, reason = False, 'Calibrate this hand'
        active, new = self.grip.update(sample.get('grip'), sample.get('click'), good, hand['grip_mode'])
        if good and sample.get('grip') is None:
            reason = 'Waiting for Grip input'
        angle = raw = output = None
        if active:
            if new:
                self.reference = copy.deepcopy(saved if hand['neutral_mode'] == 'calibrated' else sample)
                self.filtered = self.last_angle = None
            try:
                raw = angle_degrees(sample['rotation'], self.reference['rotation'], self.reference['right'])
                if self.last_angle is not None:
                    raw += round((self.last_angle-raw)/360)*360
                self.last_angle = raw
                if self.filtered is None or hand['smoothing_ms'] == 0:
                    self.filtered = raw
                else:
                    self.filtered += -math.expm1(-dt/(hand['smoothing_ms']/1000))*(raw-self.filtered)
                angle = self.filtered
                output = response(hand, angle)
                reason = 'Grip held, live tilt' if hand['grip_mode'] == 'hold' else 'Toggle ON, live tilt'
            except ValueError as error:
                self.clear()
                active, reason = False, str(error)
        else:
            self.filtered = self.last_angle = None
        return dict(valid=valid, active=active, reason=reason, angle=angle, raw_angle=raw,
                    output=output, stick=sample.get('stick'))


class RawReader:
    def __init__(self):
        self.lock = threading.Lock()
        self.enabled = threading.Event()
        self.stop_event = threading.Event()
        self.devices, self.fields = [], {}
        self.checked = 0.
        self.error = 'Input reader idle'
        self.thread = threading.Thread(target=self.run, name='raw-input', daemon=True)
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return copy.deepcopy((self.devices, self.fields, self.checked, self.error))

    @staticmethod
    def inventory(devices):
        if not isinstance(devices, list):
            raise ValueError('Missing physical controller inventory')
        return [d for d in devices if d.get('controller_type') == 'frame_controller'
                and (d.get('device_path') or '').startswith('/devices/cv/')]

    @staticmethod
    def presence(devices, side, checked, now):
        if not checked or not 0 <= now-checked < 1.5:
            return None
        candidates = [d for d in devices if d.get('is_connected') is not False and
                      (d.get('side') == side or d.get('side') not in ('left', 'right'))]
        if not candidates:
            return False
        if len(candidates) == 1 and candidates[0].get('side') == side and candidates[0].get('is_connected') is True:
            return True
        return None

    @staticmethod
    def physical_devices(devices):
        # Streaming mirrors advertise the same type and hand as physical controllers.
        return [d for d in devices if d.get('controller_type') == 'frame_controller'
                and d.get('side') in ('left', 'right') and d.get('root_path')
                and d.get('is_connected') is True
                and (d.get('device_path') or '').startswith('/devices/cv/')]

    def run(self):
        from frame_voice.vrws import HEADERS, ORIGIN, VrSocket
        while not self.stop_event.is_set():
            if not self.enabled.wait(.2):
                continue
            ws = None
            try:
                def devices():
                    req = urllib.request.Request(ORIGIN+'/input/getstate.json', headers=HEADERS)
                    with urllib.request.urlopen(req, timeout=.3) as r:
                        state = json.load(r)
                    return self.inventory(state.get('devices'))
                found = devices()
                ws = VrSocket(timeout=.3)
                ws.sock.settimeout(.03)
                ws.open('framegyrosteer_' + str(os.getpid()))
                roots = {d['root_path'] for d in self.physical_devices(found)}
                for root in roots:
                    ws.subscribe(root)
                with self.lock:
                    self.devices, self.fields = found, {}
                    self.checked, self.error = time.monotonic(), ''
                next_check = 0.
                while self.enabled.is_set() and not self.stop_event.is_set():
                    for message in ws.messages(timeout=.02):
                        update = web_update(message, roots)
                        if update:
                            with self.lock:
                                merge_components(self.fields.setdefault(update['device'], {}), update['components'])
                    now = time.monotonic()
                    if now >= next_check:
                        current = devices()
                        identity = lambda ds: sorted(tuple(str(d.get(k)) for k in (
                            'serial_number', 'root_path', 'side', 'device_path', 'is_connected', 'container')) for d in ds)
                        if identity(current) != identity(found):
                            break
                        with self.lock:
                            self.checked = time.monotonic()
                        next_check = now + 1
                    if len(ws.buf) + len(ws.parts) > 1024*1024:
                        raise ValueError('Raw-input message limit exceeded')
            except Exception as error:
                with self.lock:
                    self.error = str(error)
            finally:
                with self.lock:
                    self.checked = 0.
                    self.fields = {}
                if ws:
                    ws.close()
            self.stop_event.wait(.5)


def tracking_runtime():
    processes = []
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            if (p/'comm').read_text().strip() == 'vrserver':
                processes.append((p.name, (p/'stat').read_text().split()[21]))
        except (OSError, IndexError):
            continue
    if len(processes) != 1:
        raise RuntimeError('Cannot identify tracking runtime')
    return boot_id(), processes


class TrackingSpace:
    def __init__(self, system):
        self.system = system
        self.runtime = tracking_runtime()
        self.key = hashlib.sha256(repr(self.runtime).encode()).hexdigest()
        self.values = self.origin = None
        self.next_check = time.monotonic()+1.

    def read(self):
        now = time.monotonic()
        if now>=self.next_check:
            if self.runtime!=tracking_runtime():
                raise RuntimeError('Tracking runtime changed')
            self.next_check = now+1.
        m = self.system.getRawZeroPoseToStandingAbsoluteTrackingPose().m
        if not all(math.isfinite(float(m[i][j])) for i in range(3) for j in range(4)):
            raise ValueError('Invalid standing transform')
        values = [round(float(m[i][j]),5) for i in range(3) for j in range(4)]
        if values!=self.values:
            self.origin = hashlib.sha256(repr((*self.runtime,values)).encode()).hexdigest()
            self.values = values
        rotation = tuple(float(m[i][j]) for i in range(3) for j in range(3))
        if not valid_rotation(rotation):
            raise ValueError('Invalid standing transform')
        return self.origin, (self.key,rotation)


def origin_id(system):
    return TrackingSpace(system).read()[0]


class Worker:
    def __init__(self, vr, config, store, lease, output_allowed=True, registration_error=None,
                 profiles=None, layout_writer=None):
        self.vr, self.config, self.store = vr, copy.deepcopy(config), store
        self.layout_writer = layout_writer
        self.layout_preview = None
        self.preview_revision = None
        self.layout_write = self.layout_rejection = None
        self.layout_shared_selected = False
        self.force_on = False
        self.force_previous_mode = None
        if layout_writer is not None:
            from profile_library import PC_KEY
            layout_writer.read(PC_KEY)
        self.profiles = profiles if profiles is not None else layout_writer
        self.profile = None
        self.profile_context = None
        self.hand_binding = None
        self.profile_revision = 0
        self.profile_label = 'Waiting for Steam'
        self.profile_view = self.profile_edit = ()
        self.wants_on = False
        profile_reader = None
        if self.profiles is not None:
            from game_profiles import SteamIdentity, prepare
            lookup = SteamIdentity()
            profile_reader = lambda rows: prepare(rows, lookup, self.profiles)
        self.games = GameMonitor(profile_reader=profile_reader)
        self.pad = Outputs(lease, self.games.permit)
        self.registration_error = registration_error
        self.output_allowed = output_allowed
        self.pc_selected = False
        self.pc_path = None
        self.pc_previous = None
        self.local_selection = None
        self.pc_layout_ready = False
        self.cloning = False
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.stop_event = threading.Event()
        self.on = False
        self.version = 0
        self.epoch = 0
        self.reset_pending = False
        self.data = {}
        self.fault = ''
        self.controllers = {s: Controller() for s in ('left', 'right')}
        self.multi = None
        if layout_writer is not None or config['schema_version'] in (2, 3, 4, 5):
            from multi import Engine
            from multi_runtime import MultiPad
            self.multi = Engine()
            self.pad.legacy = MultiPad(lease, self.games.permit)
            if layout_writer is not None:
                from settings import require_generation
                require_generation(self.config, layout_writer.library.hand_routes)
                self.config = axis_config(self.config)
        self.calibration = None
        self.notice = None
        self.heartbeat = time.monotonic()
        self.intervals = []
        self.game_continuity = None
        self.pad_revocations = 0
        self.thread = threading.Thread(target=self.run, name='steering', daemon=True)

    def start(self):
        self.pad.legacy.start_watchdog()
        self.thread.start()

    def target(self, mode):
        return self.games.target() if mode == 'gamepad' else self.vr.VRApplications().getCurrentSceneProcessId()

    def profile_observation(self, token=None):
        if self.force_on:
            from game_profiles import DEFAULT
            return ('non-steam-force',), DEFAULT, None, ''
        (identity, data, problem), continuity = self.games.profile_token() if token is None else token
        context = (identity.key, identity.appid, continuity) if identity and not problem else None
        return context, identity, data, problem

    def profile_current(self, revision=None):
        return (self.profiles is None or self.profile is not None and
                (revision is None or revision==self.profile_revision) and
                self.profile_context==self.profile_observation()[0])

    def _layout_bound_key(self):
        if self.pc_selected:
            from profile_library import PC_KEY
            return PC_KEY if self.pc_layout_ready else None
        if self.profile is not None and self.layout_writer is not None and (not self.profile.appid or self.layout_shared_selected):
            from profile_library import PC_KEY
            return PC_KEY
        return self.profile.key if self.profile and self.profile.appid else None

    def _layout_destination(self):
        """Worker lock held. Check current monitor permit, not the rendered snapshot."""
        if self.layout_writer is None:
            return None, 'Layout library unavailable'
        key = self._layout_bound_key()
        if self.pc_selected:
            return (key, '') if key else (None, 'PC Streaming layout is not ready')
        context, _, _, problem = self.profile_observation()
        if context != self.profile_context or not key:
            return None, problem or ('Waiting for game profile' if context != self.profile_context else self.profile_label)
        if not self.profile.appid or self.layout_shared_selected:
            _, error = self.layout_writer.cached(key)
            if error:
                return None, error
        return key, ''

    def _layout_selections(self, config, view, edit):
        from game_profiles import selection, view_selection
        view_fn = selection if self.layout_writer.library.view_groups else view_selection
        return view_fn(config, view), selection(config, edit)

    def _layout_record(self, key):
        from profile_library import PC_KEY, PC_LABEL, VERSION
        base, error = self.layout_writer.cached(key)
        if error:
            raise RuntimeError(error)
        config = copy.deepcopy(self.config)
        for hand in config['hands'].values():
            hand['calibration'] = None
        mode = 'pc' if key == PC_KEY else config['output_mode']
        if self.force_on and key == PC_KEY and base is not None:
            config['output_mode'] = base['config']['output_mode']
        if self.layout_preview and key == self.layout_preview['key']:
            base = self.layout_preview
        if base is None:
            base = dict(version=VERSION, key=key, label=PC_LABEL if key == PC_KEY else self.profile.label,
                        last_used=0, source=None, edited=False)
        view, edit = self._layout_selections(config, self.profile_view, self.profile_edit)
        return dict(base, config=config, mode=mode, view=view, edit=edit)

    def _load_layout(self, row, pc_calibration=None):
        from profile_library import compose_calibration, compose_pc_calibration
        if pc_calibration is not None:
            self.config = compose_pc_calibration(row['config'], pc_calibration)
        else:
            self.config = compose_calibration(row['config'], self.config if self.pc_selected else self.store.config)
        self.profile_view, self.profile_edit = self._layout_selections(self.config, row['view'], row['edit'])

    def _record_layout_use(self):
        key, _ = self._layout_destination()
        if key is not None and not self.layout_preview and not self.cloning and not self.layout_shared_selected and self.profile and self.profile.appid:
            self.layout_writer.submit(dict(self._layout_record(key), last_used=time.time()))

    def library_open(self, destination, revision, source_key, *, expected=None):
        """Select a row in memory; only a later tuning change saves a preview."""
        from profile_library import PC_KEY, cloned_record, record_revision
        self.assert_library_destination(destination, revision)
        with self.lock:
            game = self.profile.key if self.profile and self.profile.appid and not self.pc_selected else None
        writer = self.layout_writer
        writer.flush(destination, wait=True)
        if source_key != destination:
            writer.flush(source_key, wait=True)
        source = writer.library.read_record(source_key)
        if source is None:
            raise ValueError('Source layout is missing')
        if expected is not None and expected != source:
            raise ValueError('Source layout changed; reopen the library')
        with self.lock:
            self._assert_library_destination(destination, revision)
            mode = self.config['output_mode']
            active = self.on
            self.pad.release()
            self.on = active if self.pc_selected else False
            self.wants_on = False
            self.calibration = None
            self.layout_preview = None
            self.preview_revision = None
            if source_key in (PC_KEY, game):
                self.layout_shared_selected = source_key == PC_KEY
            if source_key not in (PC_KEY, game):
                self.layout_preview = cloned_record(self._layout_record(destination), source, time.time(),
                                                    view_groups=writer.library.view_groups)
                self.preview_revision = record_revision(source)
            self._load_layout(self.layout_preview or source)
            self.config['output_mode'] = mode if source_key != game else self.config['output_mode']
            self.epoch += 1
            self.profile_revision += 1
            self.version += 1
            self.reset_pending = True
            self.data = {}

    def pc_preview_record(self):
        with self.lock:
            if self.pc_selected and self.layout_preview:
                from profile_library import PC_KEY
                return self._layout_record(PC_KEY)
            return None

    def library_delete_layout(self, destination, revision, key):
        return self._library_delete(destination, revision, key, template=False)

    def library_delete_template(self, destination, revision, key):
        return self._library_delete(destination, revision, key, template=True)

    def _library_delete(self, destination, revision, key, *, template):
        """After a committed delete, replace an affected selection without writing Last used."""
        from profile_library import PC_KEY

        writer = self.layout_writer
        with self.lock:
            self._assert_library_destination(destination, revision)
            if self.cloning:
                raise RuntimeError('A layout operation is in progress')
            preview_key = self.layout_preview and self.layout_preview['source']['key']
            affected = preview_key == key or destination == key
            fallback_key = (destination if writer.library.hand_routes and key == preview_key else PC_KEY)
            if affected:
                fallback, error = writer.cached(fallback_key)
                if fallback is None and not error and fallback_key != PC_KEY:
                    from game_profiles import new_profile
                    fallback = new_profile(hand_routes=writer.library.hand_routes)
                if error or fallback is None:
                    raise RuntimeError(error or 'Saved destination is unavailable')
            # Hold profile synchronization and edits through writer flush/delete,
            # which must run without the worker lock.
            self.cloning = True

        def guard():
            with self.lock:
                self._assert_library_destination(destination, revision)

        try:
            if template:
                guard()
                writer.library.delete_template(key)
            else:
                writer.delete_layout(key, guard)
            if affected:
                with self.lock:
                    mode = self.config['output_mode']
                    self.layout_preview = None
                    self.layout_shared_selected = fallback_key == PC_KEY
                    self._load_layout(fallback)
                    self.config['output_mode'] = mode
                    self.on = self.wants_on = False
                    self.calibration = None
                    self.epoch += 1
                    self.profile_revision += 1
                    self.version += 1
                    self.reset_pending = True
                    self.data = {}
                    try:
                        self.pad.release()
                    except (OSError, RuntimeError) as error:
                        self.fault = 'Output release failed: '+str(error)
            return affected
        finally:
            with self.lock:
                self.cloning = False

    def library_destination(self):
        with self.lock:
            key, reason = self._layout_destination()
            return key, self.profile_revision, self._layout_record(key) if key else None, reason

    def _assert_library_destination(self, destination, revision):
        key, reason = self._layout_destination()
        if key is None or key != destination or revision != self.profile_revision:
            raise RuntimeError(reason or 'Layout destination changed')

    def assert_library_destination(self, destination, revision):
        with self.lock:
            self._assert_library_destination(destination, revision)
            return self._layout_record(destination)

    def library_clone(self, destination, revision, source_key):
        from profile_library import cloned_record
        self.assert_library_destination(destination, revision)
        writer = self.layout_writer
        source = writer.library.read_record(source_key)
        if source is None:
            raise ValueError('Source layout is missing')
        with self.lock:
            self._assert_library_destination(destination, revision)
            row = cloned_record(self._layout_record(destination), source, time.time(),
                                view_groups=writer.library.view_groups)
            self.cloning = True
            resume_preview = self.pc_selected and self.on
            self.on = self.wants_on = False
            self.epoch += 1
            self.reset_pending = True
            self.data = {}

        def guard():
            with self.lock:
                self._assert_library_destination(destination, revision)

        try:
            # Output is gated above; neutralize before any durable mutation.
            self.pad.release()
            saved = writer.commit_clone(row, guard)
            with self.lock:
                # Acceptance is the writer's guard, before disk I/O. After that,
                # a context change can suppress publication, not reject the commit.
                key, _ = self._layout_destination()
                if key == destination and self.profile_revision == revision:
                    self._load_layout(saved)
                    self.on = resume_preview
                    self.reset_pending = True
                    self.profile_revision += 1
                    self.version += 1
            return saved
        finally:
            with self.lock:
                if resume_preview and self.pc_selected and self.profile_revision == revision:
                    self.on = True  # A failed save leaves the former PC preview usable.
                self.cloning = False

    def sync_profile(self, scene_pid=None):
        with self.lock:
            if self.pc_selected or self.cloning or self.force_on:
                return False
            token, session = self.games.hand_observation()
            context, identity, data, problem = self.profile_observation(token)
            self.profile_label = problem or identity.label
            if (session and self.on and self.profile and self.profile.appid and self.vr is not None
                    and self.config['output_mode'] == 'frame_controller'):
                # During discovery loss and recovery, verify the live scene rather
                # than relying on the slower metadata poll. Output stays strict.
                if context != self.profile_context or scene_pid is None:
                    scene_pid = self.target('frame_controller')
                binding = (session, scene_pid, self.epoch, self.version)
                if scene_pid and context != self.profile_context and binding == self.hand_binding:
                    if context is not None:
                        self.profile_context = context
                    return False
                self.hand_binding = binding if scene_pid and context == self.profile_context else None
            else:
                self.hand_binding = None
            if context==self.profile_context:
                return False
            if self.layout_writer is not None:
                self.layout_writer.flush(self._layout_bound_key())
                if self.profile and self.profile.appid:
                    self.layout_preview = None
                    self.layout_shared_selected = False
            self.pad.release()
            self.on = False
            self.profile_context = context
            self.profile = identity if context else None
            self.profile_revision += 1
            self.epoch += 1
            self.version += 1
            self.reset_pending = True
            self.data = {}
            if context is None:
                return True
            if self.layout_writer is not None:
                if identity.appid:
                    self.layout_preview = None
                    self.layout_shared_selected = False
                    from game_profiles import new_profile
                    latest, _ = self.layout_writer.cached(identity.key)
                    self._load_layout(latest if latest is not None else new_profile(self.layout_writer.library.hand_routes))
                    if latest is None and self.local_selection and self.local_selection[0] == identity.key:
                        self.profile_view, self.profile_edit = self.local_selection[1:]
                else:
                    from multi import MOTION_AXES
                    from profile_library import PC_KEY
                    mode = self.config['output_mode']
                    latest, _ = self.layout_writer.cached(PC_KEY)
                    if self.layout_preview or latest is not None:
                        self._load_layout(self.layout_preview or latest)
                        self.config['output_mode'] = mode
                    else:
                        self.config = axis_config(self.store.config)
                        self.profile_view, enabled = self._layout_selections(self.config, MOTION_AXES, MOTION_AXES)
                        self.profile_edit = enabled[:1]
                self.local_selection = None
                self.on = self.wants_on and not self.cloning
                if self.on:
                    self._record_layout_use()
                return True
            if data is None:
                from game_profiles import selection, view_selection
                self.config = copy.deepcopy(self.store.config)
                enabled = selection(self.config,tuple(self.config['axes']))
                self.profile_view, self.profile_edit = view_selection(self.config,()),enabled[:1]
            else:
                self.config = copy.deepcopy(data['config'])
                self.profile_view, self.profile_edit = data['view'],data['edit']
                for side in ('left','right'):
                    self.config['hands'][side]['calibration'] = copy.deepcopy(self.store.config['hands'][side]['calibration'])
            self.on = self.wants_on
            return True

    def save_config(self, flush=False, *, layout_key=None, edited=False):
        if self.layout_writer is not None:
            if layout_key is not None:
                row = self._layout_record(layout_key)
                self.layout_writer.submit(dict(row, edited=row['edited'] or edited, last_used=time.time()))
            elif not self.pc_selected and self.profile and not self.profile.appid:
                self.store.update(self.config, flush=flush)
        elif self.pc_selected:
            if self.pc_path is not None:
                from settings import atomic_save
                atomic_save(self.pc_path,self.config)
        elif self.profile and self.profile.appid:
            self.profiles.update(self.profile.key,self.config,self.profile_view,self.profile_edit,flush)
        else:
            self.store.update(self.config,flush=flush)

    def select_axes(self, view, edit, revision):
        from game_profiles import selection, view_selection
        if self.layout_writer is not None:
            with self.lock:
                key, _ = self._layout_destination()
                if self.cloning or revision != self.profile_revision or (key is None and self.pc_selected):
                    return
                if key is None and not self.profile_current(revision):
                    return
                selected = self._layout_selections(self.config, view, edit)
                changed = selected != (self.profile_view, self.profile_edit)
                self.profile_view, self.profile_edit = selected
                if key is not None and changed and not self.layout_preview and self.layout_writer.cached(key)[0] is not None:
                    self.layout_writer.submit(self._layout_record(key))
            self.layout_writer.flush(key)
            return
        with self.lock:
            if self.pc_selected or not self.profile_current(revision):
                return
            self.profile_view = view_selection(self.config,view)
            self.profile_edit = selection(self.config,edit)
            if self.profile and self.profile.appid:
                self.save_config(flush=True)

    def configure(self, config, flush=False, profile_revision=None):
        try:
            return self._configure(config, flush, profile_revision)
        except (ValueError, RuntimeError, TypeError, KeyError, OSError) as error:
            with self.lock:
                if self.layout_writer is not None:
                    key, _ = self._layout_destination()
                    if not self.layout_writer.status(key).startswith('Not saved: '):
                        self.layout_rejection = dict(kind='rejected', key=key, revision=self.profile_revision,
                                                     version=self.version, text=str(error), at=time.monotonic())
            raise

    def _configure(self, config, flush, profile_revision):
        with self.lock:
            writer = self.layout_writer
            key = None
            if writer is not None:
                if self.cloning or (profile_revision is not None and profile_revision != self.profile_revision):
                    raise RuntimeError('Layout destination changed')
                key, reason = self._layout_destination()
                if key is None:
                    raise RuntimeError(reason or 'Waiting for game profile')
                from settings import require_generation
                require_generation(config, writer.library.hand_routes)
                config = axis_config(config)
            elif not self.pc_selected and not self.profile_current(profile_revision):
                raise RuntimeError('Waiting for game profile')
            config = validate(copy.deepcopy(config))
            if self.force_on and config['output_mode'] != 'frame_controller':
                raise ValueError('Exit Non-Steam Force On before switching output')
            for side in ('left', 'right'):
                config['hands'][side]['calibration'] = self.config['hands'][side]['calibration']
            mode_changed = config['output_mode'] != self.config['output_mode']
            if mode_changed:
                self.on = False
                self.wants_on = False
                if self.fault:
                    raise RuntimeError(self.fault)
                self.epoch += 1
                self.reset_pending = True
                try:
                    self.pad.release()
                except (OSError, RuntimeError) as error:
                    self.fault = 'Output release failed: '+str(error)
                    raise
                if writer is not None:
                    self.profile_revision += 1
                    self.data = {}
            changed = config != self.config
            if changed or writer is None:
                edited = changed and dict(config, output_mode=self.config['output_mode']) != self.config
                previous = self.config, self.profile_view, self.profile_edit
                self.config = config
                self.version += 1
                if key is not None:
                    self.profile_view, self.profile_edit = self._layout_selections(config, self.profile_view,
                                                                                   self.profile_edit)
                if edited or (not self.layout_preview and key != self._shared_layout_key()):
                    try:
                        self.save_config(flush, layout_key=key, edited=edited)
                    except (ValueError, RuntimeError, TypeError, KeyError, OSError):
                        self.config, self.profile_view, self.profile_edit = previous
                        raise
                    if key is not None:
                        self.layout_write = dict(key=key, revision=self.profile_revision, version=self.version,
                                                 at=time.monotonic())
                        self.layout_rejection = None
                if edited:
                    self.layout_preview = None
            version = self.version
        if writer is not None and (flush or mode_changed):
            writer.flush(key, wait=True)
        return version

    @staticmethod
    def _shared_layout_key():
        from profile_library import PC_KEY
        return PC_KEY

    def select_local_output(self, enabled):
        if not enabled and self.force_on:
            self.select_force_output(False)
        with self.lock:
            writer = self.layout_writer
            switching = self.pc_selected == enabled
            if writer is not None and switching:
                writer.flush(self._layout_bound_key())
            self.pad.release()
            if enabled and self.pc_previous is not None:
                self.config = self.pc_previous
                self.pc_previous = self.pc_path = None
                self.version += 1
            if writer is not None and switching:
                if enabled:
                    self.profile_view, self.profile_edit = self.local_selection[1:]
                    from profile_library import compose_calibration
                    self.config = compose_calibration(self.config, self.store.config)
                    # An empty Steam observation can have the same continuity
                    # token on both sides of PC mode. Reload the shared row.
                    self.profile_context = self.profile = None
                    self.games.enabled.set()
                else:
                    self.pc_previous = self.config
                    self.local_selection = self._layout_bound_key(), self.profile_view, self.profile_edit
                    if self.profile and self.profile.appid and not self.layout_shared_selected and self.profile_current():
                        from profile_library import PC_KEY, cloned_record
                        self.layout_preview = cloned_record(self._layout_record(PC_KEY),
                            self._layout_record(self.profile.key), time.time(), view_groups=writer.library.view_groups)
                        self.preview_revision = None
                        self.layout_shared_selected = True
                    self.profile_view = self.profile_edit = []
                    self.games.pause()  # Reject in-flight monitor queries across a PC/local round trip.
                self.pc_layout_ready = False
                self.profile_revision += 1
            self.pc_selected = not enabled
            self.epoch += 1
            self.on = self.wants_on = False
            self.reset_pending = True
            self.data = {}

    def select_force_output(self, enabled):
        from game_profiles import DEFAULT
        from profile_library import PC_KEY

        writer = self.layout_writer
        with self.lock:
            if self.force_on == enabled:
                return
            if self.pc_selected or writer is None or not writer.library.hand_routes or self.cloning:
                raise RuntimeError('Non-Steam Force On is unavailable')
            if enabled and self.fault:
                raise RuntimeError(self.fault)
            key = self._layout_bound_key()
            resume = enabled and (self.on or self.wants_on)
            self.on = self.wants_on = False
            self.epoch += 1
            self.version += 1
            self.profile_revision += 1
            self.calibration = self.hand_binding = self.notice = None
            self.reset_pending = True
            self.data = {}
            self.pad.release()
            self.cloning = True
        try:
            writer.flush(key, wait=True)
            if enabled and key != PC_KEY:
                writer.flush(PC_KEY, wait=True)
            row, error = writer.cached(PC_KEY)
            if enabled and (error or row is None):
                raise RuntimeError(error or 'Last used layout is missing')
            with self.lock:
                self.layout_preview = self.preview_revision = self.local_selection = None
                self.layout_shared_selected = False
                self.force_on = enabled
                if enabled:
                    self.force_previous_mode = self.config['output_mode']
                    self._load_layout(row)
                    self.config['output_mode'] = 'frame_controller'
                    self.profile = DEFAULT
                    self.profile_context = ('non-steam-force',)
                    self.profile_label = 'Last used'
                    self.on = self.wants_on = resume
                else:
                    self.config['output_mode'] = self.force_previous_mode
                    self.force_previous_mode = None
                    self.profile = self.profile_context = None
                    self.profile_label = 'Waiting for Steam'
                self.version += 1
        finally:
            with self.lock:
                self.cloning = False

    def configure_pc_preview(self, config, path, record=None):
        writer = self.layout_writer
        if writer is not None:
            from profile_library import PC_KEY, read_pc_record
            if record is not None:
                writer.seed(read_pc_record(record))
            else:
                writer.read(PC_KEY)
            pc_calibration = writer.read_pc_calibration()
        with self.lock:
            if not self.pc_selected:
                raise RuntimeError('Select PC Streaming before starting preview')
            if writer is not None:
                latest, error = writer.cached(PC_KEY)
                if error or latest is None:
                    raise RuntimeError(error or 'PC Streaming layout is missing')
                self._load_layout(self.layout_preview or latest, pc_calibration)
                if not self.pc_layout_ready:
                    self.profile_revision += 1
                self.pc_layout_ready = True
            else:
                new_config = validate(copy.deepcopy(config))
                if self.pc_previous is None:
                    self.pc_previous = self.config
                self.config = new_config
            self.pc_path = path
            self.on = True
            self.epoch += 1
            self.reset_pending = True
            self.version += 1
            self.data = {}

    def emit_output(self, active, has_game, epoch=None, version=None):
        if self.output_allowed:
            with self.lock:
                if self.pc_selected or self.cloning:
                    return
                if epoch is not None and epoch != self.epoch:
                    return
                if version is not None and version != self.version:
                    return
                force = self.force_on and self.config['output_mode'] == 'frame_controller'
                if self.profiles is not None and not force and (not self.profile_current() or not self.profile.appid):
                    self.pad.release()
                    return
                if self.config['output_mode'] == 'frame_controller' and self.registration_error:
                    error = self.registration_error()
                    if error:
                        self.pad.release()
                        self.on = False
                        self.wants_on = False
                        for controller in self.controllers.values():
                            controller.clear()
                        self.pad.status = error
                        return
                allowed = (force or self.config['output_mode'] == 'frame_controller' and (self.profiles is None or bool(has_game)) or
                           bool(has_game) and has_game == self.games.target())
                if self.multi:
                    from multi import output_sample
                    mask, values = output_sample(active) if self.on and allowed else (0, [0.]*4)
                    self.pad.update_axes(mask, values, self.config['output_mode'])
                else:
                    self.pad.update(bool(active) and self.on and allowed,
                                    active[0]['output'] if active else 0., self.config['output_mode'])
        else:
            self.pad.status = 'Menu check: game output disabled'

    def command(self, name, value=None):
        with self.lock:
            if self.layout_writer is not None and not self.pc_selected and name == 'on' and not value:
                # The next tick can bind a new game before it drains the queue.
                self.wants_on = self.on = False
                self.epoch += 1  # An ON already in the queue cannot undo this OFF.
            self.queue.put((name, value, self.epoch))

    def calibration_notice(self, side, kind, text, now):
        # Caller holds the worker lock; repainting must not restart this timer.
        self.notice = dict(kind=kind, hand=side, text=side.title()+': '+text, message=text,
                           revision=self.profile_revision, epoch=self.epoch, at=now, ttl=3.)

    def apply_command(self, name, value, command_epoch, now):
        with self.lock:
            standalone_off = self.layout_writer is not None and not self.pc_selected and name == 'on' and not value
            if self.layout_writer is not None and not standalone_off and (self.cloning or command_epoch != self.epoch):
                return
            if self.pc_selected and name not in ('calibrate','cancel_calibration'):
                return
            if name=='on' and self.profiles is not None:
                self.wants_on = bool(value) and not bool(self.fault or self.pad.legacy.fault or self.data.get('error'))
                value = self.wants_on and self.profile_current()
                command_epoch = self.epoch
            if command_epoch != self.epoch:
                return
            if name == 'on':
                if not standalone_off and (self.fault or self.pad.legacy.fault or self.data.get('error')):
                    return
                first_use = bool(value) and not self.on
                self.on = bool(value)
                if self.config['schema_version'] == 5:
                    self.data = {}
                    self.notice = None
                for c in self.controllers.values():
                    c.clear()
                if self.multi:
                    self.multi.clear()
                self.pad.release()
                self.calibration = None
                if first_use and self.layout_writer is not None:
                    self._record_layout_use()
            elif name == 'calibrate':
                target = None
                if self.config['schema_version'] == 5:
                    target = value
                    value = target.side if isinstance(target, CalibrationTarget) else value
                    try:
                        if (not self.on or self.calibration or self.config['routes'][value]['neutral_mode'] != 'calibrated'
                                or target != calibration_target(self.data, value, now)
                                or (target.version, target.epoch, target.revision) != (self.version, self.epoch, self.profile_revision)):
                            raise ValueError('Calibration target changed')
                    except ValueError as error:
                        self.calibration_notice(value, 'rejected', str(error), now)
                        return
                elif not self.on:
                    return
                if self.multi:
                    from multi import Calibration2
                    self.calibration = (value, Calibration2(now))
                    if target:
                        self.calibration[1].identity = target.serial, target.origin
                    self.multi.clear()
                else:
                    self.calibration = (value, Calibration())
                self.notice = None
                self.controllers[value].clear()
                self.pad.release()
            elif name == 'cancel_calibration':
                self.calibration = None
                self.calibration_notice(value, 'rejected', 'Calibration cancelled', now)

    def snapshot(self):
        with self.lock:
            published = self.data.get('config', self.config) if self.multi else self.config
            version = self.data.get('version', self.version) if self.multi else self.version
            if self.profiles is not None:
                published, version = self.config, self.version
            data = self.data
            if self.config['schema_version'] == 5:
                published, version = self.config, self.version
                if (not self.on or not fresh_hand_frame(data, time.monotonic())
                        or data.get('version') != version or data.get('epoch') != self.epoch
                        or data.get('profile_revision') != self.profile_revision):
                    data = {}  # Never attach last frame's hands/readback to today's metadata.
            profile = (dict(profile_label=self.profile_label, profile_revision=self.profile_revision,
                            profile_view=self.profile_view, profile_edit=self.profile_edit,
                            profile_ready=self.profile is not None, profile_game=bool(self.profile and self.profile.appid),
                            profile_pending_on=self.wants_on and not self.on,
                            profile_error=self.profiles.status(self.profile.key) if self.profile else '')
                       if self.profiles is not None else {})
            if self.layout_writer is not None:
                from profile_library import LAST_USED_LABEL, PC_KEY
                key, _ = self._layout_destination()
                if key is None and self.config['schema_version'] == 5:
                    data = {}  # The Steam observation can change before sync_profile's next tick.
                row, _ = self.layout_writer.cached(key)
                row = self.layout_preview or row
                status_key = key
                if not self.pc_selected and status_key is None:
                    _, observed, _, _ = self.profile_observation()
                    status_key = observed.key if observed and observed.appid else None
                status = self.layout_writer.status(status_key)
                if self.pc_selected:
                    calibration_status = self.layout_writer.pc_calibration_status()
                    if calibration_status == 'Saving':
                        status = 'Saving PC calibration'
                    elif calibration_status.startswith('Not saved: '):
                        status = 'Not saved: PC calibration: ' + calibration_status[len('Not saved: '):]
                event = self.layout_write
                if event and (key, self.profile_revision) == (event['key'], event['revision']):
                    save_status = self.layout_writer.status(key)
                    kind = ('persist_failed' if save_status.startswith('Not saved: ') else
                            'persisted' if save_status == 'Saved' else 'applied_local')
                    event = dict(event, kind=kind)
                else:
                    event = None
                blocking = status if status.startswith('Not saved: ') else ''
                if blocking and event and event['kind'] == 'persist_failed':
                    blocking = 'Applied in session \u00b7 ' + blocking
                rejection = self.layout_rejection
                if rejection and (key, self.profile_revision) == (rejection['key'], rejection['revision']):
                    event = rejection
                profile.update(layout_key=key, active_key=key, layout_event=event, blocking_error=blocking,
                               layout_source=row['source'] if row else None,
                               source_revision=self.preview_revision if self.layout_preview else None,
                               layout_preview=self.layout_preview is not None,
                               auto_layout_key=self.profile.key if self.profile and self.profile.appid else None,
                               layout_edited=row['edited'] if row else False, layout_status=status,
                               profile_error=status if status.startswith('Not saved: ') else '')
                if self.pc_selected:
                    profile.update(profile_ready=self.pc_layout_ready, profile_game=False)
                if self.layout_preview is not None:
                    label = self.layout_preview['source']['label']
                    if self.layout_writer.library.hand_routes:
                        label = LAST_USED_LABEL if key == PC_KEY else row['label']
                    profile.update(profile_label=label,
                                   layout_status=status if blocking else 'Preview')
                elif key == PC_KEY:
                    profile.update(profile_label=LAST_USED_LABEL)
            if self.notice and (self.notice['revision'], self.notice['epoch']) == (self.profile_revision, self.epoch):
                profile['dashboard_notice'] = self.notice
            if data.get('output_problem') and not self.pc_selected and not profile.get('blocking_error'):
                profile['blocking_error'] = data['output_problem']
            return copy.deepcopy(dict(data, **profile, on=self.on, config=published, version=version, force_on=self.force_on,
                                      output_status=self.pad.status, writes=self.pad.writes,
                                      error=self.fault or self.pad.legacy.fault or self.data.get('error', '') or
                                      (self.registration_error() if self.registration_error and
                                       self.config['output_mode'] == 'frame_controller' else '')))

    def save_calibration(self, side, result, epoch, frame_version=None):
        with self.lock:
            if epoch != self.epoch or self.cloning:
                return None
            same_frame = frame_version is None or frame_version == self.version
            self.config['hands'][side]['calibration'] = copy.deepcopy(result)
            self.version += 1
            if self.pc_selected:
                if self.layout_writer is None:
                    self.save_config(flush=True)
                else:
                    hands = {key: hand['calibration'] for key, hand in self.config['hands'].items()}
                    self.layout_writer.submit_pc_calibration(hands)
            elif self.profiles is not None:
                global_config = copy.deepcopy(self.store.config)
                global_config['hands'][side]['calibration'] = result
                self.store.update(global_config, flush=True)
            else:
                self.store.update(self.config, flush=True)
            return self.version if same_frame else None

    def flush_library_calibration(self):
        """App-thread barrier before starting the producer; never wait under Worker.lock."""
        if self.layout_writer is not None:
            self.layout_writer.flush_pc_calibration()

    def update_frame_output(self, active, has_game, epoch, version):
        try:
            self.emit_output(active, has_game, epoch, version)
        except (OSError, ValueError, RuntimeError) as error:
            self.pad.release()
            self.pad.status = str(error) or type(error).__name__
            for controller in self.controllers.values():
                controller.clear()
            if self.multi:
                self.multi.clear()
            return self.pad.status
        if (not self.pc_selected and has_game and self.output_allowed and self.on
                and self.config['schema_version'] == 5):
            if not any(s['active'] for s in active.values()):
                # Releasing the grip is not a successful retry of a failed write.
                if (self.data.get('version'), self.data.get('epoch')) == (version, epoch):
                    return self.data.get('output_problem', '')
            elif self.config['output_mode'] == 'gamepad':
                if self.pad.legacy.trigger_blocked or not self.pad.legacy.owned:
                    return (self.pad.status if self.pad.status.startswith(('No Steam Input', 'Waiting', 'Gamepad: LT/RT'))
                            else 'Gamepad output unavailable')
        return ''

    def stop(self):
        self.stop_event.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise RuntimeError('Input worker did not stop; service cleanup required')

    def run(self):
        raw = RawReader()
        if self.profiles is not None:
            with self.lock:
                if self.layout_writer is None or not self.pc_selected:
                    self.games.enabled.set()
        self.games.start()
        system = self.vr.VRSystem()
        poses = (self.vr.TrackedDevicePose_t * self.vr.k_unMaxTrackedDeviceCount)()
        next_metadata = 0.
        next_feedback, native_fb = 0., None
        origin, has_game = '', False
        space = None
        physical_paths = None
        last_tick = time.monotonic()
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                self.heartbeat = now
                if self.profiles is not None and self.sync_profile(has_game):
                    origin, has_game, native_fb = '', False, None
                    next_metadata = next_feedback = 0.
                with self.lock:
                    config = copy.deepcopy(self.config)
                    frame_version = self.version
                    revision = self.profile_revision
                    epoch = self.epoch
                    pc_preview = self.pc_selected
                    if self.reset_pending:
                        for c in self.controllers.values():
                            c.clear()
                        if self.multi:
                            self.multi.clear()
                        self.calibration = None
                        self.reset_pending = False
                while not self.queue.empty():
                    name, value, command_epoch = self.queue.get_nowait()
                    self.apply_command(name, value, command_epoch, now)
                if not self.on:
                    raw.enabled.clear()
                    if self.profiles is None:
                        self.games.pause()
                    last_tick = now
                    self.stop_event.wait(.05)
                    continue
                raw.enabled.set()
                if self.profiles is None:
                    if config['output_mode'] == 'gamepad':
                        self.games.enabled.set()
                    else:
                        self.games.pause()
                if not pc_preview and config['output_mode'] == 'gamepad':
                    _, continuity = self.games.token()
                    if continuity != self.game_continuity or self.pad.legacy.revocations != self.pad_revocations:
                        for c in self.controllers.values():
                            c.clear()
                        self.pad.release()
                        if self.multi:
                            self.multi.clear()
                        self.game_continuity = continuity
                        self.pad_revocations = self.pad.legacy.revocations
                if now >= next_metadata:
                    next_game = False if pc_preview else self.target(config['output_mode'])
                    if self.multi:
                        if space is None or space.runtime != tracking_runtime():
                            space = TrackingSpace(system)
                            self.multi.clear()
                            self.pad.release()
                        next_origin = origin
                    else:
                        next_origin = origin_id(system)
                    if next_origin != origin or next_game != has_game:
                        for c in self.controllers.values():
                            c.clear()
                        self.pad.release()
                        if self.multi:
                            self.multi.clear()
                        native_fb = None
                    origin, has_game = next_origin, next_game
                    next_metadata = now+1
                self.intervals.append(now-last_tick)
                if len(self.intervals) > 3600:
                    del self.intervals[:1800]
                last_tick = now
                inventory, fields, checked, raw_error = raw.snapshot()
                devices = RawReader.physical_devices(inventory)
                basis = None
                if space:
                    try:
                        origin,basis = space.read()
                    except ValueError:
                        pass  # Withhold this sample, retain only the locked reference.
                system.getDeviceToAbsoluteTrackingPose(self.vr.TrackingUniverseStanding, 0., poses)
                coherent = not space
                if space and basis:
                    try:
                        _,after = space.read()
                        coherent = max(abs(a-b) for a,b in zip(basis[1],after[1])) <= .0001
                    except ValueError:
                        pass
                head = poses[self.vr.k_unTrackedDeviceIndex_Hmd]
                right = [float(head.mDeviceToAbsoluteTracking.m[0][0]), 0., float(head.mDeviceToAbsoluteTracking.m[2][0])]
                length = math.hypot(right[0], right[2])
                if length > .1:
                    right = [v/length for v in right]
                native = {}
                for i, pose in enumerate(poses):
                    if pose.bDeviceIsConnected and system.getTrackedDeviceClass(i) == self.vr.TrackedDeviceClass_Controller:
                        serial = system.getStringTrackedDeviceProperty(i, self.vr.Prop_SerialNumber_String)
                        native[serial] = pose
                hands, samples = {}, {}
                completed = None
                notice = None
                for side in ('left', 'right'):
                    found = [d for d in devices if d.get('side') == side]
                    dev = found[0] if len(found) == 1 else {}
                    serial = dev.get('serial_number')
                    pose = native.get(serial)
                    state = fields.get(dev.get('root_path'), {})
                    controls_valid = False
                    if self.multi:
                        state = {}
                        root = dev.get('container')
                        if root is not None and now-checked < 1.5:
                            try:
                                import ctypes as c
                                from frame_physical_source_probe import Paths, read_components
                                if physical_paths is None:
                                    physical_paths = c.cast(self.vr.getGenericInterface('FnTable:IVRPaths_002'),c.POINTER(Paths)).contents
                                names = ('/input/grip/value','/input/grip/click','/input/bumper/click',
                                         '/input/thumbstick/x','/input/thumbstick/y')
                                items = read_components(physical_paths,int(str(root),0),names)
                                state = {name: item.get('scalar',item.get('boolean')) for name,item in zip(names,items)}
                                controls_valid = len(items)==len(names)
                            except Exception as error:
                                raw_error = 'Physical preview: '+str(error)
                    rotation = [float(pose.mDeviceToAbsoluteTracking.m[i][j]) for i in range(3) for j in range(3)] if pose else []
                    good = bool(coherent and pose and pose.bPoseIsValid and head.bPoseIsValid and length > .1
                                and now-checked < 1.5 and valid_rotation(rotation))
                    present = RawReader.presence(inventory, side, checked, now)
                    sample = dict(valid=good, present=present, rotation=rotation, right=right, serial=serial, origin=origin,
                                    tracking_basis=basis, controls_valid=controls_valid,
                                   grip=state.get('/input/grip/value'), click=state.get('/input/grip/click'),
                                   bumper=state.get('/input/bumper/click'),
                                  stick=state.get('/input/thumbstick/x'), stick_x=state.get('/input/thumbstick/x'),
                                  stick_y=state.get('/input/thumbstick/y'))
                    samples[side] = sample
                    calibrating = self.calibration and self.calibration[0] == side
                    hands[side] = self.controllers[side].update(config['hands'][side], sample, now, not calibrating)
                    if calibrating:
                        if not good:
                            self.calibration = None
                            notice = (side, 'rejected', 'Calibration cancelled: tracking unavailable')
                        else:
                            try:
                                calibration = self.calibration[1]
                                result = (calibration.update(now,rotation,right,(serial,origin)) if self.multi
                                          else calibration.update(now,rotation,right))
                            except ValueError as error:
                                notice = (side, 'rejected', str(error))
                                self.calibration = None
                                result = None
                            if result:
                                result.update(serial=serial, origin=origin)
                                config['hands'][side]['calibration'] = result
                                completed = side, result
                                self.calibration = None
                                self.controllers[side].clear()
                                message = ('Calibration captured; release Grip' if pc_preview and self.layout_writer
                                           else 'Calibration saved; release Grip')
                                notice = (side, 'calibrated', message)
                if completed:
                    frame_version = self.save_calibration(*completed, epoch, frame_version)
                    if frame_version is None:
                        continue
                axis_states = self.multi.update(config, samples, now, self.calibration[0] if self.calibration else None) if self.multi else None
                active = axis_states if self.multi else [h for h in hands.values() if h['active']]
                if not pc_preview and config['output_mode'] == 'gamepad' and (self.games.token()[1] != self.game_continuity or
                                                            self.pad.legacy.revocations != self.pad_revocations):
                    for c in self.controllers.values():
                        c.clear()
                    if self.multi:
                        self.multi.clear()
                        for state in active.values():
                            state.update(active=False, output=0.)
                    else:
                        active = []
                output_problem = self.update_frame_output(active, has_game, epoch, frame_version)
                if not self.output_allowed:
                    self.pad.status = 'Menu check: game output disabled'
                elif not has_game and config['output_mode'] == 'gamepad':
                    self.pad.status = self.games.status()
                elif not active and self.pad.status.startswith(('Waiting', 'Output ready', 'Ready')):
                    self.pad.status = 'Ready on next Grip'
                if (self.multi and self.output_allowed and config['output_mode']=='frame_controller' and
                        now >= next_feedback):
                    next_feedback = now+.05
                    measured = read_native_feedback(self.pad.native.path.parent, has_game)
                    native_fb = (now,measured) if measured else None
                with self.lock:
                    if (self.layout_writer is not None or config['schema_version'] == 5) and (
                            epoch != self.epoch or frame_version != self.version or revision != self.profile_revision):
                        continue
                    if notice:
                        self.calibration_notice(*notice, now)
                    current_notice = self.notice if self.notice and self.notice['epoch'] == epoch and now < self.notice['at']+3 else None
                    self.data = dict(hands=hands, raw_error=raw_error,
                                     calibration_identity={side:{key:sample[key] for key in ('valid','serial','origin')}
                                                           for side,sample in samples.items()},
                                     calibrating=self.calibration[0] if self.calibration else None,
                                     calibration_progress=self.calibration[1].progress if self.calibration else 0,
                                     notice_hand=current_notice['hand'] if current_notice else None,
                                     notice=current_notice['message'] if current_notice else '')
                    if self.multi:
                        if config['schema_version'] == 5:
                            self.data.update(dashboard_status=self.multi.hand_snapshot() or {}, epoch=epoch,
                                             profile_revision=revision, output_problem=output_problem)
                        fb = ((getattr(self.pad.legacy,'feedback',None) if config['output_mode']=='gamepad' else native_fb)
                              if self.output_allowed else None)
                        self.data.update(axes=axis_states, config=config, version=frame_version,
                                         feedback_stamp=fb[0] if fb else 0., feedback=fb[1] if fb else {},
                                         sequence=int(now*1000), sample_time=now)
                self.stop_event.wait(max(0., 1/60-(time.monotonic()-now)))
        except Exception as error:
            self.on = False
            with self.lock:
                self.data['error'] = str(error)
            print('worker_error:', repr(error), flush=True)
        finally:
            raw.stop_event.set()
            raw.enabled.set()
            try:
                self.pad.release()
            except Exception as error:
                print('cleanup_error:', repr(error), flush=True)
            raw.thread.join(1)
            self.games.stop()
            self.pad.legacy.stop_watchdog()
