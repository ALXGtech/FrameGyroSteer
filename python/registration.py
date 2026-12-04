"""Owned, reversible OpenXR implicit layer registration."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
import time
import uuid


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _snapshot(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError('Refusing non-regular file: ' + str(path))
    data = path.read_bytes()
    after = path.lstat()
    identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
    if identity(info) != identity(after):
        raise RuntimeError('File changed while reading: ' + str(path))
    return (identity(info), data)


def _read(path):
    value = _snapshot(path)
    return None if value is None else value[1]


def _sync_dir(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _atomic_write(path, data, expected=None, on_replace=None, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(expected[0][-1]) if expected is not None else 0o644
    fd, name = tempfile.mkstemp(prefix='.fgs-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        if _snapshot(path) != expected:
            raise RuntimeError('File changed before write: ' + str(path))
        os.replace(name, path)
        if on_replace is not None:
            on_replace(_snapshot(path))
        _sync_dir(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _remove(path, expected):
    if _snapshot(path) != expected:
        raise RuntimeError('File changed before removal: ' + str(path))
    if expected is not None:
        path.unlink()
        _sync_dir(path.parent)


def _json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode('utf-8')


@contextmanager
def _transaction_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class Registration:
    def __init__(self, home=Path.home(), data_home=None, lepton=None):
        self.home = Path(home).absolute()
        self.base = self.home / '.local/share/FrameGyroSteer'
        self.native = self.base / 'native'
        self.state = self.base / 'app-state/runtime-registration.json'
        self.lock = self.base / 'app-state/runtime-registration.lock'
        self.data_home = Path(data_home) if data_home is not None else Path(
            os.environ.get('XDG_DATA_HOME') or self.home / '.local/share')
        self.lepton = Path(lepton) if lepton is not None else self.home / (
            '.local/share/Steam/steamapps/common/Lepton/images/rootfs_overlay')
        self.host_source = self.native / 'host/libfgs_openxr_host.so'
        self.android_source = self.native / 'android/libfgs_openxr.so'
        self.host_manifest = self.data_home / 'openxr/1/api_layers/implicit.d/fgs.json'
        self.android_manifest = self.lepton / 'vendor/etc/openxr/1/api_layers/implicit.d/fgs.json'

    def _sources(self):
        if not self.lepton.is_dir():
            raise RuntimeError('Lepton rootfs_overlay missing: ' + str(self.lepton))
        sources = {p: _snapshot(p) for p in (self.host_source, self.android_source)}
        if any(value is None for value in sources.values()):
            raise RuntimeError('OpenXR layer source missing')
        return sources

    def _expected(self, sources):
        host_data = sources[self.host_source][1]
        android_data = sources[self.android_source][1]
        host = self.native / 'host/versions' / (_hash(host_data) + '.so')
        android_name = _hash(android_data) + '.so'
        android = self.lepton / 'data/fgs' / android_name

        def manifest(library):
            return _json({'file_format_version': '1.0.0', 'api_layer': {
                'name': 'XR_APILAYER_FGS_steer', 'library_path': library,
                'api_version': '1.0', 'implementation_version': '1',
                'description': 'FrameGyroSteer left controller X',
                'disable_environment': 'DISABLE_FGS_INPUT_LAYER'}})
        return {host: host_data, android: android_data,
                self.host_manifest: manifest(str(host)),
                self.android_manifest: manifest('/data/fgs/' + android_name)}

    def expected(self):
        return self._expected(self._sources())

    def _ownership(self):
        raw = _read(self.state)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
            if value['version'] != 2 or set(value['sources']) != {
                    str(self.host_source), str(self.android_source)}:
                raise ValueError('unexpected sources')
            hashes = value['hashes']
            if not isinstance(hashes, dict) or len(hashes) != 4:
                raise ValueError('unexpected targets')
            if not all(isinstance(h, str) and len(h) == 64 and
                       all(c in '0123456789abcdef' for c in h)
                       for h in list(hashes.values()) + list(value['sources'].values())):
                raise ValueError('invalid hashes')
            host_hash = value['sources'][str(self.host_source)]
            android_hash = value['sources'][str(self.android_source)]
            paths = {str(self.host_manifest), str(self.android_manifest),
                     str(self.native / 'host/versions' / (host_hash + '.so'))}
            android_paths = [self.lepton / directory / (android_hash + '.so')
                             for directory in ('data/fgs', 'vendor/lib64/fgs')]
            if not any(set(hashes) == paths | {str(path)} for path in android_paths):
                raise ValueError('unexpected registration paths')
            return value
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError('Invalid registration state') from exc

    def _validate_sources(self, sources, owned):
        if {str(p): _hash(v[1]) for p, v in sources.items()} != owned['sources']:
            raise RuntimeError('OpenXR layer source changed; explicit install required')

    def _verify_sources_unchanged(self, sources):
        for path, snap in sources.items():
            if _snapshot(path) != snap:
                raise RuntimeError('OpenXR layer source changed: ' + str(path))

    def check(self):
        state_before = _snapshot(self.state)
        owned = self._ownership()
        if owned is None:
            raise RuntimeError('OpenXR automatic routing setup required')
        sources = self._sources()
        self._validate_sources(sources, owned)
        expected = self._expected(sources)
        if {str(p): _hash(v) for p, v in expected.items()} != owned['hashes']:
            raise RuntimeError('Invalid registration ownership hashes')
        for path, data in expected.items():
            if _read(path) != data:
                raise RuntimeError('Modified registration: ' + str(path))
        self._verify_sources_unchanged(sources)
        if _snapshot(self.state) != state_before:
            raise RuntimeError('Registration state changed during check')
        return 'OpenXR automatic routing ready'

    def install(self):
        with _transaction_lock(self.lock):
            return self._install(False)

    def ensure(self):
        with _transaction_lock(self.lock):
            self._install(True)
        return 'OpenXR automatic routing ready'

    def _install(self, repair):
        sources = self._sources()
        expected = self._expected(sources)
        owned = self._ownership()
        if repair:
            if owned is None:
                raise RuntimeError('OpenXR automatic routing setup required')
            self._validate_sources(sources, owned)
            if owned['hashes'] != {str(p): _hash(v) for p, v in expected.items()}:
                raise RuntimeError('Invalid registration ownership hashes')
        before = {p: _snapshot(p) for p in expected}
        state_before = _snapshot(self.state)
        for path, current in before.items():
            if current is not None and current[1] != expected[path] and (
                    owned is None or _hash(current[1]) != owned['hashes'].get(str(path))):
                raise RuntimeError('Modified registration: ' + str(path))
        if all(before[p] is not None and before[p][1] == data for p, data in expected.items()) and repair:
            self._verify_sources_unchanged(sources)
            return None
        backup = self.base / ('runtime-registration-' + str(time.time_ns()))
        backup.mkdir(parents=True)
        entries = {}
        for index, (path, snap) in enumerate(list(before.items()) + [(self.state, state_before)]):
            entry = {'present': snap is not None}
            if snap is not None:
                entry.update(backup=str(index), sha256=_hash(snap[1]), mode=stat.S_IMODE(snap[0][-1]))
                _atomic_write(backup / str(index), snap[1])
            entries[str(path)] = entry
        state_data = _json({'version': 2, 'transaction': uuid.uuid4().hex,
                            'sources': {str(p): _hash(v[1]) for p, v in sources.items()},
                            'hashes': {str(p): _hash(v) for p, v in expected.items()}})
        receipt = {'version': 2, 'backup': str(backup), 'entries': entries,
                   'installed': {str(p): _hash(v) for p, v in expected.items()},
                   'written': [str(p) for p, data in expected.items()
                               if before[p] is None or before[p][1] != data] + [str(self.state)],
                   'state_hash': _hash(state_data)}
        _atomic_write(backup / 'receipt.json', _json(receipt))
        changed = {}
        try:
            for path, data in expected.items():
                self._verify_sources_unchanged(sources)
                if before[path] is None or before[path][1] != data:
                    _atomic_write(path, data, before[path],
                                  lambda snap, target=path: changed.__setitem__(target, snap))
            self._verify_sources_unchanged(sources)
            if state_before is None or state_before[1] != state_data:
                _atomic_write(self.state, state_data, state_before,
                              lambda snap: changed.__setitem__(self.state, snap))
        except BaseException:
            self._restore(backup, entries, changed)
            raise
        return receipt

    def _restore(self, backup, entries, changed):
        failures = []
        for path, written in reversed(list(changed.items())):
            if failures and path.suffix == '.so':
                continue
            try:
                if _snapshot(path) != written:
                    raise RuntimeError('File changed before restore: ' + str(path))
                entry = entries[str(path)]
                if entry['present']:
                    data = (backup / entry['backup']).read_bytes()
                    if _hash(data) != entry['sha256']:
                        raise RuntimeError('Backup hash mismatch: ' + str(path))
                    _atomic_write(path, data, written, None, entry['mode'])
                else:
                    _remove(path, written)
            except (OSError, RuntimeError) as exc:
                failures.append(str(exc))
        if failures:
            raise RuntimeError('Incomplete restore: ' + '; '.join(failures))

    def rollback(self, backup_path):
        with _transaction_lock(self.lock):
            self._rollback(backup_path)

    def _rollback(self, backup_path):
        backup = Path(backup_path)
        if backup.parent != self.base or not backup.name.startswith('runtime-registration-') or backup.is_symlink():
            raise RuntimeError('Invalid registration backup')
        receipt = json.loads((backup / 'receipt.json').read_bytes())
        owned = self._ownership()
        if owned is None or receipt.get('version') != 2 or receipt.get('backup') != str(backup):
            raise RuntimeError('Invalid registration receipt')
        if receipt['installed'] != owned['hashes'] or set(receipt['entries']) != set(owned['hashes']) | {str(self.state)}:
            raise RuntimeError('Invalid registration receipt paths')
        written = receipt['written']
        if (not isinstance(written, list) or len(set(written)) != len(written)
                or str(self.state) not in written or not set(written) <= set(receipt['entries'])):
            raise RuntimeError('Invalid registration receipt writes')
        changed = {}
        for name, digest in list(receipt['installed'].items()) + [(str(self.state), receipt['state_hash'])]:
            path = Path(name)
            snap = _snapshot(path)
            if snap is None or _hash(snap[1]) != digest:
                raise RuntimeError('Modified registration: ' + str(path))
            if name in written:
                changed[path] = snap
        for entry in receipt['entries'].values():
            if entry['present']:
                name = entry['backup']
                if not name.isdigit() or _hash((backup / name).read_bytes()) != entry['sha256']:
                    raise RuntimeError('Invalid registration backup')
        self._restore(backup, receipt['entries'], changed)


class Guard:
    def __init__(self, registration=None):
        self.registration = registration or Registration()
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.message = 'OpenXR automatic routing setup not checked'
        self.thread = threading.Thread(target=self.run, name='runtime-registration', daemon=True)

    def check(self):
        try:
            self.registration.ensure()
            message = ''
        except (OSError, ValueError, RuntimeError) as error:
            message = 'OpenXR registration unavailable: '+str(error)
        with self.lock:
            self.message = message

    def error(self):
        with self.lock:
            return self.message

    def start(self):
        self.check()
        self.thread.start()

    def run(self):
        while not self.stopping.wait(5):
            self.check()

    def stop(self):
        self.stopping.set()
        if self.thread.ident is not None:
            self.thread.join(1)
