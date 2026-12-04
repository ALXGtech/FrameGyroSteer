"""Single-writer, same-filesystem process-interruption recovery. No VR IPC."""
import json
import os
from pathlib import Path
import stat
import tempfile

import layout as l
import registry as r

PENDING = '.framegyrosteer-rc5p2-pending'
RETIRED = '.framegyrosteer-rc5p2-retired'


def discard(home, count):
    path = l.directory(home/RETIRED)
    st = path.stat()
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError('Unowned retired workspace')
    entries = list(path.iterdir())
    j = json.loads(l.regular_bytes(path/'journal'))
    if j.get('format') != PENDING or j['record']['home'] != str(home):
        raise ValueError('Invalid retired workspace')
    allowed = {'journal','registry',*(str(i) for i in range(count))}
    if any(p.name not in allowed or p.is_dir() and not p.is_symlink() for p in entries):
        raise ValueError('Unexpected file in transaction workspace')
    for p in entries:
        if p.name!='journal': p.unlink()
    with tempfile.TemporaryDirectory(prefix='.fgs-finished-',dir=home) as tmp:
        path.rename(tmp)


def checked(path, item):
    data, perm = item
    st = path.lstat()
    actual = os.readlink(path) if isinstance(data,str) else l.regular_bytes(path)
    if actual != data or stat.S_IMODE(st.st_mode) != perm or st.st_uid != os.getuid():
        raise ValueError('Changed recovery file: '+str(path))


def prune(home, dirs):
    for rel in reversed(dirs):
        p = home/rel
        if os.path.lexists(p) and not any(l.directory(p).iterdir()):
            p.rmdir()


def recover(home, files, receipt):
    if os.path.lexists(home/RETIRED):
        return discard(home,len(files)+1)
    stage = l.directory(home/PENDING)
    st = stage.stat()
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError('Unowned recovery directory')
    j = json.loads(l.regular_bytes(stage/'journal'))
    record = j['record']
    dirs = l.parents([*files,receipt])
    if (j.get('format') != PENDING or j['action'] not in ('install','uninstall') or record['home'] != str(home) or
        not set(record['dirs']) <= {str(p) for p in dirs} or record['shape'] not in ('missing','null','list')):
        raise ValueError('Invalid recovery journal')
    data = r.encode(record)
    items = {**files,receipt:(l.digest(data).encode()+b'\n'+data,0o600)}
    registry = l.digest(r.snapshot(home/r.CONFIG)[-1])
    if registry not in (j['before'],j['after']):
        raise ValueError('Shared registry changed; retain journal for manual review')
    committed = registry == j['after']
    install = j['action'] == 'install'
    # Validate every destination before undoing the first move or link.
    steps = []
    for i,(rel,item) in enumerate(items.items()):
        dest, saved = home/rel,stage/str(i)
        for d in reversed(dest.parent.parents):
            if os.path.lexists(d): l.directory(d)
        if os.path.lexists(dest.parent): l.directory(dest.parent)
        live, kept = os.path.lexists(dest), os.path.lexists(saved)
        if install:
            checked(saved,item)
            if live and not os.path.samestat(dest.lstat(),saved.lstat()):
                raise ValueError('Recovery collision: '+str(dest))
            if committed and not live: raise ValueError('Missing committed file: '+str(dest))
            if live and not committed: steps.append((dest,None))
        else:
            if live == kept or (committed and live): raise ValueError('Recovery conflict: '+str(dest))
            checked(saved if kept else dest,item)
            if kept and not committed: steps.append((saved,dest))
    for src,dst in steps:
        if dst is None: src.unlink()
        else: src.rename(dst)
    if (install and not committed) or (not install and committed):
        prune(home,[d for d in dirs if str(d) in record['dirs']])
    # Retire atomically. A kill during workspace disposal cannot block retry.
    stage.rename(home/RETIRED)
    discard(home,len(items))


def transact(home, files, receipt, record, change, action, probe):
    stage = home/PENDING
    if os.path.lexists(stage): raise ValueError('Pending transaction: run recover')
    body = r.encode(record)
    items = {**files,receipt:(l.digest(body).encode()+b'\n'+body,0o600)}
    dirs = l.parents(items)
    for d in [home, *(home/x for x in dirs if os.path.lexists(home/x)),change.path.parent]:
        if l.directory(d).stat().st_dev != home.stat().st_dev:
            raise ValueError('Registration paths must share the HOME filesystem')
    with tempfile.TemporaryDirectory(prefix='.fgs-prepare-',dir=home) as tmp:
        prep = Path(tmp)
        (prep/'journal').write_bytes(r.encode({'format':PENDING,'action':action,'record':record,
            'before':l.digest(change.before[-1]),'after':l.digest(change.after)}))
        after = prep/'registry'
        after.write_bytes(change.after); after.chmod(stat.S_IMODE(change.before[2]))
        if action == 'install':
            for i,(data,mode) in enumerate(items.values()):
                p = prep/str(i)
                if isinstance(data,str): p.symlink_to(data)
                else: p.write_bytes(data); p.chmod(mode)
        prep.rename(stage)
    try:
        if action == 'install':
            for d in dirs:
                if str(d) in record['dirs']: (home/d).mkdir()
            for i,p in enumerate(items):
                os.link(stage/str(i),home/p,follow_symlinks=False)
            probe(home)
        else:
            for i,p in enumerate(items): (home/p).rename(stage/str(i))
        if r.snapshot(change.path) != change.before:
            raise ValueError('Shared registry changed during transaction')
        os.replace(stage/'registry',change.path)
    finally:
        recover(home,files,receipt)
