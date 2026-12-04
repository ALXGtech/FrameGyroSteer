from contextlib import closing, contextmanager, ExitStack, suppress
import ctypes as C
import json
import math
import multiprocessing
import os
from pathlib import Path
import secrets
import stat
import struct
import sys
import threading
import time
import urllib.request

from core import number, quaternion
from frame_physical_source_probe import PathRead, Paths, read_components
from multi import migrate
from probe import valid_rotation
from settings import unique_object
from stream_hand_frame import PATHS, StreamHand, packet_values


PERMIT = struct.Struct('<4sIQQ')
HAND = struct.Struct('<4sIQQ40ffI3d4d3d3d')
MS = 1_000_000
TRIAL = 20_000 * MS
ACQUIRE = 3_000 * MS
LEASE_MS = 120  # receiver's strict upper bound
SAMPLE_MS = 80
FOLDER = 'fgs-stream-hand'
TILT_PATHS = ('/input/grip/value', '/input/grip/click', '/input/bumper/click')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class TrackingOriginChanged(RuntimeError):
    pass


class TrackingLost(RuntimeError):
    pass


class InventoryStale(TrackingLost):
    pass


class PinnedOrigin:
    def __init__(self, transform, identify):
        self.transform = transform
        self.expected = transform()
        self.origin = identify()
        require(self.origin and self.expected == transform(), 'Tracking origin changed during initialization')

    def __call__(self):
        if self.expected != self.transform():
            raise TrackingOriginChanged('Tracking origin changed')
        return self.origin


class MetadataSnapshot:
    def __init__(self, stamp, devices):
        self.stamp, self.devices = stamp, devices

    def read(self, now):
        if not 0 <= now-self.stamp < 750:
            raise InventoryStale('Controller inventory is stale')
        return self.devices


@contextmanager
def refreshed_devices(read):
    def ms(): return time.monotonic_ns()//MS
    snapshot = MetadataSnapshot(ms(),read())
    stop = threading.Event()

    def pump():
        nonlocal snapshot
        while not stop.wait(.25):
            try:
                snapshot = MetadataSnapshot(ms(),read())
            except (OSError, RuntimeError, ValueError, KeyError):
                # The last successful snapshot expires. Never refresh its timestamp on failure.
                continue

    thread = threading.Thread(target=pump,name='pc-stream-inventory',daemon=True)
    thread.start()
    try:
        yield lambda: snapshot.read(ms())
    finally:
        stop.set()
        thread.join(.25)


def standing_transform(system):
    t = system.getRawZeroPoseToStandingAbsoluteTrackingPose().m
    return tuple(round(float(t[i][j]),5) for i in range(3) for j in range(4))


def physical(devices, pinned, side='right'):
    live = [d for d in devices if d.get('is_connected') is True]
    cv = [d for d in live if d.get('controller_type') == 'frame_controller'
          and d.get('device_path', '').startswith('/devices/cv/')]
    sided = [d for d in cv if d.get('side') == side]
    matches = sided if pinned is None else [d for d in cv if d.get('serial_number') == pinned[0]]
    require(len(matches) == 1 and len(sided) <= 1, f'Ambiguous or absent physical {side}')
    d = matches[0]
    serial, root = d['serial_number'], int(str(d['container']), 0)
    key = serial, root, d['device_path']
    require(isinstance(serial, str) and serial and 0 < root < 2**64 and pinned in (None, key),
            'Physical serial, path or container changed')
    for other in live:
        if other is not d:
            require(other.get('serial_number') != serial and other.get('device_path') != key[2]
                    and int(str(other.get('container', 0)), 0) != root, 'Aliased physical device')
    return key


def checked_pose(p, vr, label='device'):
    if not (p is not None and p.bDeviceIsConnected and p.bPoseIsValid
            and p.eTrackingResult == vr.TrackingResult_Running_OK):
        raise TrackingLost(f'Lost tracking: {label}')
    m = p.mDeviceToAbsoluteTracking.m
    r = [float(row[i]) for row in m for i in range(3)]
    xyz = [float(row[3]) for row in m]
    require(valid_rotation(r) and all(map(math.isfinite, xyz)), f'Invalid tracked transform: {label}')
    return r, xyz


class Source:
    def __init__(self, vr, system, apps, overlay, devices, components, origin, poses, saved, *, manual=False):
        self.vr, self.system, self.apps, self.overlay = vr, system, apps, overlay
        self.devices, self.components, self.origin, self.poses = devices, components, origin, poses
        self.manual = manual
        self.identity = self.left_identity = None
        self.left_controls = None
        config = migrate(saved)  # deep copy, including F55 curve and calibration
        if not manual:
            config['sticks']['Right'].update(source='right', activation='grip', grip_mode='hold')
        for axis, profile in config['axes'].items():
            profile['enabled'] = axis == 'Right_X' and (not manual or profile['enabled'])
        self.hand = StreamHand(config)
        self.route = config['sticks']['Right']
        self.tilt_enabled = config['axes']['Right_X']['enabled']

    def tracked_index(self, serial, side):
        vr, system = self.vr, self.system
        indices = [i for i in range(vr.k_unMaxTrackedDeviceCount) if system.isTrackedDeviceConnected(i)
                   and system.getTrackedDeviceClass(i) == vr.TrackedDeviceClass_Controller
                   and system.getStringTrackedDeviceProperty(i, vr.Prop_SerialNumber_String) == serial]
        require(len(indices) == 1 and system.getStringTrackedDeviceProperty(indices[0], vr.Prop_ControllerType_String)
                == 'frame_controller', f'Lost unique physical {side} tracked index')
        return indices[0]

    def stream_pid(self):
        link = self.apps.getApplicationProcessId('vrlink.client')
        require(type(link) is int and 0 < link < 2**32, 'Waiting for connected vrlink.client (no valid PID)')
        return link

    def diagnostic_pid(self):
        link = self.stream_pid()
        require(link == self.apps.getCurrentSceneProcessId() and not self.overlay.isDashboardVisible(),
                'Stream scene or dashboard changed')
        return link

    def guard(self):
        link = self.stream_pid() if self.manual else self.diagnostic_pid()
        origin = self.origin()
        require(origin, 'Missing tracking origin')
        devices = self.devices()
        dev = physical(devices, self.identity[0] if self.identity else None)
        identity = dev, self.tracked_index(dev[0], 'right'), origin, link
        require(self.identity in (None, identity), 'Physical right, tracking origin or vrlink.client identity changed')
        if self.tilt_enabled and self.route['source'] == 'left':
            left = physical(devices, self.left_identity[0] if self.left_identity else None, 'left')
            left_identity = left, self.tracked_index(left[0], 'left')
            require(left[0] != dev[0] and self.left_identity in (None, left_identity), 'Physical left identity changed')
            self.left_identity = left_identity
        self.identity = identity
        return identity

    def frame(self, session, stamp):
        (serial, root, _), index, origin, link = self.guard()
        vr, poses = self.vr, self.poses
        self.system.getDeviceToAbsoluteTrackingPose(vr.TrackingUniverseStanding, 0., poses)
        rotation, _ = checked_pose(poses[index], vr, 'physical right standing pose')
        heading = None
        if not self.manual or (self.tilt_enabled and self.route['neutral_mode'] == 'grip'):
            hmd, _ = checked_pose(poses[vr.k_unTrackedDeviceIndex_Hmd], vr, 'HMD standing pose')
            length = math.hypot(hmd[0], hmd[6])
            require(length > .1, 'Undefined HMD standing heading')
            heading = [hmd[0]/length, 0., hmd[6]/length]
        standing = dict(valid=True, rotation=rotation, origin=origin, serial=serial, right=heading)
        left_sample = left_controls = None
        if self.left_identity is not None:
            (left_serial, left_root, _), left_index = self.left_identity
            left_rotation, _ = checked_pose(poses[left_index], vr, 'physical left standing pose')
            values = self.components(left_root, TILT_PATHS)
            require(len(values) == len(TILT_PATHS), 'Incomplete physical left component batch')
            grip, click, bumper = (v.get(k) for v, k in zip(values, ('scalar', 'boolean', 'boolean')))
            require(number(grip, 0, 1) and type(click) is bool and type(bumper) is bool,
                    'Invalid physical left Grip/click/bumper sample')
            left_controls = grip, click, bumper
            left_sample = dict(valid=True, rotation=left_rotation, origin=origin, serial=left_serial,
                               right=heading, grip=grip, click=click, bumper=bumper)
        values = self.components(root, PATHS)
        require(len(values) == len(PATHS), 'Incomplete physical right component batch')
        controls = {k: v.get('boolean' if i < 23 else 'scalar') for i, (k, v) in enumerate(zip(PATHS, values))}
        self.system.getDeviceToAbsoluteTrackingPose(vr.TrackingUniverseRawAndUncalibrated, 0., poses)
        raw = poses[index]
        r, xyz = checked_pose(raw, vr, 'physical right raw pose')
        velocities = (*raw.vVelocity.v, *raw.vAngularVelocity.v)
        require(all(map(math.isfinite, velocities)), 'Invalid raw velocity')
        preview = self.hand.frame(controls, standing, stamp, (link, 1), left_sample=left_sample)
        require(preview is not None, 'Invalid physical right controls or sample stamp')
        stock, tilt = packet_values(preview)
        q = quaternion(r)
        norm = math.hypot(*q)
        self.guard()
        self.left_controls = left_controls
        return HAND.pack(b'FGH1', 1, session, stamp, *stock, tilt or 0., int(tilt is not None),
                         *xyz, *(v/norm for v in q), *velocities)


def permit_stamp(data, session, now_ms, previous):
    require(len(data) == PERMIT.size, 'Invalid permit size')
    magic, version, epoch, stamp = PERMIT.unpack(data)
    require((magic, version, epoch) == (b'FGP1', 1, session) and 0 < stamp and session//MS <= stamp
            and 0 <= now_ms-stamp < LEASE_MS, 'Wrong session or expired permit')
    require(previous is None or 0 <= stamp-previous < LEASE_MS, 'Permit rollback or gap')
    return stamp


@contextmanager
def directory(path, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def private_dir(fd):
    s = os.fstat(fd)
    require(s.st_uid == os.geteuid() and stat.S_IMODE(s.st_mode) == 0o700, 'Expected owner-only 0700 directory')


@contextmanager
def runtime_dir(path):
    p = Path(path)
    require(p.anchor == '/' and '..' not in p.parts and len(p.parts) > 1, 'Invalid XDG_RUNTIME_DIR')
    with ExitStack() as stack:
        fd = stack.enter_context(directory('/'))
        for name in p.parts[1:]:
            fd = stack.enter_context(directory(name, fd))
        private_dir(fd)
        yield fd


def signature(s):
    return s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size, s.st_nlink, s.st_mode, s.st_uid


class ManualProfile:
    """Read the UI's atomic saves, keeping one immutable revision per source epoch."""
    limit = 64*1024

    def __init__(self, path):
        self.path = Path(path)
        self.config_dir = None
        if self.path.parent.name == 'layouts-v2':
            from profile_library import pc_profile_path
            root = self.path.parent.parent
            if self.path == pc_profile_path(root):
                self.config_dir = root
        self.revision = self.config = None

    def _revision(self, entry):
        def optional(path):
            try:
                return signature(path.stat())
            except FileNotFoundError:
                return None
        if self.config_dir is None:
            return signature(entry), None
        from profile_library import pc_calibration_path
        path = pc_calibration_path(self.config_dir)
        dedicated = optional(path)
        inputs = (dedicated,) if dedicated is not None else (
            None, optional(path.parent/'migration.json'), optional(self.config_dir/'current.json'))
        return signature(entry), inputs

    def changed(self):
        return self._revision(self.path.lstat()) != self.revision

    @staticmethod
    def check(st):
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= ManualProfile.limit
                and (os.name != 'posix' or st.st_uid == os.geteuid() and not st.st_mode & 0o022),
                'Unsafe PC Streaming profile file')

    def read(self, entry):
        self.check(entry)
        flags = (os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY) if os.name == 'posix' else os.O_BINARY
        fd = os.open(self.path, os.O_RDONLY | flags)
        try:
            opened = os.fstat(fd)
            self.check(opened)
            revision = signature(entry)
            opened_revision = signature(opened)
            # On Windows, lstat and fstat can disagree on ctime after a rename.
            def comparable(value):
                return value if os.name == 'posix' else value[:2] + value[3:]
            require(comparable(opened_revision) == comparable(revision), 'PC Streaming profile replaced before read')
            with os.fdopen(fd, 'rb', closefd=False) as f:
                data = f.read(self.limit+1)
            require(len(data) == opened.st_size and signature(os.fstat(fd)) == opened_revision
                    and signature(self.path.lstat()) == revision, 'PC Streaming profile changed during read')
        finally:
            os.close(fd)
        try:
            saved = json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)
            require(isinstance(saved, dict), 'Expected PC Streaming profile JSON object')
            if self.config_dir is not None:
                from profile_library import compose_pc_calibration, load_pc_calibration, read_pc_record
                row = read_pc_record(saved)
                return compose_pc_calibration(row['config'], load_pc_calibration(self.config_dir))
            return migrate(saved)
        except (KeyError, TypeError, AttributeError, OverflowError, RecursionError) as error:
            raise ValueError('Invalid PC Streaming profile') from error

    def load(self):
        entry = self.path.lstat()
        revision = self._revision(entry)
        if self.revision != revision:
            config = self.read(entry)
            require(self._revision(self.path.lstat()) == revision, 'PC Streaming inputs changed during read')
            self.config = config
            self.revision = revision
        return self.config


class Mailbox:
    def __init__(self, fd, path):
        self.fd, self.path = fd, path
        self.permit_fd = self.hand_fd = None
        self.permit_snapshot = self.hand_snapshot = None

    def entry(self, name):
        return os.stat(name, dir_fd=self.fd, follow_symlinks=False)

    def check_path(self):
        with runtime_dir(self.path) as root, directory(FOLDER, root) as current:
            private_dir(current)
            require(os.path.samestat(os.fstat(current), os.fstat(self.fd)), 'Trial directory replaced')

    def read_permit(self):
        fd = os.open('permit', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=self.fd)
        try:
            s = os.fstat(fd)
            require(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode) in (0o400, 0o600)
                    and s.st_uid == os.geteuid() and s.st_nlink == 1 and s.st_size == PERMIT.size,
                    'Unsafe permit file')
            data = os.read(fd, PERMIT.size + 1)
            snapshot = signature(s), data
            require(len(data) == PERMIT.size and signature(self.entry('permit')) == signature(s), 'Permit read race')
            if self.permit_fd is not None:
                if os.path.samestat(s, os.fstat(self.permit_fd)):
                    require(snapshot == self.permit_snapshot, 'Permit edited in place')
                os.close(self.permit_fd)
            self.permit_fd, fd = fd, None  # pin observed inode against reuse
            self.permit_snapshot = snapshot
            return data
        finally:
            if fd is not None:
                os.close(fd)

    def check_hand(self):
        try:
            s = self.entry('hand')
        except FileNotFoundError:
            require(self.hand_fd is None, 'Published hand removed')
        else:
            require(self.hand_fd is not None and signature(s) == self.hand_snapshot, 'Unexpected or edited hand')

    def publish(self, data, authorize):
        self.check_path()
        tmp = '.hand-' + secrets.token_hex(12)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=self.fd)
        try:
            os.fchmod(fd, 0o600)
            require(len(data) == HAND.size and os.write(fd, data) == HAND.size, 'Incomplete hand write')
            self.check_hand()
            s = os.fstat(fd)
            require(s.st_nlink == 1 and s.st_size == HAND.size and stat.S_IMODE(s.st_mode) == 0o600
                    and signature(s) == signature(self.entry(tmp)), 'Temporary hand changed')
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

    def close(self):
        try:
            if self.hand_fd is not None:
                with suppress(FileNotFoundError):
                    if os.path.samestat(os.fstat(self.hand_fd), self.entry('hand')):
                        os.unlink('hand', dir_fd=self.fd)
        finally:
            for fd in (self.hand_fd, self.permit_fd):
                if fd is not None:
                    os.close(fd)


@contextmanager
def mailbox(path):
    import fcntl
    with runtime_dir(path) as root:
        with suppress(FileExistsError):
            os.mkdir(FOLDER, 0o700, dir_fd=root)
        with directory(FOLDER, root) as fd:
            private_dir(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with closing(Mailbox(fd, path)) as box:
                box.check_hand()
                yield box


@contextmanager
def open_source(profile=None, *, saved=None, live_origin=False):
    home = Path.home()
    manual = profile is not None or saved is not None
    if saved is None:
        saved = (ManualProfile(profile).load() if manual else
                 json.loads((home/'Documents/FrameGyroSteer/current.json').read_text()))
    import openvr as vr
    from frame_voice.vrws import HEADERS, ORIGIN
    from runtime import TrackingSpace, origin_id

    request = urllib.request.Request(ORIGIN+'/input/getstate.json', headers=HEADERS)
    def devices():
        with urllib.request.urlopen(request, timeout=SAMPLE_MS/1000) as response:
            data = response.read(2**20 + 1)
        require(len(data) <= 2**20, 'Excessive device snapshot')
        return json.loads(data)['devices']

    require(C.sizeof(PathRead) == 40, 'Unexpected IVRPaths ABI')
    system = vr.init(vr.VRApplication_Background)
    try:
        paths = C.cast(vr.getGenericInterface('FnTable:IVRPaths_002'), C.POINTER(Paths)).contents
        poses = (vr.TrackedDevicePose_t * vr.k_unMaxTrackedDeviceCount)()
        with ExitStack() as stack:
            origin = lambda: origin_id(system)
            if manual:
                devices = stack.enter_context(refreshed_devices(devices))
                if not live_origin:
                    origin = PinnedOrigin(lambda: standing_transform(system),origin)
            src = Source(vr, system, vr.VRApplications(), None if manual else vr.VROverlay(), devices,
                         lambda root, names: read_components(paths, root, names), origin, poses,
                         saved, manual=manual)
            if live_origin:
                src.tracking_space = TrackingSpace(system)
            yield src
    finally:
        vr.shutdown()
