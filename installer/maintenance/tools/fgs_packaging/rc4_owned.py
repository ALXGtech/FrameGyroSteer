"""Add maintenance to the same ownership and recovery transaction as the app."""
from pathlib import Path
import os

import layout as l
from rc2_checks import files_for as payload_files


def files_for(home):
    files = payload_files(home)
    root = Path(__file__).resolve().parents[2]
    kit = l.regular_bytes(root/'maintenance.zip')
    manager = (root/'manager.in').read_bytes().replace(b'@HASH@', l.digest(kit).encode())
    files[l.BASE/'maintenance.zip'] = kit, 0o600
    files[l.BASE/'Remove.sh'] = manager, 0o755
    menu = f'''[Desktop Entry]
Type=Application
Name=Remove FrameGyroSteer
Exec="{home/l.BASE}/Remove.sh"
Terminal=true
Categories=Utility;
'''
    files[l.DESKTOP.with_name('framegyrosteer-remove.desktop')] = menu.encode(), 0o644
    from rc5p2_locks import LOCKS
    files.update({p:(b"",0o644) for p in LOCKS})
    return files


def check_services():
    # Read the kernel's unit membership, including Python worker processes.
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            groups = (proc/'cgroup').read_text().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if any({l.MAIN, l.PC, 'steamvr.service'} & set(line.split('/')) for line in groups):
            raise ValueError('Exit SteamVR and FrameGyroSteer services first')
