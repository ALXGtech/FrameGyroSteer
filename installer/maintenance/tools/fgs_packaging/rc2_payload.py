"""Release input contract shared by the RC2 builder and installer."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

NATIVE = 'fgs-native-release.zip'
NOTICES = 'fgs-native-release-notices.zip'
DEPS = 'fgs-arm-deps-system314.tar.gz'
MEMBERS = 'members.json'
PINS = {NATIVE: '069b724278f516d1aa01105f7372e1533de886253de79d446bbc385e21a98cb1',
        NOTICES: 'fe60cdacf0f0c034e867831c4301a8b6d05823bbf513451cf80e4a1346a8b584',
        DEPS: '7341e260ac3493259f15d359408dcb192bd1a26808d319448380a08119c2eb17',
        MEMBERS: '04ffc3ffc428ff9994709e5f7e077d058961bcc44e40ef9ba78cce4b49e1e9e4'}
HOST = 'b977ae506695936099ae25e3f1381f8f49ed4d07dc128caeb3dd9595ff21ab9d'
ANDROID = 'e73abdca6a750c69bdcf5615a5fad299660f524eb2a4d96c85fa69b333906d0d'
LINKS = {'fonts/NotoSans-Bold.ttf': '/usr/share/fonts/noto/NotoSans-Bold.ttf',
         'fonts/NotoSans-Regular.ttf': '/usr/share/fonts/noto/NotoSans-Regular.ttf',
         'runtime/bin/python3': '/usr/bin/python3.14',
         'pylib/openvr/libopenvr_api_64.so': '/opt/steamvr/bin/linuxarm64/libopenvr_api.so'}


def pinned(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('Incorrect release input: '+str(path))
    return data


def load(root):
    inputs = {n: pinned(root/n, sha) for n,sha in PINS.items()}
    rows = json.loads(inputs[MEMBERS])
    result = {}
    with zipfile.ZipFile(io.BytesIO(inputs[NATIVE])) as z:
        for i in z.infolist():
            result[Path(i.filename)] = (z.read(i), i.external_attr >> 16 & 0o777)
    with tarfile.open(fileobj=io.BytesIO(inputs[DEPS]),mode='r:gz') as t:
        for m in t:
            if m.issym() and LINKS.get(m.name) == m.linkname:
                data = m.linkname
                row = {'link': data}
            elif m.isfile():
                data = t.extractfile(m).read()
                row = {'sha256':hashlib.sha256(data).hexdigest()}
            else:
                raise ValueError('Unexpected member: '+m.name)
            if rows.pop(m.name,None) != row:
                raise ValueError('Member manifest mismatch: '+m.name)
            result[Path('app')/m.name] = (data,m.mode)
    if rows:
        raise ValueError('Missing dependency members')
    return result
