"""FrameGyroSteer native dashboard entry point."""
import argparse
import base64
from codecs import getincrementaldecoder
from collections import deque
from copy import deepcopy
from ctypes import create_string_buffer
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'pylib'))
if (ROOT/'fonts').is_dir():
    os.environ['FRAMEGYROSTEER_FONT_DIR'] = str(ROOT/'fonts')

from core import axis_config, defaults
from runtime import Worker, calibration_target, cleanup_lease
from steam_state import require_no_game
from registration import Guard
from settings import Store
from texture import TextureRenderer
from multi_ui import H, W, UI
from profile_library import PC_KEY, PC_LABEL, record_revision
from overlay_keyboard import OverlayKeyboard


PROFILE_ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError,
                  RecursionError, subprocess.SubprocessError)


def reject_action(ui, error):
    ui.message = str(error) or type(error).__name__
    if ui.hand_routes:
        ui.set_action_notice('rejected', ui.message)


class PcDashboardStatus:
    """Keep service power separate from disposable sender measurements."""
    def __init__(self):
        self.row = {}
        self.retry_at = self.after_ms = 0.
        self.identity = None

    def invalidate(self):
        self.row = {}
        self.retry_at = 0.
        self.after_ms = time.monotonic()*1000

    def for_layout(self, config, on, identity=None):
        if self.identity is not None and identity != self.identity:
            self.after_ms = time.monotonic()*1000
        self.identity = identity
        if self.row.get('state') == 'Fault':
            return self.row
        if not on:
            return dict(state='OFF')
        if 'config' in self.row and self.row['config'] != config:
            return dict(state='Waiting')
        if self.row.get('stamp_ms', self.after_ms) < self.after_ms:
            return dict(state='Waiting')
        return self.row

    def poll(self, service, mode):
        if time.monotonic() < self.retry_at:
            return False
        previous = self.row, mode.on
        try:
            on, row = service.snapshot()  # Verifies the selected sender token and TTL.
            if row.get('state') == 'Fault':
                row = dict(state='Fault', reason=row.get('reason') or 'PC output fault')
            elif not on:
                row = dict(state='OFF')
            elif 'dashboard_status' not in row and isinstance(row.get('inputs'), dict):
                # F85 samples required physical devices only. An omitted side is unknown.
                present = {h: True for h, sample in row['inputs'].items() if h in ('left', 'right')
                           and isinstance(sample, dict) and isinstance(sample.get('serial'), str) and sample['serial']}
                row = dict(row, dashboard_status=dict(present=present))
            self.row, mode.on = row, on
        except (*PROFILE_ERRORS, AttributeError) as error:
            self.row = dict(state='Fault', reason='PC status unavailable: '+(str(error) or type(error).__name__))
            # PcService advances its systemd poll deadline before running the query.
            self.retry_at = time.monotonic()+.5
            if hasattr(service, 'reset_poll'):
                service.reset_poll()
            else:
                service.next_poll = 0.
        return previous != (self.row, mode.on)


class PcCalibrationResume:
    """Resume PC Streaming ON after a 2 s hand calibration finishes."""
    def __init__(self):
        self.pending = False
        self.side = None
        self.revision = None
        self.armed_at = 0.
        self.prior_notice_at = None
        self.seen_busy = False
        self.deadline = 0.

    def arm(self, side, revision, now, *, prior_notice_at=None, timeout_s=5.0):
        self.pending = True
        self.side = side
        self.revision = revision
        self.armed_at = now
        self.prior_notice_at = prior_notice_at
        self.seen_busy = False
        self.deadline = now + timeout_s

    def cancel(self):
        self.pending = False
        self.side = None
        self.revision = None
        self.armed_at = 0.
        self.prior_notice_at = None
        self.seen_busy = False
        self.deadline = 0.

    def should_resume(self, snapshot, now, *, pc_selected=True):
        if not self.pending:
            return False
        if not pc_selected or snapshot.get('profile_revision') != self.revision:
            self.cancel()
            return False
        busy = snapshot.get('calibrating')
        if busy == self.side:
            self.seen_busy = True
            return False
        if busy is not None:
            self.cancel()
            return False
        sample_time = snapshot.get('sample_time')
        has_frame = (
            not isinstance(sample_time, bool)
            and isinstance(sample_time, (int, float))
            and math.isfinite(sample_time)
        )
        notice = snapshot.get('dashboard_notice') or {}
        at = notice.get('at') if isinstance(notice, dict) else None
        fresh_notice = (
            isinstance(notice, dict)
            and notice.get('hand') == self.side
            and notice.get('kind') in ('calibrated', 'rejected')
            and not isinstance(at, bool) and isinstance(at, (int, float))
            and at >= self.armed_at
            and (self.prior_notice_at is None or at > self.prior_notice_at)
        )
        if (self.seen_busy and has_frame) or fresh_notice or now >= self.deadline:
            self.cancel()
            return True
        return False


def resume_pc_calibration(ui, pc_mode, pc_status, pc_cal_resume, snapshot, now, publish_snapshot):
    """Auto-resume PC Streaming after calibration and preserve its notice across epoch reset."""
    cal_side = pc_cal_resume.side
    cal_notice = snapshot.get('dashboard_notice')
    if not pc_cal_resume.should_resume(snapshot, now, pc_selected=bool(pc_mode and pc_mode.pc)):
        return False, snapshot
    if not (pc_mode.pc and not pc_mode.on):
        return False, snapshot
    resumed = False
    try:
        pc_mode.dispatch('on')
        resumed = True
    except PROFILE_ERRORS as error:
        reject_action(ui, error)
    pc_status.invalidate()
    ui.on = pc_mode.on
    snapshot = publish_snapshot()
    if (resumed and ui.hand_routes and isinstance(cal_notice, dict)
            and cal_notice.get('hand') == cal_side
            and cal_notice.get('kind') in ('calibrated', 'rejected')
            and cal_notice.get('text')):
        ui.set_action_notice(cal_notice['kind'], cal_notice['text'])
    return True, snapshot


def cancel_pc_calibration_for_command(name, value, pc_mode, pc_cal_resume, worker):
    """Cancel pending VRLink calibration auto-resume on explicit tab/power commands."""
    if name == 'tab' and value == 'pc' and pc_mode.pc:
        return False
    if not pc_cal_resume.pending:
        return False
    if worker and pc_cal_resume.side:
        worker.command('cancel_calibration', pc_cal_resume.side)
    pc_cal_resume.cancel()
    return True


class PcJoySwitchState:
    """Rate-limit retry of pc_service.stop() during mixed -> pure Joy transition."""
    def __init__(self):
        self.retry_at = 0.
        self.failed_version = None

    def reset(self):
        self.retry_at = 0.
        self.failed_version = None


def prepare_pc_calibration(ui, pc_mode, pc_status, pc_joy_only, pc_cal_resume, value, publish_snapshot,
                           now=time.monotonic):
    """Prepare PC Streaming for hand calibration; returns (proceed, target_value, snapshot)."""
    if pc_joy_only:
        return True, value, publish_snapshot()
    was_pc_on = bool(pc_mode.on)
    cal_side = getattr(value, 'side', value)
    if was_pc_on:
        try:
            pc_mode.dispatch('off')
            pc_status.invalidate()
            ui.on = False
            snapshot = publish_snapshot()
        except PROFILE_ERRORS as error:
            reject_action(ui, error)
            return False, None, publish_snapshot()
    else:
        snapshot = publish_snapshot()
    if ui.hand_routes:
        try:
            value = calibration_target(snapshot, cal_side, now())
        except ValueError as error:
            if was_pc_on:
                try:
                    pc_mode.dispatch('on')
                    reject_action(ui, error)
                except PROFILE_ERRORS as resume_err:
                    reject_action(ui, f'{error}; resume failed: {resume_err}')
                pc_status.invalidate()
                ui.on = pc_mode.on
                snapshot = publish_snapshot()
            else:
                reject_action(ui, error)
            return False, None, snapshot
    if was_pc_on:
        prev_notice = snapshot.get('dashboard_notice') or {}
        prev_at = (prev_notice.get('at')
                   if isinstance(prev_notice, dict) and prev_notice.get('hand') == cal_side
                   else None)
        pc_cal_resume.arm(cal_side, snapshot.get('profile_revision'), now(), prior_notice_at=prev_at)
    return True, value, snapshot


def maybe_switch_pc_to_joy_only(ui, worker, pc_service, pc_mode, pc_status, switch_state, now, snap=None):
    """Switch active mixed PC Streaming to pure Joy without VRLink producer."""
    if not (pc_mode.on and worker and pc_service):
        return False, False
    from pc_stream_mix import destinations, joy_destinations
    if snap is None:
        snap = worker.snapshot()
    snap_cfg = snap.get('config')
    snap_ver = snap.get('version')
    if snap_ver != switch_state.failed_version:
        switch_state.reset()
    if not (snap.get('profile_ready') and isinstance(snap_cfg, dict)
            and not destinations(snap_cfg) and joy_destinations(snap_cfg)):
        return False, False
    if now < switch_state.retry_at:
        return False, False
    try:
        pc_service.stop()
    except PROFILE_ERRORS as error:
        switch_state.retry_at = now + 2.0
        switch_state.failed_version = snap_ver
        reject_action(ui, error)
        return False, True
    switch_state.reset()
    worker.set_pc_joy_armed(True)
    worker.set_pc_stream_active(True)
    pc_status.invalidate()
    ui.on = True
    return True, True


def poll_pc_vrlink_status(ui, worker, pc_service, pc_mode, pc_status, switch_state, now, snap=None):
    """Poll VRLink PC service first, then switch to pure Joy if still active."""
    changed = pc_status.poll(pc_service, pc_mode)
    switched, switch_changed = maybe_switch_pc_to_joy_only(
        ui, worker, pc_service, pc_mode, pc_status, switch_state, now, snap=snap)
    if switched:
        return True, True, True
    if worker:
        worker.set_pc_stream_active(pc_mode.on)
    ui.on = pc_mode.on
    return False, changed or switch_changed, False


class DashboardLibrary:
    """UI-thread bridge. Treat every queued panel command as a stale candidate."""
    def __init__(self, ui, worker, library, pc_mode, keyboard):
        self.ui, self.worker, self.library = ui, worker, library
        self.pc_mode, self.keyboard = pc_mode, keyboard
        self.panel = ui.library_panel
        self.physical_decoder = getincrementaldecoder('utf-8')(errors='replace')
        self.physical_focus = None

    def destination(self):
        if self.worker is None:
            return None, None, None, self.ui.library_error or 'Profile library unavailable'
        return self.worker.library_destination()

    def rows(self, snapshot):
        layouts, templates = self.library.rows() if self.library else ([], [])
        # Keep storage revisions separate from presentation-only mode labels.
        self.shown = {r['key']: deepcopy(r) for r in (*layouts, *templates)}
        for row in layouts:
            if row['key'] == PC_KEY:
                row['mode'] = 'pc' if self.pc_mode and self.pc_mode.pc else snapshot.get('config', row['config'])['output_mode']
        return layouts, templates

    def open(self):
        layouts, templates = [], []
        self.close()
        snap = self.worker.snapshot() if self.worker else {}
        try:
            layouts, templates = self.rows(snap)
            key, revision, record, reason = self.destination()
        except PROFILE_ERRORS as error:
            key = revision = record = None
            reason = str(error)
        self.frozen = deepcopy(record)
        self.preview_source = snap['layout_source']['key'] if snap.get('layout_preview') else None
        self.preview_revision = snap.get('source_revision')
        self.panel.open(layouts, templates, key, revision, writable=key is not None,
                         destination_record=record, destination_label=record['label'] if record else None,
                         read_only_reason=reason, allow_rename=True,
                         source_label=(record.get('source') or {}).get('label') if record else None,
                         # The panel binds Active to destination. Its compatibility
                         # argument also enables reopening that row during a preview.
                         active_key=snap['layout_source']['key'] if snap.get('layout_preview') else key)
        if self.library is not None and self.library.errors:
            problem = next(iter(self.library.errors.values()))
            self.panel.report_error(f'Some profiles could not be read: {problem}')

    def close(self):
        self.panel.close()
        self.physical_decoder.reset()
        if self.keyboard:
            self.keyboard.cancel()

    def keyboard_event(self, event):
        keyboard = self.keyboard
        data = event.data.keyboard
        if (keyboard.pending or data.uUserValue or event.eventType != keyboard.vr.VREvent_KeyboardCharInput):
            self.physical_decoder.reset()
            return keyboard.event(event)
        if getattr(data, 'overlayHandle', 0) not in (0, keyboard.handle):
            return False
        focus = self.panel.is_open, self.panel.focus
        if focus != self.physical_focus:
            self.physical_decoder.reset()
            self.physical_focus = focus
        for ch in self.physical_decoder.decode(bytes(data.cNewInput).split(b'\0', 1)[0]):
            self.ui.key({'\b': 'Backspace', '\r': 'Enter', '\n': 'Enter', '\x1b': 'Escape', '\t': 'Tab'}.get(ch, ch))
        return True

    def refresh(self):
        if self.panel.is_open:
            try:
                key, revision, _, _ = self.destination()
                self.panel.check_context(key, revision, writable=key is not None)
            except PROFILE_ERRORS as error:
                self.panel.report_error(error, stale=True)
        if self.keyboard and self.keyboard.pending and self.panel.keyboard_request_id != self.keyboard.pending[0]:
            self.keyboard.cancel()

    def dispatch(self):
        self.refresh()
        changed = False
        for action, key, revision, *args in self.panel.take_commands():
            changed = True
            try:
                if action == 'keyboard':
                    # Filtering does not require a writable destination. A stale
                    # request must not steal the keyboard from a later field.
                    if self.panel.is_open and args[0] == self.panel.keyboard_request_id:
                        self.keyboard.show(*args)
                    continue
                if action != 'create_template':
                    target = args[0]
                    if target not in self.shown or self.library.read_record(target) != self.shown[target]:
                        raise ValueError('Selected record changed; reopen the library')
                if self.library.hand_routes:
                    keys = {key}
                    if self.preview_source and action in ('create_template', 'overwrite_template'):
                        keys.add(self.preview_source)
                        if self.preview_revision and self.preview_revision != record_revision(self.shown.get(self.preview_source)):
                            raise ValueError('Preview source changed; reopen the source layout')
                    if any(self.library.read_record(k) != self.shown.get(k) for k in keys):
                        raise ValueError('Working layout or source changed; reopen the library')
                record = self.worker.assert_library_destination(key, revision)
                if self.library.hand_routes and record != self.frozen:
                    raise ValueError('Working layout changed; reopen the library')
                if action == 'clone':
                    if self.pc_mode and self.pc_mode.pc:
                        if key != PC_KEY:
                            raise RuntimeError('PC Streaming selection changed')
                        # This tab owns the producer. Never stop it for a stale
                        # token and never restart it after replacing the layout.
                        self.pc_mode.dispatch('off')
                        self.ui.on = False
                    if self.library.hand_routes:
                        self.worker.library_open(key, revision, args[0], expected=self.shown[args[0]])
                    else:
                        self.worker.library_open(key, revision, args[0])
                    self.panel.accept()
                else:
                    reselected = False
                    if action == 'create_template':
                        name, frozen = args
                        self.library.create_template(name, frozen if frozen is not None else record)
                    elif action == 'overwrite_template':
                        self.library.overwrite_template(args[0], self.frozen, *args[1:], expected=self.shown[args[0]])
                    elif action == 'delete_template':
                        reselected = self.worker.library_delete_template(key, revision, args[0])
                    elif action == 'delete_layout':
                        reselected = self.worker.library_delete_layout(key, revision, args[0])
                    if reselected:
                        self.open()  # The previous panel token no longer matches the active selection.
                        if self.pc_mode and self.pc_mode.pc:
                            try:
                                self.pc_mode.dispatch('off')
                                self.ui.on = False
                            except PROFILE_ERRORS as error:
                                self.panel.report_error(f'Deleted, but PC output could not stop: {error}')
                    else:
                        self.panel.accept(*self.rows(self.worker.snapshot()))
            except PROFILE_ERRORS as error:
                self.refresh()
                if self.panel.check_context(key, revision):
                    self.panel.report_error(error)
                if action == 'keyboard':
                    self.panel.keyboard_result(args[0], error=str(error))
        return changed


def require_pc_layout(library):
    record = library.read_record(PC_KEY)
    if record is None:
        raise ValueError('PC Streaming / Last used is missing; restore it from backup')
    return record


def enter_pc_preview(worker, service, library):
    """Enter the single v2 destination or leave local output selected."""
    record = require_pc_layout(library)
    worker.select_local_output(False)
    try:
        config = service.select()
        worker.configure_pc_preview(config, service.path, record)
    except PROFILE_ERRORS:
        try:
            service.unselect()
        finally:
            worker.select_local_output(True)
        raise


def start_pc_preview(worker, service, library, writer, revision):
    """Explicit ON only. The producer will read the same durable Last used."""
    worker.assert_library_destination(PC_KEY, revision)
    if writer is not None:
        writer.flush(PC_KEY, wait=True)
        worker.flush_library_calibration()
    record = require_pc_layout(library)
    worker.configure_pc_preview(record['config'], service.path, record)
    service.set_preview(worker.pc_preview_record())
    service.start()


def route_mouse_event(ui, vr, event):
    kind = {vr.VREvent_MouseMove: 'move', vr.VREvent_MouseButtonDown: 'down',
            vr.VREvent_MouseButtonUp: 'up'}[event.eventType]
    mouse = event.data.mouse
    if kind != 'move' and mouse.button != vr.VRMouseButton_Left:
        return None
    # Flipped GL UV bounds make native pointer coordinates top-left based.
    ray = mouse.x, mouse.y
    ui.pointer(kind, *ray)
    return ray


def open_native_library(ui, root, config):
    from layout_writer import LayoutWriter
    from profile_library import Library

    try:
        library = Library(root, config, view_groups=True)
    except PROFILE_ERRORS as error:
        ui.library_error = f'Profile library needs recovery: {error}'
        ui.profile_ready = False
        print(ui.library_error, flush=True)
        return None, None
    return library, LayoutWriter(library)


def dashboard_hide_request():
    # Installed SteamVR DashboardRequest: string reason=1, enum visibility_action=3 (Hide=3).
    reason = b'FrameGyroSteer Back to game'
    data = bytes([10, len(reason)]) + reason + bytes([24, 3])
    return dict(type='show_or_hide_dashboard_or_frame', request_base64=base64.b64encode(data).decode('ascii'))


def select_panel_tab(ui, pc_mode, tab, *, defer_local=None):
    was_pc = pc_mode.pc
    pc_mode.dispatch('pc-select' if tab=='pc' else 'local-select')
    ui.pc_selected,ui.on = pc_mode.pc,pc_mode.on
    if tab in ('gamepad','frame_controller') and not ui.pc_selected:
        if was_pc and defer_local:
            defer_local(tab)
        else:
            ui.activate('output:'+tab)


def hide_dashboard(overlay):
    from frame_voice.vrws import VrSocket
    ws = VrSocket(timeout=.3)
    ws.sock.settimeout(.1)
    try:
        ws.open('framegyrosteer_back_'+str(os.getpid()))
        ws.send('mailbox_send vrwebui_dashboard '+json.dumps(dashboard_hide_request()))
        end = time.monotonic()+1
        while time.monotonic() < end:
            if not overlay.isDashboardVisible():
                return
            time.sleep(.02)
        raise RuntimeError('Dashboard did not close; use the Steam system button')
    finally:
        ws.close()


def show_existing(vr):
    vr.init(vr.VRApplication_Overlay)
    try:
        overlay = vr.VROverlay()
        end = time.monotonic()+5
        while True:
            try:
                handle = overlay.findOverlay('ai.framegyrosteer.tab')
                if overlay.getOverlayTextureSize(handle) == (W, H):
                    overlay.showDashboard('ai.framegyrosteer.tab')
                    if overlay.isActiveDashboardOverlay(handle):
                        return
            except vr.OpenVRError:
                pass
            if time.monotonic() >= end:
                raise RuntimeError('FrameGyroSteer tab did not become ready; inspect its service log')
            time.sleep(.1)
    finally:
        vr.shutdown()


def close_dashboard(vr, overlay, handle, thumb, renderer):
    try:
        try:
            if handle is not None:
                try:
                    overlay.clearOverlayTexture(handle)
                finally:
                    overlay.destroyOverlay(handle)
        finally:
            if thumb is not None:
                try:
                    overlay.destroyOverlay(thumb)
                except vr.OpenVRError:
                    pass
    finally:
        try:
            vr.shutdown()
        finally:
            if renderer is not None:
                renderer.close()


def run(args):
    import fcntl
    import openvr as vr
    if args.show_existing:
        return show_existing(vr)
    check = args.ui_check or args.menu_check
    state_root = Path.home()/'.local/share/FrameGyroSteer/app-state'
    state_root.mkdir(parents=True, exist_ok=True)
    lease = state_root/'output-lease.json'
    if args.cleanup:
        cleanup_lease(lease)
        print('cleanup: no owned output remains', flush=True)
        return
    if check:
        require_no_game()
    if args.ui_check:
        from smoke import run as smoke
        smoke(args.ui_check)
    lock = (state_root/('ui-check.lock' if args.ui_check else 'app.lock')).open('a')
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return show_existing(vr)
    if not args.ui_check:
        cleanup_lease(lease)
    path = Path(check)/'native-current.json' if check else Path.home()/'Documents/FrameGyroSteer/current.json'
    if check:
        Path(check).mkdir(parents=True, exist_ok=True)
    startup_warning = startup_error = ''
    store = None
    if check:
        store = Store(path, migrate_axes=True)
    else:
        from library_migration import prepare_release_storage
        try:
            startup_warning = prepare_release_storage(path.parent)
            store = Store(path, migrate_axes=True)
        except PROFILE_ERRORS as error:
            startup_error = f'Profile storage unavailable: {error}'
            print(startup_error, flush=True)
    library = layout_writer = library_ui = None
    worker = None
    pc_mode = pc_service = None
    pc_status = PcDashboardStatus()
    pc_cal_resume = PcCalibrationResume()
    pc_joy_switch = PcJoySwitchState()
    pending_local_tab = None
    registration = None
    seen_version = 0
    def change(config, flush=False):
        nonlocal seen_version
        if worker:
            seen_version = worker.configure(config, flush, ui.profile_revision)
        elif check:
            store.update(config, flush)
        else:
            raise RuntimeError(ui.library_error or 'Profile library unavailable')
    if store is None:
        from hand_config import convert_config
        ui = UI(convert_config(defaults(), {}), change)
        ui.library_error = startup_error
        ui.profile_ready = False
    else:
        ui = UI(defaults() if args.ui_check else store.config, change)
    if not check:
        ui.enable_library()
    vr.init(vr.VRApplication_Overlay)
    overlay = vr.VROverlay()
    handle = thumb = None
    started, cpu = time.monotonic(), time.process_time()
    running = True
    frames = 0
    visible_ticks = 0
    intervals = deque(maxlen=3600)
    renderer = None
    dirty = True
    report = {'telemetry': 'synthetic' if args.ui_check else 'real runtime', 'game_launched': False}
    def stop(signum, frame):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        key = 'ai.framegyrosteer.check' if args.ui_check else 'ai.framegyrosteer.tab'
        handle, thumb = overlay.createDashboardOverlay(key, 'FrameGyroSteer UI CHECK' if args.ui_check else 'FrameGyroSteer')
        overlay.setOverlayWidthInMeters(handle, 2.4)
        overlay.setOverlayInputMethod(handle, vr.VROverlayInputMethod_Mouse)
        scale = vr.HmdVector2_t()
        scale.v[0], scale.v[1] = W, H
        overlay.setOverlayMouseScale(handle, scale)
        if not check:
            overlay.setOverlayFlag(handle, vr.VROverlayFlags_SendVRDiscreteScrollEvents, True)
        renderer = TextureRenderer(vr, overlay, handle, W, H)
        report['renderer'] = 'SetOverlayTexture / '+renderer.native.renderer
        # SteamVR can retain the previous file texture across dashboard restarts.
        from PIL import Image
        with Image.open(ROOT/'fgs-icon.png') as icon:
            rgba = icon.convert('RGBA')
            overlay.setOverlayRaw(thumb, create_string_buffer(rgba.tobytes()), rgba.width, rgba.height, 4)
        from pc_stream_mode import PcMode, PcService, initial_pc_config
        if not check and store is not None:
            library, layout_writer = open_native_library(ui, path.parent, store.config)
            if library is not None:
                # Do not attach ProfileFiles (v1) or give PcService a legacy
                # fallback. Both writers and the PC producer use v2 records.
                try:
                    pc_service = PcService(path.parent, store.config, library=library)
                except PROFILE_ERRORS as error:
                    ui.pc_error = f'PC Streaming unavailable: {error}'
                    print(ui.pc_error, flush=True)
                registration = Guard()
                registration.start()
                worker = Worker(vr, ui.config, store, lease, registration_error=registration.error,
                                profiles=layout_writer, layout_writer=layout_writer)
                ui.on_selection = worker.select_axes
        elif check and not args.ui_check:
            worker = Worker(vr, ui.config, store, lease, output_allowed=False)
        if worker:
            worker.start()

        pc_joy_only = False

        def publish_snapshot(raw_snap=None):
            nonlocal seen_version
            snap = raw_snap if raw_snap is not None else (worker.snapshot() if worker else {})
            if pc_mode.pc:
                identity = snap.get('profile_revision'), snap.get('version')
                if pc_joy_only and pc_mode.on:
                    axes_map = snap.get('axes') or {}
                    live_state = 'Tilt active' if any(r.get('active') for r in axes_map.values()) else 'Ready'
                    stream_row = dict(
                        state=live_state,
                        config=snap.get('config'),
                        calculated=axes_map,
                        dashboard_status=snap.get('dashboard_status') or {},
                        pc_bridge=snap.get('pc_bridge') or {},
                    )
                    if 'sample_time' in snap:
                        stream_row['stamp_ms'] = snap['sample_time'] * 1000.
                else:
                    stream_row = pc_status.for_layout(snap.get('config'), pc_mode.on, identity)
                    from hand_dashboard import merge_pc_bridge_status
                    merged = merge_pc_bridge_status(snap.get('pc_bridge'), stream_row.get('pc_bridge'))
                    if merged:
                        snap = dict(snap, pc_bridge=merged)
                snap = dict(snap, pc_stream=stream_row, output_status='')
                if pc_service and pc_service.preview_active and not snap.get('layout_preview') and layout_writer:
                    if layout_writer.status(PC_KEY) == 'Saved':
                        try:
                            pc_service.set_preview(None)
                        except PROFILE_ERRORS as error:
                            snap.update(profile_error=f'PC preview could not switch to Last used: {error}')
                if library is not None:
                    # Worker power in PC mode controls preview only. Steam's
                    # producer remains the authoritative ON/OFF status.
                    snap.update(on=pc_mode.on)
            if worker:
                if layout_writer is not None:
                    ui.use_profile(snap)
                if snap['version'] > seen_version:
                    ui.config = snap['config']
                    seen_version = snap['version']
            ui.last_snapshot = snap
            return snap

        def local_output(enabled):
            nonlocal seen_version
            if not check:
                if not (library and pc_service and worker):
                    raise RuntimeError(ui.library_error or ui.pc_error or 'PC Streaming unavailable')
                if enabled:
                    pc_service.unselect()
                    worker.select_local_output(True)
                else:
                    enter_pc_preview(worker, pc_service, library)
                return
            if worker:
                worker.select_local_output(enabled)
            if not enabled:
                try:
                    config = initial_pc_config(store.config)
                    if worker:
                        worker.configure_pc_preview(config, None)
                    ui.config = config
                    ui.profile_ready = True
                    ui.focus = ui.drag = ui.pressed = ui.selected = ui.editor = None
                    ui.view_right_x()
                except Exception:
                    if worker:
                        worker.select_local_output(True)
                    raise
            elif worker:
                snap = worker.snapshot()
                seen_version,ui.config = snap['version'],snap['config']
                ui.profile_revision = None
        def start_pc():
            nonlocal pc_joy_only
            if not pc_service:
                return  # Synthetic check path only; native entry requires PcService.
            from pc_stream_mix import destinations, joy_destinations
            cfg = worker.snapshot().get('config') if worker else ui.config
            if not destinations(cfg) and joy_destinations(cfg):
                # Pure Virtual Joy PC Streaming: skip VRLink producer, stream UDP directly.
                pc_joy_only = True
                worker.set_pc_joy_armed(True)
                return
            pc_joy_only = False
            worker.set_pc_joy_armed(False)
            worker.set_pc_stream_active(True)
            # A clone disarms the worker too. Explicit ON restores its preview
            # from the current v2 destination before starting the producer.
            start_pc_preview(worker, pc_service, library, layout_writer, ui.profile_revision)

        def stop_pc():
            nonlocal pc_joy_only
            was_joy_only = pc_joy_only
            pc_joy_only = False
            if worker:
                worker.set_pc_joy_armed(False)
                worker.set_pc_stream_active(False)
            if pc_service and not was_joy_only:
                pc_service.stop()

        def update_pc_status(raw_snap=None):
            nonlocal pc_joy_only
            if pc_joy_only:
                from pc_stream_mix import destinations, joy_destinations
                if raw_snap is None and worker:
                    raw_snap = worker.snapshot()
                cfg = raw_snap.get('config') if worker and raw_snap is not None else ui.config
                if destinations(cfg) or not joy_destinations(cfg):
                    pc_joy_only = False
                    if worker:
                        worker.set_pc_joy_armed(False)
                        worker.set_pc_stream_active(False)
                    pc_mode.on = False
                    ui.on = False
                    return True, True
                if worker:
                    worker.set_pc_stream_active(pc_mode.on)
                ui.on = pc_mode.on
                return False, False
            switched, changed, invalidate_snap = poll_pc_vrlink_status(
                ui, worker, pc_service, pc_mode, pc_status, pc_joy_switch, time.monotonic(), snap=raw_snap)
            if switched:
                pc_joy_only = True
            return changed, invalidate_snap

        def defer_local_tab(tab):
            nonlocal pending_local_tab
            # The monitor was paused in PC mode; never write to the previous
            # game. Bind this tab choice to the first fresh local observation.
            pending_local_tab = tab, time.monotonic()+2

        pc_mode = PcMode(local_output, start_pc, stop_pc)
        if not check:
            keyboard = OverlayKeyboard(vr, overlay, handle, ui.library_panel.keyboard_result,
                                       preview=ui.library_panel.keyboard_preview)
            library_ui = DashboardLibrary(ui, worker, library, pc_mode, keyboard)
            def open_library_panel():
                nonlocal pending_local_tab
                pending_local_tab = None
                pc_cal_resume.cancel()
                library_ui.open()
            ui.on_library = open_library_panel
        scenario = None
        if check:
            from smoke import NativeScenario
            scenario = NativeScenario(vr, handle)
        if args.show or check:
            overlay.showDashboard(key)
        ev = vr.VREvent_t()
        global_ev = vr.VREvent_t() if library_ui else None
        next_frame = 0.
        next_game_guard = 0.
        show_pending = bool(args.show or check)
        phase = -1
        captured = set()
        last_profile_report = None
        ray = None
        while running and (not check or time.monotonic()-started < args.seconds):
            now = time.monotonic()
            elapsed = now-started
            if show_pending and elapsed >= .75 and frames:
                overlay.showDashboard(key)
                show_pending = False
            if scenario:
                scenario.tick(elapsed, ui)
            if check and now >= next_game_guard:
                require_no_game()
                next_game_guard = now+1
            changed = False
            if pc_service:
                try:
                    if pc_service.requested():
                        pending_local_tab = None
                        pc_cal_resume.cancel()
                        pc_joy_switch.reset()
                        ui.end_gesture()
                        pc_mode.dispatch('pc-select')
                        ui.pc_selected,ui.on = pc_mode.pc,pc_mode.on
                        changed = True
                except PROFILE_ERRORS as error:
                    reject_action(ui, error)
                    changed = True
                raw_snap = None
                if pc_mode.pc:
                    raw_snap = worker.snapshot() if worker else None
                    pc_changed, invalidate_snap = update_pc_status(raw_snap)
                    changed |= pc_changed
                    if invalidate_snap:
                        raw_snap = None
            else:
                raw_snap = None
            snapshot = publish_snapshot(raw_snap)
            resumed_changed, snapshot = resume_pc_calibration(
                ui, pc_mode, pc_status, pc_cal_resume, snapshot, now, publish_snapshot)
            changed |= resumed_changed
            if pending_local_tab:
                tab, deadline = pending_local_tab
                if worker.profile_current(ui.profile_revision) or tab == 'frame_controller' and ui.hand_routes:
                    pending_local_tab = None
                    ui.activate('output:'+tab)
                    snapshot = publish_snapshot()
                    changed = True
                elif now >= deadline:
                    pending_local_tab = None
                    reject_action(ui, 'Could not verify a game profile. Choose the standalone tab again.')
                    changed = True
            if layout_writer is not None and not pc_mode.pc:
                profile_report = (snapshot['profile_label'],snapshot['profile_ready'],
                                  snapshot['config']['output_mode'] if snapshot['profile_ready'] else None)
                if profile_report != last_profile_report:
                    print(json.dumps(dict(kind='active_profile',pid=os.getpid(),label=profile_report[0],
                                          ready=profile_report[1],output_mode=profile_report[2])),flush=True)
                    last_profile_report = profile_report
            if library_ui:
                library_ui.refresh()
            for _ in range(128):
                ok, event = overlay.pollNextOverlayEvent(handle, ev)
                if not ok:
                    break
                t = event.eventType
                if t in (vr.VREvent_MouseMove, vr.VREvent_MouseButtonDown, vr.VREvent_MouseButtonUp):
                    pos = route_mouse_event(ui, vr, event)
                    if pos is None:
                        continue
                    ray = pos
                    changed = True
                    if library_ui and ui.commands:
                        # Apply a tab/ON/OFF command before another gesture can
                        # capture the old destination in the same event batch.
                        break
                elif t == vr.VREvent_Quit:
                    running = False
                    if library_ui:
                        library_ui.close()
                    break
                elif library_ui and t in (vr.VREvent_OverlayHidden, vr.VREvent_DashboardDeactivated):
                    if t == vr.VREvent_OverlayHidden and keyboard.pending:
                        continue
                    pending_local_tab = None
                    library_ui.close()
                    ui.end_gesture()
                    ray = None
                    changed = True
                elif library_ui and t == vr.VREvent_ScrollDiscrete and ray is not None:
                    changed |= ui.library_panel.scroll(*ray, -event.data.scroll.ydelta)
                elif library_ui and t == vr.VREvent_Modal_Cancel and ui.library_panel.is_open and not keyboard.pending:
                    ui.key('Escape')
                    library_ui.refresh()
                    changed = True
                elif library_ui and t in (vr.VREvent_KeyboardDone, vr.VREvent_KeyboardClosed,
                                          vr.VREvent_KeyboardCharInput):
                    library_ui.refresh()
                    changed |= library_ui.keyboard_event(event)
                elif t == vr.VREvent_KeyboardCharInput:
                    chars = bytes(event.data.keyboard.cNewInput).split(b'\0')[0].decode('utf-8', errors='replace')
                    for char in chars:
                        ui.key({'\b': 'Backspace', '\n': 'Enter', '\r': 'Enter', '\x1b': 'Escape', '\t': 'Tab'}.get(char, char))
                    changed = True
            if library_ui and keyboard.pending:
                library_ui.refresh()
                if keyboard.pending:
                    keyboard.poll_global(vr.VRSystem(), global_ev)
                    changed |= keyboard.pending is None
            if worker:
                if snapshot.get('error') and not pc_mode.pc:
                    ui.on = False
                    ui.message = snapshot['error']
                if not worker.thread.is_alive() or now-worker.heartbeat > 1:
                    raise RuntimeError('Input worker stopped or stalled: '+snapshot.get('error', 'no heartbeat'))
            if check:
                next_phase = int(elapsed//2)
                if next_phase != phase:
                    phase = next_phase
                    if phase == 0 and not scenario:
                        ui.activate('off')
                    elif phase == 1 and not scenario:
                        ui.activate('on')
                    changed = True
                if args.ui_check:
                    angle = 110*math.sin(elapsed)
                    from multi import axis_response
                    snapshot = dict(simulated=True, output_status='SIMULATED / no output device',
                                    axes={a: dict(valid=True, active=ui.on, angle=angle,
                                                  output=axis_response(ui.config['axes'][a],angle)) for a in ui.views})
                if phase not in captured:
                    captured.add(phase)
                    snapshot['overlay_visible'] = bool(overlay.isOverlayVisible(handle))
                    snapshot['dashboard_active'] = bool(overlay.isActiveDashboardOverlay(handle))
                    report.setdefault('samples', []).append(snapshot)
                    ui.render(snapshot).save(Path(check)/f'native-{phase:02d}.png')
            for name, value in ui.take_commands():
                changed = True
                if name == 'scan_pc_bridge' and worker:
                    worker.start_pc_bridge_scan(manual=True)
                    continue
                if name in ('force-on', 'force-gamepad') and worker:
                    pending_local_tab = None
                    pc_cal_resume.cancel()
                    try:
                        worker.select_force_output(value)
                        if name == 'force-gamepad':
                            ui.force_frame_tab = False
                            worker.sync_profile()
                    except PROFILE_ERRORS as error:
                        reject_action(ui, error)
                    snapshot = publish_snapshot()
                    if name == 'force-gamepad' and not ui.force_on:
                        ui.activate('output:gamepad')
                    continue
                if name == 'calibrate' and ui.hand_routes:
                    try:
                        value = calibration_target(snapshot, value, time.monotonic())
                    except ValueError as error:
                        reject_action(ui, error)
                        continue
                if name=='calibrate' and pc_mode.pc:
                    proceed, value, snapshot = prepare_pc_calibration(
                        ui, pc_mode, pc_status, pc_joy_only, pc_cal_resume, value, publish_snapshot)
                    if not proceed:
                        continue
                if name=='tab' or name=='on' and pc_mode.pc:
                    pending_local_tab = None
                    cancel_pc_calibration_for_command(name, value, pc_mode, pc_cal_resume, worker)
                    pc_joy_switch.reset()
                    ui.message = ''
                    try:
                        if name=='tab':
                            select_panel_tab(ui,pc_mode,value, defer_local=defer_local_tab if layout_writer else None)
                        else:
                            pc_mode.dispatch('on' if value else 'off')
                        pc_status.invalidate()
                    except PROFILE_ERRORS as error:
                        reject_action(ui, error)
                    ui.pc_selected,ui.on = pc_mode.pc,pc_mode.on
                    if layout_writer is not None:
                        snapshot = publish_snapshot()
                    continue
                if name == 'quit':
                    pc_cal_resume.cancel()
                    running = False
                elif name == 'back':
                    try:
                        hide_dashboard(overlay)
                        report['back_button'] = dict(dashboard_closed=not bool(overlay.isDashboardVisible()),
                                                     master_still_on=ui.on)
                    except Exception as error:
                        reject_action(ui, error)
                elif name == 'recover':
                    pc_cal_resume.cancel()
                    try:
                        store.recover()
                        ui.config = axis_config(store.config)
                        if worker:
                            seen_version = worker.configure(ui.config)
                    except Exception as error:
                        reject_action(ui, error)
                elif worker:
                    if name == 'on':
                        pending_local_tab = None
                        pc_cal_resume.cancel()
                        pc_joy_switch.reset()
                    worker.command(name, value)
                    if name == 'on' and not value and layout_writer is not None:
                        snapshot = publish_snapshot()
                    if name == 'calibrate':
                        report['calibration_button'] = dict(hand=getattr(value, 'side', value), command_delivered=True)
            visible = bool(overlay.isOverlayVisible(handle))
            visible_ticks += visible
            if library_ui:
                if not visible:
                    pending_local_tab = None
                    library_ui.close()
                    ui.end_gesture()
                elif library_ui.dispatch():
                    changed = True
                    pc_cal_resume.cancel()
                    pc_joy_switch.reset()
                    # Drop pre-mutation status/readback before submitting the
                    # first frame with the replacement destination/config.
                    raw_snap = None
                    if pc_mode.pc:
                        raw_snap = worker.snapshot() if worker else None
                        _, invalidate_snap = update_pc_status(raw_snap)
                        if invalidate_snap:
                            raw_snap = None
                    snapshot = publish_snapshot(raw_snap)
            elif not visible and ui.drag:
                ui.pointer('up', -1, -1)
            dirty = dirty or changed
            active_ui = bool(ui.tuning or snapshot.get('calibrating'))
            if renderer.ready() and (not frames or (visible and (dirty or now >= next_frame))):
                snapshot.update(save_status=store.status() if store else '',
                                save_blocked=bool(store and store.blocked and not snapshot.get('profile_game')),
                                startup_warning=startup_warning, startup_error=startup_error)
                if renderer.submit(ui.render(snapshot)):
                    frames += 1
                    intervals.append(time.monotonic())
                    if frames == 1:
                        print(json.dumps(dict(kind='dashboard_ready', pid=os.getpid(), master_on=ui.on,
                                              check_mode=bool(check), output_writes=0)), flush=True)
                dirty = False
                next_frame = now + (1/30 if active_ui else .25)
            time.sleep(.005 if visible and active_ui else .03)
        if check:
            if scenario:
                report['native_event_checks'] = scenario.results
                if args.seconds >= 11 and len(scenario.results) != 20:
                    raise AssertionError('Native event scenario did not finish')
            before = bool(overlay.isDashboardVisible())
            hide_dashboard(overlay)
            report['back_to_game'] = dict(before=before, after=bool(overlay.isDashboardVisible()))
    finally:
        try:
            if library_ui:
                library_ui.close()
            if pc_service and pc_mode and pc_mode.pc:
                pc_service.unselect()
                try:
                    pc_service.stop()
                except (OSError,subprocess.SubprocessError) as error:
                    print('PC Streaming cleanup: '+str(error),flush=True)
            if pc_service is not None:
                pc_service.close()
            if worker:
                worker.stop()
                report['output_writes'] = worker.pad.writes
                if worker.intervals:
                    durations = sorted(worker.intervals)
                    report['control_interval_p95_ms'] = durations[int(.95*(len(durations)-1))]*1000
                    report['control_gaps_over_100ms'] = sum(t > .1 for t in durations)
            else:
                report['output_writes'] = 0
        finally:
            if registration:
                registration.stop()
            if layout_writer is not None:
                report['profiles_saved'] = layout_writer.close()
            try:
                report['saved'] = store.close() if store else False
            finally:
                try:
                    close_dashboard(vr, overlay, handle, thumb, renderer)
                finally:
                    lock.close()
        report.update(elapsed=time.monotonic()-started, cpu_seconds=time.process_time()-cpu, frames=frames,
                      visible_ticks=visible_ticks)
        import resource
        report['max_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if len(intervals) > 2:
            ticks = list(intervals)
            diffs = sorted(b-a for a, b in zip(ticks, ticks[1:]))
            report['display_interval_p95_ms'] = diffs[int(.95*(len(diffs)-1))]*1000
            active_diffs = [d for d in diffs if d < .2]
            if active_diffs:
                report['changing_display_interval_p95_ms'] = active_diffs[int(.95*(len(active_diffs)-1))]*1000
        if check:
            (Path(check)/'native-report.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
        print(json.dumps({k: v for k, v in report.items() if k != 'samples'}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    parser.set_defaults(ui_check=None, menu_check=None, seconds=12)
    group.add_argument('--cleanup', action='store_true')
    group.add_argument('--show-existing', action='store_true')
    parser.add_argument('--show', action='store_true')
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 2 <= args.seconds <= 60:
        parser.error('Check duration must be 2..60 seconds')
    run(args)


if __name__ == '__main__':
    main()
