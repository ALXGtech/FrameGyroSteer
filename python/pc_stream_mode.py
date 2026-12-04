"""Owner switch between existing local output and the Frame-only PC unit."""
import json
import os
from pathlib import Path
import stat
import subprocess
import time

from multi import migrate, validate
from settings import atomic_save


def initial_pc_config(saved):
    config = migrate(saved)
    if config['schema_version'] == 5:
        for route in config['routes'].values():
            route['axes'] = dict.fromkeys('XYZ')
        right = config['routes']['right']
        right.update(activation='grip', grip_mode='hold')
        right['axes']['X'] = 'Right_X'
        return config
    for axis, profile in config['axes'].items():
        profile['enabled'] = axis=='Right_X'
    config['sticks']['Right'].update(source='right',activation='grip',grip_mode='hold')
    return config


class PcProfiles:
    slots = ('default','1','2','3')

    def __init__(self, config_dir, saved=None):
        self.root, self.saved = Path(config_dir), saved
        self.index = self.root/'pc-stream-selection.json'
        self.slot = self._selected()

    def _selected(self):
        try:
            data=json.loads(self.index.read_text(encoding='ascii'))
        except FileNotFoundError:
            return 'default'
        if not isinstance(data,dict) or set(data)!={'slot'} or data['slot'] not in self.slots:
            raise ValueError('Invalid PC Streaming profile')
        return data['slot']

    def _path(self, slot):
        return self.slot_path(self.root, slot)

    @classmethod
    def slot_path(cls, config_dir, slot):
        if slot not in cls.slots:
            raise ValueError('Invalid PC Streaming profile')
        return Path(config_dir)/('pc-stream.json' if slot=='default' else f'pc-stream-{slot}.json')

    @property
    def path(self):
        return self._path(self.slot)

    def read(self, slot, template=None):
        try:
            return migrate(json.loads(self._path(slot).read_text(encoding='utf-8')))
        except FileNotFoundError:
            if template is None: raise
            config = migrate(template)
            atomic_save(self._path(slot),config)
            return config

    def load(self):
        return self.read(self.slot,initial_pc_config(self.saved) if self.saved is not None else None)

    def choose(self, slot, current):
        if slot not in self.slots:
            raise ValueError('Invalid PC Streaming profile')
        config=self.read(slot,current)
        for side in ('left','right'):
            config['hands'][side]['calibration']=current['hands'][side]['calibration']
        atomic_save(self._path(slot),config)
        atomic_save(self.index,{'slot':slot},lambda _: None)
        self.slot=slot
        return config


class PcMode:
    def __init__(self, select_local_output, start, stop):
        self.local, self.start, self.stop = select_local_output, start, stop
        self.pc = self.on = False

    def dispatch(self, command):
        if command=='pc-select' and not self.pc:
            self.local(False); self.pc = True
        elif command=='on' and self.pc and not self.on:
            self.start(); self.on = True
        elif command in ('off','local-select') and self.pc:
            self.stop(); self.on = False
            if command=='local-select':
                self.local(True); self.pc = False


class PcService:
    unit = 'framegyrosteer-pc.service'

    def __init__(self, config_dir, saved, library=None):
        self.dir = Path(os.environ['XDG_RUNTIME_DIR'])/'fgs-pc-ui'
        self.dir.mkdir(mode=0o700,exist_ok=True)
        s=self.dir.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:
            raise RuntimeError('Expected private PC Streaming state directory')
        self.marker = self.dir/'selected'
        self.request = self.dir/'select-request'
        self.preview_path = self.dir/'preview.json'
        self.owner = f'{os.getpid()}:{time.monotonic_ns()}'
        self.library = library
        self.profiles = PcProfiles(config_dir,saved) if library is None else None
        self.marker.unlink(missing_ok=True)
        self.request.unlink(missing_ok=True)
        self.set_preview(None)
        self.next_poll = 0.
        self.state = 'inactive'

    def set_preview(self, record_or_None):
        """Stage or clear producer tuning without selecting or starting PC output."""
        if record_or_None is None:
            self.preview_path.unlink(missing_ok=True)
        else:
            from profile_library import read_pc_record
            # atomic_save installs a 0600 temporary file with os.replace.
            atomic_save(self.preview_path, record_or_None, read_pc_record)
        self.preview_active = record_or_None is not None

    def select(self):
        config = self.profiles.load() if self.library is None else self.library.pc_config()
        with self.marker.open('x',encoding='ascii') as f:
            f.write(self.owner)
        return config

    @property
    def path(self):
        return self.profiles.path if self.library is None else self.library.pc_path

    def unselect(self):
        self.marker.unlink(missing_ok=True)
        self.set_preview(None)

    def requested(self):
        try:
            s=self.request.lstat()
        except FileNotFoundError:
            return False
        self.request.unlink()
        return stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_size==0

    def start(self):
        subprocess.run(['systemctl','--user','start',self.unit],check=True,timeout=4)
        self.next_poll = 0.

    def stop(self):
        subprocess.run(['systemctl','--user','stop',self.unit],check=True,timeout=4)
        self.state = 'inactive'
        self.next_poll = 0.
        self.set_preview(None)

    def snapshot(self):
        now=time.monotonic()
        if now>=self.next_poll:
            self.next_poll=now+.5
            self.state=subprocess.run(['systemctl','--user','show',self.unit,'-p','ActiveState','--value'],
                                      capture_output=True,text=True,timeout=1,check=True).stdout.strip()
        try:
            row=json.loads((self.dir/'status.json').read_text())
        except (OSError,ValueError):
            row={}
        fresh=row.get('owner')==self.owner and 0<=now*1000-row.get('stamp_ms',-1000)<1000
        if self.state=='failed':
            return False, dict(state='Fault',reason=row.get('reason') if fresh else 'See PC Streaming service log')
        active=self.state in ('active','activating')
        return active, (row if active and fresh else dict(state='Waiting' if active else 'OFF'))
