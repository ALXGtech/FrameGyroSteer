"""Interactive hand-route dashboard. All device evidence comes from snapshots."""
from copy import deepcopy
import json
import math
import time

from PIL import Image, ImageDraw

import calibration_ui
from core import PRESETS
from dashboard_layout import CARD_X, HANDS, MASTER, MODE_GROUP, PROFILE, hand_cells, mode_segment, rail, rect, selectors
from dashboard_status import hand_status, select_status
from multi_ui import (AMBER, BG, BLUE, DIM, FG, FIELDS, GREEN, GRID, LAV, OFF_RED,
                      PANEL, PLOT, SLIDER_TINT, YELLOW)

SEVERITY = dict(ok=GREEN, warning=YELLOW, info=DIM, error=OFF_RED)
MOTION = dict(X='roll', Y='pitch', Z='yaw')
FORCE_BOX = (1049, 90, 1281, 161)


def short(axis):
    return axis[0]+axis[-1]


def _hand_buttons(ui, hand, busy):
    route = ui.config['routes'][hand]
    for command, box in hand_cells(hand):
        action, _, *args = command.split(':')
        fill, enabled = None, ui.tuning
        if action == 'activate':
            button, mode = args
            label = ('Grip' if button=='grip' else 'LB' if hand=='left' else 'RB')+' '+mode.title()
            if (button,mode)==(route['activation'],route['grip_mode']):
                fill = BLUE
        elif action in ('assign','invert'):
            axis, = args
            assigned = axis == route['axes'][axis[-1]]
            if action=='assign':
                label = f'{short(axis)} ({MOTION[axis[-1]]})'
                fill = BLUE if assigned else None
            else:
                inverted = ui.config['axes'][axis]['inverted']
                label = short(axis)+(' Inverted' if inverted else '')
                enabled = enabled and assigned
                fill = LAV if assigned and inverted else None
        elif action=='neutral':
            label = 'Fixed' if args[0]=='calibrated' else 'On Activation'
            fill = BLUE if route['neutral_mode']==args[0] else None
        else:
            label = 'Cancel' if busy==hand else 'Set (2s)'
            enabled = busy==hand or (enabled and not busy and route['neutral_mode']=='calibrated')
        yield command, box, label, fill, False, enabled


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
    if not ui.pc_selected and local_mode == 'frame_controller' and ui.library_panel is not None:
        yield tile('force-on', FORCE_BOX, 'Non-Steam Force On', AMBER if ui.force_on else None,
                   enabled=not (ui.library_error or busy))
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

    for axis,x in selectors():
        enabled = ui.tuning and axis in ui.available
        yield tile('view:'+axis,rect(x,201,118,36),'Viewing' if axis in ui.views else 'View',
                   BLUE if axis in ui.views else None,enabled)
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
    if data.get('save_blocked') and (ui.pc_selected or local_mode != 'frame_controller'):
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
        for y,h,label in ((261,26,'Activation'),(555,25,'Invert Axis'),(726,25,'Neutral Position')):
            _cell_text(ui,d,rect(x+15,y,217,h),label,19,DIM,align='left')
        d.line((x+15,854,x+231,854),fill=GRID)
        for i,label in enumerate(('Left Stick','Right Stick')):
            _cell_text(ui,d,rect(x+15+i*112,385,105,26),label,19,FG,align='left')
    for axis,x in selectors():
        ui.center_label(d,(x,177,x+117,198),axis.replace('_',' '),19,FG if axis in ui.available else DIM)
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
        selector = cmd.startswith(('view:', 'select:')) or cmd=='apply_selected'
        ink = DIM if not enabled else BG if fill else FG
        outline = FG if cmd==ui.focus and enabled else YELLOW if edit else fill if fill and enabled and not selector else GRID
        surface = (fill or ('#343C49' if selector else '#313A46')) if enabled else PLOT
        d.rounded_rectangle(box,4 if t<960 else 5,fill=surface,outline=outline,width=2 if edit or cmd==ui.focus else 1)
        if cmd.startswith('assign:'):
            side = label[0]
            font = ui.f[17]
            width = max(font.getbbox(f'{side}{a} ({m})')[2] for a,m in MOTION.items())
            _cell_text(ui,d,box,label,17,ink,group=width)
        elif cmd.startswith(('activate:', 'invert:', 'neutral:', 'cal:')):
            _cell_text(ui,d,box,label,17,ink)
        elif cmd=='apply_selected' and ui.f[17].getlength(label)>r-l-6:
            ui.fit_text(d,l+3,(t+b)//2,label,17,ink,r-l-6,center_x=True,center_y=True)
        else:
            ui.center_label(d,box,label,17,ink)
    return img


def _card(ui,d,hand,state,axes,pair):
    x = CARD_X[hand]+15
    badge,severity = hand_status(state,hand)
    box = rect(x+46,222,125,28)
    surface,edge = {'ok':('#263E37',None),'warning':('#3D3422','#8B723A')}.get(severity,(PLOT,GRID))
    d.rounded_rectangle(box,4,fill=surface,outline=edge)
    ui.center_label(d,box,badge,17,SEVERITY[severity])
    assigned = [a for a in ui.config['routes'][hand]['axes'].values() if a]
    active = badge=='Active'
    angles = [(MOTION[a[-1]].title(),
               axes.get(a,{}).get('angle') if active and axes.get(a,{}).get('source',hand)==hand else None)
              for a in assigned]
    line = '   '.join(f'{label} {v:+.0f}\N{DEGREE SIGN}' if v is not None else label+' --' for label,v in angles) or '--'
    side = next((s for s in ('Left','Right') if set(assigned)=={s+'_X',s+'_Y'}),None)
    # The current spec adds a stick/owner caption above paired readback. Keep
    # the square at the approved baseline and spend the space above it only.
    offset = -15 if side else 0
    _cell_text(ui,d,rect(x,877+offset,217,26),'Controller angle',19,FG,align='left')
    if len(angles)==3:
        # Three full names and signed degree values need two lines, not ellipsis.
        for i,(label,value) in enumerate(angles):
            _cell_text(ui,d,rect(x+72*i,901,72,18),label,17,DIM)
            _cell_text(ui,d,rect(x+72*i,919,72,18),'--' if value is None else f'{value:+.0f}\N{DEGREE SIGN}',17,DIM)
    else:
        _cell_text(ui,d,rect(x,904+offset,217,26),line,17,DIM)
    _cell_text(ui,d,rect(x,934+offset,217,26),'Pad output' if side else 'Gyro output',19,FG,align='left')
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
        for i,a in enumerate(assigned):
            value = axes.get(a,{}).get('output') if active and axes.get(a,{}).get('source',hand)==hand else None
            label = short(a)+('  Yaw \N{RIGHTWARDS ARROW} LT/RT' if a.endswith('Z') else '')
            box = rect(x if a.endswith('Z') else x+56,963+i*31,217 if a.endswith('Z') else 105,28)
            d.rounded_rectangle(box,4,fill=PLOT if value is None else '#263E37',outline=GRID if value is None else '#4E8873')
            ui.center_label(d,box,label+('  --' if value is None else f'  {value:+.0%}'),17,GREEN if value is not None else DIM)
        if not assigned:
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
    if ui.force_on and status == ('Ready','ok') and not any(v is not None for v in pairs.values()):
        status = 'Waiting for VR app', 'info'
    controls = list(buttons(ui,data,now))
    base_key = ('hand',json.dumps([ui.config,ui.views,ui.targets,ui.selected,ui.focus,controls,
                                   data.get('active_key'),data.get('layout_source'),data.get('layout_edited'),data.get('profile_game')],sort_keys=True))
    key = (base_key,status,cal,repr(state),repr(axes),repr(pairs),repr(ui.editor),ui.message,ui.apply_hover)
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
    if ui.apply_hover:
        d.rounded_rectangle((674,326,1295,369),5,fill=PANEL,outline=BLUE)
        ui.center_label(d,(674,326,1295,369),'Copy points, preset, rounding, range, deadzones and smoothing.',17)
    if ui.editor:
        ui.draw_keypad(d)
    ui.live_key,ui.live_image = key,img
    return img
