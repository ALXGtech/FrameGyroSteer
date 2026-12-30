"""v10 dashboard. Only worker snapshots supply live readings."""
import copy
import json
import math
import time

from PIL import Image, ImageDraw, ImageOps
import calibration_ui
import ui as legacy
from core import POWERS, PRESETS, reset_curve, validate
from curve_rounding import geometry
from multi import ALL_AXES, JOY_AXES, MOTION_AXES, Z_AXES, axis_response, calibration_required, migrate, short_axis
from game_profiles import view_selection

W, H = 1600, 1080
BODY_TOP = 141
STATUS_LEFT, STATUS_RIGHT = 880, 1545
NATIVE_STATUS_LEFT = 1052
MODE_TOP, MODE_BOTTOM = 66, 137
PROFILE_RECT = (632, MODE_TOP, 1034, MODE_BOTTOM)
PROFILE_FILL = '#383344'
HEADER_CENTER_Y = 48
BG, PANEL, FG, DIM, BLUE, AMBER, LAV = (legacy.BG, legacy.PANEL, legacy.FG, legacy.DIM,
                                      legacy.BLUE, legacy.AMBER, legacy.LAV)
GREEN, YELLOW, GRID, PLOT = '#86E4B3', '#F4D467', '#465161', '#20252D'
OFF_RED = '#FF797D'
GX, GR, CY, GH = 350, 1284, 593, 244
FIELDS = [('angle_range_deg', 'Range', 1., 120., 1.), ('input_deadzone_deg', 'Deadzone', 0., 119.9, .1),
          ('anti_deadzone', 'Anti-deadzone', 0., 1., .001), ('smoothing_ms', 'Smoothing', 0., 200., 1.)]
SLIDER_TINT = (legacy.TEAL, legacy.ROSE, LAV, BLUE)
TUNING_FIELDS = ('points', 'base_preset', 'curve_smooth') + tuple(row[0] for row in FIELDS)
CLONE_BUTTONS = {'clone_cancel': (726, 609, 892, 670), 'clone_confirm': (912, 609, 1130, 670)}
LIMIT_FILLS = ('#29413A', '#50333C', '#383048')


def slider_rail(i):
    x = 304 + i*247
    return x+8, x+225, 993


def title(axis):
    return axis.replace('_', ' ')


def read_config(config):
    if config.get('schema_version') == 5:
        from hand_config import convert_config
        return convert_config(config, {})
    return migrate(config)


def plot_trace(axis, span):
    # Keep the base grid, but sample both sides of narrow steps even when they
    # fall entirely between grid angles. Use the same trim geometry as response.
    points = tuple(map(tuple, axis['points']))
    knots = {u for u, _ in points}
    if axis['curve_smooth']:
        power = POWERS[axis['base_preset']]
        _, corners = geometry(power, points)
        for (left, _), (knot, _), (right, _) in corners:
            for lo, hi in ((left, knot), (knot, right)):
                knots.update((lo+(hi-lo)*i/16)**(1/power) for i in range(17))
    deadzone = axis['input_deadzone_deg']
    travel = axis['angle_range_deg']-deadzone
    angles = {span*i/100 for i in range(101)}
    angles.update(deadzone+u*travel for u in knots)
    angles.update(-a for a in tuple(angles))
    return [(a, axis_response(axis, a)) for a in sorted(angles)]


class UI(legacy.UI):
    graph_bounds = (GX, GR, CY, GH)
    heading = 'FrameGyroSteer'

    def __init__(self, config, on_change):
        super().__init__(read_config(config), on_change)
        self.view_axis = None
        self.edit_set = set(self.available[:1])
        self.point_edit = False
        self.profile_revision = None
        self.profile_ready = True
        self.pc_selected = False
        self.force_on = False
        self.force_frame_tab = False
        self.on_selection = None
        self.library_panel = self.on_library = self.view_set = None
        self.library_error = self.pc_error = ''
        self.base_key = self.base_image = self.live_key = self.live_image = None
        self.plot_traces = {}
        self.clone_request = None
        self.axis_picker = None
        self.action_notice = None
        self.hand_observation = None
        self.lost_notice = self.cal_notice = None
        self.apply_hover = False
        if self.hand_routes:
            self.view_set = set(self.available[:1])

    @property
    def hand_routes(self):
        return self.config['schema_version'] == 5

    def enable_library(self, on_open=None):
        """Native Frame opt-in; desktop retains its existing View and controls."""
        from library_panel import LibraryPanel
        self.library_panel = LibraryPanel(self.f)
        self.on_library = on_open
        self.view_set = set(self.available[:1])
        return self.library_panel

    def use_profile(self, snapshot):
        self.force_on = snapshot.get('force_on', False)
        if self.pc_selected:
            self.force_frame_tab = False
        revision = snapshot['profile_revision']
        if revision != self.profile_revision:
            self.clone_request = self.axis_picker = None
            self.profile_revision = revision
            was_hand = self.hand_routes
            self.config = read_config(snapshot['config'])
            self.action_notice = self.hand_observation = self.lost_notice = self.cal_notice = None
            self.apply_hover = False
            if self.hand_routes:
                self.view_set = set()
            elif was_hand and self.library_panel is None:
                self.view_set = None
            if self.view_set is not None:
                self.view_set = set(snapshot['profile_view'])
            else:
                view = view_selection(self.config,snapshot['profile_view'])
                self.view_axis = view[0] if len(view)==1 else None
            self.edit_set = set(snapshot['profile_edit'])
            self.drag = self.pressed = self.selected = self.editor = self.focus = None
            self.message = ''
        self.profile_ready = snapshot['profile_ready']
        self.on = snapshot['on']

    @property
    def on(self):
        return self._on

    @on.setter
    def on(self, value):
        if not value and getattr(self, '_on', False):
            self.action_notice = self.hand_observation = self.lost_notice = self.cal_notice = None
            self.clone_request = self.axis_picker = None
            self.drag = self.pressed = self.selected = self.editor = self.focus = None
        self._on = value

    @property
    def tuning(self):
        return self.on and (not self.hand_routes or self.profile_ready)

    def view_right_x(self):
        self.view_axis = 'Right_X' if 'Right_X' in self.available else None
        self.edit_set = {'Right_X'} if self.view_axis else set()
        if self.view_set is not None:
            self.view_set = self.edit_set.copy()

    def save_selection(self):
        if self.on_selection is not None:
            view = self.views if self.view_set is not None else [self.view_axis] if self.view_axis else list(MOTION_AXES)
            self.on_selection(view,self.targets,self.profile_revision)

    @property
    def available(self):
        if self.hand_routes:
            assigned = {name for r in self.config['routes'].values() for name in r['axes'].values() if name}
            return [name for name in ALL_AXES if name in assigned]
        return [a for a in MOTION_AXES if self.config['axes'][a]['enabled']]

    @property
    def views(self):
        if self.view_set is not None:
            return [a for a in self.available if a in self.view_set]
        return [a for a in self.available if self.view_axis is None or a==self.view_axis]

    @property
    def targets(self):
        return [a for a in self.available if a in self.edit_set]

    @property
    def reference(self):
        return self.views[0] if len(self.views) == 1 else None

    @property
    def hand(self):
        return self.config['axes'][self.reference or next(iter(self.targets), 'Left_X')]

    @property
    def editable(self):
        if self.hand_routes:
            return (self.tuning and self.reference in self.targets and
                    not calibration_ui.current(self).for_axis(self.config,self.reference))
        return (self.reference is not None and self.reference in self.targets and
                not self.calibration_status(self.reference.split('_')[0]))

    def calibration_status(self, stick):
        route = self.config['sticks'][stick]
        hand = route['source']
        if self.last_snapshot.get('calibrating')==hand:
            return 'running'
        evidence = self.last_snapshot.get('calibration_identity',{}).get(hand)
        if route['neutral_mode']=='calibrated' and calibration_required(self.config['hands'][hand]['calibration'],evidence):
            return 'required'
        return None

    def calibration_cards(self):
        plots = self.plots()
        for stick in ('Left','Right'):
            status = self.calibration_status(stick)
            boxes = [box for axis,box in plots if axis.startswith(stick+'_')]
            if status and boxes:
                left,top = min(b[0] for b in boxes),min(b[1] for b in boxes)
                right,bottom = max(b[2] for b in boxes),max(b[3] for b in boxes)
                x,y = (left+right)//2,(top+bottom)//2
                yield stick,status,(left,top,right,bottom),(x-118,y+13,x+118,y+53)

    def calibration_button(self, stick):
        active = self.last_snapshot.get('calibrating')
        hand = self.config['sticks'][stick]['source']
        return ('Cancel calibration' if active==hand else 'Calibrate (2 s)', not active or active==hand)

    def commit(self, c, flush=False):
        try:
            if self.hand_routes:
                if self.on_change(read_config(c), flush=flush) is False:
                    raise ValueError('Edit rejected')
            else:
                validate(c)
                self.on_change(copy.deepcopy(c), flush=flush)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
            self.message = str(error)
            if self.hand_routes:
                self.set_action_notice('rejected', self.message or 'Edit rejected')
            return False
        self.config, self.message = c, ''
        if self.view_axis not in self.available:
            self.view_axis = None
        if self.view_set is not None:
            self.view_set.intersection_update(self.available)
        self.edit_set.intersection_update(self.available)
        return True

    def set_action_notice(self, kind, text):
        self.action_notice = dict(kind=kind, text=text, revision=self.profile_revision,
                                  at=time.monotonic())

    def change(self, fn, flush=False):
        names = self.targets
        if not names:
            return False
        c = copy.deepcopy(self.config)
        if self.point_edit:
            if not self.editable:
                return False
            source = c['axes'][self.reference]
            fn(c, source)
            for a in names:
                if a != self.reference:
                    c['axes'][a].update(points=copy.deepcopy(source['points']), base_preset=source['base_preset'])
        else:
            for a in names:
                fn(c, c['axes'][a])
        return self.commit(c, flush)

    def group_value(self, key):
        values = {self.config['axes'][a][key] for a in self.targets}
        return next(iter(values)) if len(values)==1 else None

    def slider_bounds(self, key):
        i = next(i for i,row in enumerate(FIELDS) if row[0]==key)
        _, _, lo, hi, step = FIELDS[i]
        if key=='angle_range_deg':
            lo=min(hi,max(lo,max(self.config['axes'][a]['input_deadzone_deg'] for a in self.targets)+.1))
        if key=='input_deadzone_deg':
            hi=min(hi,min(self.config['axes'][a]['angle_range_deg'] for a in self.targets)-.1)
        return i,lo,hi,step

    def set_slider(self, key, value, flush=False):
        if not self.targets:
            return
        _,lo,hi,step=self.slider_bounds(key)
        c=copy.deepcopy(self.config)
        value=max(lo,min(hi,round(round(value/step)*step, 10)))
        for name in self.targets:
            c['axes'][name][key]=value
        if c!=self.config:
            self.commit(c, flush)

    def slider(self, key, x):
        if not self.targets:
            return
        i,lo,hi,_=self.slider_bounds(key)
        if self.hand_routes:
            from dashboard_layout import rail
            left,right,_ = rail(i)
        else:
            left,right,_=slider_rail(i)
        self.set_slider(key,lo+(hi-lo)*max(0.,min(1.,(x-left)/(right-left))))

    def key(self, key):
        if self.axis_picker:
            if key == 'Escape':
                self.axis_picker = self.pressed = self.focus = None
            return
        if (self.hand_routes and key=='Escape' and not self.editor and
                not (self.library_panel and self.library_panel.is_open)):
            self.end_gesture()
            hand = calibration_ui.current(self).busy
            if hand:
                self.commands.append(('cancel_calibration',hand))
            return
        if self.clone_request:
            if key == 'Escape':
                self.activate('clone_cancel')
            elif key in ('Tab','Shift+Tab'):
                self.focus = 'clone_confirm' if self.focus=='clone_cancel' else 'clone_cancel'
            elif key in ('Enter','Space') and self.focus in CLONE_BUTTONS:
                self.activate(self.focus)
            return
        if self.library_panel and self.library_panel.key(key):
            return
        if not self.tuning and key == 'Escape':
            return
        if self.editor and (key=='Backspace' or len(key)==1 and key in '0123456789.'):
            if self.editor.pop('replace_on_input',False) and key!='Backspace':
                self.editor['text']=''
        if (not self.editor and self.tuning and self.focus and self.focus.startswith('slider:')
                and key in ('Left','Right','Up','Down')):
            if not self.targets:
                return
            field=self.focus.split(':',1)[1]
            step=self.slider_bounds(field)[3]
            value=self.config['axes'][self.targets[0]][field]
            return self.set_slider(field,value+(step if key in ('Right','Up') else -step),True)
        if not self.editor and self.tuning and self.selected is not None and key in ('Left','Right','Up','Down'):
            if not self.editable:
                return
            self.point_edit=True
            try:
                return super().key(key)
            finally:
                self.point_edit=False
        return super().key(key)

    def buttons(self):
        if self.hand_routes:
            from hand_dashboard import buttons
            yield from buttons(self)
            return
        # (command, rectangle, label, selected fill, edit frame, enabled)
        def b(command, x, y, w, h, caption, fill=None, frame=False, enabled=True):
            return command, (x, y, x+w, y+h), caption, fill, frame, enabled

        yield b('on', 1050, 56, 90, 49, 'ON', GREEN if self.on else None,
                enabled=not self.library_error)
        yield b('off', 1150, 56, 90, 49, 'OFF', OFF_RED if not self.on else None)
        yield b('back', 1260, 56, 285, 49, 'Back to game', enabled=self.on)
        native = self.library_panel is not None
        y, height = (MODE_TOP, MODE_BOTTOM - MODE_TOP) if native else (103, 35)
        for x,w,mode,label in [(48,146,'gamepad','Gamepad'),(204,217,'frame_controller','Frame Controller')]:
            selected = not self.pc_selected and self.profile_ready and self.config['output_mode']==mode
            yield b('output:'+mode,x,y,w,height,'Standalone\n'+label if native else label,BLUE if selected else None,
                    enabled=not self.library_error and (self.pc_selected or self.profile_ready))
        yield b('tab:pc',435,y,178,height,'PC\nStreaming' if native else 'PC Streaming',
                BLUE if self.pc_selected else None, enabled=not (self.library_error or self.pc_error))
        if native:
            yield ('library', PROFILE_RECT, 'Active profile', PROFILE_FILL, False, True)
        elif self.pc_selected:
            current=self.last_snapshot.get('pc_slot','default')
            for slot,x,w,label in [('1',638,42,'1'),('2',686,42,'2'),('3',734,42,'3'),('default',782,76,'Default')]:
                yield b('pc-profile:'+slot,x,103,w,35,label,BLUE if slot==current else None)
        if not self.profile_ready and not self.pc_selected:
            return
        for name, rect, label, fill, frame, enabled in self._settings_buttons(b):
            yield name, rect, label, fill, frame, enabled and self.tuning

    def _settings_buttons(self, b):
        available = set(self.available)
        for group, y in [('view', 153), ('select', 209)]:
            for i, a in enumerate(MOTION_AXES):
                shown = a in self.views if self.view_set is not None else a==self.view_axis
                yield b(group+':'+a,483+i*91,y,84,43,title(a), BLUE if group=='view' and shown else None,
                        a in self.targets, enabled=a in available)
            if group=='view' and self.view_set is None:
                yield b('view:all',1040,y,116,43,'Show All',BLUE if self.view_axis is None and available else None,
                        enabled=bool(available))
            else:
                yield b(group+':all',1040,y,116,43,'Select All',enabled=bool(available))
                yield b(group+':none',1165,y,128,43,'Select None')
        for stick, x in [('Left', 28), ('Right', 1326)]:
            route = self.config['sticks'][stick]
            busy = any(self.config['axes'][a]['enabled'] for a in Z_AXES if not a.startswith(stick))
            for i, component in enumerate('XYZ'):
                name = stick+'_'+component
                h = self.config['axes'][name]
                xx = x+15+i*76
                yield b('emulate:'+name,xx,270,64,43,component+(' Busy' if component=='Z' and busy else ' On' if h['enabled'] else ' Off'),
                        GREEN if h['enabled'] else None, enabled=component!='Z' or not busy)
                yield b('invert:'+name,xx,375,64,35,component,LAV if h['enabled'] and h['inverted'] else None,
                        enabled=h['enabled'])
            for i, (button, mode) in enumerate((('grip','hold'),('grip','toggle'),('bumper','hold'),('bumper','toggle'))):
                label = ('Grip' if button=='grip' else 'LB' if route['source']=='left' else 'RB')+' '+mode.title()
                yield b(f'activate:{stick}:{button}:{mode}',x+15+(i%2)*110,452+(i//2)*45,105,39,label,
                        BLUE if (route['activation'],route['grip_mode'])==(button,mode) else None)
            for i, (key, label) in enumerate([('grip','On Activation'),('calibrated','Pre-Calibrated')]):
                yield b(f'neutral:{stick}:{key}',x+15,574+i*42,215,37,label,BLUE if route['neutral_mode']==key else None)
            label, enabled = self.calibration_button(stick)
            yield b('cal:'+stick,x+15,677,215,36,label,AMBER if enabled and self.calibration_status(stick) else None,enabled=enabled)
            for i, side in enumerate(('left','right')):
                yield b(f'source:{stick}:{side}',x+15+110*i,203,105,32,side.title()+' hand',BLUE if route['source']==side else None)
        if self.targets:
            for i, (key, label, *_bounds) in enumerate(FIELDS):
                value = self.group_value(key)
                unit = '%' if key=='anti_deadzone' else ' ms' if key=='smoothing_ms' else ' deg'
                caption = 'Mixed' if value is None else f"{value*(100 if unit=='%' else 1):g}{unit}"
                yield b('number:'+key,304+i*247,946,233,30,f'{label}: {caption}')
                yield b('slider:'+key,304+i*247,978,233,32,'')
        has_targets = bool(self.targets)
        smooth = self.group_value('curve_smooth')
        caption = 'Smooth' if not has_targets else 'Smooth: '+('Mixed' if smooth is None else 'ON' if smooth else 'OFF')
        yield b('curve:smooth',304,900,152,39,caption,AMBER if self.tuning and smooth else None,enabled=has_targets)
        for i, preset in enumerate(PRESETS):
            yield b('preset:'+preset,464+i*127,900,119,39,preset.title(),enabled=has_targets)
        source = self.reference
        destinations = [a for a in self.targets if a != source]
        caption = ('Apply '+source[0]+source[-1]+' -> '+','.join(a[0]+a[-1] for a in destinations)
                   if source and destinations else 'Apply')
        yield b('apply_selected',1002,257,292,41,caption,enabled=bool(source and destinations))
        if self.editable:
            deleting = self.selected not in (None,0,len(self.hand['points'])-1)
            yield b('delete' if deleting else 'reset',1166,900,129,39,'Delete point' if deleting else 'Reset curve')
        for stick,status,_,rect in self.calibration_cards():
            label, enabled = self.calibration_button(stick)
            yield ('calplot:'+stick,rect,label,AMBER if enabled else None,False,enabled)
        for a, r in self.plots():
            if len(self.views)>1 and not self.calibration_status(a.split('_')[0]):
                yield ('plot_select:'+a,r,'',None,False,True)
        if self.last_snapshot.get('save_blocked'):
            yield b('recover',1095,1047,197,29,'Recover settings')

    def controls(self):
        if self.axis_picker:
            from hand_dashboard import picker_controls
            return picker_controls(self)
        if self.clone_request:
            return list(CLONE_BUTTONS.items())
        if self.library_panel and self.library_panel.is_open:
            return []  # Panel owns hit testing, including disabled/hole regions.
        return [(name, rect) for name, rect, _, _, _, enabled in self.buttons() if enabled]

    def end_gesture(self):
        """Flush any last accepted drag sample, then discard transient controls."""
        self.flush_drag()
        self.clone_request = self.axis_picker = None
        self.drag = self.pressed = self.editor = self.selected = self.focus = None

    def activate(self, name):
        if self.hand_routes:
            from hand_dashboard import activate
            if name not in dict(self.controls()) or activate(self, name):
                return
        if self.clone_request:
            if name in CLONE_BUTTONS:
                source, targets = self.clone_request
                self.clone_request = self.pressed = self.focus = None
                if (name=='clone_confirm' and self.tuning and source==self.reference and
                        targets==tuple(a for a in self.targets if a!=source)):
                    config = copy.deepcopy(self.config)
                    for axis in targets:
                        config['axes'][axis].update({k:copy.deepcopy(config['axes'][source][k]) for k in TUNING_FIELDS})
                    if self.commit(config, True):
                        self.message = 'Applied '+title(source)+' to '+', '.join(map(title,targets))+'.'
            return
        if self.library_panel:
            if self.library_panel.is_open:
                return
            if name == 'library':
                self.end_gesture()
                if self.on_library:
                    self.on_library()
                return
            if self.library_error and (name=='on' or name.startswith(('tab:', 'output:'))):
                return
        if self.pc_selected and self.library_panel is None and name.startswith('pc-profile:'):
            self.commands.append(('pc-profile',name.split(':',1)[1]))
            self.drag = self.selected = self.editor = None
            return
        if name=='tab:pc' or self.pc_selected and name in ('output:gamepad','output:frame_controller'):
            if self.library_panel:
                self.end_gesture()
            self.commands.append(('tab',name.split(':',1)[1]))
            self.drag = self.selected = self.editor = None
            return
        if name in ('on','off'):
            return super().activate(name)
        parts = name.split(':'); what = parts[0]
        if what=='plot_select':
            if self.calibration_status(parts[1].split('_')[0]):
                return
            what='select'
        if what=='output':
            if not self.profile_ready:
                return
            if self.config['output_mode']!=parts[1]:
                c = copy.deepcopy(self.config); c['output_mode']=parts[1]
                if self.commit(c, True):
                    self.on = False
                    self.drag = self.selected = self.editor = None
            return
        if not self.tuning:
            return
        self.drag = None
        if what in ('view','focus') and self.view_set is not None:
            axis = parts[1]
            if axis=='all':
                self.view_set.update(self.available)
            elif axis=='none':
                self.view_set.clear()
            elif axis in self.available:
                if what=='focus':
                    self.view_set = {axis}
                else:
                    self.view_set.symmetric_difference_update({axis})
            self.selected = self.editor = None
            self.save_selection()
        elif what in ('view','focus'):
            if parts[1]=='all':
                self.view_axis = None
            elif parts[1] in self.available:
                self.view_axis = parts[1]
            else:
                return
            self.selected = self.editor = None
            self.save_selection()
        elif what in ('clear','select'):
            selected = self.edit_set
            if what=='clear' or parts[1]=='none':
                selected.clear()
            elif parts[1]=='all':
                selected.update(self.available)
            elif parts[1] in self.available:
                selected.symmetric_difference_update({parts[1]})
            self.selected = self.editor = None
            self.save_selection()
        elif what in ('emulate','invert','activate','neutral','source'):
            c=copy.deepcopy(self.config)
            if what in ('emulate','invert'):
                key='enabled' if what=='emulate' else 'inverted'
                if key=='inverted' and parts[1] not in self.available:
                    return
                axis = c['axes'][parts[1]]
                axis[key]=not axis[key]
            elif what=='activate':
                c['sticks'][parts[1]].update(activation=parts[2], grip_mode=parts[3])
            else:
                c['sticks'][parts[1]]['neutral_mode' if what=='neutral' else 'source']=parts[2]
            self.selected = self.editor = None
            if self.commit(c, True) and what=='emulate':
                if self.view_set is not None and axis['enabled']:
                    self.view_set.add(parts[1])
                self.save_selection()
        elif what in ('cal','calplot'):
            if (what=='calplot' and not self.calibration_status(parts[1])) or not self.calibration_button(parts[1])[1]:
                return
            source=self.config['sticks'][parts[1]]['source']
            self.commands.append(('cancel_calibration' if self.last_snapshot.get('calibrating')==source else 'calibrate',source))
        elif what=='apply_selected' and self.reference and any(a!=self.reference for a in self.targets):
            self.end_gesture()
            source = self.reference
            targets = [a for a in self.targets if a!=source]
            config = copy.deepcopy(self.config)
            for axis in targets:
                config['axes'][axis].update({k:copy.deepcopy(config['axes'][source][k]) for k in TUNING_FIELDS})
            if self.commit(config, True):
                    self.message = 'Applied '+short_axis(source)+' -> '+','.join(short_axis(a) for a in targets)
                    if self.hand_routes:
                        self.set_action_notice('applied', self.message)
        elif name=='curve:smooth' and self.targets:
            enable = self.group_value('curve_smooth') is not True
            self.change(lambda c,h: h.update(curve_smooth=enable), True)
        elif what=='preset' and self.targets:
            self.change(lambda c,h: reset_curve(h,parts[1]), True)
            self.selected=None
        elif what in ('delete','reset'):
            if self.editable:
                self.point_edit=True
                try:
                    super().activate(name)
                finally:
                    self.point_edit=False
        elif what=='number':
            if self.targets and parts[1] in {row[0] for row in FIELDS}:
                field=parts[1]
                value=self.group_value(field)
                self.message=''
                self.editor={'key':field,'text':'' if value is None else f"{value*(100 if field=='anti_deadzone' else 1):g}",
                             'replace_on_input':value is not None}
        elif what in ('back','recover'):
            super().activate(name)

    def pointer(self, kind, x, y):
        if self.axis_picker:
            from dashboard_layout import PICKER_BOX
            from hand_dashboard import picker_controls
            hit = next((k for k, (l, t, r, b) in picker_controls(self) if l <= x <= r and t <= y <= b), None)
            if kind == 'down':
                if hit is not None:
                    self.focus = self.pressed = hit
                elif not (PICKER_BOX[0] <= x <= PICKER_BOX[2] and PICKER_BOX[1] <= y <= PICKER_BOX[3]):
                    self.axis_picker = self.pressed = self.focus = None
                else:
                    self.pressed = None
            elif kind == 'up':
                if hit and hit == self.pressed:
                    self.activate(hit)
                self.pressed = None
            return
        if self.clone_request:
            hit = next((k for k,(l,t,r,b) in CLONE_BUTTONS.items() if l<=x<=r and t<=y<=b),None)
            if kind=='down':
                self.focus = self.pressed = hit
            elif kind=='up':
                if hit and hit==self.pressed:
                    self.activate(hit)
                self.pressed = None
            return
        if self.library_panel and self.library_panel.pointer(kind, x, y):
            return
        if self.library_panel and kind=='down' and self.drag:
            self.end_gesture()
        if self.hand_routes and kind=='move':
            box = dict(self.controls()).get('apply_selected')
            self.apply_hover = bool(box and box[0]<=x<=box[2] and box[1]<=y<=box[3])
        if self.editor and kind=='down' and 'off' in dict(self.controls()):
            left,top,right,bottom=dict(self.controls())['off']
            if left<=x<=right and top<=y<=bottom:
                self.editor=None
        cal = calibration_ui.current(self) if self.hand_routes else None
        if cal and kind=='up' and self.pressed and self.pressed.startswith('cal:'):
            if self.cal_press_busy != cal.busy:
                self.pressed = None  # Cancel became Set (or vice versa) during the press.
        blocked = self.reference and (cal.for_axis(self.config,self.reference)
                                     if self.hand_routes else self.calibration_status(self.reference.split('_')[0]))
        if blocked and self.drag and self.drag[0]=='point':
            self.drag = None
        left,right,cy,gh = self.focus_bounds()
        graph_press = kind=='down' and self.tuning and not self.editor and self.reference and not blocked and left<=x<=right and cy-gh<=y<=cy+gh
        if graph_press and not self.editable:
            self.message='Select this axis for editing'
            self.pressed=self.drag=None
            return
        self.point_edit=bool(graph_press or (kind=='move' and self.drag and self.drag[0]=='point'))
        self.graph_bounds = (left,right,cy,gh) if self.tuning and self.reference and not blocked else (0,-1,0,0)
        try:
            super().pointer(kind,x,y)
            if cal and kind=='down' and self.pressed and self.pressed.startswith('cal:'):
                self.cal_press_busy = cal.busy
        finally:
            self.graph_bounds=(GX, GR, CY, GH)
            self.point_edit=False

    @staticmethod
    def scale(axis, h):
        return max(45 if axis in Z_AXES else 120, h['angle_range_deg'])

    def point_xy(self, u, v, sign=1):
        left,right,cy,gh = self.focus_bounds()
        h=self.hand
        angle=h['input_deadzone_deg']+u*(h['angle_range_deg']-h['input_deadzone_deg'])
        value=(h['anti_deadzone']+(1-h['anti_deadzone'])*v) if v else 0
        return (left+right)/2+sign*angle*(right-left)/(2*self.scale(self.reference,h)), cy-sign*value*gh*(-1 if h['inverted'] else 1)

    def focus_bounds(self):
        if self.hand_routes:
            from dashboard_layout import FOCUS_GRID
            l,t,r,b = FOCUS_GRID
            return l,r,(b+t)/2,(b-t)/2
        return GX,GR,CY,GH

    def plot_point(self, x, y):
        h=self.hand
        left,right,cy,gh = self.focus_bounds()
        a=(x-(left+right)/2)*2*self.scale(self.reference,h)/(right-left)
        if not h['input_deadzone_deg'] < abs(a) < h['angle_range_deg'] or h['anti_deadzone']>=1:
            return None
        sign=(-1 if a<0 else 1)*(-1 if h['inverted'] else 1)
        u=(abs(a)-h['input_deadzone_deg'])/(h['angle_range_deg']-h['input_deadzone_deg'])
        v=(sign*(cy-y)/gh-h['anti_deadzone'])/(1-h['anti_deadzone'])
        return [u,max(0.,min(1.,v))]

    def plots(self):
        if self.hand_routes:
            from dashboard_layout import plots
            return plots(self.views)
        if self.reference:
            return [(self.reference,(298,307,1302,895))]
        views=set(self.views)
        rows=[component for component in 'XYZ' if any(stick+'_'+component in views for stick in ('Left','Right'))]
        if not rows:
            return []
        height=(560-14*(len(rows)-1))//len(rows)
        return [(stick+'_'+component,(x,326+(height+14)*i,x+484,326+(height+14)*i+height))
                for i,component in enumerate(rows) for stick,x in (('Left',304),('Right',810))
                if stick+'_'+component in views]

    def geom(self, axis, rect):
        x,y,r,b=rect
        l,t,r,b=(GX,CY-GH,GR,CY+GH) if self.reference else (x+19,y+47,r-19,b-32)
        if self.hand_routes and self.reference:
            from dashboard_layout import FOCUS_GRID
            l,t,r,b = FOCUS_GRID
        span=self.scale(axis,self.config['axes'][axis])
        return l,t,r,b,span

    def text(self, d, x, y, value, size=19, fill=FG):
        d.text((x,y),str(value),font=self.f[size],fill=fill)

    def center_label(self, d, rect, text, size, fill=FG):
        font = self.f[size]
        mask, (dx, dy) = font.getmask2(text, mode='L')
        l, t, r, b = mask.getbbox()
        x0, y0, x1, y1 = rect
        self.text(d, (x0+x1-l-r+1)//2-dx, (y0+y1-t-b+1)//2-dy, text, size, fill)

    def draw_plot(self, d, axis, rect, state=None, base=False, image=None):
        x,y,r,b=rect
        l,t,r0,b0,span=self.geom(axis,rect)
        cx,cy=(l+r0)/2,(t+b0)/2
        h=self.config['axes'][axis]
        width,height=(r0-l)/2,(b0-t)/2
        def xy(angle, out):
            return cx+angle/span*width,cy-out*height
        is_joy = axis in JOY_AXES
        if base:
            border = YELLOW if axis in self.targets else '#4B7A6C' if (is_joy and self.hand_routes) else PANEL
            d.rectangle(rect,fill=PANEL,outline=border,width=3)
            if self.hand_routes:
                from hand_dashboard import mode_stick_tag
                tag = 'JOY' if is_joy else mode_stick_tag(self)
                tag_fill = '#243C38' if is_joy else '#22313F'
                tag_edge = '#5CA895' if is_joy else '#5E94B3'
                tag_ink = GREEN if is_joy else BLUE
                comps = {c for r_cfg in self.config['routes'].values() for c, a in r_cfg['axes'].items() if a == axis}
                motion_suffix = (' (' + {'X': 'Roll', 'Y': 'Pitch', 'Z': 'Yaw'}[next(iter(comps))] + ')'
                                 if len(comps) == 1 else '')
                if self.reference:
                    self.text(d,x+14,y+7,'Gyro output (%)',17,DIM)
                    chip = (x+164, y+7, x+208, y+31)
                    d.rounded_rectangle(chip, 4, fill=tag_fill, outline=tag_edge)
                    d.text(((chip[0]+chip[2])//2, (chip[1]+chip[3])//2), tag,
                           font=self.f[17].font_variant(size=14), fill=tag_ink, anchor='mm')
                    self.fit_text(d, x+216, y+19, title(axis)+motion_suffix, 19, FG, (r-215)-(x+216), center_y=True)
                else:
                    chip = (x+10, y+8, x+54, y+32)
                    d.rounded_rectangle(chip, 4, fill=tag_fill, outline=tag_edge)
                    d.text(((chip[0]+chip[2])//2, (chip[1]+chip[3])//2), tag,
                           font=self.f[17].font_variant(size=14), fill=tag_ink, anchor='mm')
                    self.fit_text(d, x+62, y+20, title(axis)+motion_suffix, 19, FG, (r-210)-(x+62), center_y=True)
            elif self.reference:
                self.text(d,x+14,y+7,'Gyro output (%)',17,DIM)
            else:
                self.text(d,x+12,y+6,title(axis),22)
            d.rectangle((l,t,r0,b0),fill=PLOT)
            range_x=xy(h['angle_range_deg'],0)[0]-cx
            dead_x=xy(h['input_deadzone_deg'],0)[0]-cx
            anti_y=h['anti_deadzone']*height
            if h['angle_range_deg']<span:
                d.rectangle((l,t,cx-range_x,b0),fill=LIMIT_FILLS[0])
                d.rectangle((cx+range_x,t,r0,b0),fill=LIMIT_FILLS[0])
            if anti_y>0:
                d.rectangle((l,cy-anti_y,r0,cy+anti_y),fill=LIMIT_FILLS[2])
            if dead_x>0:
                d.rectangle((cx-dead_x,t,cx+dead_x,b0),fill=LIMIT_FILLS[1])
            for i in range(5):
                a=l+(r0-l)*i/4; v=t+(b0-t)*i/4
                d.line((a,t,a,b0),fill=GRID); d.line((l,v,r0,v),fill=GRID)
            if h['angle_range_deg']<span:
                for pos in (cx-range_x,cx+range_x):
                    d.line((pos,t,pos,b0),fill='#607E71')
            if anti_y>0:
                for pos in (cy-anti_y,cy+anti_y):
                    d.line((l,pos,r0,pos),fill='#786087')
            if dead_x>0:
                for pos in (cx-dead_x,cx+dead_x):
                    d.line((pos,t,pos,b0),fill='#A76D7B')
            for deg in (-span,0,span):
                xx,_=xy(deg,0)
                label=f'{deg:+g}' if deg else '0'
                width_px=d.textlength(label,font=self.f[17])
                self.text(d,max(x+5,min(r-5-width_px,xx-width_px/2)),b0+3,label,17,DIM)
            if self.reference:
                for value in (-1,0,1):
                    self.text(d,x+8,xy(0,value)[1]-9,f'{value*100:+g}' if value else '0',17,DIM)
                self.text(d,cx-93,b0+29,'Controller angle (deg)',17,DIM)
        if base or axis not in self.plot_traces:
            self.plot_traces[axis] = plot_trace(h, span)
        trace = self.plot_traces[axis]
        tint = AMBER if is_joy else (AMBER if axis.endswith('X') else legacy.TEAL if axis.endswith('Y') else LAV)
        if state and state.get('active') and state.get('angle') is not None:
            angle = max(-span,min(span,state['angle']))
            px,py=xy(angle,state['output'])
            lo,hi=sorted((0.,angle))
            segment=[xy(a,out) for a,out in trace if lo<a<hi]
            if angle<0:
                segment.reverse()
            area=[(cx,cy)]+segment+[xy(angle,axis_response(h,angle)),(px,cy)]
            if image is not None and px!=cx:
                x0=math.floor(min(p[0] for p in area)); y0=math.floor(min(p[1] for p in area))
                x1=math.ceil(max(p[0] for p in area)); y1=math.ceil(max(p[1] for p in area))
                if y1>y0:
                    fill=Image.new('RGBA',(x1-x0+1,y1-y0+1))
                    ImageDraw.Draw(fill).polygon([(ax-x0,ay-y0) for ax,ay in area],
                                                fill=(245,184,106,65) if tint==AMBER else (140,183,206,60))
                    image.alpha_composite(fill,dest=(x0,y0))
            d.line((px,t,px,b0),fill=tint,width=2)
            d.polygon([(px,py-7),(px+7,py),(px,py+7),(px-7,py)],fill=tint)
            self.text(d,r-205,y+8,f"{state['angle']:+.1f} deg / {state['output']*100:+.0f}%",17,tint)
        if base or state:
            curve_ink = GREEN if (is_joy and self.hand_routes) else BLUE
            d.line([xy(a,out) for a,out in trace],fill=curve_ink,width=2)
            if self.editable:
                for i,(u,v) in enumerate(h['points']):
                    for sign in (-1,1):
                        px,py=self.point_xy(u,v,sign)
                        d.ellipse((px-6,py-6,px+6,py+6),fill=FG if i==self.selected else curve_ink)

    def render(self, snapshot):
        frame = self._render_dashboard(snapshot)
        if self.clone_request:
            source, targets = self.clone_request
            frame = frame.copy()
            d = ImageDraw.Draw(frame)
            d.rectangle((412,355,1188,700),fill=PANEL,outline=BLUE,width=3)
            self.text(d,456,385,'Replace curve settings?',34)
            self.text(d,456,450,'Copy from: '+title(source),24,BLUE)
            self.text(d,456,490,'Overwrite: '+', '.join(map(title,targets)),24,AMBER)
            self.text(d,456,548,'Inversion, activation, neutral position and calibration stay unchanged.',19,DIM)
            for k,rect in CLONE_BUTTONS.items():
                d.rectangle(rect,fill=BLUE if k=='clone_confirm' else GRID,outline=FG if self.focus==k else GRID,width=2)
                self.center_label(d,rect,'Apply' if k=='clone_confirm' else 'Cancel',22,BG if k=='clone_confirm' else FG)
            return frame
        # Modal state and hover can change without changing any live/base key.
        return self.library_panel.render(frame) if self.library_panel and self.library_panel.is_open else frame

    def _render_dashboard(self, snapshot):
        self.last_snapshot=snapshot
        if self.hand_routes:
            from hand_dashboard import render
            return render(self, snapshot, time.monotonic())
        config = snapshot.get('config')
        if config and config['schema_version'] != self.config['schema_version']:
            config = migrate(config)
        coherent = ((not config or config == self.config) and
                    snapshot.get('profile_revision', self.profile_revision) == self.profile_revision)
        feedback=snapshot.get('feedback',{}) if self.tuning and coherent else {}
        axes=snapshot.get('axes',{}) if self.tuning and coherent else {}
        if 'feedback_stamp' in snapshot and not 0 <= time.monotonic()-snapshot['feedback_stamp'] < .25:
            feedback={}
        notices=(snapshot.get('output_status'),snapshot.get('notice'),snapshot.get('notice_hand'),snapshot.get('calibrating'),snapshot.get('calibration_progress'),snapshot.get('save_blocked'),snapshot.get('profile_label'),snapshot.get('profile_pending_on'),snapshot.get('profile_error'))
        cal_states = {stick:self.calibration_status(stick) for stick in ('Left','Right')}
        key=json.dumps([self.config,self.view_axis,self.views,self.targets,self.on,self.focus,self.selected,self.message,self.profile_ready,notices,cal_states],sort_keys=True)
        pc=snapshot.get('pc_stream',{})
        pc_output=pc if self.pc_selected and self.tuning else {}
        if self.pc_selected:
            # The local preview has its own grip latch and can disagree with
            # the sender. Missing sender status is unknown, never preview.
            axes = pc_output.get('calculated', {}) if coherent else {}
            feedback = {}
        body_visible=self.profile_ready or self.pc_selected
        native = self.library_panel is not None
        tracking = self.tracking_status(axes) if native else None
        header = (self.library_error, self.pc_error, snapshot.get('layout_source'), snapshot.get('layout_edited'),
                  snapshot.get('layout_preview'), snapshot.get('layout_status'), snapshot.get('save_status'), tracking) if native else ()
        key=(key,self.pc_selected,snapshot.get('pc_slot'),pc.get('state'),pc.get('reason'),native,header)
        live=(key,json.dumps([axes,feedback,self.editor,pc_output.get('role_readback'),pc_output.get('role_rx')],sort_keys=True))
        if live==self.live_key:
            return self.live_image
        if key!=self.base_key:
            img=Image.new('RGBA',(W,H),BG); d=ImageDraw.Draw(img)
            d.rectangle((28,28,1572,140),fill=PANEL)
            if native:
                self.fit_text(d,49,HEADER_CENTER_Y,self.heading,34,FG,293,center_y=True)
            else:
                self.text(d,49,48,self.heading,34)
            label = snapshot.get('profile_label')
            if label and not native:
                tag_start = label.rfind(' [') if label.endswith(']') else -1
                name, tag = (label[:tag_start],label[tag_start:]) if tag_start>=0 else (label,'')
                while name and d.textlength('Active profile: '+name+tag,font=self.f[22])>677:
                    name = name[:-4]+'...' if len(name)>4 else ''
                self.text(d,346,57,'Active profile: '+name+tag,22,FG if self.profile_ready else AMBER)
            status = (snapshot.get('output_status') or snapshot.get('profile_error') or '') if native else (
                snapshot.get('profile_error') or snapshot.get('output_status') or '')
            if self.pc_selected:
                state = pc.get('state','OFF')
                status = 'PC output / '+state+(': '+pc['reason'] if pc.get('reason') else '')
            status_left = NATIVE_STATUS_LEFT if native else STATUS_LEFT
            self.fit_text(d, status_left, 111, status, 17, DIM, STATUS_RIGHT-status_left)
            if native:
                self.fit_text(d, status_left, 31, tracking[0], 17, tracking[1], STATUS_RIGHT-status_left)
                global_save = snapshot.get('save_status') or ''
                error = (self.library_error or self.pc_error or snapshot.get('profile_error') or
                         (global_save if global_save.startswith('Not saved: ') else ''))
                save = snapshot.get('layout_status') or global_save
                self.fit_text(d, 350, HEADER_CENTER_Y, error or self.message or save, 17,
                              AMBER if error or self.message else DIM, 683, center_y=True)
            if body_visible:
                for stick,x in [('Left',28),('Right',1326)]:
                    d.rectangle((x,153,x+246,1040),fill=PANEL)
                    for y,label in [(166,stick+' stick'),(241,'Emulation'),(348,'Invert Axis'),(422,'Activation'),(546,'Neutral Position'),(656,'Calibration'),(737,'Controller angle')]:
                        self.text(d,x+15,y,label,24 if y==166 else 19,DIM if y!=166 else FG)
                    z=stick+'_Z'
                    owner=next((a for a in Z_AXES if self.config['axes'][a]['enabled']),None)
                    if owner:
                        self.text(d,x+15,319,'Z output: LT / RT' if owner==z else 'LT/RT in use by '+title(owner),17,DIM)
                    cal=snapshot.get('calibrating')==self.config['sticks'][stick]['source']
                    if cal:
                        self.text(d,x+15,715,f"Hold still: {2*(1-(snapshot.get('calibration_progress') or 0)):.1f} s",17,AMBER)
                    elif snapshot.get('notice_hand')==self.config['sticks'][stick]['source'] and snapshot.get('notice'):
                        self.text(d,x+15,715,snapshot['notice'][:28],17,DIM)
                    elif cal_states[stick]=='required':
                        self.text(d,x+15,715,'Calibration required',17,AMBER)
                self.text(d,304,160,'Viewing Axis',22,DIM)
                self.text(d,304,217,'Editing Axes',22,DIM)
                caption='Graph: '+title(self.reference) if self.reference else f'Graph: {len(self.views)} axes' if self.views else 'No axes selected for viewing'
                self.text(d,304,262,caption,34)
                for a,r in self.plots():
                    self.draw_plot(d,a,r,base=True)
                for stick,status,box,button in self.calibration_cards():
                    crop = img.crop(box)
                    img.paste(Image.blend(crop,Image.new('RGBA',crop.size,'#252930'),.86),box[:2])
                    center = (button[0]+button[2])//2
                    hand = self.config['sticks'][stick]['source'].title()
                    message = 'Calibrate first' if status=='required' else f"Hold still: {2*(1-(snapshot.get('calibration_progress') or 0)):.1f} s"
                    d.text((center,button[1]-36),message,font=self.f[34],fill=AMBER,anchor='mm')
                    d.text((center,button[1]-10),hand+' controller',font=self.f[17],fill=FG,anchor='mm')
                if not self.views:
                    hint = ('Choose an axis in Viewing Axis or press Select All.' if native and self.available else
                            'Enable an axis in Emulation to show its graph.')
                    self.text(d,335,372,hint,24)
                if self.views and not self.targets:
                    self.text(d,304,1024,'Select axes in Editing Axes to adjust settings.',19,DIM)
                if self.targets:
                    scope='Settings apply to: '+', '.join(map(title,self.targets))
                    self.text(d,304,1024,(self.message or scope)[:66],17,DIM)
                    for field, *_ in FIELDS:
                        i,lo,hi,_=self.slider_bounds(field)
                        left,right,y=slider_rail(i)
                        d.line((left,y,right,y),fill=GRID,width=5)
                        value=self.group_value(field)
                        if value is not None:
                            u=max(0.,min(1.,(value-lo)/(hi-lo))) if hi>lo else 0.
                            pos=left+(right-left)*u
                            d.line((left,y,pos,y),fill=SLIDER_TINT[i],width=5)
                            d.ellipse((pos-7,y-7,pos+7,y+7),fill=SLIDER_TINT[i])
                        if self.focus=='slider:'+field:
                            d.rectangle((left-8,y-14,right+8,y+16),outline=FG,width=1)
                if self.views:
                    for x,caption,shade in zip((914,1022,1136),('Range','Deadzone','Anti-deadzone'),LIMIT_FILLS):
                        d.rectangle((x,1028,x+13,1041),fill=shade)
                        self.text(d,x+19,1024,caption,17,DIM)
            else:
                hint = 'Waiting for game profile' if snapshot.get('profile_pending_on') else 'Turn ON to configure'
                self.text(d,635,493,hint,34)
            for name,rect,label,fill,frame,enabled in self.buttons():
                if not label:
                    continue
                d.rectangle(rect,fill=fill or ('#343C49' if enabled else '#282C34'),outline=YELLOW if frame else FG if enabled and name==self.focus else GRID,width=3 if frame else 1)
                if name=='library':
                    self.draw_library_header(d, snapshot)
                    continue
                if '\n' in label:
                    top, bottom = label.split('\n')
                    tint = BG if fill else FG if enabled else DIM
                    x,y,right,_ = rect
                    self.fit_text(d,x+13,y+27,top,17,tint,right-x-26,baseline=True)
                    self.fit_text(d,x+13,y+52,bottom,22,tint,right-x-26,baseline=True)
                    continue
                font=self.f[17 if rect[2]-rect[0]<=106 else 19]
                bx=d.textbbox((0,0),label,font=font)
                d.text(((rect[0]+rect[2]-bx[2])/2,(rect[1]+rect[3]-bx[3]-bx[1])/2),label,font=font,fill=BG if fill else FG if enabled else DIM)
            self.base_key,self.base_image=key,img
        img=self.base_image.copy(); d=ImageDraw.Draw(img)
        for a,r in self.plots() if self.tuning else ():
            state=axes.get(a)
            if state and state.get('active') and not cal_states[a.split('_')[0]]:
                self.draw_plot(d,a,r,state,image=img)
        if body_visible:
            for stick,x in [('Left',28),('Right',1326)]:
                a0=x+15
                for i, c in enumerate('XYZ'):
                    a=stick+'_'+c
                    if not self.config['axes'][a]['enabled']:
                        continue
                    angle=axes.get(a,{}).get('angle')
                    self.text(d,a0+(110 if i==1 else 0),759+(25 if i==2 else 0),c+'  '+(f'{angle:+.1f} deg' if angle is not None else '--'),17,DIM)
                observed=pc_output.get('role_readback',{}).get(stick.lower(),{})
                measured=all(isinstance(observed.get(c),(float,int)) for c in 'xy')
                label = 'Frame role output' if self.pc_selected else ('Pad output' if self.config['output_mode']=='gamepad' else 'Final output')
                self.text(d,a0,811,label,19 if self.pc_selected else 22)
                y=841; center=a0+63
                d.rectangle((a0,y,a0+126,y+126),fill=PLOT,outline=GRID)
                d.line((center,y,center,y+126),fill=GRID); d.line((a0,y+63,a0+126,y+63),fill=GRID)
                pair=feedback.get(stick)
                if self.pc_selected and self.tuning:
                    pair=[observed['x'],observed['y']] if measured else None
                    if stick=='Right' and not measured and isinstance(pc_output.get('role_rx'),(float,int)):
                        self.text(d,a0+105,811,f'RX {pc_output["role_rx"]:+.3f}',17,BLUE)
                if pair is not None:
                    px,py=center+pair[0]*56,y+63-pair[1]*56
                    d.ellipse((px-7,py-7,px+7,py+7),fill=BLUE)
                    for i,c in enumerate('XY'):
                        self.text(d,a0+138,y+29+i*38,f'{c} {pair[i]*100:+.0f}%',17,BLUE)
                else:
                    self.text(d,a0+136,y+48,'No fresh',17,DIM)
                    self.text(d,a0+136,y+69,'output',17,DIM)
                if self.config['axes'][stick+'_Z']['enabled']:
                    trigger=feedback.get('trigger')
                    if self.pc_selected:
                        pair_triggers=[pc_output.get('role_readback',{}).get(side,{}).get('trigger') for side in ('left','right')]
                        if all(isinstance(v,(int,float)) for v in pair_triggers): trigger=pair_triggers
                    self.text(d,a0,980,'LT --' if trigger is None else f'LT {trigger[0]*100:.0f}%',17,LAV)
                    self.text(d,a0+147,980,'RT --' if trigger is None else f'RT {trigger[1]*100:.0f}%',17,LAV)
                    d.line((a0,1014,a0+216,1014),fill=GRID,width=4)
                    d.line((a0+108,1008,a0+108,1020),fill=DIM,width=2)
                    if trigger is not None:
                        pos=a0+108+102*(trigger[1]-trigger[0]); d.line((pos,1006,pos,1022),fill=LAV,width=5)
        if self.editor:
            self.draw_keypad(d)
        if not self.tuning:
            gray=ImageOps.grayscale(img.crop((0,BODY_TOP,W,H))).convert('RGBA')
            img.paste(Image.blend(gray,Image.new('RGBA',gray.size,'#1C1C1C'),.45),(0,BODY_TOP))
        self.live_key,self.live_image=live,img
        return img

    def draw_keypad(self, d):
        d.rectangle((750,290,1170,830),fill=PANEL,outline=BLUE,width=2)
        self.text(d,782,318,'Exact value',28)
        self.text(d,790,365,self.editor['text'] or 'Enter value',30,AMBER)
        if self.message:
            self.text(d,790,397,self.message[:38],17,AMBER)
        for label,rect in self.keypad():
            d.rectangle(rect,fill='#343C49',outline=DIM,width=2)
            self.center_label(d,rect,{'Enter':'Apply','Escape':'Cancel','Backspace':'Del'}.get(label,label),22)

    def fit_text(self, d, x, y, text, size, fill, width, *, center_y=False, center_x=False, baseline=False):
        text = ' '.join(str(text).split())
        font = self.f[size]

        def extent(value):
            left, _, right, _ = font.getbbox(value)
            return max(font.getlength(value), right) - min(0, left)

        if extent(text) > width:
            text = text[:width]
            while text and extent(text+'...') > width:
                text = text[:-1]
            text = text.rstrip()+'...' if extent('...') <= width else ''
        if center_x and center_y:
            if text:
                self.center_label(d,(x,y-1,x+width,y),text,size,fill)
            return
        left, top, right, bottom = font.getbbox(text)
        if center_x:
            x += (width-right+left)//2
        if baseline:
            d.text((x-min(0, left), y), text, font=font, fill=fill, anchor='ls')
        else:
            if center_y:
                y -= (top+bottom)//2
            self.text(d, x-min(0, left), y, text, size, fill)

    def tracking_status(self, axes):
        if not self.on:
            return 'Tracking / OFF', DIM
        if not self.available:
            return 'Tracking / No axes enabled', DIM
        groups = {}
        for axis in self.available:
            state = axes.get(axis)
            if state is None:
                continue
            valid = state.get('valid', False)
            active = valid and state.get('active', False)
            reason = state.get('reason') or ('Live tilt' if active else 'Ready' if valid else 'Tracking unavailable')
            groups.setdefault((valid, active, reason), []).append(axis[0] + axis[-1])
        if not groups:
            return 'Tracking / Waiting for controller status', DIM
        rows = sorted(groups.items(), key=lambda item: item[0][:2])  # Keep faults first if clipped.
        detail = ' | '.join(', '.join(names)+': '+reason for (_, _, reason), names in rows)
        color = AMBER if not all(valid for valid, _, _ in groups) else GREEN if all(active for _, active, _ in groups) else DIM
        return 'Tracking / '+detail, color

    def draw_library_header(self, d, snapshot):
        x, y, right, bottom = PROFILE_RECT
        label = snapshot.get('profile_label') or 'Unknown game'
        source = snapshot.get('layout_source')
        origin = ('From: '+source['label'] if source else 'Game layout' if snapshot.get('profile_game')
                  else 'Working layout')
        if source and snapshot.get('layout_edited'):
            origin += ' (edited)'
        if snapshot.get('layout_preview'):
            origin = 'Preview / edits save to Last used'
        cy = (y+bottom)//2
        for text, offset, size, color in (('Active profile', 20, 17, DIM), (label, 44, 22, FG),
                                          (origin, 62, 17, DIM)):
            self.fit_text(d,x+13,y+offset,text,size,color,right-x-48,baseline=True)
        d.polygon([(right-26,cy-3),(right-12,cy-3),(right-19,cy+4)],fill=FG)
