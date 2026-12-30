"""Interactive hand-route dashboard. All device evidence comes from snapshots."""
from copy import deepcopy
import json
import math
import time

from PIL import Image, ImageDraw

import calibration_ui
from core import PRESETS
from dashboard_layout import (CARD_X, HANDS, MASTER, MODE_GROUP, OUTPUTS, PICKER_BOX,
                              PROFILE, hand_cells, mode_segment, picker_cells, rail, rect, selectors)
from dashboard_status import hand_status, select_status
from multi import JOY_AXES, MOTION_AXES, default_joy_axis, short_axis
from multi_ui import (AMBER, BG, BLUE, DIM, FG, FIELDS, GREEN, GRID, LAV, OFF_RED,
                      PANEL, PLOT, SLIDER_TINT, YELLOW)

SEVERITY = dict(ok=GREEN, warning=YELLOW, info=DIM, error=OFF_RED)
MOTION = dict(X='roll', Y='pitch', Z='yaw')
MOTION_TITLE = dict(X='Roll', Y='Pitch', Z='Yaw')
STICK_FILL, STICK_EDGE = '#22313F', '#5E94B3'
JOY_FILL, JOY_EDGE = '#243C38', '#5CA895'
FORCE_BOX = (1049, 90, 1281, 161)


def short(axis):
    return short_axis(axis)


def mode_stick_tag(ui):
    pending_frame = ui.force_frame_tab and not ui.pc_selected
    local_mode = 'frame_controller' if pending_frame else ui.config['output_mode']
    return 'PAD' if not ui.pc_selected and local_mode == 'gamepad' else 'VR'


def _selector_axes(ui):
    avail = ui.available
    if any(a in JOY_AXES for a in avail):
        return tuple(avail[:6])
    return OUTPUTS


def merge_pc_bridge_status(top, nested):
    top_d = mapping(top)
    nested_d = mapping(nested)
    if nested_d and not (top_d.get('online') and not nested_d.get('online')):
        merged = dict(nested_d)
        if top_d.get('scanning'):
            merged['scanning'] = True
        return merged
    if top_d:
        merged = dict(top_d)
        if nested_d.get('scanning'):
            merged['scanning'] = True
        return merged
    return {}


def _pc_bridge_status(data):
    return merge_pc_bridge_status(data.get('pc_bridge'), mapping(data.get('pc_stream')).get('pc_bridge'))


def _finite_rtt(b):
    rtt = b.get('rtt_ms')
    if not isinstance(rtt, bool) and isinstance(rtt, (int, float)) and math.isfinite(rtt):
        return round(rtt)
    return None


def _pc_bridge_key(data):
    b = _pc_bridge_status(data)
    return (bool(b.get('online')), bool(b.get('scanning')), bool(b.get('fgs_slot_ok', True)),
            b.get('fgs_slot'), b.get('host_name') or b.get('host') or '')


def _fit_header_subtitle(ui, prefix, middle, suffix, max_w):
    """Fit header subtitle in 14px -> 13px, truncating middle before suffix."""
    full = f'{prefix}{middle}{suffix}'
    sub_font = ui.f[17].font_variant(size=14)
    if sub_font.getlength(full) <= max_w:
        return sub_font, full
    sub_font = ui.f[17].font_variant(size=13)
    if sub_font.getlength(full) <= max_w:
        return sub_font, full
    if middle:
        cut = middle
        while cut and sub_font.getlength(f'{prefix}{cut}...{suffix}') > max_w:
            cut = cut[:-1]
        candidate = f'{prefix}{cut.rstrip()}...{suffix}' if cut else f'{prefix}...{suffix}'
        if sub_font.getlength(candidate) <= max_w:
            return sub_font, candidate
    cut = full
    while cut and sub_font.getlength(cut + '...') > max_w:
        cut = cut[:-1]
    return sub_font, (cut.rstrip() + '...') if sub_font.getlength('...') <= max_w else ''


def _hand_buttons(ui, hand, busy):
    route = ui.config['routes'][hand]
    for command, box in hand_cells(hand):
        action, _, *args = command.split(':')
        fill, frame, enabled = None, False, ui.tuning
        if action == 'activate':
            button, mode = args
            label = ('Grip' if button=='grip' else 'LB' if hand=='left' else 'RB')+' '+mode.title()
            if (button,mode)==(route['activation'],route['grip_mode']):
                fill = BLUE
        elif action == 'invert_motion':
            comp, = args
            axis = route['axes'][comp]
            assigned = bool(axis)
            inverted = bool(assigned and axis in ui.config['axes'] and ui.config['axes'][axis]['inverted'])
            label = 'Inverted' if inverted else 'Invert'
            enabled = enabled and assigned
            fill = LAV if inverted else None
        elif action == 'pick_axis':
            comp, = args
            axis = route['axes'][comp]
            label = axis or 'Off'
            fill = GREEN if axis in JOY_AXES else BLUE if axis else None
            frame = ui.axis_picker == (hand, comp)
        elif action=='neutral':
            label = 'Fixed' if args[0]=='calibrated' else 'On Activation'
            fill = BLUE if route['neutral_mode']==args[0] else None
        else:
            label = 'Cancel' if busy==hand else 'Set (2s)'
            enabled = busy==hand or (enabled and not busy and route['neutral_mode']=='calibrated')
        yield command, box, label, fill, frame, enabled


def picker_buttons(ui, data=None):
    if not ui.axis_picker:
        return []
    hand, comp = ui.axis_picker
    other_hand = 'right' if hand == 'left' else 'left'
    route = ui.config['routes'][hand]['axes']
    other_axes = {v for v in ui.config['routes'][other_hand]['axes'].values() if v}
    same_hand_joy = {v: k for k, v in route.items() if k != comp and v in JOY_AXES}
    current = route[comp]
    snap = data if data is not None else current_snapshot(ui, ui.last_snapshot)
    bridge = _pc_bridge_status(snap)
    rows = []
    for cmd, box in picker_cells(hand, comp, ui.pc_selected):
        if cmd == 'close_axis_picker':
            rows.append((cmd, box, 'Close', '', 'close', False, True))
        elif cmd == 'scan_pc_bridge':
            scanning = bool(bridge.get('scanning'))
            rows.append((cmd, box, 'Scanning...' if scanning else 'Scan LAN', '', 'scan', False, not scanning))
        else:
            target = cmd.split(':')[3]
            if target == 'off':
                rows.append((cmd, box, 'Off (Unassigned)', '', 'off', current is None, ui.tuning))
            elif target in MOTION_AXES:
                side = target.split('_')[0]
                sel = current == target
                other = target in other_axes
                top = f'{side} Stick \N{MIDDLE DOT} {short(target)}' + (' (LT/RT)' if comp == 'Z' else '')
                sub = ('Selected' if sel else 'Other hand (shared handover)' if other else
                       'Shared LT / RT triggers' if comp == 'Z' else f'{side} {comp} stick axis')
                rows.append((cmd, box, top, sub, 'stick_other' if other and not sel else 'stick', sel, ui.tuning))
            else:
                idx = JOY_AXES.index(target)
                sel = current == target
                same_comp = same_hand_joy.get(target)
                other = target in other_axes
                top = target.replace('_', ' ')
                sub = ('Selected' if sel else f'In use ({MOTION_TITLE[same_comp]})' if same_comp else
                       'Other hand' if other else f'Axis {idx + 1}')
                kind = 'joy_other' if other and not sel else 'joy'
                rows.append((cmd, box, top, sub, kind, sel, ui.tuning and same_comp is None))
    return rows


def picker_controls(ui):
    return [(cmd, box) for cmd, box, *_, enabled in picker_buttons(ui) if enabled]


def buttons(ui, data=None, now=None):
    def tile(name, box, text, fill=None, enabled=True, frame=False):
        return name, box, text, fill, frame, enabled

    if data is None:
        data = current_snapshot(ui, ui.last_snapshot)
    cal = calibration_ui.from_worker(ui, worker_sample(data, time.monotonic() if now is None else now))
    busy = cal.busy
    pending_frame = ui.force_frame_tab and not ui.pc_selected
    local_mode = 'frame_controller' if pending_frame else ui.config['output_mode']
    for i,(cmd,label) in enumerate((('output:gamepad','Standalone\nGamepad'),
                                    ('output:frame_controller','Standalone\nFrame Controller'),
                                    ('tab:pc','PC\nStreaming'))):
        pc = i==2
        selected = ui.pc_selected if pc else not ui.pc_selected and cmd=='output:'+local_mode
        allowed = not ui.library_error and (not ui.pc_error if pc else ui.pc_selected or ui.profile_ready
                                             or cmd=='output:frame_controller' and ui.library_panel is not None
                                             or pending_frame)
        yield tile(cmd, mode_segment(i), label, BLUE if selected else None, allowed)
    yield tile('library', PROFILE, data.get('profile_label') or 'Working layout',
               enabled=ui.library_panel is not None)
    joy_assigned = [a for a in JOY_AXES if a in ui.available]
    stick_assigned = [a for a in MOTION_AXES if a in ui.available]
    pure_joy_gamepad = (not ui.pc_selected and local_mode == 'gamepad'
                        and bool(joy_assigned) and not stick_assigned)
    if not ui.pc_selected and (local_mode == 'frame_controller' or pure_joy_gamepad) and ui.library_panel is not None:
        yield tile('force-on', FORCE_BOX, 'Non-Steam Force On', AMBER if ui.force_on else None,
                   enabled=not (ui.library_error or busy))
    elif ui.pc_selected and not data.get('save_blocked'):
        if joy_assigned:
            bridge = _pc_bridge_status(data)
            scanning = bool(bridge.get('scanning'))
            yield tile('scan_pc_bridge', FORCE_BOX, 'PC Bridge', enabled=not (ui.library_error or busy or scanning))
        else:
            yield tile('pc-vrlink-info', FORCE_BOX, 'VRLink', enabled=False)
    yield tile('off' if ui.on else 'on', MASTER, 'GYRO ON' if ui.on else 'GYRO OFF',
               GREEN if ui.on else OFF_RED, ui.on or not (ui.library_error or busy or
                   pending_frame and not ui.force_on and ui.config['output_mode'] != local_mode))
    yield tile('back', rect(1509,32,44,42), '-', enabled=True)
    for hand in HANDS:
        for cmd,box,label,fill,frame,enabled in _hand_buttons(ui, hand, busy):
            if cmd=='neutral:'+hand+':calibrated' and hand in cal.required:
                label = 'Fixed: Set first' if hand!=busy else 'Fixed: Hold still'
            if cmd=='cal:'+hand and (hand in cal.required or hand==busy):
                fill = AMBER
            yield cmd,box,label,fill,frame,enabled

    for axis,x in selectors(_selector_axes(ui)):
        enabled = ui.tuning and axis in ui.available
        view_fill = (GREEN if axis in JOY_AXES else BLUE) if axis in ui.views else None
        yield tile('view:'+axis,rect(x,201,118,36),'Viewing' if axis in ui.views else 'View',
                   view_fill,enabled)
        yield tile('select:'+axis,rect(x,241,118,36),'Editing' if axis in ui.targets else 'Edit',
                   enabled=enabled,frame=axis in ui.targets)
    for i,(cmd,label) in enumerate((('view:all','View all'),('view:none','View none'),
                                    ('select:all','Edit all'),('select:none','Edit none'))):
        yield tile(cmd,rect(1075+i%2*112,201+i//2*40,108,36),label,enabled=ui.tuning)
    targets = [short(a) for a in ui.targets if a!=ui.reference]
    apply = bool(ui.reference and targets)
    label = 'Apply '+short(ui.reference)+' -> '+','.join(targets) if apply else 'Apply'
    yield tile('apply_selected',rect(1075,281,220,36),label,enabled=ui.tuning and apply)
    if not ui.views and ui.targets:
        yield tile('view:edited',rect(670,478,260,48),'View edited',enabled=ui.tuning)
    if not ui.reference:
        for axis,box in ui.plots():
            if not cal.for_axis(ui.config,axis):
                yield tile('plot_select:'+axis,box,'',enabled=ui.tuning)
    for _,_,_,cmd,button,enabled in cal.cards(ui):
        yield tile(cmd,button,'',enabled=enabled)

    editing = ui.tuning and bool(ui.targets)
    for i,preset in enumerate(PRESETS):
        yield tile('preset:'+preset,rect(370+106*i,960,102,40),preset.title(),
                   BLUE if preset==ui.group_value('base_preset') else None,editing)
    smooth = ui.group_value('curve_smooth')
    label = 'Round corners: '+('Mixed' if ui.targets and smooth is None else 'ON' if smooth else 'OFF' if ui.targets else '--')
    yield tile('curve:smooth',rect(804,960,241,40),label,BLUE if smooth else None,editing)
    delete = ui.editable and ui.selected not in (None,0,len(ui.hand['points'])-1)
    if ui.editable:
        yield tile('delete' if delete else 'reset',rect(1147,960,148,40),'Delete point' if delete else 'Reset curve')
    for i,(key,*_) in enumerate(FIELDS):
        value = ui.group_value(key)
        suffix = ('\N{DEGREE SIGN}','\N{DEGREE SIGN}','%',' ms')[i]
        text = ('Mixed' if ui.targets else '--') if value is None else f'{value*(100 if i==2 else 1):g}{suffix}'
        yield tile('number:'+key,rect(456+250*i,1010,78,30),text,enabled=editing)
        yield tile('slider:'+key,rect(304+250*i,1041,241,24),'',enabled=editing)
    if data.get('save_blocked') and (ui.pc_selected or (local_mode != 'frame_controller' and not pure_joy_gamepad)):
        yield tile('recover',rect(1050,90,225,72),'Recover settings',enabled=ui.on)


def activate(ui, name):
    """Handle hand-specific commands; return False to use shared edit actions."""
    action,*args = name.split(':')
    if name=='back':
        ui.commands.append(('back',None))
    elif name=='force-on':
        ui.end_gesture()
        ui.commands.append(('force-on', not ui.force_on))
    elif name=='output:gamepad' and ui.force_on:
        if ui.config['output_mode'] != 'gamepad':
            ui.end_gesture()
            ui.commands.append(('force-gamepad', False))
    elif name=='output:gamepad' and ui.force_frame_tab and not ui.pc_selected:
        ui.force_frame_tab = False
        if ui.profile_ready and ui.config['output_mode']!='gamepad':
            return False
    elif name=='output:frame_controller' and not ui.profile_ready and not ui.pc_selected:
        ui.force_frame_tab = True
    elif name=='tab:pc' and ui.pc_selected:
        pass  # Selecting the current position must not restart the session.
    elif name == 'close_axis_picker':
        ui.axis_picker = ui.pressed = ui.focus = None
    elif name == 'scan_pc_bridge':
        ui.commands.append(('scan_pc_bridge', None))
    elif action == 'pick_axis':
        hand, comp = args
        if ui.tuning:
            ui.end_gesture()
            ui.axis_picker = (hand, comp)
    elif action == 'set_axis':
        hand, comp, target = args
        c = deepcopy(ui.config)
        route = c['routes'][hand]
        if target == 'off':
            route['axes'][comp] = None
        else:
            if target in JOY_AXES and target not in c['axes']:
                c['axes'][target] = default_joy_axis()
            route['axes'][comp] = target
        assigned_all = {a for r in c['routes'].values() for a in r['axes'].values() if a}
        if not any(a in JOY_AXES for a in assigned_all):
            for joy_key in tuple(k for k in c['axes'] if k in JOY_AXES):
                del c['axes'][joy_key]
        was_available = set(ui.available)
        if ui.commit(c, True):
            ui.axis_picker = ui.pressed = ui.focus = None
            ui.selected = ui.editor = ui.drag = None
            if target != 'off' and target not in was_available and ui.view_set is not None and not ui.view_set:
                ui.view_set.add(target)
                ui.edit_set.add(target)
            ui.save_selection()
    elif action == 'invert_motion':
        hand, comp = args
        c = deepcopy(ui.config)
        axis = c['routes'][hand]['axes'][comp]
        if axis and axis in c['axes']:
            c['axes'][axis]['inverted'] = not c['axes'][axis]['inverted']
            if ui.commit(c, True):
                ui.selected = ui.editor = ui.drag = None
    elif name=='view:edited':
        ui.view_set = set(ui.targets)
        ui.selected = ui.editor = None
        ui.save_selection()
    elif action=='plot_select':
        ui.activate('select:'+args[0])
    elif action in ('cal','calplot'):
        hand = args[0]
        now = time.monotonic()
        data = current_snapshot(ui, ui.last_snapshot)
        worker = worker_sample(data, now)
        # PC sender supplies output telemetry, never the local capture target.
        facts = worker.get('dashboard_status',worker) or {}
        present = mapping(facts.get('present')).get(hand)
        if worker.get('calibrating')==hand:
            ui.commands.append(('cancel_calibration',hand))
        elif ui.tuning and not worker.get('calibrating') and present is True:
            ui.commands.append(('calibrate',hand))
        else:
            ui.set_action_notice('rejected',('Turn on ' if present is False else 'Checking ')+hand+' controller')
    elif action in ('assign','invert','activate','neutral'):
        c = deepcopy(ui.config)
        hand, value, *rest = args
        route = c['routes'][hand]
        if action=='assign':
            row = value[-1]
            route['axes'][row] = None if route['axes'][row]==value else value
        elif action=='invert':
            c['axes'][value]['inverted'] = not c['axes'][value]['inverted']
        elif action=='activate':
            route.update(activation=value,grip_mode=rest[0])
        else:
            route['neutral_mode'] = value
        if ui.commit(c,True):
            ui.selected = ui.editor = ui.drag = None
            if action=='assign':
                ui.save_selection()
    else:
        return False
    return True


def fresh(stamp, now, ttl):
    return type(stamp) in (int,float) and 0 <= now-stamp < ttl


def current_snapshot(ui, snap):
    return snap if (snap.get('config',ui.config)==ui.config and
                    snap.get('profile_revision',ui.profile_revision)==ui.profile_revision) else {}


def worker_sample(data, now):
    return data if fresh(data.get('sample_time'),now,.25) else {}


def mapping(value):
    return value if isinstance(value,dict) else {}


def sender_sample(data, now):
    row = mapping(data.get('pc_stream'))
    return row if fresh(row.get('stamp_ms'),now*1000,1000) else {}


def telemetry(ui, source):
    # Sender envelope.owner identifies a service, not a physical hand.
    data = source.get('dashboard_status', {} if ui.pc_selected else source) or {}
    assigned = {h:[short(a) for c in 'XYZ' if (a := ui.config['routes'][h]['axes'][c])] for h in HANDS}
    if not isinstance(data,dict) or data.get('assigned',assigned)!=assigned:
        data = {}
    present = {h:v for h,v in mapping(data.get('present')).items() if h in HANDS and type(v) is bool}
    raw_owners = data.get('owners')
    if raw_owners is None:
        raw_owners = (data.get('owner'),) if data.get('owner') in HANDS else ()
    gyro_on = ui.on and data.get('gyro_on',True)
    owners = tuple(h for h in HANDS if gyro_on and h in raw_owners and present.get(h) and assigned[h])
    owner = owners[0] if len(owners) == 1 else None
    return dict(revision=ui.profile_revision, gyro_on=gyro_on, assigned=assigned,
                present=present, eligible=data.get('eligible') or (),
                owner=owner, owners=owners,
                needs_calibration=data.get('needs_calibration') or (), live_axes=data.get('live_axes') or (),
                blocking_error=data.get('blocking_error'))


def pad_readback(snap, pc, side, now):
    if pc:
        source = sender_sample(snap, now)
        row = mapping(mapping(source.get('role_readback')).get(side.lower()))
        pair = (row.get('x'),row.get('y'))
    else:
        if not fresh(snap.get('feedback_stamp'),now,.25):
            return None
        pair = mapping(snap.get('feedback')).get(side)
    if (isinstance(pair,(tuple,list)) and len(pair)==2 and
            all(type(v) in (int,float) and math.isfinite(v) and -1<=v<=1 for v in pair)):
        return tuple(pair)
    return None


def _header_control(ui, d, snap, cmd, box, label, fill, enabled):
    l,t,r,b = box
    focus = cmd==ui.focus and enabled
    if cmd.startswith(('output:', 'tab:')):
        i = ('output:gamepad','output:frame_controller','tab:pc').index(cmd)
        x = 52+186*i
        if fill:
            d.rounded_rectangle((x,t+4,x+185,b-4),11,fill=fill)
        elif i and (ui.pc_selected or ui.config['output_mode'] != ('gamepad','frame_controller')[i-1]):
            d.line((x,t+13,x,b-13), fill=GRID)
        family, mode = label.split('\n')
        for s,size,baseline in ((family,17,t+25),(mode,19,t+51)):
            ink = BG if fill else DIM if size==17 or not enabled else FG
            d.text((x+93,baseline),s,font=ui.f[size],anchor='ms',fill=ink)
    elif cmd=='library':
        known = snap.get('active_key') is not None
        accent = '#9BC8AE'
        d.rectangle(box,fill='#2D3239',outline=GRID)
        if known:
            d.ellipse((l+15,t+14,l+21,t+20),fill=accent)
        d.text((l+29,t+23),'Active profile',font=ui.f[17],fill=accent if known else DIM,anchor='ls')
        d.line((l+137,t+10,l+137,t+23),fill=GRID)
        source = snap.get('layout_source') or {}
        origin = ('From: '+source['label']+(' (edited)' if snap.get('layout_edited') else '')
                  if source else 'Game layout' if snap.get('profile_game') else 'Working layout')
        ui.fit_text(d,l+149,t+23,origin,17,DIM,r-l-178,baseline=True)
        ui.fit_text(d,l+15,t+57,label,30,FG,r-l-62,baseline=True)
        cy = (t+b)//2
        d.line((r-28,cy-3,r-21,cy+4,r-14,cy-3),fill=FG,width=2)
    elif cmd == 'force-on':
        d.rounded_rectangle(box,9,fill='#2c2926' if fill else PLOT,outline='#79664d' if fill else GRID)
        square = (l+13,t+22,l+39,t+48)
        d.rounded_rectangle(square,5,fill=fill or PANEL,outline=fill or DIM)
        if fill:
            d.line(((l+19,t+34),(l+24,t+39),(l+33,t+30)),fill=PANEL,width=3,joint='curve')
        for text,size,y,ink in ((label,17,23,fill or FG),('No Steam shortcut needed',15,47,DIM)):
            font = ui.f[17]
            if size != 17 or font.getlength(text) > r-l-58:
                font = font.font_variant(size=15)
            if font.getlength(text) > r-l-58:
                font = font.font_variant(size=14)
            d.text((l+49,t+y),text,font=font,fill=ink,anchor='lm')
    elif cmd == 'pc-vrlink-info':
        d.rounded_rectangle(box, 9, fill=PLOT, outline=GRID)
        ui.fit_text(d, l + 13, t + 24, 'VRLink \N{MIDDLE DOT} No PC app', 17, BLUE, r - l - 26, center_y=True)
        d.text((l + 13, t + 49), 'Virtual Joy needs PC Bridge',
               font=ui.f[17].font_variant(size=14), fill=DIM, anchor='lm')
    elif cmd == 'scan_pc_bridge':
        bridge = _pc_bridge_status(snap)
        scanning = bool(bridge.get('scanning'))
        online = bool(bridge.get('online'))
        slot_ok = bool(bridge.get('fgs_slot_ok', True))
        slot = bridge.get('fgs_slot') or 1
        host_label = bridge.get('host_name') or bridge.get('host') or ''
        if scanning:
            bg_c, edge_c, dot_c, title_c = STICK_FILL, BLUE, BLUE, BLUE
            title_t, sub_parts = 'Scanning LAN...', ('', 'UDP 39721 \N{MIDDLE DOT} PC Bridge', '')
        elif online and slot_ok:
            bg_c, edge_c, dot_c, title_c = '#1E332D', JOY_EDGE, GREEN, GREEN
            title_t = 'PC Bridge: Online'
            sub_parts = (f'vJoy #{slot} \N{MIDDLE DOT} ', host_label or 'Ready', ' | Scan')
        elif online:
            bg_c, edge_c, dot_c, title_c = '#332B1E', '#A88248', AMBER, AMBER
            title_t, sub_parts = f'PC Bridge: Slot #{slot}?', ('', 'Run Prepare PC', ' | Scan')
        else:
            bg_c, edge_c, dot_c, title_c = '#332B1E', '#A88248', AMBER, AMBER
            title_t, sub_parts = 'Needs PC Bridge', ('', 'Frame-PC-Bridge.exe', ' | Scan')
        d.rounded_rectangle(box, 9, fill=bg_c, outline=edge_c)
        d.ellipse((l + 13, t + 20, l + 21, t + 28), fill=dot_c)
        ui.fit_text(d, l + 29, t + 24, title_t, 17, title_c, r - l - 40, center_y=True)
        sub_font, sub_t = _fit_header_subtitle(ui, sub_parts[0], sub_parts[1], sub_parts[2], r - l - 26)
        d.text((l + 13, t + 49), sub_t, font=sub_font, fill=DIM, anchor='lm')
    elif cmd in ('on','off'):
        d.rounded_rectangle(box,8,fill=fill)
        baseline = round((t+b-ui.f[30].getbbox('H',anchor='ls')[1])/2)
        d.text((l+16,baseline),label,font=ui.f[30],fill=BG,anchor='ls')
        d.rounded_rectangle((r-74,t+19,r-15,t+52),17,fill=BG)
        knob = r-32 if ui.on else r-57
        d.ellipse((knob-12,t+24,knob+12,t+48),fill=FG)
    elif cmd=='back':
        d.rounded_rectangle(box,6,fill=PLOT,outline=GRID)
        d.line((l+12,t+22,r-12,t+22),fill=FG,width=3)
    else:
        return False
    if focus:
        d.rounded_rectangle(box,6,outline=FG,width=2)
    return True


def _scope(ui,d):
    n = len(ui.views)
    viewed = f'Viewing: {n} '+('axis' if n==1 else 'axes') if n or not ui.targets else 'No graphs shown'
    edit = 'Editing: '+(', '.join(map(short,ui.targets)) or 'None')
    size = 30 if ui.f[30].getlength(viewed+edit)+40 < 761 else 19
    font = ui.f[size]
    x = 304
    d.text((x,313),viewed,font=font,fill=FG,anchor='ls')
    x += round(font.getlength(viewed))+20
    d.text((x,313),'|' if n or not ui.targets else '\N{MIDDLE DOT}',font=font,fill=DIM,anchor='ls')
    d.text((x+20,313),edit,font=font,fill=YELLOW if ui.targets else DIM,anchor='ls')


def _cell_text(ui,d,box,label,size,color,*,align='center',group=None,baseline=None):
    """Typeset within an inclusive cell; optional shared left edge for axis rows."""
    l,t,r,b = box
    f = ui.f[size]
    x0,y0,x1,y1 = f.getbbox(label)
    width = x1-x0 if group is None else group
    x = l-x0 if align=='left' else l+(r-l+1-width)//2-x0
    y = (t+b+1-y0-y1)//2 if baseline is None else baseline-f.getmetrics()[0]
    d.text((x,y),label,font=f,fill=color)


def _base(ui, snap, controls):
    img = Image.new('RGBA',(1600,1080),BG)
    d = ImageDraw.Draw(img)
    d.rectangle((28,16,1572,164),fill=PANEL)
    end = 48+round(ui.f[34].getlength(ui.heading))
    ui.center_label(d,(48,31,end,74),ui.heading,34)
    ui.center_label(d,(end+14,31,end+14+round(ui.f[17].getlength('by ALXGtech')),74),'by ALXGtech',17,'#697480')
    d.rounded_rectangle((448,21,1488,84),7,fill=PLOT,outline=GRID)
    ui.center_label(d,(461,31,545,74),'STATUS',19)
    d.line((551,39,551,67),fill=GRID)
    d.rounded_rectangle(MODE_GROUP,14,fill=PLOT,outline=GRID,width=2)
    for hand,x in CARD_X.items():
        d.rectangle((x,177,x+246,1064),fill=PANEL)
        _cell_text(ui,d,rect(x+15,180,217,41),hand.title()+' Hand',30,FG,baseline=210)
        for y,h,label in ((261,26,'Activation'),(384,25,'Axis Routing'),(726,25,'Neutral Position')):
            _cell_text(ui,d,rect(x+15,y,217,h),label,19,DIM,align='left')
        for row_i, comp in enumerate('XYZ'):
            _cell_text(ui,d,rect(x+15,418+row_i*94,124,26),MOTION_TITLE[comp],19,FG,align='left')
        d.line((x+15,854,x+231,854),fill=GRID)
    for axis,x in selectors(_selector_axes(ui)):
        hdr_color = GREEN if axis in JOY_AXES else (FG if axis in ui.available else DIM)
        ui.center_label(d,(x,177,x+117,198),axis.replace('_',' '),19,hdr_color)
    views = len(ui.views)
    _scope(ui,d)
    for axis,box in ui.plots():
        ui.draw_plot(d,axis,box,base=True)
    if not views:
        hint = 'Select axes to view their curves.' if ui.available else 'Assign a motion on either hand to show its curve.'
        ui.center_label(d,(298,376,1302,469),hint,24,DIM)
    d.text((304,986),'Curve',font=ui.f[19],fill=DIM,anchor='ls')
    for i,(key,label,*_) in enumerate(FIELDS):
        x = 304+250*i
        d.rounded_rectangle(rect(x,1007,241,58),6,fill=PANEL)
        d.text((x+12,1031),label,font=ui.f[19],fill=FG,anchor='ls')
        l,r,y = rail(i)
        d.line((l,y,r,y),fill=GRID,width=4)
        v = ui.group_value(key)
        if v is not None:
            _,lo,hi,_ = ui.slider_bounds(key)
            pos = round(l+(r-l)*max(0,min(1,(v-lo)/(hi-lo)))) if hi>lo else l
            d.line((l,y,pos,y),fill=SLIDER_TINT[i],width=4)
            d.ellipse((pos-6,y-6,pos+6,y+6),fill=SLIDER_TINT[i])
    for cmd,box,label,fill,edit,enabled in controls:
        if not label:
            if cmd==ui.focus:
                d.rectangle(box,outline=FG)
            continue
        l,t,r,b = box
        if _header_control(ui,d,snap,cmd,box,label,fill,enabled):
            continue
        if cmd.startswith('pick_axis:'):
            _draw_pick_button(ui, d, box, label, edit, cmd == ui.focus, enabled)
            continue
        selector = cmd.startswith(('view:', 'select:')) or cmd=='apply_selected'
        ink = DIM if not enabled else BG if fill else FG
        outline = FG if cmd==ui.focus and enabled else YELLOW if edit else fill if fill and enabled and not selector else GRID
        surface = (fill or ('#343C49' if selector else '#313A46')) if enabled else PLOT
        d.rounded_rectangle(box,4 if t<960 else 5,fill=surface,outline=outline,width=2 if edit or cmd==ui.focus else 1)
        if cmd.startswith(('activate:', 'invert_motion:', 'neutral:', 'cal:')):
            _cell_text(ui,d,box,label,17,ink)
        elif cmd=='apply_selected' and ui.f[17].getlength(label)>r-l-6:
            ui.fit_text(d,l+3,(t+b)//2,label,17,ink,r-l-6,center_x=True,center_y=True)
        else:
            ui.center_label(d,box,label,17,ink)
    return img


def _draw_pick_button(ui, d, box, axis, is_open, focused, enabled):
    l, t, r, b = box
    cy = (t + b) // 2
    is_joy = axis in JOY_AXES
    is_stick = axis in MOTION_AXES
    if not enabled:
        surface, outline = PLOT, GRID
    elif is_joy:
        surface, outline = JOY_FILL, JOY_EDGE
    elif is_stick:
        surface, outline = STICK_FILL, STICK_EDGE
    else:
        surface, outline = '#2D3540', GRID
    if is_open:
        outline = YELLOW
    elif focused and enabled:
        outline = FG
    d.rounded_rectangle(box, 6, fill=surface, outline=outline, width=2 if (is_open or (focused and enabled)) else 1)
    if is_joy or is_stick:
        chip = (l + 8, t + 9, l + 54, b - 9)
        chip_fill = (GREEN if is_joy else BLUE) if enabled else ('#2E4741' if is_joy else '#364452')
        chip_ink = BG if enabled else DIM
        tag = 'JOY' if is_joy else mode_stick_tag(ui)
        d.rounded_rectangle(chip, 4, fill=chip_fill)
        d.text(((chip[0] + chip[2]) // 2, (chip[1] + chip[3]) // 2), tag,
               font=ui.f[17].font_variant(size=14), fill=chip_ink, anchor='mm')
        text = (f"Virtual \N{MIDDLE DOT} {axis.replace('_', ' ')}" if is_joy
                else f"{axis.split('_')[0]} Stick \N{MIDDLE DOT} {short(axis)}")
        ui.fit_text(d, l + 62, cy, text, 17, FG if enabled else DIM, (r - 24) - (l + 62), center_y=True)
    else:
        ui.fit_text(d, l + 14, cy, 'Off', 17, DIM, (r - 24) - (l + 14), center_y=True)
    chev_color = ((GREEN if is_joy else BLUE if is_stick else DIM) if enabled else DIM)
    d.line(((r - 18, cy - 2), (r - 13, cy + 3), (r - 8, cy - 2)), fill=chev_color, width=2)


def _draw_picker(ui, d, img, data):
    hand, comp = ui.axis_picker
    current = ui.config['routes'][hand]['axes'][comp]
    crop = img.crop((290, 177, 1310, 1064))
    img.paste(Image.blend(crop, Image.new('RGBA', crop.size, BG), 0.72), (290, 177))
    border = GREEN if current in JOY_AXES else BLUE
    d.rounded_rectangle(PICKER_BOX, 12, fill=PANEL, outline=border, width=2)
    d.text((392, 282), f'{hand.title()} Hand \N{MIDDLE DOT} {MOTION_TITLE[comp]} Output', font=ui.f[28], fill=FG)
    d.text((392, 320), 'Pick a compatible stick axis or an independent Virtual Joy axis (-100..+100%).',
           font=ui.f[17], fill=DIM)
    tag = mode_stick_tag(ui)
    stick_heading = ('Gamepad Stick (PAD - no PC app required)' if tag == 'PAD'
                     else 'Frame Controller Stick (VR - VRLink, no PC app required)' if ui.pc_selected
                     else 'Frame Controller Stick (VR - no PC app required)')
    d.text((392, 424), stick_heading, font=ui.f[19], fill=BLUE)
    d.text((392, 544), 'Virtual Joy (JOY - 6 independent bipolar axes)', font=ui.f[19], fill=GREEN)
    joy_sub = ('Windows vJoy - requires Frame-PC-Bridge.exe on PC' if ui.pc_selected
               else 'Local Linux Virtual Joystick - works standalone, no PC needed')
    d.text((392, 571), joy_sub, font=ui.f[17], fill=DIM)

    sub_font = ui.f[17].font_variant(size=14)
    for cmd, box, top, sub, kind, selected, enabled in picker_buttons(ui, data):
        l, t, r, b = box
        focused = cmd == ui.focus and enabled
        if kind == 'close':
            d.rounded_rectangle(box, 6, fill='#313A46', outline=FG if focused else GRID, width=2 if focused else 1)
            ui.center_label(d, box, top, 17, FG)
        elif kind == 'off':
            fill_c = '#394352' if selected else '#2D3540'
            edge_c = FG if focused else (BLUE if selected else GRID)
            d.rounded_rectangle(box, 6, fill=fill_c, outline=edge_c, width=2 if (selected or focused) else 1)
            ui.center_label(d, box, top, 17, FG if selected else DIM)
        elif kind == 'scan':
            fill_c = STICK_FILL if enabled else PLOT
            edge_c = FG if focused else (BLUE if enabled else GRID)
            d.rounded_rectangle(box, 6, fill=fill_c, outline=edge_c, width=2 if focused else 1)
            ui.center_label(d, box, top, 17, BLUE if enabled else DIM)
        elif kind in ('stick', 'stick_other'):
            fill_c = BLUE if selected else (STICK_FILL if kind == 'stick_other' else '#2D3540')
            edge_c = FG if focused else (BLUE if selected else (STICK_EDGE if kind == 'stick_other' else GRID))
            d.rounded_rectangle(box, 7, fill=fill_c, outline=edge_c, width=2 if (selected or focused) else 1)
            top_ink = BG if selected else FG
            sub_ink = BG if selected else (AMBER if kind == 'stick_other' else DIM)
            ui.center_label(d, (l, t + 6, r, t + 36), top, 19, top_ink)
            d.text(((l + r) // 2, t + 48), sub, font=sub_font, fill=sub_ink, anchor='mm')
        else:
            if selected:
                fill_c, edge_c, top_ink, sub_ink = GREEN, GREEN, BG, BG
            elif not enabled:
                fill_c, edge_c, top_ink, sub_ink = PLOT, GRID, DIM, DIM
            elif kind == 'joy_other':
                fill_c, edge_c, top_ink, sub_ink = JOY_FILL, JOY_EDGE, FG, AMBER
            else:
                fill_c, edge_c, top_ink, sub_ink = '#2D3540', GRID, FG, DIM
            if focused:
                edge_c = FG
            d.rounded_rectangle(box, 7, fill=fill_c, outline=edge_c, width=2 if (selected or focused) else 1)
            ui.center_label(d, (l, t + 10, r, t + 44), top, 19, top_ink)
            d.text(((l + r) // 2, t + 60), sub, font=sub_font, fill=sub_ink, anchor='mm')

    d.line((392, 714, 1208, 714), fill=GRID)
    if not ui.pc_selected:
        ui.fit_text(d, 392, 761,
                    'FGS Virtual Stick opens automatically in Standalone when GYRO ON and any Joy axis is bound.',
                    17, DIM, 816, center_y=True)
    else:
        bridge = _pc_bridge_status(data)
        slot = bridge.get('fgs_slot') or 1
        host_label = bridge.get('host_name') or bridge.get('host') or 'PC'
        rtt = _finite_rtt(bridge)
        rtt_str = f'{rtt:d} ms' if rtt is not None else '--'
        if bridge.get('scanning'):
            msg, ink = 'Scanning LAN (UDP 39721) for Frame-PC-Bridge.exe...', BLUE
        elif bridge.get('online') and bridge.get('fgs_slot_ok', True):
            msg = f'PC Bridge: Online \N{MIDDLE DOT} {host_label} \N{MIDDLE DOT} vJoy #{slot} ({rtt_str})'
            ink = GREEN
        elif bridge.get('online'):
            msg = f'PC Bridge: Online ({host_label}) - run Prepare PC in Frame-PC-Bridge.exe for Slot #{slot}'
            ink = AMBER
        else:
            msg = 'PC Bridge: Offline - run Frame-PC-Bridge.exe on Windows PC, then click Scan LAN.'
            ink = AMBER
        ui.fit_text(d, 392, 761, msg, 17, ink, 628, center_y=True)


def _card(ui,d,hand,state,axes,pair):
    x = CARD_X[hand]+15
    badge,severity = hand_status(state,hand)
    box = rect(x+46,222,125,28)
    surface,edge = {'ok':('#263E37',None),'warning':('#3D3422','#8B723A')}.get(severity,(PLOT,GRID))
    d.rounded_rectangle(box,4,fill=surface,outline=edge)
    ui.center_label(d,box,badge,17,SEVERITY[severity])
    assigned_rows = [(comp, a) for comp in 'XYZ' if (a := ui.config['routes'][hand]['axes'][comp])]
    assigned = [a for _, a in assigned_rows]
    active = badge=='Active'
    angles = [(MOTION_TITLE[comp],
               axes.get(a,{}).get('angle') if active and axes.get(a,{}).get('source',hand)==hand else None)
              for comp, a in assigned_rows]
    line = '   '.join(f'{label} {v:+.0f}\N{DEGREE SIGN}' if v is not None else label+' --' for label,v in angles) or '--'
    side = next((s for s in ('Left','Right') if set(assigned)=={s+'_X',s+'_Y'}),None)
    # The current spec adds a stick/owner caption above paired readback. Keep
    # the square at the approved baseline and spend the space above it only.
    offset = -15 if side else (-12 if len(angles) == 3 else 0)
    _cell_text(ui,d,rect(x,877+offset,217,26),'Controller angle',19,FG,align='left')
    if len(angles)==3:
        # Three full names and signed degree values need two lines, not ellipsis.
        for i,(label,value) in enumerate(angles):
            _cell_text(ui,d,rect(x+72*i,890,72,18),label,17,DIM)
            _cell_text(ui,d,rect(x+72*i,908,72,18),'--' if value is None else f'{value:+.0f}\N{DEGREE SIGN}',17,DIM)
    else:
        _cell_text(ui,d,rect(x,904+offset,217,26),line,17,DIM)
    _cell_text(ui,d,rect(x,934+(-15 if side else 0),217,26),'Pad output' if side else 'Live output',19,FG,align='left')
    if side:
        stick_axes = (side+'_X', side+'_Y')
        stick_owners = tuple(dict.fromkeys(
            axes[a]['source'] for a in stick_axes if a in axes and axes[a].get('source') in HANDS))
        if not stick_owners and active:
            stick_owners = (hand,)
        caption = side+' Stick \N{MIDDLE DOT} '+(
            stick_owners[0].title()+' Hand' if len(stick_owners)==1 else
            'Left & Right' if len(stick_owners)==2 else 'No gyro owner')
        ui.fit_text(d,x,951,caption,17,DIM,217,center_y=True,center_x=True)
        font = ui.f[17]
        keys = [side[0]+c for c in 'XY']
        width = (round(font.getlength('No fresh data')) if pair is None else
                 max(round(font.getlength(k)) for k in keys)+8+round(font.getlength('+100%'))) + 2
        px = x+(217-99-14-width)//2
        cx,cy = px+49,1012
        readout = px+99+14
        d.rectangle((cx-49,cy-49,cx+49,cy+49),fill=PLOT,outline=GRID)
        d.line((cx-49,cy,cx+49,cy),fill=GRID)
        d.line((cx,cy-49,cx,cy+49),fill=GRID)
        if pair is None:
            ui.center_label(d,rect(readout,cy-14,width,29),'No fresh data',17,DIM)
        else:
            px,py = cx+round(43*pair[0]),cy-round(43*pair[1])
            d.ellipse((px-5,py-5,px+5,py+5),fill=BLUE)
            for i,v in enumerate(pair):
                mid = cy-17+34*i
                d.text((readout,mid),keys[i],font=font,fill=BLUE,anchor='lm')
                d.text((readout+width-1,mid),f'{v:+.0%}',font=font,fill=BLUE,anchor='rm')
    else:
        tag_font = ui.f[17].font_variant(size=13)
        stick_tag = mode_stick_tag(ui)
        for i, (_, a) in enumerate(assigned_rows):
            value = axes.get(a,{}).get('output') if active and axes.get(a,{}).get('source',hand)==hand else None
            is_joy = a in JOY_AXES
            box = rect(x, 963+i*31, 217, 28)
            pill_fill = PLOT if value is None else (JOY_FILL if is_joy else STICK_FILL)
            pill_edge = GRID if value is None else (JOY_EDGE if is_joy else STICK_EDGE)
            d.rounded_rectangle(box, 4, fill=pill_fill, outline=pill_edge)
            chip = (x + 4, 963 + i*31 + 4, x + 46, 963 + i*31 + 24)
            chip_fill = (GREEN if is_joy else BLUE) if value is not None else '#2C333E'
            d.rounded_rectangle(chip, 3, fill=chip_fill)
            d.text(((chip[0]+chip[2])//2, (chip[1]+chip[3])//2), 'JOY' if is_joy else stick_tag,
                   font=tag_font, fill=BG if value is not None else DIM, anchor='mm')
            name_txt = a.replace('_', ' ') if is_joy else (short(a) + ' LT/RT' if a.endswith('Z') else short(a))
            val_txt = '--' if value is None else f'{value:+.0%}'
            mid_y = 963 + i*31 + 14
            d.text((x + 54, mid_y), name_txt, font=ui.f[17], fill=FG if value is not None else DIM, anchor='lm')
            val_ink = (GREEN if is_joy else BLUE) if value is not None else DIM
            d.text((x + 211, mid_y), val_txt, font=ui.f[17], fill=val_ink, anchor='rm')
        if not assigned_rows:
            ui.center_label(d,rect(x,963,217,35),'No axes assigned',17,DIM)


def _notices(ui, data, worker, source, state, now):
    def events(row):
        incoming = row.get('dashboard_notice') or ()
        return [incoming] if isinstance(incoming,dict) else list(incoming)

    # Calibration runs on the local worker even when the PC producer is stopped.
    notices = events(data)
    if ui.pc_selected:
        notices = [e for e in notices if e['kind'] in ('calibrated','rejected')] + events(source)
    rejection = data.get('layout_event')
    if rejection and rejection['kind']=='rejected':
        notices.append(rejection)

    # Older workers expose a level for calibration feedback, not an event.
    # Latch its first appearance, never restart the TTL on a repaint.
    context = ui.profile_revision,ui.pc_selected,ui.config['output_mode']
    previous = ui.hand_observation
    if previous and previous[0]!=context:
        previous = None
        ui.lost_notice = ui.cal_notice = ui.action_notice = None
    prev_owners = previous[1] if previous else ()
    if isinstance(prev_owners, str):
        prev_owners = (prev_owners,)
    elif prev_owners is None:
        prev_owners = ()
    for owner in prev_owners:
        if state['gyro_on'] and owner not in state['owners'] and state['present'].get(owner) is False:
            ui.lost_notice = dict(kind='lost', text=owner.title()+' controller lost',
                                  revision=ui.profile_revision, at=now)
            break
    cal = worker.get('notice_hand'), worker.get('notice')
    if all(cal) and not data.get('dashboard_notice') and (not previous or cal!=previous[2]):
        failed = any(term in cal[1].lower() for term in ('fail','unavailable','cancel','lost','reject'))
        ui.cal_notice = dict(kind='rejected' if failed else 'calibrated', text=cal[0].title()+': '+cal[1],
                             revision=ui.profile_revision, at=now)
    ui.hand_observation = context,state['owners'],cal
    return notices + [n for n in (ui.lost_notice,ui.cal_notice,ui.action_notice) if n]


def render(ui, snap, now):
    data = current_snapshot(ui, snap)
    worker = worker_sample(data, now)
    cal = calibration_ui.from_worker(ui, worker)
    source = sender_sample(data, now) if ui.pc_selected else worker
    state = telemetry(ui,source)
    save = data.get('save_status') or ''
    pc = mapping(data.get('pc_stream'))
    # PcService also synthesizes an unstamped Fault directly from systemd.
    pc_fault = (pc.get('reason') or 'PC output fault' if ui.pc_selected and pc.get('state')=='Fault'
                and ('stamp_ms' not in pc or source) else '')
    state['blocking_error'] = (data.get('blocking_error') or state['blocking_error'] or ui.library_error or
                               (ui.pc_error if ui.pc_selected else data.get('error')) or pc_fault or
                               data.get('profile_error') or (save if save.startswith('Not saved') else None))
    key = 'calculated' if ui.pc_selected else 'axes'
    active_owners = tuple(h for h in state['owners'] if ui.tuning and h in state['eligible'])
    fallback_owner = active_owners[0] if len(active_owners) == 1 else None
    axes = {a:s for a,s in mapping(source.get(key)).items() if isinstance(s,dict) and a in ui.available
            and (src := s.get('source', fallback_owner)) in active_owners
            and short(a) in state['assigned'].get(src, ())
            and short(a) in state['live_axes'] and s.get('active')
            and s.get('valid',True) and type(s.get('angle')) in (float,int) and math.isfinite(s['angle'])
            and type(s.get('output')) in (float,int) and -1 <= s['output'] <= 1}
    if key in source:
        state['live_axes'] = [short(a) for a in axes]
    status = select_status(state,_notices(ui,data,worker,source,state,now),now)
    if not state['blocking_error'] and data.get('startup_warning') and not ui.on:
        status = data['startup_warning'], 'warning'
    if cal.busy and not state['blocking_error'] and status==select_status(state,None,now):
        status = cal.busy.title()+' controller: '+cal.countdown, 'warning'
    if ui.pc_selected and status==('Checking','info') and source.get('state') in ('Waiting','Recovering','Acquiring'):
        reason = source.get('reason')
        status = 'PC '+source['state']+(': '+reason if reason else ''), 'warning'
    pairs = {s:pad_readback(data,ui.pc_selected,s,now) for s in ('Left','Right')}
    has_stick = any(a in MOTION_AXES for a in ui.available)
    if ui.force_on and has_stick and status == ('Ready','ok') and not any(v is not None for v in pairs.values()):
        status = 'Waiting for VR app', 'info'
    if not ui.pc_selected and data.get('vjoy_error') and status in (('Ready', 'ok'), ('Checking', 'info')):
        status = data['vjoy_error'], 'warning'
    controls = list(buttons(ui,data,now))
    bridge_key = _pc_bridge_key(data) if ui.pc_selected else None
    picker_rtt = _finite_rtt(_pc_bridge_status(data)) if (ui.pc_selected and ui.axis_picker) else None
    base_key = ('hand',json.dumps([ui.config,ui.views,ui.targets,ui.selected,ui.focus,controls,
                                   ui.pc_selected,ui.force_frame_tab,bridge_key,
                                   data.get('active_key'),data.get('layout_source'),data.get('layout_edited'),data.get('profile_game')],sort_keys=True))
    key = (base_key,status,cal,repr(state),repr(axes),repr(pairs),repr(ui.editor),ui.message,ui.apply_hover,
           ui.axis_picker,ui.focus if ui.axis_picker else None,bridge_key,picker_rtt)
    if key==ui.live_key:
        return ui.live_image
    if base_key!=ui.base_key:
        ui.base_image = _base(ui,data,controls)
        calibration_ui.dim_plots(ui,ui.base_image,cal)
        ui.base_key = base_key
    img = ui.base_image.copy()
    d = ImageDraw.Draw(img)
    text,severity = status
    accent = SEVERITY[severity]
    d.rectangle((449,30,453,75),fill=accent)
    ui.fit_text(d,558,53,text,34,FG if severity=='info' else accent,925,center_y=True,center_x=True)
    for hand in HANDS:
        row = ui.config['routes'][hand]['axes']['X']
        _card(ui,d,hand,state,axes,pairs.get(row.split('_')[0]) if row else None)
    for axis,box in ui.plots():
        if axis in axes and not cal.for_axis(ui.config,axis):
            ui.draw_plot(d,axis,box,axes[axis],image=img)
    calibration_ui.draw(ui,d,cal)
    if ui.apply_hover and not ui.axis_picker:
        d.rounded_rectangle((674,326,1295,369),5,fill=PANEL,outline=BLUE)
        ui.center_label(d,(674,326,1295,369),'Copy points, preset, rounding, range, deadzones and smoothing.',17)
    if ui.axis_picker:
        _draw_picker(ui, d, img, data)
    if ui.editor:
        ui.draw_keypad(d)
    ui.live_key,ui.live_image = key,img
    return img
