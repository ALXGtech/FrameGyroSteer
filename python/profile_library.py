"""Durable working layouts and template snapshots. The panel owns all writes."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid

from core import axis_config, defaults, validate
from game_profiles import (LIMIT, SHORTCUT, SteamIdentity, bounded, new_profile, record, selection,
                           view_selection)
from multi import MOTION_AXES, migrate
from pc_stream_mode import PcProfiles, initial_pc_config
from settings import atomic_save, config_location, load, require_generation, unique_object


VERSION = 2
PC_KEY = 'pc:last'
PC_LABEL = 'PC Streaming / Last used'
LAST_USED_LABEL = 'Last used'
DIRECTORY = 'layouts-v2'
PC_CALIBRATION = 'pc-calibration.json'
MODES = ('gamepad', 'frame_controller', 'pc')
FIELDS = {'version', 'key', 'label', 'last_used', 'mode', 'source', 'edited', 'config', 'view', 'edit'}
LEGACY_FIELDS = {'version', 'key', 'config', 'view', 'edit'}
READ_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)
RECEIPT_LIMIT = 1024 * 1024


def _key_kind(key):
    if key == PC_KEY:
        return 'pc'
    if isinstance(key, str) and len(key) <= 256:
        kind, _, token = key.partition(':')
        if ((kind == 'steam' and re.fullmatch(r'[1-9][0-9]{0,9}', token)) or
                (kind == 'android' and re.fullmatch(r'[A-Za-z]\w*(?:\.[A-Za-z]\w*)+', token, re.ASCII)) or
                (kind == 'shortcut' and re.fullmatch(r'[A-Za-z0-9_-]+', token))):
            return kind
        if kind == 'template':
            try:
                if str(uuid.UUID(token)) == token:
                    return kind
            except ValueError:
                pass
    raise ValueError('Invalid profile key')


def _filename(key):
    return hashlib.sha256(key.encode('ascii')).hexdigest() + '.json'


def record_revision(row):
    """Fingerprint a detached storage record, never a presentation label."""
    return hashlib.sha256(json.dumps(row, sort_keys=True, allow_nan=False).encode()).hexdigest()


def pc_profile_path(config_dir):
    """Stable producer path; does not inspect or migrate the legacy selector."""
    return config_location(config_dir)[0]/DIRECTORY/_filename(PC_KEY)


def _text(label, limit=256):
    if (not isinstance(label, str) or not label.strip() or len(label) > limit or
            any(unicodedata.category(ch) in ('Cc', 'Cs') for ch in label)):
        raise ValueError('Invalid profile label')
    return label


def _template_name(name):
    if not isinstance(name, str) or any(unicodedata.category(ch) in ('Cc', 'Cs') for ch in name):
        raise ValueError('Invalid template name')
    return _text(unicodedata.normalize('NFC', name).strip(), 60)


def _tuning(config, view, edit, view_groups):
    config = axis_config(config)
    if view_groups or config['schema_version'] == 5:
        for hand in config['hands'].values():
            hand['calibration'] = None
        return dict(config=config, view=selection(config, view), edit=selection(config, edit))
    return record(config, view, edit)


def _validate_record(value, key, *, writing=False, view_groups=True):
    kind = _key_kind(key)
    if (not isinstance(value, dict) or set(value) != FIELDS or
            type(value['version']) is not int or value['version'] != VERSION or value['key'] != key):
        raise ValueError('Invalid v2 profile envelope or key')
    label = _text(value['label'])
    if kind == 'template' and label != _template_name(label):
        raise ValueError('Invalid template name')
    if (type(value['last_used']) not in (int, float) or not 0 <= value['last_used'] <= 253402300799
            or type(value['edited']) is not bool or value['mode'] not in MODES):
        raise ValueError('Invalid profile metadata')
    source = value['source']
    if source is not None:
        if not isinstance(source, dict) or set(source) != {'key', 'label'} or source['key'] == key:
            raise ValueError('Invalid profile source')
        _key_kind(source['key'])
        _text(source['label'])
    try:
        result = dict(deepcopy(value), **_tuning(value['config'], value['view'], value['edit'], view_groups))
    except (TypeError, KeyError, AttributeError, OverflowError, RecursionError) as error:
        raise ValueError('Invalid profile tuning') from error
    if not writing and any(h['calibration'] is not None for h in value['config']['hands'].values()):
        raise ValueError('Profile tuning contains physical calibration')
    mode = value['mode']
    if ((kind == 'pc' and (mode != 'pc' or label != PC_LABEL)) or
            (kind not in ('pc', 'template') and mode != result['config']['output_mode'])):
        raise ValueError('Profile mode differs from its destination')
    return result


def read_pc_record(value):
    """Validate decoded producer input with the same rules as the library."""
    return _validate_record(value, PC_KEY)


def compose_calibration(config, current):
    """Combine durable tuning with physical calibration from current.json."""
    config = axis_config(config)
    for side in ('left', 'right'):
        config['hands'][side]['calibration'] = deepcopy(current['hands'][side]['calibration'])
    return validate(config)


def load_current(path):
    try:
        current, error = load(path)
    except (OverflowError, RecursionError) as exc:
        raise ValueError(f'Current calibration could not load ({path}): {exc}') from exc
    if error:
        raise ValueError(f'Current calibration could not load ({path}): {error}')
    return current


def pc_calibration_path(config_dir):
    # Raw path: offline verification compares original and staged calibration.
    return Path(config_dir)/DIRECTORY/PC_CALIBRATION


def compose_pc_calibration(config, calibration):
    current = {'hands': {side: {'calibration': value} for side, value in calibration.items()}}
    return compose_calibration(config, current)


def cloned_record(dst, src, used_at, *, view_groups=True):
    """Copy tuning only; the caller owns the destination generation and commit."""
    if dst['key'] == src['key']:
        raise ValueError('A layout cannot clone itself')
    tuning = _tuning(src['config'], src['view'], src['edit'], view_groups)
    tuning['config']['output_mode'] = dst['config']['output_mode']
    return dict(deepcopy(dst), **tuning, last_used=used_at, edited=False,
                source={'key': src['key'], 'label': src['label']})


def _decode(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_object)


def _save(path, value, limit=LIMIT):
    # Match settings.atomic_save formatting, including CRLF expansion on Windows.
    text = json.dumps(value, indent=2, allow_nan=False) + '\n'
    if len(text.replace('\n', os.linesep).encode('utf-8')) > limit:
        raise ValueError(f'{path.name} exceeds size limit')
    atomic_save(path, value, lambda _: None)


def _envelope(key, label, used_at, mode, config, view, edit):
    return dict(version=VERSION, key=key, label=label, last_used=used_at, mode=mode, source=None,
                edited=False, config=config, view=view, edit=edit)


def _legacy_label(key, steam):
    if key.startswith('steam:'):
        appid = key.split(':')[1]
        for library in ('.local/share/Steam', '.steam/steam'):
            path = steam.home/library/'steamapps'/f'appmanifest_{appid}.acf'
            try:
                data = bounded(path).decode('utf-8')
                ids = re.findall(r'^\s*"appid"\s+"([0-9]+)"', data, flags=re.M)
                names = re.findall(r'^\s*"name"\s+"((?:[^"\\\r\n]|\\["\\])+)"', data, flags=re.M)
                if ids == [appid] and len(names) == 1:
                    return _text(' '.join(re.sub(r'\\(["\\])', r'\1', names[0]).split())[:96])
            except (OSError, ValueError):
                pass
        return key
    try:
        paths = steam.files()
    except OSError:
        return key
    labels = set()
    for path in paths:
        try:
            for item in steam.shortcuts(path):
                label = ' '.join(item.get('appname', '').split())[:96]
                identity = steam(dict(appid=item['appid'], name=label, app_type=SHORTCUT))
                if label and identity and identity.key == key:
                    labels.add(_text(label))
        except READ_ERRORS:
            continue
    return labels.pop() if len(labels) == 1 else key


def _validate_calibration(calibration):
    if not isinstance(calibration, dict) or set(calibration) != {'left', 'right'}:
        raise ValueError('Invalid PC calibration hands')
    config = defaults()
    for side, data in calibration.items():
        config['hands'][side]['calibration'] = data
    migrate(config)
    return calibration


def _receipt(value):
    if (not isinstance(value, dict) or set(value) != {'version', 'inputs', 'errors', 'selected_calibration'}
            or type(value['version']) is not int or value['version'] != VERSION or
            not isinstance(value['inputs'], dict) or not isinstance(value['errors'], dict) or
            any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v) for v in value['inputs'].values()) or
            any(not isinstance(v, str) for v in value['errors'].values())):
        raise ValueError('Invalid layout migration receipt')
    calibration = value['selected_calibration']
    if calibration is not None:
        _validate_calibration(calibration)
    return value


def _read_pc_calibration(path):
    value = _decode(bounded(path))
    if (not isinstance(value, dict) or set(value) != {'version', 'hands'} or
            type(value['version']) is not int or value['version'] != VERSION):
        raise ValueError('Invalid PC calibration envelope')
    return _validate_calibration(value['hands'])


def load_pc_calibration(config_dir):
    """Read dedicated calibration, or use selected legacy values with per-hand fallback."""
    path = pc_calibration_path(config_dir)
    try:
        return _read_pc_calibration(path)
    except FileNotFoundError:
        pass
    except READ_ERRORS as error:
        raise ValueError(f'PC calibration could not load ({path}): {error}') from error
    try:
        selected = _receipt(_decode(bounded(path.parent/'migration.json', RECEIPT_LIMIT)))['selected_calibration']
    except FileNotFoundError:
        selected = None
    except READ_ERRORS as error:
        raise ValueError(f'PC calibration migration receipt could not load: {error}') from error
    hands = dict(selected) if selected is not None else dict(left=None, right=None)
    if None in hands.values():
        current = load_current(Path(config_dir)/'current.json')
        for side, data in hands.items():
            if data is None:
                hands[side] = current['hands'][side]['calibration']
    return hands


class Library:
    """One synchronous writer, with detached records; call off the input loop."""

    pc_profile_path = staticmethod(pc_profile_path)

    def __init__(self, config_dir, saved=None, view_groups=False):
        self.config_dir, self.hand_routes = config_location(config_dir)
        self.root = self.config_dir/DIRECTORY
        self.receipt_path = self.root/'migration.json'
        self.view_groups = view_groups
        try:
            data = bounded(self.receipt_path, RECEIPT_LIMIT)
        except FileNotFoundError:
            if self.hand_routes:
                raise ValueError('Missing selected layout migration receipt')
            receipt = self._migrate(defaults() if saved is None else saved)
        except READ_ERRORS as error:
            raise ValueError(f'Layout migration receipt could not load: {error}') from error
        else:
            try:
                receipt = _receipt(_decode(data))
            except READ_ERRORS as error:
                raise ValueError(f'Invalid layout migration receipt: {error}') from error
        self.errors = dict(receipt['errors'])
        self.legacy_pc_calibration = deepcopy(receipt['selected_calibration'])
        if self.hand_routes:
            self._seed_template('Base Steering', ('Left_X',), ('Left_X',), 90.)
            self._seed_template('Base Flying', ('Left_X', 'Left_Y'), (), 60.)
            self._seed_template('Base Space Flight', ('Left_X', 'Left_Y'), ('Right_X', 'Right_Y'), 60.)

    def _seed_template(self, label, left, right, angle_range_deg):
        # Separate from legacy migration: existing v5 libraries already have its receipt.
        slug = label.lower().replace(' ', '-')
        marker = self.root/f'.{slug}-v1-seeded'
        if os.path.lexists(marker):
            return
        key = f'template:{uuid.uuid5(uuid.NAMESPACE_URL, "framegyrosteer/builtin/" + slug)}'
        if not os.path.lexists(self.path(key)) and not any(
                row['label'].casefold() == label.casefold() for row in self.rows()[1]):
            config = new_profile(hand_routes=True)['config']
            for hand, outputs in [('left', left), ('right', right)]:
                axes = dict.fromkeys('XYZ')
                axes.update(zip('XY', outputs))
                config['routes'][hand].update(axes=axes, activation='grip', grip_mode='hold')
            view = list(dict.fromkeys(left + right))
            for axis in view:
                config['axes'][axis].update(angle_range_deg=angle_range_deg, anti_deadzone=.10, base_preset='linear',
                                            points=[[0., 0.], [.5, .5], [1., 1.]], curve_smooth=False)
            self.commit_record(key, _envelope(key, label, 0, 'gamepad', config, view, view[:1]))
        # Mark skips too: a later user rename or deletion must not resurrect the seed.
        _save(marker, True)

    @property
    def pc_path(self):
        return self.path(PC_KEY)

    def path(self, key):
        _key_kind(key)
        return self.root/_filename(key)

    def _read(self, path, key=None):
        value = _decode(bounded(path))
        require_generation(value['config'], self.hand_routes)
        if key is None:
            key = value.get('key') if isinstance(value, dict) else None
            if self.path(key) != path:
                raise ValueError('Profile filename differs from key')
        return _validate_record(value, key, view_groups=self.view_groups)

    def read_record(self, key):
        try:
            return self._read(self.path(key), key)
        except FileNotFoundError:
            return None
        except (OverflowError, RecursionError) as error:
            raise ValueError(f'Invalid profile data for {key}: {error}') from error

    def pc_config(self):
        row = self.read_record(PC_KEY)
        if row is None:
            raise ValueError('PC Streaming layout is missing; restore it from backup')
        return compose_pc_calibration(row['config'], load_pc_calibration(self.config_dir))

    def commit_pc_calibration(self, calibration):
        path = pc_calibration_path(self.config_dir)
        try:
            _read_pc_calibration(path)  # Do not overwrite unreadable user data.
        except FileNotFoundError:
            pass
        data = _validate_calibration(deepcopy(calibration))
        _save(path, dict(version=VERSION, hands=data))
        return data

    def rows(self):
        layouts, templates = [], []
        for path in self.root.glob('*.json'):
            if path == self.receipt_path or path.name == PC_CALIBRATION:
                continue
            try:
                row = self._read(path)
            except READ_ERRORS as error:
                self.errors[path.name] = str(error)
            else:
                self.errors.pop(path.name, None)
                (templates if row['key'].startswith('template:') else layouts).append(row)
        layouts.sort(key=lambda r: (r['key'] != PC_KEY, -r['last_used'], r['key']))
        templates.sort(key=lambda r: (r['label'].casefold(), r['key']))
        if not layouts or layouts[0]['key'] != PC_KEY:
            self.errors.setdefault(self.pc_path.name, 'PC Streaming layout is missing; restore it from backup')
        return layouts, templates

    def commit_record(self, key, value):
        """Return a detached, normalized copy only after atomic_save succeeds."""
        path = self.path(key)
        require_generation(value['config'], self.hand_routes)
        self.read_record(key)  # Never replace unreadable user data with a new record.
        row = _validate_record(value, key, writing=True, view_groups=self.view_groups)
        _save(path, row)
        return row

    def _unique_template_name(self, name, exclude=None):
        label = _template_name(name)
        if any(label.casefold() == row['label'].casefold() and row['key'] != exclude for row in self.rows()[1]):
            raise ValueError('A template with that name already exists')
        return label

    def create_template(self, name, value):
        label = self._unique_template_name(name)
        key = f'template:{uuid.uuid4()}'
        return self.commit_record(key, _envelope(key, label, time.time(), value['mode'],
                                                 value['config'], value['view'], value['edit']))

    def _template(self, key):
        if _key_kind(key) != 'template':
            raise ValueError('Expected a template key')
        row = self.read_record(key)
        if row is None:
            raise ValueError('Template is missing')
        return row

    def overwrite_template(self, key, value, name=None, *, expected=None):
        previous = self._template(key)
        if expected is not None and previous != expected:
            raise ValueError('Template changed; reopen the library')
        label = previous['label'] if name is None else self._unique_template_name(name, exclude=key)
        return self.commit_record(key, _envelope(key, label, time.time(), value['mode'],
                                                 value['config'], value['view'], value['edit']))

    def delete_template(self, key):
        self._template(key)
        self._remove(key)

    def delete_layout(self, key):
        if _key_kind(key) not in ('steam', 'android', 'shortcut'):
            raise ValueError('Only game layouts can be deleted')
        if self.read_record(key) is None:
            raise ValueError('Game layout is missing')
        self._remove(key)

    def _remove(self, key):
        self.path(key).unlink()
        if os.name == 'posix':
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _migrate(self, saved):
        inputs, errors = {}, {}

        def legacy(path):
            data = bounded(path)
            name = path.relative_to(self.config_dir).as_posix()
            inputs[name] = hashlib.sha256(data).hexdigest()
            return _decode(data), max(0, path.stat().st_mtime)

        # Complete and validate the selected slot first. A broken selector or explicit
        # missing slot cannot be interpreted as a request for default tuning.
        paths = {slot: PcProfiles.slot_path(self.config_dir, slot) for slot in PcProfiles.slots}
        selector = self.config_dir/'pc-stream-selection.json'
        numbered = [path for slot, path in paths.items() if slot != 'default']
        selected = None
        path = selector
        try:
            try:
                choice, _ = legacy(selector)
            except FileNotFoundError:
                pass
            else:
                if not isinstance(choice, dict) or set(choice) != {'slot'} or choice['slot'] not in PcProfiles.slots:
                    raise ValueError('invalid slot selection')
                selected = choice['slot']
            slot = selected or 'default'
            path = paths[slot]
            try:
                raw, used_at = legacy(path)
            except FileNotFoundError:
                if selected is not None or any(p.exists() for p in numbered):
                    raise
                config, used_at, calibration = initial_pc_config(saved), time.time(), None
            else:
                config = migrate(raw)
                calibration = {side: hand['calibration'] for side, hand in config['hands'].items()}
        except READ_ERRORS as error:
            raise ValueError(f'PC Streaming migration needs recovery ({path.name}): {error}') from error

        def pc_row(key, label, config, used_at):
            return _validate_record(_envelope(key, label, used_at, 'pc', config, MOTION_AXES, []),
                                    key, writing=True, view_groups=self.view_groups)

        pc = pc_row(PC_KEY, PC_LABEL, config, used_at)
        rows = [pc]
        tunings = [pc['config']]
        for other, path in paths.items():
            if other == slot:
                continue
            try:
                raw, used_at = legacy(path)
                label = 'Legacy PC ' + ('Default' if other == 'default' else other)
                key = f'template:{uuid.uuid5(uuid.NAMESPACE_URL, "framegyrosteer/legacy-pc/" + other)}'
                row = pc_row(key, label, raw, used_at)
                if row['config'] not in tunings:
                    rows.append(row)
                    tunings.append(row['config'])
            except FileNotFoundError:
                continue
            except READ_ERRORS as error:
                errors[path.name] = str(error)

        steam = SteamIdentity()
        for path in sorted((self.config_dir/'profiles').glob('*.json')):
            try:
                raw, used_at = legacy(path)
                if (not isinstance(raw, dict) or set(raw) != LEGACY_FIELDS or
                        type(raw['version']) is not int or raw['version'] != 1):
                    raise ValueError('Invalid v1 profile envelope')
                key = raw['key']
                if _key_kind(key) not in ('steam', 'android', 'shortcut') or path.name != _filename(key):
                    raise ValueError('Legacy profile filename differs from game key')
                config = migrate(raw['config'])
                row = _envelope(key, _legacy_label(key, steam), used_at, config['output_mode'],
                                config, raw['view'], raw['edit'])
                rows.append(_validate_record(row, key, writing=True, view_groups=self.view_groups))
            except READ_ERRORS as error:
                errors[path.relative_to(self.config_dir).as_posix()] = str(error)

        # Receipt is the completion marker. A retry only fills missing records and
        # never rewrites a good record left by an interrupted migration.
        for row in rows:
            if self.read_record(row['key']) is None:
                self.commit_record(row['key'], row)
        receipt = dict(version=VERSION, inputs=inputs, errors=errors, selected_calibration=calibration)
        _save(self.receipt_path, _receipt(receipt), RECEIPT_LIMIT)
        return receipt
