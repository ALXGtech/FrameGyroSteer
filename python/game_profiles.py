"""Stable Steam game identities and one background writer for per-game tuning."""
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from core import defaults, enabled_axes, validate
from multi import ALL_AXES, AXES, JOY_AXES, MOTION_AXES, migrate
from settings import atomic_save, unique_object

SHORTCUT = 1073741824
LIMIT = 65536


@dataclass(frozen=True)
class Identity:
    key: str
    label: str
    appid: int


DEFAULT = Identity('default', 'Game not launched', 0)


def prepare(rows, lookup, profiles):
    if not rows:
        return DEFAULT, None, ''
    if len(rows)!=1:
        return None, None, 'Multiple games running'
    try:
        identity = lookup(rows[0])
        if identity:
            data, error = profiles.read(identity.key)
            return identity, data, 'Game profile could not load' if error else ''
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None, None, 'Game could not be identified'


def decode_shortcuts(data):
    index = 0

    def string():
        nonlocal index
        end = data.index(b'\0', index)
        value = data[index:end].decode('utf-8')
        index = end+1
        return value

    def block(depth):
        nonlocal index
        if depth > 8:
            raise ValueError('Shortcut metadata nested too deeply')
        fields = {}
        while index < len(data):
            kind = data[index]
            index += 1
            if kind == 8:
                return fields
            name = string().lower()
            if name in fields:
                raise ValueError('Duplicate shortcut field')
            if kind == 0:
                value = block(depth+1)
            elif kind == 1:
                value = string()
            elif kind in (2, 7):
                size = 4 if kind == 2 else 8
                if index+size > len(data):
                    raise ValueError('Truncated shortcut number')
                value = int.from_bytes(data[index:index+size], 'little')
                index += size
            else:
                raise ValueError('Unsupported shortcut field')
            fields[name] = value
        raise ValueError('Unterminated shortcut metadata')

    rows = block(0).get('shortcuts')
    if index != len(data) or not isinstance(rows, dict):
        raise ValueError('Unexpected shortcuts file')
    return list(rows.values())


def path_field(value):
    if not isinstance(value, str):
        raise ValueError('Invalid shortcut path')
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if not value.startswith('/') or '"' in value:
        return None
    return Path(os.path.normpath(value))


def bounded(path, limit=LIMIT):
    with Path(path).open('rb') as stream:
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ValueError('Metadata exceeds size limit')
    return data


class SteamIdentity:
    def __init__(self, home=None):
        self.home = Path(home or Path.home())
        self.cache = {}

    def files(self):
        root = self.home/'.local/share/Steam/userdata'
        return sorted(root.glob('*/config/shortcuts.vdf'))

    def shortcuts(self, path):
        def stamp():
            st = path.stat()
            return st.st_ino, st.st_size, st.st_mtime_ns
        before = stamp()
        cached = self.cache.get(path)
        if cached and cached[0] == before:
            return cached[1]
        rows = decode_shortcuts(bounded(path, 4*1024*1024))
        if before != stamp():
            raise ValueError('Steam shortcuts changed while reading')
        self.cache[path] = before, rows
        return rows

    def __call__(self, row):
        appid = row['appid']
        label = ' '.join((row.get('name') or '').split())[:96]
        if row['app_type'] != SHORTCUT:
            return Identity(f'steam:{appid}', f'{label} [{appid}]' if label else str(appid), appid)
        port_root = self.home/'Applications/quest-frame'
        candidates = set()
        fallback = ''
        for path in self.files():
            rows = self.shortcuts(path)
            targets = [(path_field(x.get('exe', '')), path_field(x.get('startdir', ''))) for x in rows]
            for item, pair in zip(rows, targets):
                if item.get('appid') != appid:
                    continue
                exe, wd = pair
                if not exe or not wd or not exe.is_file() or targets.count(pair) != 1:
                    return None
                if exe.name == 'launch.sh' and exe.parent.parent == port_root and exe.parent == wd:
                    package = exe.parent.name
                    doc = json.loads(bounded(wd/'deployment.json'), object_pairs_hook=unique_object)
                    if (not re.fullmatch(r'[A-Za-z][\w]*(\.[A-Za-z][\w]*)+', package, flags=re.ASCII)
                            or doc.get('package') != package or not (wd/'lepton-app/game.apk').is_file()):
                        return None
                    candidates.add(('android:'+package, package))
                elif exe.suffix.lower()=='.exe' and wd.is_dir() and exe.is_relative_to(wd):
                    token = hashlib.sha256(json.dumps([str(exe),str(wd)]).encode('ascii')).hexdigest()
                    candidates.add(('shortcut:'+token, token[:8]))
                else:
                    return None
                fallback = ' '.join(item.get('appname', '').split())[:96]
        if len(candidates) != 1:
            return None
        key, tag = next(iter(candidates))
        title = label or fallback
        return Identity(key, f'{title} [{tag}]' if title else tag, appid)


def selection(config, axes):
    if not isinstance(axes, (list, tuple, set)) or any(a not in ALL_AXES for a in axes):
        raise ValueError('Invalid profile axis selection')
    return [a for a in enabled_axes(config) if a in axes]


def view_selection(config, axes):
    """Keep one enabled axis in focus; encode Show All as the full axis list."""
    active = selection(config, axes)
    if len(axes) == 1 and active:
        return active
    assigned = enabled_axes(config)
    return list(assigned) if any(a in JOY_AXES for a in assigned) else list(MOTION_AXES)


def record(config, view, edit):
    config = copy.deepcopy(validate(config))
    for hand in config['hands'].values():
        hand['calibration'] = None
    return dict(config=config, view=view_selection(config,view), edit=selection(config,edit))


def new_profile(hand_routes=False):
    config = migrate(defaults())
    for axis in AXES:
        config['axes'][axis].update(enabled=True, angle_range_deg=90., anti_deadzone=.10)
    if hand_routes:
        from hand_config import convert_config
        config = convert_config(config, {})
    return record(config, AXES, AXES)


def validate_file(value):
    if value.get('version') != 1 or set(value) != {'version','key','config','view','edit'}:
        raise ValueError('Unsupported profile file')
    return record(value['config'],value['view'],value['edit'])


class ProfileFiles:
    def __init__(self, root):
        self.root = Path(root)
        self.cv = threading.Condition()
        self.cached, self.pending, self.errors = {}, {}, {}
        self.closing = False
        self.thread = threading.Thread(target=self._write, name='game-profile-writer', daemon=True)
        self.thread.start()

    def path(self, key):
        return self.root/(hashlib.sha256(key.encode('ascii')).hexdigest()+'.json')

    def read(self, key):
        with self.cv:
            if key in self.cached:
                return self.cached[key]
        try:
            raw = json.loads(bounded(self.path(key)), object_pairs_hook=unique_object)
            if raw.get('key') != key:
                raise ValueError('Profile key differs')
            result = validate_file(raw), ''
        except FileNotFoundError:
            result = new_profile(), ''
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            result = None, str(error)
        with self.cv:
            return self.cached.setdefault(key,result)

    def update(self, key, config, view, edit, flush=False):
        data = record(config,view,edit)
        with self.cv:
            if self.closing or self.cached.get(key,(None,))[0] is None:
                raise RuntimeError('Profile is unavailable for saving')
            if self.cached[key][0] == data and not self.errors.get(key):
                return
            self.cached[key] = data, ''
            due = 0 if flush else self.pending.get(key,(time.monotonic()+.25,))[0]
            self.pending[key] = due, data
            self.cv.notify()

    def status(self, key):
        with self.cv:
            return self.errors.get(key, '')

    def _write(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.pending or self.closing)
                if not self.pending:
                    return
                key = min(self.pending, key=lambda k: self.pending[k][0])
                due, data = self.pending[key]
                delay = due-time.monotonic()
                if delay > 0 and not self.closing:
                    self.cv.wait(delay)
                    continue
                self.pending.pop(key)
            try:
                atomic_save(self.path(key),dict(data,version=1,key=key),validate_file)
                error = ''
            except (OSError, TypeError, ValueError) as exc:
                error = str(exc)
            with self.cv:
                self.errors[key] = error

    def close(self):
        with self.cv:
            self.closing = True
            self.cv.notify()
        self.thread.join(2)
        return not self.thread.is_alive() and not any(self.errors.values())
