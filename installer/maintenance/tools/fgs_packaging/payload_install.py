"""Offline, single-writer byte staging under an explicit existing user home."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat


ROOT = '.fgs-beta-payload'
RECEIPT = '.fgs-ownership-v1'


def mode(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
        raise ValueError(f'Linked path: {path}')
    return info.st_mode


def directory(path):
    path = Path(path)
    if '..' in path.parts:
        raise ValueError(f'Parent traversal: {path}')
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        if not stat.S_ISDIR(mode(part)):
            raise ValueError(f'Expected directory: {part}')
    return path


def checked_name(name):
    parts = name.split('/')
    for part in parts:
        if (not re.fullmatch(r'[A-Za-z0-9_.-]+', part) or part.endswith('.') or
                re.fullmatch(r'(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?', part, re.I)):
            raise ValueError(f'Unsafe payload name: {name}')
    if parts[0].lower() == RECEIPT:
        raise ValueError(f'Reserved payload name: {name}')
    return Path(*parts)


def inventory(base, current):
    for path in sorted(current.iterdir()):
        relative = checked_name(path.relative_to(base).as_posix())
        kind = mode(path)
        if stat.S_ISDIR(kind):
            yield from inventory(base, path)
        elif stat.S_ISREG(kind):
            yield relative
        else:
            raise ValueError(f'Expected regular payload file: {path}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def install(source, home):
    source = directory(source)
    root = directory(home) / ROOT
    if source == root or source in root.parents:
        raise ValueError('Source contains destination')
    names = list(inventory(source, source))
    if not names:
        raise ValueError('Empty payload')
    root.mkdir(mode=0o700)  # Exclusive: never merge into an existing tree.
    try:
        files = {}
        for name in names:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = (source / name).read_bytes()
            with target.open('xb') as stream:
                stream.write(data)
            files[name.as_posix()] = digest(data)
        body = json.dumps(files, sort_keys=True).encode('ascii')
        with (root / RECEIPT).open('xb') as stream:
            stream.write(digest(body).encode('ascii') + b'\n' + body)
    except Exception:
        shutil.rmtree(root)  # Fresh private tree; assumes no concurrent writer.
        raise


def regular_bytes(path):
    if not stat.S_ISREG(mode(path)):
        raise ValueError(f'Expected regular file: {path}')
    return path.read_bytes()


def uninstall(home):
    root = directory(Path(home) / ROOT)
    receipt = root / RECEIPT
    checksum, _, body = regular_bytes(receipt).partition(b'\n')
    if digest(body).encode('ascii') != checksum:
        raise ValueError('Modified ownership receipt')
    files = json.loads(body)
    if not isinstance(files, dict) or not files:
        raise ValueError('Invalid ownership receipt')
    owned = set()
    dirs = {root}
    for name, expected in files.items():
        relative = checked_name(name)
        target = root / relative
        directory(target.parent)
        if target in owned or digest(regular_bytes(target)) != expected:
            raise ValueError(f'Changed or duplicate owned file: {name}')
        owned.add(target)
        dirs.update(root / parent for parent in relative.parents)

    # All checks precede the first unlink. Never recurse into unknown entries.
    for path in owned:
        path.unlink()
    receipt.unlink()
    for path in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        if not any(path.iterdir()):
            path.rmdir()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    stage = commands.add_parser('install')
    stage.add_argument('--source', type=Path, required=True)
    for cmd in (stage, commands.add_parser('uninstall')):
        cmd.add_argument('--home', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'install':
            install(args.source, args.home)
        else:
            uninstall(args.home)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{args.action}: {exc}\n')
