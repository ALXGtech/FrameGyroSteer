"""One durable current configuration; disk writes never run in the input loop."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from core import defaults, validate


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field: ' + key)
        result[key] = value
    return result


def config_location(root):
    """Resolve the offline selector before opening any writer. New installs have no root yet."""
    root = Path(root)
    if not root.exists():
        return root, False
    from library_migration import MANIFEST, _read_manifest, selected_root
    selected = selected_root(root)
    if root.name == 'generation' and (root.parent/MANIFEST).is_file():
        source = _read_manifest(root.parent)['source']
        if selected_root(source) != root.resolve():
            raise ValueError('This hand routing generation is not active')
        return root.resolve(), True
    return selected, selected != root.resolve()


def require_generation(config, hand_routes):
    if (config.get('schema_version') == 5) != hand_routes:
        raise ValueError('Configuration schema differs from the selected generation')


def load(path):
    try:
        with Path(path).open('rb') as f:
            data = f.read(65537)
        if len(data) > 65536:
            raise ValueError('Configuration exceeds 64 KiB')
        return validate(json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)), ''
    except FileNotFoundError:
        return defaults(), ''
    except (OSError, ValueError, TypeError, KeyError) as error:
        return defaults(), str(error)


def atomic_save(path, config, validator=validate):
    validator(config)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.current-', suffix='.tmp', delete=False) as f:
            temp = Path(f.name)
            json.dump(config, f, indent=2, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        if os.name == 'posix':
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class Store:
    def __init__(self, path, migrate_axes=False):
        self.path = Path(path)
        self.hand_routes = False
        if self.path.name == 'current.json':
            root, self.hand_routes = config_location(self.path.parent)
            self.path = root/self.path.name
        self.config, self.error = load(self.path)
        if self.hand_routes and self.error:
            raise ValueError(f'Selected current.json could not load: {self.error}')
        if self.hand_routes and not self.path.exists():
            from library_migration import _read_manifest
            from hand_config import convert_config
            if self.path.name in _read_manifest(self.path.parent.parent)['generation_hashes']:
                raise ValueError('Selected current.json is missing; restore it from backup')
            self.config = convert_config(defaults(), {})
        require_generation(self.config, self.hand_routes)
        self.blocked = bool(self.error)
        migrated = False
        if migrate_axes and not self.blocked and self.config['schema_version'] in (1, 2, 3):
            from multi import migrate
            if self.path.exists():
                backup = self.path.with_name(f"current.v{self.config['schema_version']}-{time.time_ns()}.json")
                with self.path.open('rb') as src, backup.open('xb') as dst:
                    dst.write(src.read())
                    dst.flush()
                    os.fsync(dst.fileno())
            self.config = migrate(self.config)
            migrated = True
        self.cv = threading.Condition()
        self.pending = None
        self.revision = self.saved = 0
        self.due = 0.
        self.closing = False
        self.thread = threading.Thread(target=self._run, name='settings-writer', daemon=True)
        self.thread.start()
        if (not self.path.exists() or migrated) and not self.blocked:
            self.update(self.config, flush=True)

    def update(self, config, flush=False):
        require_generation(config, self.hand_routes)
        snapshot = copy.deepcopy(validate(config))
        with self.cv:
            self.config = snapshot
            self.revision += 1
            if self.blocked:
                return
            if self.pending is None:
                self.due = time.monotonic() + .25
            if flush:
                self.due = 0
            self.pending = (self.revision, snapshot)
            self.cv.notify()

    def status(self):
        with self.cv:
            return 'Not saved: ' + self.error if self.error else ('Saving' if self.saved < self.revision else 'Saved')

    def _run(self):
        while True:
            with self.cv:
                while self.pending is None and not self.closing:
                    self.cv.wait()
                if self.pending is None and self.closing:
                    return
                delay = self.due - time.monotonic()
                if delay > 0 and not self.closing:
                    self.cv.wait(delay)
                    continue
                rev, config = self.pending
                self.pending = None
            try:
                atomic_save(self.path, config)
                with self.cv:
                    self.saved = rev
                    self.error = ''
            except Exception as error:
                with self.cv:
                    self.error = str(error)

    def recover(self):
        if not self.blocked:
            return None
        backup = self.path.with_name('current.invalid-' + str(time.time_ns()) + '.json')
        with self.path.open('rb') as src, backup.open('xb') as dest:
            dest.write(src.read())
            dest.flush()
            os.fsync(dest.fileno())
        self.blocked, self.error = False, ''
        self.update(defaults(), flush=True)
        return backup

    def close(self, timeout=2):
        with self.cv:
            self.closing = True
            self.cv.notify()
        self.thread.join(timeout)
        return not self.thread.is_alive() and not self.error and self.saved == self.revision
