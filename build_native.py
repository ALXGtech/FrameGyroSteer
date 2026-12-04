"""Build four native targets offline using separately provisioned Windows tools."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess

p = argparse.ArgumentParser(description=__doc__)
for arg in ('arm', 'ndk', 'xr_include', 'vr_include', 'new_output'):
    p.add_argument(arg, type=Path)
a = p.parse_args()
src = Path(__file__).resolve().parent / 'native'
gcc = a.arm.resolve() / 'bin/aarch64-none-linux-gnu-gcc.exe'
gxx = gcc.with_name('aarch64-none-linux-gnu-g++.exe')
llvm = a.ndk.resolve() / 'toolchains/llvm/prebuilt/windows-x86_64'
vr = a.vr_include.resolve()
for name, pin in [('openvr.h', 'adc53a7bd95d9246750ad378c8392b62fe46f01b9019d2252a3b6d3339f537d0'),
                  ('openvr_driver.h', '1036efe998d63e82d1d3db2b32a2f58df4a8eeaf5280f50aaf28220ff60a40ab')]:
    if sha256((vr / name).read_bytes()).hexdigest() != pin:
        raise ValueError('Wrong Valve header: ' + name)
uapi = llvm / 'sysroot/usr/include'
if '#define __NR_openat2 437' not in (uapi / 'asm-generic/unistd.h').read_text().splitlines():
    raise ValueError('Unexpected openat2 UAPI')
out = a.new_output.resolve()
out.mkdir()
(out / 'linux').mkdir()
shutil.copyfile(uapi / 'linux/openat2.h', out / 'linux/openat2.h')
xr = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-I' + str(a.xr_include.resolve()), src / 'openxr_layer.c']
cpp = ['-std=c++17', '-pthread', '-I' + str(vr)]
jobs = {
    'libfgs_openxr_host.so': [gcc, *xr, '-pthread', '-lm'],
    'libfgs_openxr.so': [llvm / 'bin/clang.exe', '--target=aarch64-linux-android29', *xr,
                         '-Wl,--no-undefined', '-Wl,-soname,libfgs_openxr.so', '-lm'],
    'vrclient.so': [gxx, *cpp, '-Wall', '-Wextra', '-Werror', src / 'openvr_proxy.cpp', '-ldl'],
    'driver_fgsstream.so': [gxx, *cpp, '-I.', '-D__NR_openat2=437', '-fvisibility=hidden',
                            '-Wl,-z,defs', src / 'stream_hand_provider.cpp'],
}
for name, (cc, *args) in jobs.items():
    subprocess.run([cc, '-O2', '-fPIC', '-shared', *args, '-o', name], cwd=out, check=True)
    print(sha256((out / name).read_bytes()).hexdigest(), name)
