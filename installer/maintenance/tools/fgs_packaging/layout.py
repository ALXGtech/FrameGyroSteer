import argparse

from io import BytesIO

import json

import os

from pathlib import Path

import platform

import re

import stat

import subprocess

import tempfile

import zipfile



from source_inventory import MODULES

from payload_install import digest, directory, mode, regular_bytes

PIN = 'c92f3aec5b1973c134c0a702e778d6fa2fbb2f4f35faf86c924b1b4b08545902'

BASE = Path('.local/share/FrameGyroSteer')

APP = BASE / 'app'

UNITS = Path('.config/systemd/user')

DESKTOP = Path('.local/share/applications/framegyrosteer.desktop')

RECEIPT = BASE / 'user-install-v2.json'

ICON = Path(__file__).resolve().parents[2] / 'release/FrameGyroSteer/images/fgs-icon.png'

NAMES = [m + '.py' for m in MODULES] + ['SHA256SUMS']

MAIN = 'framegyrosteer.service'

PC = 'framegyrosteer-pc.service'

WANTS = UNITS / 'steamvr.service.wants' / MAIN

SHORTCUT = Path('Desktop/FrameGyroSteer.desktop')

def plan(home, candidate, offline):
    raw = regular_bytes(candidate)
    if digest(raw) != PIN:
        raise ValueError('Expected reviewed beta_stage ZIP: ' + PIN)
    with zipfile.ZipFile(BytesIO(raw)) as z:
        files = {APP / n: (z.read(n), 0o644) for n in NAMES}
    files[APP / 'fgs-icon.png'] = regular_bytes(ICON), 0o644
    app = (home / APP).as_posix()
    # Reject desktop Exec metacharacters rather than mixing shell and desktop quoting.
    if not re.fullmatch(r'[\w /.:!+-]+', app):
        raise ValueError('Unsupported desktop entry path: ' + app)
    here = 'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
    here += f'[ "$here" = "$HOME/{APP.as_posix()}" ] || {{ echo "Wrong launch HOME" >&2; exit 1; }}\n'
    scripts = {
        'launch.sh': here + 'unset LD_PRELOAD LD_LIBRARY_PATH PYTHONHOME PYTHONPATH\n'
                     'if [ "${1-}" = --pc ]; then\n  shift\n'
                     '  exec "$here/runtime/bin/python3" -I -B -S -c '
                     "'import sys; sys.path.insert(0, sys.argv.pop(1)); from pc_stream_output import main; sys.exit(main())' "
                     '"$here" "$@"\nfi\n'
                     'exec "$here/runtime/bin/python3" -I -B -S "$here/app.py" "$@"\n',
        'open.sh': here + 'systemctl --user is-active --quiet steamvr.service\n'
                   'systemctl --user start framegyrosteer.service\nexec "$here/launch.sh" --show-existing\n'}
    for name, body in scripts.items():
        if offline:
            body = 'echo "Offline test registration; launch disabled" >&2\nexit 1\n'
        files[APP / name] = ('#!/bin/sh\nset -eu\n' + body).encode(), 0o755
    main = f'''[Unit]
Description=FrameGyroSteer dashboard
ConditionPathExists={app}/launch.sh
Requisite=steamvr.service
After=steamvr.service
PartOf=steamvr.service
[Service]
ExecStart="{app}/launch.sh"
ExecStopPost="{app}/launch.sh" --cleanup
Restart=no
TimeoutStopSec=5
Slice=session.slice
[Install]
WantedBy=steamvr.service
'''
    pc = f'''[Unit]
Description=FrameGyroSteer PC Streaming
Requisite={MAIN} steamvr.service
After={MAIN} steamvr.service
PartOf={MAIN} steamvr.service
ConditionPathExists=%t/fgs-pc-ui/selected
[Service]
ExecStart="{app}/launch.sh" --pc
Restart=no
TimeoutStopSec=2
'''
    desktop = f'''[Desktop Entry]
Type=Application
Name=FrameGyroSteer
Exec="{app}/open.sh"
Icon={app}/fgs-icon.png
Terminal=false
Categories=Utility;
'''
    for path, text in [(UNITS / MAIN, main), (UNITS / PC, pc), (DESKTOP, desktop)]:
        files[path] = text.encode(), 0o644
    files[SHORTCUT] = desktop.encode(), 0o755
    files[WANTS] = '../' + MAIN, 0o777
    return files

def parents(files):
    return sorted({p for f in files for p in f.parents if p != Path('.')},
                  key=lambda p: (len(p.parts), str(p)))

def check_destination(home, files, dirs):
    missing = []
    for rel in dirs:
        try:
            directory(home / rel)
        except FileNotFoundError:
            missing.append(rel)
    conflicts = [APP, BASE / 'openvr', BASE / 'native', BASE / 'fgsstream-v3-pair-binds',
                 RECEIPT, BASE / 'user-install-v1.json', *files, UNITS / 'framesteer-live.service']
    for unit in (MAIN, PC):
        conflicts.append(UNITS / (unit + '.d'))
        for suffix in ('wants', 'requires', 'upholds'):
            conflicts.extend(p.relative_to(home) for p in (home / UNITS).glob(f'*.{suffix}/{unit}'))
    for rel in conflicts:
        if os.path.lexists(home / rel):
            raise ValueError('Installation collision: ' + str(rel))
    return missing
