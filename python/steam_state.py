"""Read-only Steam consumer state, off the control thread and without game names."""
import threading
import time
import os
import re
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from steam_page import Page

# Steam EAppType: Game, Demo, Mod, Shortcut. Tools and applications are excluded.
CONSUMERS = (1, 8, 32, 1073741824)
MAX_AGE = 1.5
QUERY = '''(async () => {
  const [client,actions] = await Promise.all([
    SteamClient.RemotePlay.GetClientID(), SteamClient.Apps.GetActiveGameActions()]);
  const apps=appStore.allApps;
  if (!Array.isArray(apps) || !apps.length) throw new Error('Steam library unavailable');
  return {client,actions,apps:apps.map(a => ({appid:a.appid,app_type:a.app_type,gameid:a.m_gameid ?? String(a.appid),
       local_status:a.local_per_client_data?.display_status ?? null,
       name:a.local_per_client_data?.display_status===4 ? a.display_name : undefined,
      local_client:a.local_per_client_data?.clientid ?? null}))};
})()'''


def targets(value):
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError('Invalid Steam running-app snapshot')
    ids = []
    for row in value:
        if (not isinstance(row, dict) or type(row.get('appid')) is not int or
                not 0 < row['appid'] <= 0xffffffff or type(row.get('app_type')) is not int or row.get('app_type') not in CONSUMERS or
                row.get('running') is not True or row.get('local_status') != 4):
            raise ValueError('Untrusted Steam consumer state')
        ids.append(row['appid'])
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate Steam consumer identity')
    return tuple(sorted(ids))


def tracked_process_ids(value, root=Path('/proc'), log=None, boot=None, ticks=None):
    if not isinstance(value, dict) or not isinstance(value.get('apps'), list):
        raise ValueError('Steam library unavailable')
    identities = {}
    for app in value['apps']:
        if not isinstance(app, dict):
            raise ValueError('Invalid Steam app identity')
        gameid = app.get('gameid')
        if not isinstance(gameid, str) or not gameid.isdigit() or type(app.get('appid')) is not int:
            raise ValueError('Invalid Steam game identity')
        if gameid in identities:
            raise ValueError('Duplicate Steam game identity')
        identities[gameid] = app['appid']
    log = log or Path.home()/'.local/share/Steam/logs/gameprocess_log.txt'
    try:
        before = log.stat()
        if before.st_size > 16 * 1024 * 1024:
            raise ValueError('Steam process log too large')
        data = log.read_text(encoding='utf-8', errors='replace')
        after = log.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns) or (data and not data.endswith('\n')):
            raise ValueError('Steam process log changed during read')
        if boot is None:
            boot = int(next(line.split()[1] for line in (root/'stat').read_text().splitlines() if line.startswith('btime ')))
        ticks = ticks or os.sysconf('SC_CLK_TCK')
        active = {}
        pattern = re.compile(r'^\[([^]]+)\] AppID (\d+) (adding PID (\d+) as a tracked process|no longer tracking PID (\d+),)', re.MULTILINE)
        for match in pattern.finditer(data):
            pid = int(match[4] or match[5])
            key = (match[2], pid)
            if match[5]:
                active.pop(key, None)
            else:
                active[key] = match[1]
        found = {}
        for (gameid, pid), stamp in active.items():
            proc = root/str(pid)
            try:
                if proc.stat().st_uid != os.getuid():
                    continue
                observed = datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S').timestamp()
                stat = (proc/'stat').read_text().rsplit(')', 1)[1].split()
                start = int(stat[19])
                if stat[0] == 'Z' or observed < boot or boot + start/ticks > observed + 1:
                    continue
                environment = (proc/'environ').read_bytes().split(b'\0')
                appid = identities.get(gameid, int(gameid))
                if (f'SteamAppId={appid}'.encode() not in environment and
                        f'SteamGameId={appid}'.encode() not in environment and
                        f'SteamGameId={gameid}'.encode() not in environment):
                    continue
                current = (proc/'stat').read_text().rsplit(')', 1)[1].split()
                if current[0] != 'Z' and int(current[19]) == start:
                    found.setdefault(appid, []).append((pid, start))
            except FileNotFoundError:
                continue
        return found
    except (OSError, ValueError, IndexError, StopIteration) as error:
        raise RuntimeError('Steam tracked process state unavailable') from error


def validate_snapshot(value, processes):
    if (not isinstance(value, dict) or not isinstance(value.get('client'), str) or
            not value['client'].isdigit() or int(value['client']) <= 0 or
            not isinstance(value.get('actions'), list) or
            not isinstance(value.get('apps'), list) or not value['apps']):
        raise ValueError('Steam native client unavailable or library not initialized')
    rows = []
    app_types = {}
    for app in value['apps']:
        if (not isinstance(app, dict) or type(app.get('appid')) is not int or
                not 0 < app['appid'] <= 0xffffffff or type(app.get('app_type')) is not int):
            raise ValueError('Invalid Steam app identity')
        if app['appid'] in app_types:
            raise ValueError('Duplicate Steam app identity')
        app_types[app['appid']] = app['app_type']
    if set(processes) - set(app_types):
        raise ValueError('Live Steam process absent from library')
    known = set(range(4, 15)) | set(range(16, 40))
    for app in value['apps']:
        if app['app_type'] not in CONSUMERS:
            continue
        if app.get('local_status') is None and app.get('local_client') is None and not processes.get(app['appid']):
            continue
        if (not isinstance(app, dict) or type(app.get('appid')) is not int or
                not 0 < app['appid'] <= 0xffffffff or type(app.get('app_type')) is not int or
                app['app_type'] not in CONSUMERS or app.get('local_client') != '0' or
                type(app.get('local_status')) is not int or app['local_status'] not in known):
            raise ValueError('Incomplete or transitional Steam local state')
        if app['local_status'] == 4:
            if not processes.get(app['appid']):
                raise ValueError('Running Steam app has no matching live process')
            instance = min(processes[app['appid']], key=lambda p: (p[1], p[0]))
            row = dict(appid=app['appid'], app_type=app['app_type'], running=True,
                       local_status=4, instance=instance)
            if isinstance(app.get('name'),str):
                row['name'] = app['name']
            rows.append(row)
        elif processes.get(app['appid']):
            raise ValueError('Steam app and live process disagree')
    targets(rows)
    return rows


def read_snapshot(page=None):
    value = (page or Page()).eval(QUERY)
    return validate_snapshot(value, tracked_process_ids(value))


def require_no_game():
    try:
        apps = targets(read_snapshot())
    except Exception as error:
        raise RuntimeError('Steam game state unavailable; check refused') from error
    if apps:
        raise RuntimeError('Steam consumer running; check refused')


def guarded_wait(seconds):
    end = time.monotonic()+seconds
    while True:
        require_no_game()
        remaining = end-time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(.5, remaining))


class GameMonitor:
    def __init__(self, page_factory=None, profile_reader=None):
        self.page_factory = page_factory
        self.profile_reader = profile_reader
        self.profile = (None, None, '')
        self.enabled = threading.Event()
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.apps = ()
        self.checked = None
        self.error = 'Waiting for Steam game state'
        self.page = None
        self.generation = 0
        self.continuity = 0
        self.last_target = ()
        self.instance = None
        self.hand_session = self.confirmed_at = None
        self.thread = threading.Thread(target=self.run, name='steam-game-state', daemon=True)

    def start(self):
        self.thread.start()

    def accept(self, value, observed=None, generation=None):
        apps = targets(value)
        profile = self.profile_reader(value) if self.profile_reader else (None, None, '')
        with self.lock:
            if generation is not None and (generation != self.generation or not self.enabled.is_set()):
                return
            self._target()
            instance = value[0].get('instance') if len(value) == 1 else None
            now = time.monotonic()
            if not (len(apps) == 1 and instance and profile[0] and not profile[2]):
                self.hand_session = None
            elif (self.hand_session is None or apps != self.apps or instance != self.instance or
                  self.profile[0] != profile[0] or now-self.confirmed_at >= MAX_AGE):
                self.hand_session = object()
            self.confirmed_at = now if observed is None else observed
            if apps == self.last_target and apps and instance != self.instance:
                self.continuity += 1
            self.instance = instance
            self.apps, self.checked, self.error = apps, time.monotonic() if observed is None else observed, ''
            self.profile = profile
            self._target()

    def pause(self):
        with self.lock:
            self.enabled.clear()
            self.hand_session = None
            self.generation += 1
            self.checked = None
            self._target()

    def _target(self):
        current = ()
        if (self.enabled.is_set() and not self.stopping.is_set() and not self.error and
                self.checked is not None and time.monotonic()-self.checked < MAX_AGE and len(self.apps) == 1):
            current = self.apps
        if current != self.last_target:
            self.continuity += 1
            self.last_target = current
        return current

    def token(self):
        with self.lock:
            return self._target(), self.continuity

    def target(self):
        return self.token()[0]

    def profile_token(self):
        with self.lock:
            return self._profile_token()

    def _profile_token(self):
        self._target()
        if (not self.enabled.is_set() or self.stopping.is_set() or self.error or
                self.checked is None or time.monotonic()-self.checked >= MAX_AGE):
            return (None,None,'Waiting for Steam'), self.continuity
        return self.profile, self.continuity

    def hand_observation(self):
        # The session can retain input state, never authorize output or profile edits.
        with self.lock:
            fresh = (self.enabled.is_set() and not self.stopping.is_set() and self.confirmed_at is not None
                     and time.monotonic()-self.confirmed_at < MAX_AGE)
            return self._profile_token(), self.hand_session if fresh else None

    def permit(self):
        target, generation = self.token()
        return (target, generation) if target else ()

    def status(self):
        with self.lock:
            if self.error:
                return self.error
            if self.checked is None or time.monotonic()-self.checked >= MAX_AGE:
                return 'Steam game state expired'
            return 'More than one Steam consumer; waiting' if len(self.apps) > 1 else 'Waiting for active Steam game'

    def close_page(self):
        page, self.page = self.page, None
        if page is not None and page.sock is not None:
            try:
                page.sock.close()
            except OSError:
                pass

    def run(self):
        while not self.stopping.is_set():
            if not self.enabled.wait(.2):
                self.close_page()
                continue
            try:
                with self.lock:
                    generation = self.generation
                observed = time.monotonic()
                page = self.page_factory() if self.page_factory else Page()
                self.accept(read_snapshot(page), observed, generation)
            except Exception as error:
                with self.lock:
                    if generation == self.generation:
                        self.checked, self.error = None, 'Steam state unavailable: '+str(error)
                        self._target()
                self.close_page()
            self.stopping.wait(.5)
        self.close_page()

    def stop(self):
        self.pause()
        self.stopping.set()
        self.enabled.set()
        self.close_page()
        if self.thread.ident is not None:
            self.thread.join(.5)
