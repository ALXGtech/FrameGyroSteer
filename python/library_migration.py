"""Offline hand-routing migration for a completed layouts-v2 config directory.

Use with stopped writers. Inspection and staging never instantiate Library (its
constructor can seed user files). Staging is a separate, same-volume directory.
Only explicit activation/rollback touch the selector. Existing runtime readers
do not consult this selector until integrated with schema 5.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile

import profile_library as layouts
from game_profiles import LIMIT, bounded, validate_file
from hand_config import RoutingConflict, convert_config
from multi import axis_response, migrate
from pc_stream_mode import PcProfiles
from settings import atomic_save


POINTER = 'hand-routing-active.json'
RECEIPT = layouts.DIRECTORY + '/migration.json'
CALIBRATION = layouts.DIRECTORY + '/' + layouts.PC_CALIBRATION
CURRENT = 'current.json'
MANIFEST = 'manifest.json'


class MigrationError(ValueError):
    def __init__(self, report):
        self.report = report
        super().__init__(f"Migration blocked: {report['errors']}; conflicts: {report['conflicts']}")


def _limit(name):
    return layouts.RECEIPT_LIMIT if name in (RECEIPT, MANIFEST) else LIMIT


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _hashes(files):
    return {name: _sha(data) for name, data in files.items()}


def _equal_json(a, b):
    # In Python True == 1. That is not equality of saved configuration fields.
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def _plain(path):
    if path.is_symlink() or (os.name == 'nt' and path.is_junction()):
        raise ValueError(f'Linked migration path: {path}')
    return path


def _paths(root, staging):
    root, staging = Path(root).resolve(strict=True), _plain(Path(staging)).resolve()
    if root.is_relative_to(staging) or staging.is_relative_to(root):
        raise ValueError('Source and staging must not overlap')
    if root.stat().st_dev != staging.parent.stat().st_dev:
        raise ValueError('Staging must be on the source volume')
    return root, staging


def _source_names(root):
    yield RECEIPT
    for path in [root/CURRENT, root/'pc-stream-selection.json',
                 *(PcProfiles.slot_path(root, slot) for slot in PcProfiles.slots)]:
        if _plain(path).exists():
            yield path.name
    for directory in ('profiles', layouts.DIRECTORY):
        folder = _plain(root/directory)
        if not folder.exists():
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix != '.json' or path == root/RECEIPT:
                continue
            # Recognize historical backups, not a second profile with the same key.
            if re.fullmatch(r'[0-9a-f]{64}\.(?:bak|backup|v\d+-\d+)\.json', path.name):
                continue
            yield path.relative_to(root).as_posix()


def _local_choices(decisions, key, digest):
    if key not in decisions:
        return {}
    entry = decisions[key]
    if not isinstance(entry, dict) or set(entry) != {'sha256', 'choices'} or entry['sha256'] != digest:
        raise ValueError(f'{key}: decision must match the source file hash')
    choices = entry['choices']
    if not isinstance(choices, dict) or not all(isinstance(c, dict) for c in choices.values()):
        raise ValueError('Expected choices per hand')
    # Activation options from the converter are pairs; JSON manifests store arrays.
    return {hand: {k: tuple(v) if k == 'activation' and isinstance(v, list) else v
                   for k, v in group.items()} for hand, group in choices.items()}


def _scan(root, decisions):
    originals, expected, records, legacy, conflicts, errors = {}, {}, {}, {}, {}, {}
    for name in _source_names(root):
        key = None
        path = root/name
        try:
            _plain(path.parent)
            if not _plain(path).is_file():
                raise ValueError('Missing or not a regular file')
            data = originals[name] = bounded(path, _limit(name))
            value = layouts._decode(data)
            if name == RECEIPT:
                receipt = layouts._receipt(value)
                if receipt['errors']:
                    raise ValueError(f"Unresolved legacy migration errors: {receipt['errors']}")
                expected[name] = data
            elif name == CALIBRATION:
                layouts._read_pc_calibration(path)
                expected[name] = data
            elif name == CURRENT or path.parent == root/layouts.DIRECTORY:
                if name == CURRENT:
                    key, label, config = CURRENT, CURRENT, value
                    layouts.load_current(path)
                else:
                    key, label, config = value['key'], value['label'], value['config']
                    layouts._validate_record(value, key, view_groups=True)
                    if path.name != layouts._filename(key):
                        raise ValueError('Layout filename differs from key')
                digest = _sha(data)
                records[key] = dict(path=name, label=label, version=config['schema_version'], sha256=digest)
                converted = convert_config(config, _local_choices(decisions, key, digest))
                # Do not persist legacy reader normalization of view/edit groups.
                expected[name] = converted if name == CURRENT else dict(value, config=converted)
            elif path.parent == root/'profiles':
                key = value['key']
                if layouts._key_kind(key) not in ('steam', 'android', 'shortcut') or path.name != layouts._filename(key):
                    raise ValueError('Legacy game filename differs from key')
                if type(value['version']) is not int:
                    raise ValueError('Invalid legacy game envelope version')
                validate_file(dict(value, config=migrate(value['config'])))
                legacy[name] = dict(key=key, version=value['config']['schema_version'])
            elif name == 'pc-stream-selection.json':
                legacy[name] = dict(slot=PcProfiles(root).slot)
            else:
                migrate(value)
                legacy[name] = dict(version=value['schema_version'])
        except RoutingConflict as conflict:
            conflicts[key] = dict(records[key], hand=conflict.hand, component=conflict.component,
                                  options=conflict.options)
        except layouts.READ_ERRORS as error:
            errors[name] = str(error)
    if layouts.PC_KEY not in records:
        errors[layouts.PC_KEY] = 'Missing Last used record'
    if decisions.keys() - records.keys():
        errors['choices'] = 'Unknown decision keys: ' + repr(decisions.keys() - records.keys())
    if CALIBRATION not in originals and not errors:
        # Freeze the existing per-hand fallback before current.json becomes v5.
        try:
            expected[CALIBRATION] = dict(version=layouts.VERSION, hands=layouts.load_pc_calibration(root))
        except layouts.READ_ERRORS as error:
            errors[CALIBRATION] = str(error)
    report = dict(records=records, legacy=legacy, source_hashes=_hashes(originals),
                  conflicts=conflicts, errors=errors)
    return report, originals, expected


def inspect_library(root):
    """Report original record keys, file hashes, first conflict per record and errors."""
    return _scan(Path(root).resolve(strict=True), {})[0]


def _tree(folder):
    files = {}

    def visit(directory):
        for path in _plain(directory).iterdir():
            name = path.relative_to(folder).as_posix()
            if _plain(path).is_dir():
                visit(path)
            elif path.is_file() and path.stat().st_nlink == 1:
                files[name] = bounded(path, _limit(name))
            else:
                raise ValueError(f'Not an independent file: {path}')
    visit(folder)
    return files


def _verify_config(original, new):
    old = migrate(original)
    convert_config(new, {})  # Validate the v5 data read back from disk.
    if any(old[k] != new[k] for k in ('hands', 'selected_hand', 'output_mode')):
        raise ValueError('Changed physical hand settings or mode')
    for output, axis in old['axes'].items():
        target = new['axes'][output]
        if {k: v for k, v in axis.items() if k != 'enabled'} != target:
            raise ValueError('Changed tuning: ' + output)
        dead, end = axis['input_deadzone_deg'], axis['angle_range_deg']
        knots = [dead + x*(end-dead) for x, _ in axis['points']]
        angles = [0, max(0, dead-1e-8), dead, dead+1e-8, end, *knots,
                  *((a+b)/2 for a,b in zip(knots, knots[1:]))]
        for angle in angles:
            for signed in (angle, -angle):
                if not math.isclose(axis_response(axis, signed), axis_response(target, signed),
                                    rel_tol=0, abs_tol=1e-9):
                    raise ValueError('Changed curve response: ' + output)


def _verified_manifest(root, stage, decisions):
    report, originals, expected = _scan(root, decisions)
    if report['errors'] or report['conflicts']:
        raise MigrationError(report)
    if _hashes(_tree(stage/'backup')) != report['source_hashes']:
        raise ValueError('Backup and current source file hashes differ')
    actual = _tree(stage/'generation')
    if actual.keys() != expected.keys():
        raise ValueError('Generation inventory differs from source')
    for name, value in expected.items():
        if isinstance(value, bytes):
            if actual[name] != value:
                raise ValueError('Changed file: ' + name)
            continue
        loaded = layouts._decode(actual[name])
        if not _equal_json(loaded, value):
            raise ValueError('Changed record: ' + name)
        if name != CALIBRATION:
            old = layouts._decode(originals[name])
            _verify_config(old if name == CURRENT else old['config'],
                           loaded if name == CURRENT else loaded['config'])
    return dict(version=1, source=str(root), records=report['records'], legacy=report['legacy'],
                choices=decisions, source_hashes=report['source_hashes'],
                generation_hashes=_hashes(actual), verified=True)


def _read_manifest(stage):
    return layouts._decode(bounded(_plain(stage/MANIFEST), _limit(MANIFEST)))


def verify_library(root, staging, manifest):
    """Recompute from source, byte backup and decoded generation. Raise on mismatch."""
    root, stage = _paths(root, staging)
    if not _equal_json(_read_manifest(stage), manifest):
        raise ValueError('Stored manifest differs')
    if not _equal_json(_verified_manifest(root, stage, manifest['choices']), manifest):
        raise ValueError('Manifest differs from current file hashes or records')


def _write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def stage_library(root, staging, choices_by_key):
    """Stage once. Decisions are {record_key: {'sha256': hex, 'choices': per_hand}}.

    On conflict MigrationError.report carries the next unresolved choice per key.
    A retry verifies an existing stage; it never rewrites it, even after edits.
    """
    root, stage = _paths(root, staging)
    if not isinstance(choices_by_key, dict):
        raise ValueError('Expected decisions by record key')
    decisions = json.loads(json.dumps(choices_by_key, allow_nan=False))
    active = selected_root(root)
    if active not in (root, stage/'generation'):
        raise ValueError('Another generation is active; roll back first')
    if stage.exists():
        manifest = _read_manifest(stage)
        if manifest['choices'] != decisions:
            raise ValueError('Existing stage uses different choices')
        verify_library(root, stage, manifest)
        return manifest
    report, originals, expected = _scan(root, decisions)
    if report['errors'] or report['conflicts']:
        raise MigrationError(report)
    temp = Path(tempfile.mkdtemp(prefix='.hand-routing-', dir=stage.parent))
    try:
        for name, data in originals.items():
            _write_bytes(temp/'backup'/name, data)
        for name, value in expected.items():
            path = temp/'generation'/name
            if isinstance(value, bytes):
                _write_bytes(path, value)
            else:
                atomic_save(path, value, lambda _: None)
        manifest = _verified_manifest(root, temp, decisions)
        atomic_save(temp/MANIFEST, manifest, lambda _: None)
        if not _equal_json(_read_manifest(temp), manifest):
            raise ValueError('Manifest write failed verification')
        if os.name == 'posix':
            for directory, _, _ in os.walk(temp, topdown=False):
                _sync_directory(directory)
        temp.rename(stage)
        if os.name == 'posix':
            _sync_directory(stage.parent)
        return manifest
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def selected_root(root):
    """Return the config root shared by offline readers and writers. Fail closed."""
    root = Path(root).resolve(strict=True)
    try:
        pointer = layouts._decode(bounded(_plain(root/POINTER)))
    except FileNotFoundError:
        return root
    if not isinstance(pointer, dict) or set(pointer) != {'version', 'stage'} or pointer['version'] != 1:
        raise ValueError('Invalid migration pointer')
    if pointer['stage'] is None:
        return root
    _, stage = _paths(root, pointer['stage'])
    manifest = _read_manifest(stage)
    generation = _plain(stage/'generation')
    if manifest.get('source') != str(root) or manifest.get('verified') is not True or not generation.is_dir():
        raise ValueError('Missing selected generation or wrong source')
    return generation


def selected_pc_path(root):
    return layouts.pc_profile_path(selected_root(root))


def activate_library(root, staging, manifest):
    """Explicit offline switch. Verification never grants permission for a later switch."""
    root, stage = _paths(root, staging)
    if selected_root(root) not in (root, stage/'generation'):
        raise ValueError('Another generation is active; roll back first')
    verify_library(root, stage, manifest)
    atomic_save(root/POINTER, dict(version=1, stage=str(stage)), lambda _: None)


def rollback_library(root):
    """Select the original config directory without modifying either generation."""
    root = Path(root).resolve(strict=True)
    if _plain(root/POINTER).exists():
        atomic_save(root/POINTER, dict(version=1, stage=None), lambda _: None)


def prepare_release_storage(root):
    """Activate schema 5 before starting any production profile writer."""
    from core import defaults

    root = _plain(Path(root)).resolve()
    root.mkdir(parents=True, exist_ok=True)
    warning = ''
    selector = _plain(root/POINTER)
    try:
        if selected_root(root) != root:
            return ''
    except layouts.READ_ERRORS as error:
        warning = 'Old profiles not imported'
        # Preserve a regular but invalid selector before replacing it.
        if not selector.is_file():
            raise
        print(f'{warning}: {error}', flush=True)

    stages = _plain(root.with_name('.'+root.name+'-generations'))
    stages.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.prepare-', dir=stages) as tmp:
        if not warning and any(root.iterdir()):
            stage = Path(tmp)/'imported'
            try:
                manifest = stage_library(root, stage, {})
                verify_library(root, stage, manifest)
            except layouts.READ_ERRORS as error:
                warning = 'Old profiles not imported'
                print(f'{warning}: {error}', flush=True)
            else:
                final = stages/Path(tmp).name.lstrip('.')
                stage.rename(final)
                if os.name == 'posix':
                    _sync_directory(stages)
                activate_library(root, final, manifest)
                return ''

        clean = Path(tmp)/'clean'
        atomic_save(clean/CURRENT, defaults())
        layouts.Library(clean, view_groups=True)
        stage = Path(tmp)/'fresh'
        manifest = stage_library(clean, stage, {})
        verify_library(clean, stage, manifest)
        if selector.exists():
            _write_bytes(stage/'prior-selector.json', bounded(selector))
        atomic_save(stage/MANIFEST, dict(manifest, source=str(root)), lambda _: None)
        final = stages/Path(tmp).name.lstrip('.')
        stage.rename(final)
        if os.name == 'posix':
            _sync_directory(stages)
        atomic_save(selector, dict(version=1, stage=str(final)), lambda _: None)
        return warning
