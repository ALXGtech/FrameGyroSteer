"""Finite ABS_X experiment on the existing Steam Input virtual Xbox pad only."""

import argparse
import json
import os
from pathlib import Path
import platform
import signal
import stat
import struct
import subprocess
import sys
import time

EVENT = struct.Struct("=qqHHi")
ABSINFO = struct.Struct("=6i")
EVIOCGID = 0x80084502
EVIOCGNAME = 0x81004506
EVIOCGABS_X = 0x80184540
LIMIT = 13107


class GamepadUnavailableError(ValueError):
    """The current Steam layout has not exposed a virtual gamepad target."""


def emit(record):
    print(json.dumps(record, allow_nan=False, separators=(",", ":")), flush=True)


def validate_target(info):
    if (tuple(info["identity"]) != (3, 0x28DE, 0x11FF, 1)
            or info["name"] != "Microsoft X-Box 360 pad 0" or not info["virtual"]):
        raise ValueError("Not the expected virtual Steam Input Xbox pad 0")
    if tuple(info["axis"][1:3]) != (-32767, 32767):
        raise ValueError("Unexpected ABS_X range; refusing input")


def packet(value):
    if type(value) is not int or not -LIMIT <= value <= LIMIT:
        raise ValueError("Only bounded integer ABS_X values are allowed")
    return EVENT.pack(0, 0, 3, 0, value) + EVENT.pack(0, 0, 0, 0, 0)


def write_x(fd, value):
    payload = packet(value)
    written = os.write(fd, payload)
    if written != len(payload):
        raise OSError(f"Short evdev write: {written}/{len(payload)}")


def read_axis(fd):
    import fcntl
    return ABSINFO.unpack(fcntl.ioctl(fd, EVIOCGABS_X, bytes(ABSINFO.size)))


def open_target(writable):
    import fcntl

    candidates = []
    for event in Path("/sys/class/input").glob("event*"):
        device = event / "device"
        try:
            if (int((device / "id/vendor").read_text().strip(), 16) == 0x28DE
                    and int((device / "id/product").read_text().strip(), 16) == 0x11FF
                    and (device / "name").read_text().strip() == "Microsoft X-Box 360 pad 0"):
                candidates.append(Path("/dev/input") / event.name)
        except FileNotFoundError:
            continue
    if not candidates:
        raise GamepadUnavailableError('No Steam Input gamepad for this game; use Frame Controller Left Stick')
    if len(candidates) != 1:
        raise ValueError(f"Expected exactly one Steam Input pad 0, found {len(candidates)}")
    node = candidates[0]
    flags = os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW
    fd = os.open(node, flags | (os.O_RDWR if writable else os.O_RDONLY))
    try:
        opened = os.fstat(fd)
        if not stat.S_ISCHR(opened.st_mode):
            raise ValueError("Input target is not a character device")
        devpath = (Path("/sys/dev/char") / f"{os.major(opened.st_rdev)}:{os.minor(opened.st_rdev)}"
                   / "device").resolve(strict=True)
        info = {
            "node": str(node), "sysfs": str(devpath),
            "identity": struct.unpack("=4H", fcntl.ioctl(fd, EVIOCGID, bytes(8))),
            "name": fcntl.ioctl(fd, EVIOCGNAME, bytes(256)).split(b"\0", 1)[0].decode("ascii"),
            "virtual": devpath.is_relative_to(Path("/sys/devices/virtual/input")),
            "axis": read_axis(fd),
        }
        emit({"kind": "candidate", **info})
        validate_target(info)
        return fd, info
    except BaseException:
        os.close(fd)
        raise
