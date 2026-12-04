"""In-memory working layouts and a coalescing queue for durable v2 saves."""

from copy import deepcopy
import threading
import time

from game_profiles import new_profile
from profile_library import READ_ERRORS, load_pc_calibration


_PC_CALIBRATION = object()


class LayoutWriter:
    def __init__(self, library, *, delay=.25):
        self.library = library
        self.delay = delay
        self.cv = threading.Condition()
        self.io = threading.Lock()
        self.cache = {}  # key -> (latest record or None, load error)
        self.pending = {}  # key -> first sample's deadline
        self.errors = {}
        self.writing = None
        self.closing = False
        self.thread = threading.Thread(target=self._run, name='layout-writer', daemon=True)
        self.thread.start()

    def read(self, key):
        """GameMonitor adapter. A missing game has tuning, but no durable row yet."""
        with self.cv:
            known = key in self.cache
        if not known:
            try:
                result = self.library.read_record(key), ''
            except READ_ERRORS as error:
                result = None, str(error)
            with self.cv:
                self.cache.setdefault(key, result)
        row, error = self.cached(key)
        return (new_profile() if row is None and not error else row), error

    def cached(self, key):
        """No I/O. Never use the copy returned earlier to GameMonitor as a write base."""
        with self.cv:
            return deepcopy(self.cache.get(key, (None, '')))

    def seed(self, row):
        """Accept an app-loaded PC record only if there is no newer working copy."""
        with self.cv:
            self.cache.setdefault(row['key'], (deepcopy(row), ''))

    def submit(self, row):
        self._submit(row['key'], row)

    def _submit(self, key, value, *, immediate=False):
        with self.cv:
            if self.closing or self.cache.get(key, (None, ''))[1]:
                raise RuntimeError('Layout is unavailable for saving')
            self.cache[key] = deepcopy(value), ''
            if immediate:
                self.pending[key] = 0
            else:
                self.pending.setdefault(key, time.monotonic() + self.delay)
            self.cv.notify_all()

    def read_pc_calibration(self):
        # Do not cache the fallback: current.json can change while in standalone.
        working, _ = self.cached(_PC_CALIBRATION)
        return working if working is not None else load_pc_calibration(self.library.config_dir)

    def submit_pc_calibration(self, hands):
        self._submit(_PC_CALIBRATION, hands, immediate=True)

    def pc_calibration_status(self):
        return self.status(_PC_CALIBRATION)

    def flush_pc_calibration(self):
        self.flush(_PC_CALIBRATION, wait=True)

    def status(self, key):
        with self.cv:
            row, error = self.cache.get(key, (None, ''))
            error = error or self.errors.get(key)
            if error:
                return 'Not saved: ' + error
            if key in self.pending or self.writing == key:
                return 'Saving'
            return 'Saved' if row is not None else ''

    def flush(self, key, *, wait=False):
        if key is None:
            return
        with self.cv:
            if key in self.pending or key in self.errors:
                if not self.closing:
                    self.pending[key] = 0
                    self.cv.notify_all()
            if wait:
                if not self.cv.wait_for(lambda: key not in self.pending and self.writing != key, 2):
                    raise RuntimeError('Layout save is still pending')
                if key in self.errors:
                    raise RuntimeError('Layout not saved: ' + self.errors[key])

    def commit_clone(self, row, guard):
        """App-thread transaction. Caller reserves this destination against new edits."""
        key = row['key']
        self.flush(key, wait=True)
        with self.io:
            guard()  # Acceptance point: stale here means no clone will be written.
            saved = self.library.commit_record(key, row)
            with self.cv:
                self.cache[key] = saved, ''
            return deepcopy(saved)

    def delete_layout(self, key, guard):
        self.flush(key, wait=True)
        with self.io:
            guard()
            self.library.delete_layout(key)
            with self.cv:
                self.cache[key] = None, ''
                self.errors.pop(key, None)

    def _run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.pending or self.closing)
                if not self.pending:
                    return
                key = min(self.pending, key=self.pending.get)
                remaining = self.pending[key] - time.monotonic()
                if remaining > 0 and not self.closing:
                    self.cv.wait(remaining)
                    continue
                del self.pending[key]
                self.writing = key
                row = self.cache[key][0]
            error = ''
            try:
                with self.io:
                    saved = (self.library.commit_pc_calibration(row) if key is _PC_CALIBRATION else
                             self.library.commit_record(key, row))
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            with self.cv:
                if error:
                    self.errors[key] = error
                else:
                    self.errors.pop(key, None)
                    if self.cache[key][0] is row:
                        self.cache[key] = saved, ''
                self.writing = None
                self.cv.notify_all()

    def close(self):
        with self.cv:
            if not self.closing:
                self.pending.update(dict.fromkeys(self.errors, 0))
                self.closing = True
                self.cv.notify_all()
        self.thread.join(2)
        with self.cv:
            return not self.thread.is_alive() and not self.errors
