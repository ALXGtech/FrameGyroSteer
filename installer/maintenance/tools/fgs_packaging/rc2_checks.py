"""Host, release payload and installed runtime checks, without VR initialization."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig

import layout as l
import registry as r
import rc2_payload as release


def files_for(home):
    if (sys.implementation.name != 'cpython' or sys.version_info[:2] != (3,14) or
        sysconfig.get_config_var('Py_GIL_DISABLED') or Path(sys.executable).resolve() != Path('/usr/bin/python3.14') or
        platform.freedesktop_os_release().get('ID') != 'steamos'):
        raise ValueError('Requires SteamOS VR with standard system CPython 3.14 (cp314, not cp314t)')
    for target in release.LINKS.values():
        if not Path(target).is_file() or not os.access(target,os.R_OK):
            raise ValueError('Missing system dependency: '+target)
    root = Path(__file__).resolve().parents[2]
    files = l.plan(home,root/'.runtime/fgs-beta-python-f91.zip',False)
    for n,item in release.load(root/'payload').items():
        if l.BASE/n in files:
            raise ValueError('Release member collision: '+str(n))
        files[l.BASE/n] = item
    files.update(r.xr_files(home,files))
    return files


def installed_probe(home):
    app = home/l.APP
    probe = '''import ctypes,sys
from pathlib import Path
a=Path(sys.argv[1]); sys.path[:0]=[str(a),str(a/'pylib')]
import app,pc_stream_output,openvr,frame_voice.vrws
from PIL import Image,_imaging,_imagingft
from registration import Registration
for m in (app,pc_stream_output,openvr,frame_voice.vrws,Image,_imaging,_imagingft):
    if not Path(m.__file__).resolve().is_relative_to(a): raise RuntimeError(m.__name__)
with Image.open(a/'fgs-icon.png') as icon: icon.load()
from ui import fonts
fonts(); ctypes.CDLL('libSDL2-2.0.so.0'); ctypes.CDLL('libGLX.so.0')
mapped={s.split()[-1] for s in Path('/proc/self/maps').read_text().splitlines() if 'libopenvr_api' in s}
if mapped!={'/opt/steamvr/bin/linuxarm64/libopenvr_api.so'}: raise RuntimeError(str(mapped))
print(Registration().check())'''
    subprocess.run([app/'runtime/bin/python3','-I','-B','-S','-c',probe,app],check=True,timeout=30,
                   cwd=home,env={'HOME':str(home),'PATH':'/usr/bin:/bin'})
