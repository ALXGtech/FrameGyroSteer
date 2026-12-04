"""FrameGyroSteer first-install manager for Steam Frame."""
import argparse
import fcntl
import json
import os
import platform
import pwd
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'tools/fgs_packaging'))
import layout as l
import registry as r
import recovery

RECEIPT = l.BASE/'production-rc5.json'


def account():
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if os.getuid() == 0 or Path.home() != home or home.stat().st_uid != os.getuid():
        raise ValueError('Run as the signed-in Frame user, with the normal HOME')
    if platform.machine() != 'aarch64' or platform.freedesktop_os_release().get('VARIANT_ID') != 'vr':
        raise ValueError('Steam Frame required')
    for var, rel in [('XDG_DATA_HOME',r.DATA), ('XDG_CONFIG_HOME',Path('.config'))]:
        if os.environ.get(var) and Path(os.environ[var]) != home/rel:
            raise ValueError('Unsupported '+var)
    desktop = subprocess.check_output(['/usr/bin/xdg-user-dir','DESKTOP'],text=True).strip()
    if Path(desktop) != home/'Desktop':
        raise ValueError('Unsupported desktop location: '+desktop)
    return l.directory(home)


def quiet():
    for process in ('vrserver','vrmonitor','vrcompositor','steam'):
        rc = subprocess.run(['/usr/bin/pgrep','-u',str(os.getuid()),'-x',process],stdout=subprocess.DEVNULL).returncode
        if rc != 1:
            raise ValueError('Exit Steam and SteamVR before changing registrations: '+process)


from rc2_checks import installed_probe
from rc4_owned import files_for, check_services


def run(home, action):
    l.directory(home/r.LEPTON)
    l.directory(home/'Desktop')
    if any(os.path.lexists(home/n) for n in (".framegyrosteer-rc5-pending", ".framegyrosteer-rc5-retired")):
        raise ValueError("Recover older transaction using its original release")
    files = files_for(home)
    if action == 'recover':
        return recovery.recover(home,files,RECEIPT)
    if any(os.path.lexists(home/n) for n in (recovery.PENDING,recovery.RETIRED)): raise ValueError('Pending transaction: run recover')
    dirs = l.parents([*files, RECEIPT])
    for d in dirs:
        if os.path.lexists(home/d):
            l.directory(home/d)
    first = action in ('install','preflight')
    receipt = home/RECEIPT
    if first:
        if os.path.lexists(receipt) or os.path.lexists(home/l.BASE):
            raise ValueError('Existing FrameGyroSteer installation or state; cannot adopt it')
        missing = l.check_destination(home,files,dirs)
        for d in dirs:
            if d not in missing and not os.access(home/d,os.W_OK|os.X_OK):
                raise ValueError('Not writable: '+str(home/d))
        change = r.change(home)
        for other in json.loads(change.before[-1]).get('external_drivers') or []:
            if 'fgsstream' in Path(other).name.lower():
                raise ValueError('Existing FGS driver registration: '+other)
        record = {'home':str(home),'shape':change.shape,'dirs':[str(d) for d in missing]}
        if action == 'preflight':
            return
    else:
        if stat.S_IMODE(l.mode(receipt)) != 0o600:
            raise ValueError('Invalid receipt mode')
        checksum, body = l.regular_bytes(receipt).split(b'\n',1)
        if checksum != l.digest(body).encode():
            raise ValueError('Changed receipt')
        record = json.loads(body)
        if record['home'] != str(home) or not set(record['dirs']) <= set(map(str,dirs)):
            raise ValueError('Wrong ownership receipt')
        change = r.change(home,remove=record['shape'])
        for d in dirs:
            l.directory(home/d)
        for rel,(data,perm) in files.items():
            path = home/rel
            st = path.lstat()
            actual = os.readlink(path) if isinstance(data,str) else l.regular_bytes(path)
            if actual != data or stat.S_IMODE(st.st_mode) != perm or st.st_uid != os.getuid() or st.st_nlink != 1:
                raise ValueError('Changed installed path: '+str(path))
        if action == 'verify':
            return
    from contextlib import nullcontext
    from rc5p2_locks import idle_state
    with idle_state(home) if action == "uninstall" else nullcontext():
        recovery.transact(home,files,RECEIPT,record,change,action,installed_probe)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preflight','install','verify','uninstall','recover'])
    action = parser.parse_args().action
    home = account()
    if action in ('install','uninstall','recover'):
        quiet()
        check_services()
    fd = os.open(home,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run(home,action)
    finally:
        os.close(fd)
    print(action,'OK')


if __name__ == '__main__':
    try:
        main()
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
