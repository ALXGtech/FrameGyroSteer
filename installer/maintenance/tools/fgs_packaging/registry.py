from contextlib import contextmanager

from dataclasses import dataclass

import json

import os

from pathlib import Path

import stat

import tempfile

from payload_install import digest, directory, regular_bytes

CONFIG = Path('.config/openvr/openvrpaths.vrpath')

DATA = Path('.local/share')

BASE = DATA / 'FrameGyroSteer'

DRIVER = BASE / 'fgsstream-v3-pair-binds'

LEPTON = DATA / 'Steam/steamapps/common/Lepton/images/rootfs_overlay'

MARKER = '.fgs-private-fixture-v1'

HOST = BASE / 'native/host/libfgs_openxr_host.so'

ANDROID = BASE / 'native/android/libfgs_openxr.so'

HOST_SHA = 'b977ae506695936099ae25e3f1381f8f49ed4d07dc128caeb3dd9595ff21ab9d'

ANDROID_SHA = 'e73abdca6a750c69bdcf5615a5fad299660f524eb2a4d96c85fa69b333906d0d'

H_LIB = HOST.parent / 'versions' / (HOST_SHA + '.so')

A_LIB = LEPTON / 'data/fgs' / (ANDROID_SHA + '.so')

LAYER = Path('openxr/1/api_layers/implicit.d/fgs.json')

STATE = BASE / 'app-state/runtime-registration.json'

XR_PATHS = (H_LIB, A_LIB, DATA / LAYER, LEPTON / 'vendor/etc' / LAYER, STATE)

def encode(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()

def xr_files(home, files):
    host, android = files[HOST][0], files[ANDROID][0]
    if (digest(host), digest(android)) != (HOST_SHA, ANDROID_SHA):
        raise ValueError('Unexpected fixture layer sources')

    def manifest(library):
        return encode({'file_format_version': '1.0.0', 'api_layer': {
            'name': 'XR_APILAYER_FGS_steer', 'library_path': library,
            'api_version': '1.0', 'implementation_version': '1',
            'description': 'FrameGyroSteer left controller X',
            'disable_environment': 'DISABLE_FGS_INPUT_LAYER'}})

    entries = dict(zip(XR_PATHS[:4], (host, android, manifest(str(home / H_LIB)),
                                      manifest('/data/fgs/' + A_LIB.name))))
    entries[STATE] = encode({'version': 2, 'transaction': 'fgs-production-rc2',
                             'sources': {str(home / HOST): HOST_SHA, str(home / ANDROID): ANDROID_SHA},
                             'hashes': {str(home / p): digest(v) for p, v in entries.items()}})
    return {p: (v, 0o644) for p, v in entries.items()}

def snapshot(path):
    directory(path.parent)
    st = path.lstat()
    if st.st_nlink != 1 or (os.name == 'posix' and
                            (st.st_uid != os.getuid() or st.st_gid != os.getegid())):
        raise ValueError('Expected privately owned fixture config')
    if hasattr(os, 'listxattr') and os.listxattr(path, follow_symlinks=False):
        raise ValueError('Fixture config with extended attributes is unsupported')
    return (st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_ctime_ns, regular_bytes(path))

@dataclass
class Change:
    path: Path
    before: tuple
    after: bytes
    shape: str

    def commit(self):
        directory(self.path.parent)
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, 'wb') as out:
                out.write(self.after)
            os.chmod(name, stat.S_IMODE(self.before[2]))
            if snapshot(self.path) != self.before:
                raise ValueError('Fixture registry changed during transaction')
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate fixture config key')
    return result

def change(home, remove=None):
    path = home / CONFIG
    before = snapshot(path)
    value = json.loads(before[-1], object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError('Expected fixture config object')
    key = 'external_drivers'
    drivers = value.get(key)
    shape = 'missing' if key not in value else 'null' if drivers is None else 'list'
    if drivers is None:
        drivers = []
    if not isinstance(drivers, list) or not all(isinstance(d, str) for d in drivers):
        raise ValueError('Invalid external_drivers')
    owned = str(home / DRIVER)
    matches = [d for d in drivers if Path(os.path.normpath(d)) == Path(owned)]
    if remove is None:
        if matches:
            raise ValueError('External driver collision')
        value[key] = drivers + [owned]
    else:
        if remove not in ('list', 'missing', 'null') or matches != [owned]:
            raise ValueError('Missing or ambiguous owned driver')
        drivers.remove(owned)
        value[key] = drivers
        if not drivers and remove == 'null':
            value[key] = None
        if not drivers and remove == 'missing':
            del value[key]
    return Change(path, before, encode(value), shape)

def remove_files(home, paths, change):
    # Keep the installed bytes until the shared config replacement succeeds.
    # The fixture is a single private filesystem; other writers take lock().
    stage = Path(tempfile.mkdtemp(dir=home, prefix='.fgs-uninstall-'))
    moved = []
    try:
        for index, rel in enumerate(paths):
            src, backup = home / rel, stage / str(index)
            src.rename(backup)
            moved.append((src, backup))
        change.commit()
    except BaseException:
        for src, backup in reversed(moved):
            if os.path.lexists(src):
                raise ValueError('Restore collision; retained backup in ' + str(stage))
            backup.rename(src)
        stage.rmdir()
        raise
    for _, backup in moved:
        backup.unlink()
    stage.rmdir()
