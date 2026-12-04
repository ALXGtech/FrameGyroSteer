"""Native FGS library dialog. UI-thread reducer; no storage or OpenVR calls.

While is_open, route all pointer, scroll, and key events here, not to the
dashboard. Cancel any dashboard gesture before open(). Compose render() last.
Commands carry the open-time destination/revision; the owner must validate them
again before writing. Acknowledge writes with accept() or report_error().

Tuple payloads after (action, destination, revision):
    clone               source_key (layout or template)
    create_template     name, frozen_destination_record_or_None
    overwrite_template  template_key [, explicit_new_name if allow_rename]
    delete_template     template_key
    delete_layout       layout_key
    keyboard            request_id, initial_text [, prompt, draft_limit]

The owner supplies fresh records on template-write or layout-delete acknowledgement and handles
keyboard display/hide. Route drafts to keyboard_preview(), completion to keyboard_result().
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import math
import unicodedata

from PIL import Image, ImageColor, ImageDraw

from core import PRESETS, base
from ui import AMBER, BG, BLUE, DIM, FG, H, PANEL, W, fonts


COLUMN, CARD, LINE, ROW = '#20252D', '#313A46', '#465161', '#29333F'
MUTED_CARD, HOVER_CARD, ERROR = '#293441', '#394C5E', '#FF797D'
PC_KEY, PC_LABEL = 'pc:last', 'PC Streaming / Last used'
LAST_USED_LABEL = 'Last used'
_DEFAULT_ACTIVE = object()
MODES = {'gamepad': 'Standalone Gamepad', 'frame_controller': 'Standalone Frame Controller',
         'pc': 'PC Streaming', 'template': 'Template'}
AXES = {'Left_X': 'LX', 'Left_Y': 'LY', 'Right_X': 'RX', 'Right_Y': 'RY',
        'Left_Z': 'LZ', 'Right_Z': 'RZ'}
NAME_LIMIT = 60


@dataclass(frozen=True)
class Box:
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def center(self):
        return (self.x0 + self.x1) // 2, (self.y0 + self.y1) // 2

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def pixels(self):
        return self.x0, self.y0, self.x1 - 1, self.y1 - 1

    def contains(self, x, y):
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def overlaps(self, other):
        return (max(self.x0, other.x0) < min(self.x1, other.x1)
                and max(self.y0, other.y0) < min(self.y1, other.y1))


@dataclass(frozen=True)
class Control:
    action: str
    rect: Box
    key: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class Dialog:
    action: str
    key: str | None = None
    label: str = ''
    snapshot: dict | None = None


@dataclass
class Press:
    target: Control | None
    column: int | None
    x: float
    y: float
    offset: int
    dragged: bool = False
    gesture: str = 'card'


LIBRARY = Box(100, 240, 1500, 840)
COLUMNS = (Box(118, 329, 692, 762), Box(706, 329, 1482, 762))
ROWS_TOP, ROW_HEIGHT, PITCH, VISIBLE = 398, 84, 92, 4
GUTTER = 24
FILTER = Box(706, 257, 1406, 305)
FILTER_CLEAR = Box(1277, 259, 1404, 303)
ACTIVE = '#9BC8AE'
COMPARE = Box(310, 340, 1290, 740)
AFTER_NAME = Box(818, 513, 1156, 557)
CHANGES = Box(342, 651, 932, 726)
CHANGE_PITCH = 25
NAME_DIALOG = CONFIRM_DIALOG = Box(270, 253, 1330, 817)
CONFIRM_BODY = Box(320, 424, 1280, 636)
DELETE_TITLE_Y, DELETE_SUMMARY_HEIGHT = 432, 66
NAME_FIELD = Box(302, 640, 1298, 692)
CANCEL = Box(936, 743, 1066, 787)
CONFIRM = Box(1082, 743, 1298, 787)
STALE = 'Active profile changed. Close and reopen the library.'


def _label(row):
    return LAST_USED_LABEL if row['key'] == PC_KEY else row['label']


def _curve_name(axis):
    preset = axis.get('base_preset')
    if preset in PRESETS and any(abs(y - base(preset, x)) > 1e-6 for x, y in axis['points']):
        return 'Custom'
    return preset and preset.title()


def _tuning_parts(row):
    axes = row['config']['axes']
    routes = row['config'].get('routes')
    assigned = ({k for route in routes.values() for k in route['axes'].values()} if routes is not None
                else {k for k in axes if axes[k]['enabled']})
    enabled = [axes[k] for k in AXES if k in assigned]
    if enabled:
        names = ', '.join(AXES[k] for k in AXES if k in assigned)
        ranges = {a['angle_range_deg'] for a in enabled}
        adzs = {a['anti_deadzone'] for a in enabled}
        angle = f'{next(iter(ranges)):g}\u00b0' if len(ranges) == 1 else 'Mixed range'
        adz = f'{next(iter(adzs)) * 100:g}%' if len(adzs) == 1 else 'Mixed'
        presets = {_curve_name(a) for a in enabled}
        curve = ''
        if None not in presets:
            curve = next(iter(presets)) + ' curve' if len(presets) == 1 else 'Mixed curves'
        return names, curve, angle, adz
    return 'No enabled axes', '', '', ''


def row_summary(row):
    """Return (full name, enabled-axis tuning, mode/source and local last-use time)."""
    names, curve, angle, adz = _tuning_parts(row)
    tuning = ' / '.join(filter(None, (names, curve, angle, 'Anti-DZ '+adz if adz else '')))
    detail = MODES[row['mode']]
    if row['mode'] == 'template' and row['source']:
        detail = row['source']['label']
    try:
        used = datetime.fromtimestamp(row['last_used']).strftime('%Y-%m-%d %H:%M')
    except (OSError, OverflowError, ValueError):
        used = 'Unknown time'
    return _label(row), tuning, f'{detail} / {used}'


def _width(font, text):
    left, _, right, _ = font.getbbox(text)
    return max(font.getlength(text), right) - min(0, left)


@lru_cache(maxsize=512)
def _ellipsis(font, text, width):
    if _width(font, text) <= width:
        return text
    suffix = '\u2026'
    if _width(font, suffix) > width:
        return ''
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _width(font, text[:mid].rstrip() + suffix) <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + suffix


def _wrap(font, text, width):
    """Pixel wrap, preferring word boundaries but never dropping a wide name."""
    lines = []
    while text:
        end = 1
        while end <= len(text) and _width(font, text[:end]) <= width:
            end += 1
        if end > len(text):
            return lines + [text]
        split = text.rfind(' ', 0, end)
        if split <= 0:
            split = max(1, end - 1)
        lines.append(text[:split].rstrip())
        text = text[split:].lstrip()
    return lines


class LibraryPanel:
    def __init__(self, font_map=None):
        self.f = font_map if font_map is not None else fonts()
        self._keyboard_sequence = 0
        self.close()

    def open(self, layouts, templates, destination, revision, writable=True, *,
             destination_label=None, destination_record=None, read_only_reason=None,
             active_key=_DEFAULT_ACTIVE, source_label=None, allow_rename=False):
        """Start a session for a stable destination key and opaque revision.

        Use destination_record for live tuning/view/edit if the destination is
        missing from layouts or its current tuning is newer than the list.
        The panel takes its own copy. A read-only session may have destination=None.
        """
        self.close()
        self.is_open = True
        self._stale = False
        self.destination, self.revision = destination, revision
        self.active_key = destination
        self.allow_rename = allow_rename
        self.writable = bool(writable and destination is not None)
        self.read_only_reason = read_only_reason or 'Read only: active profile cannot be changed.'
        self._offset, self._wheel = [0, 0], [0., 0.]
        self._set_rows(layouts, templates)
        active = self._layouts.get(destination)
        self.destination_label = (LAST_USED_LABEL if destination == PC_KEY else
                                  destination_label or (active and _label(active)) or destination or 'Unknown game')
        self._snapshot = deepcopy(destination_record) if destination_record is not None else active
        self.destination_mode = MODES.get((active or self._snapshot or {}).get('mode'))
        # Older owners pass the preview source as active_key. Never use it for the badge.
        preview = active_key is not _DEFAULT_ACTIVE and active_key not in (None, destination)
        source = (self._templates.get(active_key) or self._layouts.get(active_key)) if preview else None
        source = source or (self._snapshot or {}).get('source')
        self.source_label = source_label or (source and _label(source))
        self._preview = preview

    def close(self):
        """Dismiss the session and discard its keyboard token and queued commands."""
        self.is_open = False
        self.query = ''
        self._commands = []
        self._writing = None
        self._layouts, self._templates = {}, {}
        self._snapshot = self._hover = None
        self.error = self.notice = ''
        self._dismiss_dialog()

    def _dismiss_dialog(self):
        self._dialog = self._press = self.keyboard_request_id = self.focus = None
        self.name_buffer = ''
        self.keyboard_field = None
        self._change_offset = self._change_wheel = 0

    def _set_rows(self, layouts, templates):
        if layouts is not None:
            self._layouts = {row['key']: deepcopy(row) for row in layouts}
        if templates is not None:
            self._templates = {row['key']: deepcopy(row) for row in templates}
        self._summaries = {key: row_summary(row) for rows in (self._layouts, self._templates)
                           for key, row in rows.items()}
        self._project()

    def _set_query(self, query):
        if self.query != query:
            self.query = query
            self._press = None
            self._offset, self._wheel = [0, 0], [0., 0.]
            self._project()

    def _project(self):
        terms = self.query.casefold().split()
        self._matches = [[key for key, row in rows.items()
                          if all(term in _label(row).casefold() for term in terms)]
                         for rows in (self._layouts, self._templates)]
        if PC_KEY in self._matches[0]:
            self._matches[0].remove(PC_KEY)
            self._matches[0].insert(0, PC_KEY)
        for column in range(2):
            self._scroll_to(column, self._offset[column])

    def take_commands(self):
        """Drain (action, destination, revision, ...) tuples, in event order."""
        commands, self._commands = self._commands, []
        return commands

    def check_context(self, destination, revision, writable=True):
        """Invalidate an open session on switch or loss of write permission."""
        if not self.is_open:
            return False
        if not self._stale and ((destination, revision) != (self.destination, self.revision)
                                or (self.writable and not writable)):
            self.report_error(STALE, stale=True)
        return not self._stale

    def report_error(self, message, *, stale=False):
        """Show a failed write in place. stale=True disarms all writes until reopen."""
        if not self.is_open:
            return
        self._writing = self._press = None
        self._commands.clear()
        if stale:
            self._stale = True
            self.writable = False
            self._dismiss_dialog()
        elif self._dialog and self._dialog.action != 'create_template':
            self.focus = 'no'
        self.error = str(message) or 'Storage operation failed.'

    def accept(self, layouts=None, templates=None, *, notice='Saved'):
        """Acknowledge a durable write: close after clone, otherwise refresh supplied lists."""
        if self._writing == 'clone':
            self.close()
        elif self._writing is not None:
            self._writing = None
            self._set_rows(layouts, templates)
            self._dismiss_dialog()
            self.error, self.notice = '', notice

    def _count(self, column):
        return len(self._matches[column])

    def _max_offset(self, column):
        return max(0, self._count(column) - VISIBLE)

    def _scroll_to(self, column, offset):
        self._offset[column] = max(0, min(offset, self._max_offset(column)))

    def _column_at(self, x, y):
        return next((i for i, b in enumerate(COLUMNS) if y >= ROWS_TOP and b.contains(x, y)), None)

    def _visible_keys(self, column):
        start = self._offset[column]
        keys = self._matches[column]
        if column == 0 and keys[:1] == [PC_KEY]:
            return [PC_KEY] + keys[start+1:start+VISIBLE]
        return keys[start:start + VISIBLE]

    def _library_controls(self):
        ready = self._writing is None and self.keyboard_request_id is None
        write = self.writable and ready
        field = Box(FILTER.x0, FILTER.y0, FILTER_CLEAR.x0, FILTER.y1) if self.query else FILTER
        result = [Control('close', Box(1432, 257, 1480, 305), enabled=ready),
                  Control('filter', field, enabled=ready and not self._stale),
                  Control('new_template', Box(1270, 783, 1480, 827), enabled=write)]
        if self.query:
            result.append(Control('clear_filter', FILTER_CLEAR, enabled=ready))
        for index, column in enumerate(COLUMNS):
            for i, key in enumerate(self._visible_keys(index)):
                y = ROWS_TOP + i * PITCH
                right = column.x1 - GUTTER
                game = not index and self._has_game_action(key)
                trash_x = right - 12 - 44
                action_x = trash_x - 128 if index else trash_x
                clone_end = action_x - 12 if index or game else right
                can_clone = write and (key != self.active_key or self._preview)
                result.append(Control('clone', Box(column.x0 + 12, y, clone_end, y + ROW_HEIGHT),
                                      key, can_clone))
                if index:
                    result.append(Control('overwrite_template', Box(action_x, y + 20, action_x + 120, y + 64), key, write))
                if index or game:
                    result.append(Control('delete_template' if index else 'delete_layout',
                                           Box(trash_x, y + 20, trash_x + 44, y + 64), key, write))
        return tuple(result)

    @staticmethod
    def _has_game_action(key):
        return key.startswith(('steam:', 'android:', 'shortcut:'))

    def controls(self):
        """Topmost controls only; disabled targets still describe visual geometry."""
        if not self.is_open:
            return ()
        if not self._dialog:
            return self._library_controls()
        enabled = self._writing is None and self.keyboard_request_id is None
        compare = self._dialog.action == 'overwrite_template'
        close = Control('dismiss', Box(1218, 364, 1266, 412) if compare else Box(1254, 277, 1302, 325), enabled=enabled)
        if self._dialog.action == 'create_template':
            return (close, Control('name', NAME_FIELD, enabled=enabled),
                    Control('cancel', CANCEL, enabled=enabled),
                    Control('save_template', CONFIRM, enabled=enabled))
        if compare:
            return (close, Control('name', AFTER_NAME, enabled=enabled and self.allow_rename),
                    Control('no', Box(944, 665, 1074, 709), enabled=enabled),
                    Control('yes', Box(1090, 665, 1258, 709), enabled=enabled))
        return (close, Control('no', CANCEL, enabled=enabled), Control('yes', CONFIRM, enabled=enabled))

    def scroll(self, x, y, delta):
        """Consume wheel events; delta is in rows, positive means down."""
        if not self.is_open:
            return False
        column = self._column_at(x, y)
        if self._writing is not None or self.keyboard_request_id is not None or not math.isfinite(delta):
            return True
        if self._dialog and self._dialog.action == 'overwrite_template' and COMPARE.contains(x, y):
            self._press = None
            self._change_wheel += delta
            rows = int(self._change_wheel)
            self._change_wheel -= rows
            self._scroll_changes(self._change_offset + rows)
        elif not self._dialog and column is not None:
            if delta:
                self._press = None
            self._wheel[column] += delta
            rows = int(self._wheel[column])
            self._wheel[column] -= rows
            self._scroll_to(column, self._offset[column] + rows)
        return True

    def pointer(self, kind, x, y):
        """Handle a top-left pixel gesture; return True if the library owns it."""
        if not self.is_open:
            return False
        self._hover = x, y
        if kind == 'down':
            target = self._hit(x, y)
            ready = self._writing is None and self.keyboard_request_id is None
            column = self._column_at(x, y) if not self._dialog and ready else None
            self._press = Press(target, column, x, y, self._offset[column] if column is not None else 0)
            if ready and self._dialog and self._dialog.action == 'overwrite_template' and CHANGES.contains(x, y):
                self._press.gesture, self._press.offset = 'changes', self._change_offset
            if column is not None and (rail := self._rail(column)) and rail[0].contains(x, y):
                _, thumb = rail
                if not thumb.contains(x, y):
                    self._scroll_to(column, self._offset[column] + (VISIBLE if y >= thumb.y1 else -VISIBLE))
                self._press.gesture, self._press.offset = 'rail', self._offset[column]
        elif kind in ('move', 'up') and (press := self._press) is not None:
            if abs(x - press.x) >= 16 or abs(y - press.y) >= 16:
                press.dragged = True
            if press.dragged and press.gesture == 'changes':
                self._scroll_changes(press.offset + int((press.y - y) / CHANGE_PITCH))
            elif press.dragged and press.gesture == 'rail':
                track, thumb = self._rail(press.column)
                travel = (track.y1 - track.y0) - (thumb.y1 - thumb.y0)
                self._scroll_to(press.column, press.offset + round((y - press.y) * self._max_offset(press.column) / travel))
            elif press.dragged and press.column is not None:
                self._scroll_to(press.column, press.offset + int((press.y - y) / PITCH))
            if kind == 'up':
                self._press = None
                if not press.dragged and press.target and press.target == self._hit(x, y):
                    self._activate(press.target.action, press.target.key)
        return True

    def _hit(self, x, y):
        controls = self.controls()
        for c in controls:
            if c.rect.contains(x, y):
                return c if c.enabled else None
        # The action lane outside its buttons is part of the card. The gutter is not.
        column = self._column_at(x, y)
        if not self._dialog and column is not None and x < COLUMNS[column].x1 - GUTTER:
            return next((c for c in controls if c.action == 'clone' and c.enabled and
                         COLUMNS[column].x0 < c.rect.x0 <= x and c.rect.y0 <= y < c.rect.y1), None)
        return None

    def _emit(self, action, *args):
        self._commands.append((action, self.destination, self.revision, *args))

    def _write(self, action, *args):
        self.error = self.notice = ''
        self._writing = action
        self._emit(action, *args)

    def _activate(self, action, key=None):
        if action == 'close':
            self.close()
        elif action == 'clear_filter':
            self._set_query('')
        elif action in ('cancel', 'no', 'dismiss'):
            self.error = ''
            self._dismiss_dialog()
        elif action == 'clone':
            self._write('clone', key)
        elif action == 'new_template':
            self.error = ''
            self._dialog = Dialog('create_template', snapshot=deepcopy(self._snapshot))
            self.focus = 'name'
            base = unicodedata.normalize('NFC', self.destination_label).split(' [', 1)[0].strip()
            if self.destination == PC_KEY and self._snapshot and self._snapshot.get('source'):
                base = self._snapshot['source']['label']
            base = base or 'Template'
            base = ''.join(c for c in base if unicodedata.category(c) not in ('Cc', 'Cs')).strip() or 'Template'
            used = {unicodedata.normalize('NFC', row['label']).casefold() for row in self._templates.values()}
            for i in range(1, len(used)+2):
                suffix = '' if i == 1 else f' {i}'
                name = base[:NAME_LIMIT-len(suffix)].rstrip()+suffix
                if name.casefold() not in used:
                    self.name_buffer = name
                    break
        elif action in ('overwrite_template', 'delete_template', 'delete_layout'):
            self.error = ''
            rows = self._layouts if action == 'delete_layout' else self._templates
            self._dialog = Dialog(action, key, _label(rows[key]))
            self.focus = 'no'
            if action == 'overwrite_template':
                self.name_buffer = self._dialog.label
                self._changes = self._comparison_content()
        elif action == 'yes':
            if self._dialog.action == 'overwrite_template' and self.allow_rename:
                self._save_name()
            else:
                self._write(self._dialog.action, self._dialog.key)
        elif action in ('name', 'filter'):
            self.focus = self.keyboard_field = action
            self._keyboard_sequence += 1
            self.keyboard_request_id = self._keyboard_sequence
            self._keyboard_initial = self.query if action == 'filter' else self.name_buffer
            prompt = ('Filter games and templates', 256) if action == 'filter' else ()
            self._emit('keyboard', self.keyboard_request_id, self._keyboard_initial, *prompt)
        elif action == 'save_template':
            self._save_name()

    def _save_name(self):
        normalized = unicodedata.normalize('NFC', self.name_buffer)
        name = normalized.strip()
        if any(unicodedata.category(c) in ('Cc', 'Cs') for c in normalized):
            self.error = 'Names cannot contain control characters.'
        elif not name:
            self.error = 'Enter a name for this template.'
        elif len(name) > NAME_LIMIT:
            self.error = f'Use 1 to {NAME_LIMIT} characters.'
        elif any(row['key'] != self._dialog.key and name.casefold() == unicodedata.normalize('NFC', row['label']).casefold()
                 for row in self._templates.values()):
            self.error = 'Choose a unique template name.'
        elif self._dialog.action == 'overwrite_template':
            rename = (name,) if name != self._dialog.label else ()
            self._write('overwrite_template', self._dialog.key, *rename)
        else:
            self._write('create_template', name, deepcopy(self._dialog.snapshot))

    def _set_name(self, text):
        self.name_buffer, self.error = text, ''
        if self._dialog.action == 'overwrite_template':
            self._changes = self._comparison_content()
            self._scroll_changes(self._change_offset)

    def keyboard_preview(self, request_id, text):
        if self.keyboard_request_id is None or request_id != self.keyboard_request_id:
            return False
        if self.keyboard_field == 'filter':
            self._set_query(text)
        else:
            self._set_name(text)
        return True

    def keyboard_result(self, request_id, text=None, *, error=None):
        """Apply a matching system keyboard Done; None means Closed/cancel."""
        if self.keyboard_request_id is None or request_id != self.keyboard_request_id:
            return False
        if text is not None and not error:
            self.keyboard_preview(request_id, text)
        elif self.keyboard_field == 'name':
            self._set_name(self._keyboard_initial)
        if error:
            self.error = str(error)
        self.keyboard_request_id = self.keyboard_field = self._press = None
        return True

    def input_text(self, text):
        """Append pasted/text input for an offline adapter, never native char events."""
        if not self.is_open:
            return False
        if self._name_editable() and self.focus == 'name':
            self._set_name(self.name_buffer + text)
        elif not self._dialog and not self._stale and self.keyboard_request_id is None and self._writing is None:
            self._set_query(self.query + ''.join(ch for ch in text if ch.isprintable()))
        return True

    def _name_editable(self):
        return (self._dialog is not None and (self._dialog.action == 'create_template' or
                (self._dialog.action == 'overwrite_template' and self.allow_rename))
                and self.keyboard_request_id is None and self._writing is None)

    def key(self, key):
        if not self.is_open:
            return False
        if self._writing is not None:
            return True
        if key in ('Escape', 'Back'):
            if self.keyboard_request_id is not None:
                self.keyboard_result(self.keyboard_request_id)
                self._commands = [c for c in self._commands if c[0] != 'keyboard']
            elif self._dialog:
                self._activate('cancel')
            elif self.query:
                self._set_query('')
            else:
                self.close()
        elif self._dialog and self.keyboard_request_id is None:
            order = (('name', 'cancel', 'save_template') if self._dialog.action == 'create_template'
                     else ('no', 'yes', 'name') if self._name_editable() else ('no', 'yes'))
            if key in ('Tab', 'Shift+Tab'):
                self._press = None
                self.focus = order[(order.index(self.focus) + (1 if key == 'Tab' else -1)) % len(order)]
            elif key == 'Enter':
                self._press = None
                self._activate(self.focus)
            elif key == 'Backspace' and self._name_editable() and self.focus == 'name':
                self._set_name(self.name_buffer[:-1])
            elif len(key) == 1:
                self.input_text(key)
        elif not self._dialog and self.keyboard_request_id is None and not self._stale:
            if key == 'Backspace':
                self._set_query(self.query[:-1])
            elif len(key) == 1:
                self.input_text(key)
        return True

    def confirmation_lines(self):
        """Wrapped full target name for the current destructive action."""
        return self._confirmation()[0] if self._dialog and self._dialog.key is not None else []

    def confirmation_summary(self):
        if self._dialog and self._dialog.action in ('delete_layout', 'delete_template'):
            return self._summaries[self._dialog.key][1:]
        return ()

    def comparison_lines(self):
        """Describe what overwrite changes, even for outputs with no current route."""
        if not self._dialog or self._dialog.action != 'overwrite_template':
            return []
        if self._snapshot is None:
            return ['Current settings unavailable']
        before, after = self._templates[self._dialog.key]['config'], self._snapshot['config']
        lines = []

        def compare(label, old, new):
            if old != new:
                lines.append(f'{label}: {old} -> {new}')

        for key, label in AXES.items():
            old, new = before['axes'].get(key, {}), after['axes'].get(key, {})
            for field in sorted(old.keys() | new.keys()):
                if field == 'points':
                    if old.get(field) != new.get(field):
                        lines.append(f'{label}: curve points changed')
                else:
                    title = {'angle_range_deg': 'range (deg)', 'base_preset': 'preset',
                             'curve_smooth': 'round corners'}.get(field, field.replace('_', ' '))
                    compare(f'{label}: {title}', old.get(field), new.get(field))
        for section, kind in (('routes', 'hand'), ('sticks', 'stick')):
            a, b = before.get(section, {}), after.get(section, {})
            for side in sorted(a.keys() | b.keys()):
                label = f'{side.title()} {kind}'
                old, new = a.get(side, {}), b.get(side, {})
                for field in sorted(old.keys() | new.keys()):
                    if field == 'axes':
                        for component in 'XYZ':
                            first, last = (route.get(field, {}).get(component) for route in (old, new))
                            compare(f'{label} {component}', AXES.get(first, 'Off'), AXES.get(last, 'Off'))
                    else:
                        compare(f'{label} {field.replace("_", " ")}', old.get(field), new.get(field))
        return lines or ['No axis or routing changes']

    def _comparison_content(self):
        text = self.comparison_lines()
        # Preserve full identities when a card/header has had to shorten a name.
        if _width(self.f[19], self._dialog.label) > 314:
            text.append('Template: ' + self._dialog.label)
        if self.name_buffer != self._dialog.label and _width(self.f[19], self.name_buffer) > 314:
            text.append('After: ' + self.name_buffer)
        if _width(self.f[19], self._settings_from()) > 890:
            text.append('Settings from: ' + self.destination_label)
        return [line for item in text for line in _wrap(self.f[19], item, CHANGES.width - 40)]

    def _scroll_changes(self, offset):
        self._change_offset = max(0, min(offset, len(self._changes) - (CHANGES.y1 - CHANGES.y0) // CHANGE_PITCH))

    def _confirmation(self):
        dialog = self._dialog
        name = f'"{dialog.label}"'
        if dialog.action == 'overwrite_template':
            phrase = f'Overwrite {name} with the current settings from {self.destination_label}?'
            sizes = (24, 22, 19, 17)
            height = CONFIRM_BODY.y1 - CONFIRM_BODY.y0
        else:
            kind = 'layout' if dialog.action == 'delete_layout' else 'template'
            phrase = f'Delete {kind} {name}?'
            sizes = (34, 24, 22, 19, 17)
            height = CONFIRM_BODY.y1 - DELETE_TITLE_Y - DELETE_SUMMARY_HEIGHT
        for size in sizes:
            lines = _wrap(self.f[size], phrase, CONFIRM_BODY.width)
            if len(lines) * (size + 3) <= height:
                break
        return lines, size

    def render(self, image=None):
        """Composite the panel on a 1600x1080 RGB/RGBA frame without mutating it."""
        image = image if image is not None else Image.new('RGBA', (W, H), BG)
        if not self.is_open:
            return image
        if image.size != (W, H) or image.mode not in ('RGB', 'RGBA'):
            raise ValueError('LibraryPanel requires a 1600x1080 RGB or RGBA image')
        frame = self._dim(image, '#080e16', .62)
        self._draw_library(ImageDraw.Draw(frame))
        if self._dialog:
            frame = self._dim(frame, BG, .8)
            self._draw_dialog(ImageDraw.Draw(frame))
        return frame

    @staticmethod
    def _dim(image, color, opacity):
        if image.mode == 'RGB':
            return Image.blend(image, Image.new('RGB', image.size, color), opacity)
        return Image.alpha_composite(image, Image.new('RGBA', image.size, (*ImageColor.getrgb(color), round(255*opacity))))

    def _text(self, d, x, y, value, size, color=FG, width=None, anchor='lt'):
        font = self.f[size]
        if width is not None:
            value = _ellipsis(font, ' '.join(value.splitlines()), width)
        d.text((x, y), value, fill=color, font=font, anchor=anchor)

    def _box(self, d, box, fill, outline=LINE):
        d.rounded_rectangle(box.pixels, radius=6, fill=fill, outline=outline)

    def _button(self, d, control, label=None, focused=False, hover=True):
        r = control.rect
        over = hover and self._hover is not None and r.contains(*self._hover)
        primary = control.action in ('save_template', 'new_template')
        danger = control.action == 'yes'
        fill = BLUE if primary else '#442F36' if danger else COLUMN if control.action == 'name' else CARD
        edge = None if primary or danger else LINE
        self._box(d, r, fill if control.enabled else MUTED_CARD, BLUE if control.enabled and (focused or over) else edge)
        color = DIM if not control.enabled else BG if primary else ERROR if danger else FG
        if control.action in ('close', 'dismiss'):
            x, y = r.center
            for sign in (-1, 1):
                d.line((x-8, y-8*sign, x+8, y+8*sign), fill=color, width=2)
        elif label is None:
            x, y = r.center
            d.line([(x-10, y-7), (x+10, y-7)], fill=color, width=2)
            d.line([(x-4, y-8), (x-4, y-11), (x+4, y-11), (x+4, y-8)], fill=color, width=2)
            d.line([(x-7, y-4), (x-6, y+10), (x+6, y+10), (x+7, y-4)], fill=color, width=2)
            for dx in (-2, 2):
                d.line([(x+dx, y-2), (x+dx, y+6)], fill=color, width=1)
        elif control.action == 'name':
            self._text(d, r.x0 + 16, r.center[1]+6, label, 19, color, r.width - 32, 'ls')
        else:
            self._text(d, *r.center, label, 17, color, r.width - 10, 'mm')

    def _draw_library(self, d):
        self._box(d, LIBRARY, PANEL)
        self._text(d, 122, 287, 'Clone settings', 34, anchor='ls')
        mode = self.destination_mode
        context = f'Copy to: {self.destination_label}' + (f'   /   {mode}' if mode else '')
        source = 'From: ' + self.source_label if self.source_label else ''
        combined = context + ('   /   ' + source if source else '')
        if _width(self.f[19], combined) <= 570:
            context = combined
        elif source:
            self._text(d, FILTER.x0, 324, source, 17, DIM, FILTER.width, 'ls')
        self._text(d, 122, 316, context, 19, DIM, 570, 'ls')
        for index, b in enumerate(COLUMNS):
            self._box(d, b, COLUMN, COLUMN)
            title, caption, empty = (('Templates', 'Saved by you', 'No templates yet.') if index else
                                     ('Game layouts', 'Saved automatically', 'No game layouts yet.'))
            filtering = bool(self.query.strip())
            if filtering:
                total = len(self._templates if index else self._layouts)
                caption = f'Showing {self._count(index)} of {total}'
                empty = 'No matching templates' if index else 'No matching game layouts'
            self._text(d, b.x0 + 14, 363, title, 30, anchor='ls')
            self._text(d, b.x0 + 14, 386, caption, 17, AMBER if filtering else DIM, anchor='ls')
            if not self._count(index):
                self._text(d, b.x0 + 24, 454, empty, 19, anchor='ls')
            self._draw_scrollbar(d, index)
        d.line((118, 773, 1481, 773), fill=LINE)
        footer_error = self.error if not self._dialog else ''
        status = (footer_error or ('Saving...' if self._writing and not self._dialog else '') or self.notice or
                   (f'Clone opens a working copy. Edits save to {self.destination_label}.' if self.writable else self.read_only_reason))
        self._text(d, 122, 811, status, 19, ERROR if footer_error else DIM, 1130, 'ls')
        labels = {'clear_filter': 'Clear filter', 'new_template': '+ New template', 'overwrite_template': 'Overwrite'}
        for control in self._library_controls():
            if control.action == 'clone':
                self._draw_row(d, control)
            elif control.action == 'filter':
                filtering = bool(self.query.strip())
                color = AMBER if filtering else DIM
                self._box(d, FILTER, '#342E28' if filtering else COLUMN, color if filtering else LINE)
                d.ellipse((723, 271, 738, 286), outline=color, width=2)
                d.line((736, 284, 744, 292), fill=color, width=2)
                if filtering:
                    self._text(d, 758, 288, 'FILTER ON', 17, AMBER, anchor='ls')
                    self._text(d, 861, 289, self.query, 19, FG, 401, 'ls')
                else:
                    self._text(d, 758, 288, 'Type to filter games and templates', 19, DIM, anchor='ls')
            else:
                self._button(d, control, labels.get(control.action), hover=self._dialog is None)

    def _rail(self, column):
        if not (maximum := self._max_offset(column)):
            return None
        box = COLUMNS[column]
        top = ROWS_TOP + (PITCH if column == 0 and self._matches[0][:1] == [PC_KEY] else 0)
        bottom = ROWS_TOP + (VISIBLE - 1) * PITCH + ROW_HEIGHT
        x0, x1 = box.x1 - 14, box.x1 - 7
        length = bottom - top
        thumb = max(24, round(length * (VISIBLE - (top != ROWS_TOP)) / (maximum + VISIBLE - (top != ROWS_TOP))))
        y = top + round((length - thumb) * self._offset[column] / maximum)
        return Box(x0, top, x1+1, bottom), Box(x0, y, x1+1, y+thumb)

    def _draw_scrollbar(self, d, column):
        if rail := self._rail(column):
            self._box(d, rail[0], '#303945', None)
            self._box(d, rail[1], DIM, None)

    def _draw_row(self, d, control):
        r = control.rect
        active = control.key == self.active_key
        over = self._dialog is None and self._hover is not None and r.contains(*self._hover) and control.enabled
        column = COLUMNS[int(control.key in self._templates)]
        card = Box(r.x0, r.y0, column.x1 - GUTTER, r.y1)
        self._box(d, card, HOVER_CARD if over else ROW, BLUE if over else LINE)
        label, tuning, _ = self._summaries[control.key]
        action_x = card.x1 - 56 if r.x1 == card.x1 else r.x1 + 12
        x, width = r.x0 + 12, action_x - 110 - (r.x0 + 12)
        self._text(d, x, r.y0 + 32, label, 19, FG, width, 'ls')
        summary = tuning.replace(' / ', '  /  ')
        if control.key in self._layouts:
            row = self._layouts[control.key]
            mode = MODES[row['mode']]
            axes = tuning.partition(' / ')[0]
            if control.key == PC_KEY:
                source = self.source_label if active else (row.get('source') or {}).get('label')
                if source or axes != 'No enabled axes':
                    summary = mode + '  /  ' + ('From: '+source if source else axes)
            elif _width(self.f[17], summary) > width:
                summary = mode.removeprefix('Standalone ') + '  /  ' + axes
        self._text(d, x, r.y0 + 62, summary, 17, DIM, width, 'ls')
        if r.x1 != card.x1:
            d.line((r.x1, r.y0+16, r.x1, r.y0+67), fill=LINE)
        status = 'Active' if active else 'Open' if control.key == PC_KEY else 'Clone'
        center = action_x - 64
        if active:
            dot = center - round(self.f[19].getlength(status)/2) - 6
            d.ellipse((dot, r.y0+38, dot+6, r.y0+44), fill=ACTIVE)
            center += 6
        _, top, _, bottom = self.f[19].getbbox(status, anchor='ms')
        self._text(d, center, r.center[1] - (top+bottom)//2, status, 19,
                   ACTIVE if active else BLUE if control.enabled else DIM, anchor='ms')

    def _settings_from(self):
        kind = 'Working layout' if self.destination == PC_KEY else 'Game layout'
        return f'Settings from: {self.destination_label}  /  {kind}'

    def _draw_comparison(self, d):
        self._box(d, COMPARE, PANEL)
        self._text(d, 342, 400, 'Overwrite template?', 34, anchor='ls')
        self._text(d, 342, 438, self._settings_from(), 19, DIM, 890, 'ls')
        for x, title, tuning in ((342, 'Before', self._summaries[self._dialog.key][1]),
                                 (810, 'After', row_summary(self._snapshot)[1] if self._snapshot else 'Unknown')):
            self._text(d, x, 493, title, 19, anchor='ls')
            self._box(d, Box(x, 507, x + 448, 612), ROW)
            self._text(d, x+355, 545, 'Template', 17, DIM, anchor='ls')
            self._text(d, x+14, 581, tuning.replace(' / ', '  /  '), 17, DIM, 420, 'ls')
        self._text(d, 356, 545, self._dialog.label, 19, FG, 314, 'ls')
        count = (CHANGES.y1 - CHANGES.y0) // CHANGE_PITCH
        for i, line in enumerate(self._changes[self._change_offset:self._change_offset+count]):
            self._text(d, CHANGES.x0, CHANGES.y0 + i*CHANGE_PITCH, line, 19, DIM)
        d.line((342, 642, 1258, 642), fill=LINE)
        if self.error or self._writing:
            self._text(d, 342, 636, self.error or 'Saving...', 19, ERROR if self.error else AMBER, 916, 'ls')
        elif len(self._changes) > count:
            self._text(d, 342, 636, f'Scroll changes: {self._change_offset+1}-{self._change_offset+count} of {len(self._changes)}',
                       17, DIM, anchor='ls')
        labels = {'no': 'Cancel', 'yes': 'Overwrite'}
        for c in self.controls():
            if c.action == 'name':
                self._text(d, 824, 545, self.name_buffer or 'Enter template name', 19, FG, 314, 'ls')
                if self.allow_rename:
                    d.line((824, 551, 1140, 551), fill=BLUE if self.focus == 'name' else LINE)
            else:
                self._button(d, c, labels.get(c.action), focused=c.action == self.focus)

    def _draw_info(self, d, top, caption, row, name):
        # Keep the reviewed single-line card for normal names. Expand only a
        # destructive review: its target must never be hidden by an ellipsis.
        lines, size = [name], 30
        if caption == 'WILL BE DELETED' and _width(self.f[size], name) > 960:
            for size in (30, 24, 19, 17):
                lines = _wrap(self.f[size], name, 960)
                if (len(lines)-1)*(size+3) <= 80:
                    break
        extra = (len(lines)-1)*(size+3)
        self._box(d, Box(302, top, 1298, top+194+extra), COLUMN)
        self._text(d, 320, top+29, caption, 17, BLUE, anchor='ls')
        for i, line in enumerate(lines):
            self._text(d, 320, top+67+i*(size+3), line, size, FG, 960, 'ls')
        if row:
            _, _, detail = row_summary(row)
            mode = (self.destination_mode if caption == 'COPY SETTINGS FROM' else
                    MODES.get(row['config'].get('output_mode')) if row['mode']=='template' else MODES[row['mode']])
            kind = 'Template' if row['mode']=='template' else 'Working layout' if row['key']==PC_KEY else 'Game layout'
            self._text(d, 320, top+96+extra, kind + ('  /  '+mode if mode else ''), 17, DIM, anchor='ls')
            axes, curve, angle, adz = _tuning_parts(row)
            if angle:
                self._text(d, 320, top+165+extra, f'Range {angle}   /   Anti-deadzone {adz}', 19, anchor='ls')
            self._text(d, 320, top+135+extra, axes + ('   /   '+curve if curve else ''), 19, anchor='ls')
            # Timestamp and template provenance are live record metadata.
            self._text(d, 1280, top+29, detail if row.get('source') else detail.rsplit(' / ', 1)[-1],
                       17, DIM, 700, 'rs')
        return top+194+extra

    def _draw_dialog(self, d):
        action = self._dialog.action
        if action == 'overwrite_template':
            self._draw_comparison(d)
            return
        naming = action == 'create_template'
        box = NAME_DIALOG if naming else CONFIRM_DIALOG
        self._box(d, box, PANEL)
        title = {'create_template': 'New template', 'delete_layout': 'Delete game layout?',
                 'delete_template': 'Delete template?'}[action]
        self._text(d, 302, 319, title, 34, anchor='ls')
        if naming:
            self._text(d, 302, 360, 'Save a copy of the current controller settings.', 19, DIM, anchor='ls')
            self._draw_info(d, 390, 'COPY SETTINGS FROM', self._dialog.snapshot, self.destination_label)
            self._text(d, 302, 626, 'Template name', 19, anchor='ls')
            self._text(d, 1298, 626, 'Typing...' if self.keyboard_request_id else 'Open system keyboard',
                       17, DIM, 650, 'rs')
        else:
            game = action == 'delete_layout'
            name = self._dialog.label
            intro = f'Remove the saved settings for {name}.' if game else f'Remove {name} from your templates.'
            consequence = 'The game stays installed.' if game else 'The game layout stays saved.'
            intro = _ellipsis(self.f[19], intro, 985-_width(self.f[19], consequence))
            self._text(d, 302, 360, intro+' '+consequence, 19, DIM, anchor='ls')
            row = (self._layouts if game else self._templates)[self._dialog.key]
            bottom = self._draw_info(d, 410, 'WILL BE DELETED', row, name)
            if self._dialog.key == self.active_key:
                self._text(d, 302, max(655, bottom+24), 'This is the active layout. After deletion: Last used.', 19, anchor='ls')
        d.line((302, 716, 1298, 716), fill=LINE)
        if self.error or self._writing:
            self._text(d, 302, 754, self.error or 'Saving...', 19, ERROR if self.error else AMBER, 618)
        labels = {'name': self.name_buffer or 'Enter template name', 'cancel': 'Cancel',
                  'save_template': 'Save template', 'yes': 'Delete layout' if action == 'delete_layout' else 'Delete template',
                  'no': 'Cancel'}
        for control in self.controls():
            action = control.action
            self._button(d, control, labels.get(action), focused=action == self.focus)
