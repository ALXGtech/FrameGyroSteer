"""The dashboard opens these two files in append mode and uses Linux flock."""
from contextlib import contextmanager, ExitStack
import fcntl
import os
import stat

import registry as r

LOCKS = tuple(r.STATE.parent / n for n in ('app.lock','runtime-registration.lock'))


@contextmanager
def idle_state(home):
    state = home/r.STATE.parent
    st = state.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
        raise ValueError('Unsafe app-state directory: '+str(state))
    if set(state.iterdir()) != {home/p for p in (r.STATE,*LOCKS)}:
        raise ValueError('Unexpected app-state contents; retaining installation')
    with ExitStack() as stack:
        for rel in LOCKS:
            path = home/rel
            fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            stack.callback(os.close,fd)
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_size or st.st_nlink != 1 or
                    st.st_uid != os.getuid() or st.st_gid != os.getegid() or
                    stat.S_IMODE(st.st_mode) != 0o644 or not os.path.samestat(st,path.lstat())):
                raise ValueError('Unexpected runtime lock: '+str(path))
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError('Runtime lock in use: '+str(path)) from exc
        yield
