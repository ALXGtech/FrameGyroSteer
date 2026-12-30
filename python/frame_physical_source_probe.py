"""One-shot, read-only OpenVR component identity check for the Frame runtime."""
import ctypes as C
import json
import math
from pathlib import Path
import struct
import sys
import urllib.request


class PathRead(C.Structure):
    # PathRead_t from Valve's headers/openvr_capi.h (IVRPaths_002).
    _fields_ = [('path', C.c_uint64), ('buffer', C.c_void_p), ('size', C.c_uint32),
                ('tag', C.c_uint32), ('required', C.c_uint32), ('error', C.c_int),
                ('name', C.c_char_p)]


Read = C.CFUNCTYPE(C.c_int, C.c_uint64, C.POINTER(PathRead), C.c_uint32)
Lookup = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_uint64), C.c_char_p)


class Paths(C.Structure):
    _fields_ = [('read', Read), ('reserved', C.c_void_p), ('lookup', Lookup)]


def decode(batch, entry, buffer):
    data = dict(batch=batch, error=entry.error, tag=entry.tag, size=entry.required)
    if not batch and not entry.error and entry.tag == 33 and entry.required == 72:
        variant, = struct.unpack_from('<I', buffer, 16)
        data['variant'] = variant
        if variant == 2:
            data['scalar'], = struct.unpack_from('<f', buffer, 24)
        elif variant == 1 and buffer.raw[24] in (0, 1):
            data['boolean'] = bool(buffer.raw[24])
    return data


def read_components(api, root, names, cache=None):
    buffers = [C.create_string_buffer(128) for _ in names]
    entries = (PathRead * len(names))()
    for i, (name, buf) in enumerate(zip(names, buffers)):
        handle_val = cache.get(name) if cache is not None else None
        if not handle_val:
            handle = C.c_uint64()
            if api.lookup(C.byref(handle), name.encode('ascii')) or not handle.value:
                raise RuntimeError('Path lookup failed: ' + name)
            handle_val = handle.value
            if cache is not None:
                cache[name] = handle_val
        entries[i] = PathRead(handle_val, C.addressof(buf), len(buf), 0, 0, -1, None)
    batch = api.read(root, entries, len(names))
    return [decode(batch, e, b) for e, b in zip(entries, buffers)]
