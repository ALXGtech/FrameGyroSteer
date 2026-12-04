"""Publish one immutable boot request, then execute under the writer barrier."""
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import installer as core

NAME = 'fgs-rc5-apply.service'
VR = 'steamvr.service'
STEAM = 'steam.service'
QUEUE = '.fgs-rc5-request'
UNIT = f'''[Unit]
Description=Apply pending FrameGyroSteer RC5 request
Before={VR} {STEAM} framegyrosteer.service framegyrosteer-pc.service
RefuseManualStart=yes
ConditionPathExists=%h/{QUEUE}/intent
[Service]
Type=oneshot
TimeoutStartSec=120
ExecStart=/bin/sh "%h/{QUEUE}/boot.sh"
'''.encode()


def boot_id():
    return str(uuid.UUID(Path('/proc/sys/kernel/random/boot_id').read_text().strip()))


def ctl(*args):
    return subprocess.check_output(['/usr/bin/systemctl','--user',*args], text=True).strip()


def barrier():
    groups = Path('/proc/self/cgroup').read_text().splitlines()
    if not any(line.endswith('/'+NAME) for line in groups):
        raise ValueError('Not in the startup helper service')
    for writer in (VR, STEAM):
        if NAME not in ctl('show',writer,'-p','After','--value').split() or ctl(
                'show',writer,'-p','ActiveState','--value') != 'inactive':
            raise ValueError('Startup ordering not established: '+writer)
    if NAME not in ctl('show',VR,'-p','Wants','--value').split():
        raise ValueError('SteamVR does not pull in helper')
    core.quiet()
    core.check_services()


def links(home):
    units = home/core.l.UNITS
    return [(units/NAME,'unit'), (units/(VR+'.wants')/NAME,'want')]


def journal(home):
    return any(os.path.lexists(home/n) for n in (core.recovery.PENDING, core.recovery.RETIRED))


def templates():
    kit = (ROOT/'maintenance.zip').read_bytes()
    return {'maintenance.zip':kit, 'boot.sh':(ROOT/'manager.in').read_bytes().replace(
        b'@HASH@', core.l.digest(kit).encode()), 'unit':UNIT}


def inspect(q):
    st = core.l.directory(q).stat()
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError('Foreign request directory')
    files = templates()
    if {p.name for p in q.iterdir()} != {*files,'want','intent'}:
        raise ValueError('Unexpected request contents')
    for n,data in files.items():
        if (q/n).is_symlink() or (q/n).read_bytes() != data:
            raise ValueError('Changed request: '+n)
    if os.readlink(q/'want') != '../'+NAME:
        raise ValueError('Changed dependency')
    action,boot = json.loads(core.l.regular_bytes(q/'intent'))
    if action not in ('install','recover','uninstall') or str(uuid.UUID(boot)) != boot:
        raise ValueError('Bad request')
    return action,boot


def wire(home, q, *, remove=False):
    pairs = links(home)
    for dst,src in pairs:
        for d in reversed(dst.parents):
            if os.path.lexists(d): core.l.directory(d)
        if os.path.lexists(dst) and not os.path.samestat(dst.lstat(),(q/src).lstat()):
            raise ValueError('Foreign startup hook: '+str(dst))
    for dst,src in (reversed(pairs) if remove else pairs):
        if remove:
            dst.unlink(missing_ok=True)
        elif not os.path.lexists(dst):
            dst.parent.mkdir(parents=True,exist_ok=True)
            os.link(q/src,dst,follow_symlinks=False)


def activate():
    ctl('daemon-reload')
    ctl('--no-block','start',core.l.MAIN)


def manage(home, cmd):
    q = home/QUEUE
    present = os.path.lexists(q)
    if present:
        action,boot = inspect(q)
    receipt = home/core.RECEIPT
    if cmd == 'status':
        if present:
            armed = all(os.path.lexists(p) and os.path.samestat(p.lstat(),(q/n).lstat()) for p,n in links(home))
            print('pending:',action, '(armed)' if armed else '(incomplete hook: rerun recover)')
        if journal(home): print('Interrupted transaction: recover required')
        elif receipt.exists():
            core.run(home,'verify'); print('effective: installed (verified)')
        else: print('effective: no RC5 receipt')
        return
    if cmd == 'verify':
        core.run(home,'verify'); print('verify OK'); return
    if cmd == 'boot':
        if not present or boot == boot_id():
            print('No eligible next-boot request'); return
        barrier()
        wire(home,q)
        if journal(home): core.run(home,'recover')
        if action == 'install' and not receipt.exists(): core.run(home,'install')
        if action == 'uninstall' and receipt.exists(): core.run(home,'uninstall')
        if action == 'uninstall': core.run(home,'preflight')
        if receipt.exists():
            core.run(home,'verify'); activate()
        wire(home,q,remove=True)
        with tempfile.TemporaryDirectory(prefix='.fgs-rc5-done-',dir=home) as tmp:
            q.rename(tmp)
        print(action,'complete'); return
    if cmd not in ('install','uninstall','recover'): raise ValueError('Unknown command')
    if present:
        if cmd not in (action,'recover'): raise ValueError('Conflicting pending '+action)
        if cmd == 'recover':
            with tempfile.TemporaryDirectory(dir=home) as tmp:
                intent = Path(tmp)/'intent'
                intent.write_text(json.dumps(['recover',boot_id()]))
                os.replace(intent,q/'intent')
            action = cmd
    else:
        if cmd == 'recover':
            if not journal(home): raise ValueError('No transaction to recover')
        else: core.run(home,'preflight' if cmd == 'install' else 'verify')
        for dst,_ in links(home):
            if os.path.lexists(dst): raise ValueError('Foreign startup hook: '+str(dst))
        with tempfile.TemporaryDirectory(prefix='.fgs-rc5-stage-',dir=home) as tmp:
            p = Path(tmp)
            for name,data in templates().items(): (p/name).write_bytes(data)
            (p/'want').symlink_to('../'+NAME)
            (p/'intent').write_text(json.dumps([cmd,boot_id()]))
            p.rename(q)
        action = cmd
    wire(home,q)
    print('pending:',action,'- next normal boot')


if __name__ == '__main__':
    try:
        home = core.account()
        fd = os.open(home,os.O_DIRECTORY|os.O_NOFOLLOW)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        manage(home,sys.argv[1])
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
