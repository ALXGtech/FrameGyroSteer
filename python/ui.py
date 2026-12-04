"""Pillow dashboard and pointer reducer; no device access."""
import copy
import json
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core import PRESETS, base, defaults, reset_curve, response, validate
from output import LABELS

W, H = 1600, 1080
BG, PANEL, FG, DIM = '#181B20', '#242932', '#ECEFF3', '#BAC3CE'
BLUE, AMBER, ROSE, TEAL, LAV = '#9CD8F5', '#F4BF80', '#D4A0AD', '#99C8BB', '#C8AFDC'
GX, GR, CY, GH = 660, 1510, 568, 280
SLIDERS = [('anti_deadzone', 'Anti Dead Zone', 578, 0., 1., .01, LAV),
           ('angle_range_deg', 'Angle range', 682, 1., 120., 1., TEAL),
           ('input_deadzone_deg', 'Input deadzone', 786, 0., 119.9, .1, ROSE),
           ('smoothing_ms', 'Gyro smoothing', 888, 0., 200., 1., DIM)]


def fonts():
    root = os.environ.get('FRAMEGYROSTEER_FONT_DIR')
    candidates = ([Path(root)] if root else []) + [Path('/usr/share/fonts/noto'), Path('C:/Windows/Fonts')]
    for folder in candidates:
        for regular, bold in [('NotoSans-Regular.ttf', 'NotoSans-Bold.ttf'), ('segoeui.ttf', 'segoeuib.ttf')]:
            if (folder / regular).exists():
                return {size: ImageFont.truetype(str(folder / (bold if size in (30, 34) else regular)), size)
                        for size in (17, 19, 22, 24, 28, 30, 34)}
    raise RuntimeError('Noto Sans or Segoe UI font is required')


class UI:
    graph_bounds = (GX, GR, CY, GH)
    def __init__(self, config, on_change):
        self.config = copy.deepcopy(validate(config))
        self.on_change = on_change
        self.on = False
        self.message = ''
        self.selected = self.drag = self.editor = self.focus = None
        self.pressed = None
        self.commands = []
        self.f = fonts()
        self.live_drawn = False
        self.calibrating = False
        self.last_snapshot = {}
        self.cache_key = None
        self.cache_image = self.cache_trace = None
        self.live_key = self.live_image = None

    @property
    def hand(self):
        return self.config['hands'][self.config['selected_hand']]

    def take_commands(self):
        result, self.commands = self.commands, []
        return result

    def change(self, fn, flush=False):
        c = copy.deepcopy(self.config)
        try:
            fn(c, c['hands'][c['selected_hand']])
            validate(c)
        except (ValueError, TypeError, KeyError) as error:
            self.message = str(error)
            return False
        try:
            self.on_change(copy.deepcopy(c), flush=flush)
        except (OSError, RuntimeError) as error:
            self.message = str(error)
            return False
        self.config = c
        self.message = ''
        return True

    def controls(self):
        result = [('on', (1030, 63, 1123, 116)), ('off', (1135, 63, 1228, 116))]
        result += [('output:gamepad', (220, 2, 500, 46)),
                   ('output:frame_controller', (512, 2, 865, 46))]
        if not self.on:
            return result
        result += [('back', (1252, 63, 1545, 116))]
        for group, y in [('hand', 176), ('enabled', 242), ('mode', 308), ('neutral', 374)]:
            result += [(group + ':0', (220, y, 351, y+53)), (group + ':1', (365, y, 495, y+53))]
        result += [('preset:'+p, (x, 440, end, 493)) for p, x, end in
                   [('linear', 156, 250), ('wide', 260, 355), ('aggressive', 365, 496)]]
        for key, _, y, *_ in SLIDERS:
            result += [('slider:'+key, (52, y-22, 495, y+22)),
                       ('number:'+key, (355, y-65, 493, y-22))]
        result += [('calibrate', (52, 950, 269, 1002)), ('reset', (282, 950, 387, 1002)),
                   ('quit', (400, 950, 495, 1002))]
        if self.selected is not None and 0 < self.selected < len(self.hand['points'])-1:
            result += [('delete', (1310, 176, 1530, 226))]
        if self.last_snapshot.get('save_blocked'):
            result += [('recover', (560, 1022, 1080, 1070))]
        return result

    def activate(self, name):
        if name.startswith('output:'):
            mode = name.split(':')[1]
            if mode != self.config['output_mode']:
                self.on = False
                self.drag = self.selected = self.editor = None
                self.change(lambda c, h: c.update(output_mode=mode), True)
        elif name in ('on', 'off'):
            self.on = name == 'on'
            self.drag = self.selected = self.editor = None
            self.commands.append(('on', self.on))
        elif not self.on:
            return
        elif name in ('back', 'quit', 'recover'):
            self.commands.append((name, None))
        elif name == 'calibrate':
            self.commands.append(('cancel_calibration' if self.calibrating else 'calibrate', self.config['selected_hand']))
        elif name == 'delete':
            if self.selected is not None and 0 < self.selected < len(self.hand['points'])-1:
                index = self.selected
                self.change(lambda c, h: h['points'].pop(index), True)
                self.selected = None
        elif name == 'reset':
            self.change(lambda c, h: reset_curve(h, h['base_preset']), True)
            self.selected = None
        elif name.startswith('preset:'):
            preset = name.split(':')[1]
            if preset != self.hand['base_preset']:
                self.change(lambda c, h: reset_curve(h, preset), True)
                self.selected = None
        elif name.startswith('number:'):
            key = name.split(':')[1]
            value = self.hand[key] * (100 if key == 'anti_deadzone' else 1)
            self.editor = {'key': key, 'text': f'{value:g}'}
        elif ':' in name:
            group, index = name.split(':')
            index = int(index)
            if group == 'hand':
                self.change(lambda c, h: c.update(selected_hand=('left', 'right')[index]), True)
                self.selected = None
            else:
                key, values = {'enabled': ('enabled', (True, False)), 'mode': ('grip_mode', ('hold', 'toggle')),
                               'neutral': ('neutral_mode', ('grip', 'calibrated'))}[group]
                self.change(lambda c, h: h.update({key: values[index]}), True)

    def point_xy(self, u, v, sign=1):
        h = self.hand
        deg = h['input_deadzone_deg'] + u*(h['angle_range_deg']-h['input_deadzone_deg'])
        value = h['anti_deadzone'] + (1-h['anti_deadzone'])*v if v else 0
        return (GX+GR)/2 + sign*deg*(GR-GX)/240, CY-sign*value*GH

    def plot_point(self, x, y):
        h = self.hand
        angle = (x-(GX+GR)/2)*240/(GR-GX)
        sign = -1 if angle < 0 else 1
        if not h['input_deadzone_deg'] < abs(angle) < h['angle_range_deg'] or h['anti_deadzone'] >= 1:
            return None
        u = (abs(angle)-h['input_deadzone_deg'])/(h['angle_range_deg']-h['input_deadzone_deg'])
        value = max(0., min(1., sign*(CY-y)/GH))
        v = max(0., min(1., (value-h['anti_deadzone'])/(1-h['anti_deadzone'])))
        return [u, v]

    def slider(self, key, x):
        _, _, _, lo, hi, step, _ = next(s for s in SLIDERS if s[0] == key)
        if key == 'input_deadzone_deg':
            hi = self.hand['angle_range_deg']-.1
        val = lo + max(0., min(1., (x-66)/(480-66)))*(hi-lo)
        val = max(lo, min(hi, round(val/step)*step))
        self.change(lambda c, h: h.update({key: val}))

    def flush_drag(self):
        if self.drag is None:
            return
        self.drag = None
        try:
            self.on_change(copy.deepcopy(self.config), flush=True)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as error:
            self.message = str(error) or 'Could not save this edit'

    def pointer(self, kind, x, y):
        gx, gr, cy, gh = self.graph_bounds
        if self.editor:
            if kind == 'up':
                for label, rect in self.keypad():
                    if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                        self.key(label)
                        return
            return
        if kind == 'down':
            self.pressed = None
            for name, rect in self.controls():
                if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                    self.focus = name
                    if name.startswith('slider:'):
                        self.drag = ('slider', name.split(':')[1])
                        self.slider(self.drag[1], x)
                    else:
                        self.pressed = name
                    return
            if self.on and gx <= x <= gr and cy-gh <= y <= cy+gh:
                if self.hand['anti_deadzone'] >= 1:
                    self.message = 'Lower Anti Dead Zone to edit points'
                    return
                for i, (u, v) in enumerate(self.hand['points']):
                    for sign in (-1, 1):
                        px, py = self.point_xy(u, v, sign)
                        if abs(px-x) <= 22 and abs(py-y) <= 22:
                            self.selected = i
                            if 0 < i < len(self.hand['points'])-1:
                                self.drag = ('point', i)
                            return
                p = self.plot_point(x, y)
                if p and len(self.hand['points']) < 32 and all(abs(p[0]-n[0]) >= .0001 for n in self.hand['points']):
                    if self.change(lambda c, h: h['points'].append(p) or h['points'].sort()):
                        self.selected = self.hand['points'].index(p)
                        self.drag = ('point', self.selected)
            else:
                self.selected = None
        elif kind == 'move' and self.drag and self.on:
            what, index = self.drag
            if what == 'slider':
                self.slider(index, x)
            else:
                p = self.plot_point(x, y)
                if p:
                    p[0] = max(self.hand['points'][index-1][0]+.0001,
                               min(self.hand['points'][index+1][0]-.0001, p[0]))
                    self.change(lambda c, h: h['points'].__setitem__(index, p))
        elif kind == 'up':
            if self.drag:
                self.flush_drag()
            elif self.pressed:
                for name, rect in self.controls():
                    if name == self.pressed and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                        self.activate(name)
                        break
            self.pressed = None

    def keypad(self):
        labels = ['7', '8', '9', '4', '5', '6', '1', '2', '3', '.', '0', 'Backspace']
        result = [(k, (790+(i%3)*115, 420+(i//3)*75, 895+(i%3)*115, 485+(i//3)*75))
                  for i, k in enumerate(labels)]
        return result + [('Escape', (790, 740, 945, 800)), ('Enter', (960, 740, 1130, 800))]

    def key(self, key):
        if self.editor:
            if key == 'Escape':
                self.editor = None
            elif key == 'Enter':
                try:
                    value = float(self.editor['text'])
                    field = self.editor['key']
                    if field == 'anti_deadzone':
                        value /= 100
                    if self.change(lambda c, h: h.update({field: value}), True):
                        self.editor = None
                except ValueError:
                    self.message = 'Enter a valid number'
            elif key == 'Backspace':
                self.editor['text'] = self.editor['text'][:-1]
            elif key in '0123456789.' and len(key) == 1 and len(self.editor['text']) < 12:
                self.editor['text'] += key
            return
        controls = [c[0] for c in self.controls()]
        if key in ('Tab', 'Shift+Tab'):
            i = controls.index(self.focus) if self.focus in controls else -1
            self.focus = controls[(i + (-1 if key == 'Shift+Tab' else 1)) % len(controls)]
        elif key in ('Enter', 'Space') and self.focus and not self.focus.startswith('slider:'):
            self.activate(self.focus)
        elif key == 'Delete' and self.on:
            self.activate('delete')
        elif key == 'Escape':
            self.selected = self.drag = None
            self.commands.append(('cancel_calibration', self.config['selected_hand']))
        elif self.on and key in ('Left', 'Right', 'Up', 'Down'):
            delta = 1 if key in ('Right', 'Up') else -1
            if self.focus and self.focus.startswith('slider:'):
                field = self.focus.split(':')[1]
                step = next(s[5] for s in SLIDERS if s[0] == field)
                self.change(lambda c, h: h.update({field: h[field]+step*delta}), True)
            elif self.selected is not None and 0 < self.selected < len(self.hand['points'])-1:
                axis = 0 if key in ('Left', 'Right') else 1
                p = list(self.hand['points'][self.selected])
                p[axis] += delta*.01
                self.change(lambda c, h: h['points'].__setitem__(self.selected, p), True)

    def render(self, snapshot):
        if not self.on:
            key = json.dumps([self.config, self.focus, self.message, snapshot.get('simulated'), snapshot.get('save_status')], sort_keys=True)
            if self.cache_key != ('off', key):
                self.cache_image = self._render_full(snapshot)
                self.cache_key = ('off', key)
            self.live_drawn = False
            return self.cache_image
        if self.editor or snapshot.get('calibrating'):
            self.cache_key = None
            return self._render_full(snapshot)
        self.last_snapshot = snapshot
        live = snapshot.get('hands', {}).get(self.config['selected_hand'], {})
        static = copy.deepcopy(snapshot)
        static['hands'] = {self.config['selected_hand']: {k: v for k, v in live.items()
                                                       if k in ('active', 'valid', 'reason')}}
        key = json.dumps([self.config, self.selected, self.focus, self.message,
                          {k: static.get(k) for k in ('hands', 'output_status', 'save_status', 'save_blocked', 'simulated',
                                                     'notice_hand', 'notice')}], sort_keys=True)
        if key != self.cache_key:
            self.cache_image = self._render_full(static)
            self.cache_key = key
            self.cache_trace = self.trace_layer()
        dynamic_key = (key, live.get('angle'), live.get('output'), live.get('stick'))
        if self.live_key == dynamic_key:
            return self.live_image
        img = self.cache_image.copy()
        d = ImageDraw.Draw(img)
        h = self.hand
        angle = live.get('angle') if live.get('active') else None
        self.live_drawn = angle is not None
        center, scale = (GX+GR)/2, (GR-GX)/240
        if angle is not None:
            end = center+max(-120, min(120, angle))*scale
            for x in range(int(min(center, end)), int(max(center, end))+1):
                deg = (x-center)/scale
                variable = h['input_deadzone_deg'] < abs(deg) < h['angle_range_deg']
                d.line((x, CY, x, CY-response(h, deg)*GH), fill='#705032' if variable else '#3B332A')
            img.alpha_composite(self.cache_trace, (GX-15, CY-GH-15))
            d = ImageDraw.Draw(img)
            y = CY-response(h, angle)*GH
            tint = AMBER if h['input_deadzone_deg'] < abs(angle) < h['angle_range_deg'] else '#B3A08B'
            d.line((end, CY-GH, end, CY+GH), fill=tint, width=3)
            d.polygon([(end,y-15),(end+15,y),(end,y+15),(end-15,y)], fill=tint, outline='#172029', width=2)
        for x, value, is_angle, tint in [(572, live.get('stick'), False, FG), (905, angle, True, AMBER),
                                        (1244, live.get('output') if live.get('active') else None, False, FG)]:
            d.rectangle((x, 1000, x+305, 1040), fill=BG)
            text = 'Unavailable' if value is None else f'{value:+.1f} deg' if is_angle else f'{value*100:+.0f}%'
            d.text((x, 1001), text, font=self.f[30], fill=tint)
        self.live_key, self.live_image = dynamic_key, img
        return img

    def trace_layer(self):
        left, top = GX-15, CY-GH-15
        layer = Image.new('RGBA', (GR-GX+31, 2*GH+31))
        d = ImageDraw.Draw(layer)
        center, scale = (GX+GR)/2, (GR-GX)/240
        previous = None
        h = self.hand
        for x in range(GX, GR+1):
            deg = (x-center)/scale
            p = (x-left, CY-response(h, deg)*GH-top)
            if previous:
                tint = BLUE if h['input_deadzone_deg'] < abs(deg) < h['angle_range_deg'] else '#939FAB'
                d.line((previous, p), fill=tint, width=3)
            previous = p
        for i, (u, v) in enumerate(h['points'][1:], 1):
            for sign in (-1, 1):
                x, y = self.point_xy(u, v, sign)
                x, y = x-left, y-top
                d.ellipse((x-7, y-7, x+7, y+7), fill=BLUE if i < len(h['points'])-1 else '#939FAB')
                if i == self.selected:
                    d.ellipse((x-13, y-13, x+13, y+13), outline=FG, width=2)
        return layer

    def _render_full(self, snapshot):
        self.last_snapshot = snapshot
        self.calibrating = snapshot.get('calibrating') == self.config['selected_hand']
        img = Image.new('RGBA', (W, H), BG)
        d = ImageDraw.Draw(img)
        def text(x, y, value, size=24, color=FG):
            d.text((x, y), str(value), font=self.f[size], fill=color)
        def button(rect, value, active=False):
            d.rectangle(rect, fill=BLUE if active else '#343D49', outline='#8395A8', width=2)
            box = d.textbbox((0, 0), value, font=self.f[22])
            text(rect[0]+max(8, (rect[2]-rect[0]-(box[2]-box[0]))/2), rect[1]+11,
                 value, 22, '#10222D' if active else FG)
        d.rectangle((37, 48, 1564, 131), fill='#20382D' if self.on else PANEL)
        text(55, 10, 'Output', 22, DIM)
        for mode, rect in [('gamepad', (220, 2, 500, 46)),
                           ('frame_controller', (512, 2, 865, 46))]:
            button(rect, LABELS[mode], self.config['output_mode'] == mode)
        text(63, 68, 'FrameGyroSteer', 34)
        text(685, 72, 'Utility ON' if self.on else 'Utility OFF', 30, '#8DDEB1' if self.on else DIM)
        d.ellipse((646, 80, 664, 98), fill='#8DDEB1' if self.on else DIM)
        button((1030, 63, 1123, 116), 'ON', self.on)
        button((1135, 63, 1228, 116), 'OFF', not self.on)
        if self.on:
            button((1252, 63, 1545, 116), 'Back to game')
        d.rectangle((37, 154, 511, 1034), fill=PANEL)
        h = self.hand
        for label, y, values, selected in [
            ('Hand', 176, ('Left', 'Right'), self.config['selected_hand'] == 'right'),
            ('Use hand', 242, ('On', 'Off'), not h['enabled']),
            ('Grip', 308, ('Hold', 'Toggle'), h['grip_mode'] == 'toggle'),
            ('Neutral Zero', 374, ('On Grip', 'Calibrated'), h['neutral_mode'] == 'calibrated')]:
            text(55, y+11, label, 22, DIM)
            for i, x in enumerate((220, 365)):
                button((x, y, x+130, y+53), values[i], bool(selected) == bool(i))
        text(55, 450, 'Preset', 22, DIM)
        for preset, x, end in [('linear', 156, 250), ('wide', 260, 355), ('aggressive', 365, 496)]:
            button((x, 440, end, 493), preset.capitalize(), h['base_preset'] == preset)
        for key, label, y, lo, hi, _, color in SLIDERS:
            if key == 'input_deadzone_deg':
                hi = h['angle_range_deg']-.1
            value = h[key]
            readout = (f'{value*100:g}%' if key == 'anti_deadzone' else
                       ('Raw' if not value else f'{value:g} ms') if key == 'smoothing_ms' else f'{value:g} deg')
            text(55, y-52, label, 24, color)
            text(365, y-56, readout, 24)
            d.line((365, y-22, 480, y-22), fill=color)
            d.line((66, y, 480, y), fill='#8291A3', width=6)
            xx = 66+(value-lo)/(hi-lo)*(480-66)
            d.line((66, y, xx, y), fill=color if key != 'smoothing_ms' else BLUE, width=6)
            d.ellipse((xx-10, y-10, xx+10, y+10), fill=color if key != 'smoothing_ms' else BLUE)
        text(55, 910, 'Jittery (OFF)', 17, DIM)
        text(398, 910, 'Smoothed', 17, DIM)
        button((52, 950, 269, 1002), 'Cancel' if self.calibrating else 'Calibrate (3 s)')
        button((282, 950, 387, 1002), 'Reset')
        button((400, 950, 495, 1002), 'Quit')
        live = snapshot.get('hands', {}).get(self.config['selected_hand'], {})
        active = bool(live.get('active')) and self.on
        color = '#8DDEB1' if active else '#E59A9A'
        d.ellipse((578, 174, 598, 194), fill=color)
        text(618, 163, 'Gyro active' if active else 'Gyro ready' if live.get('valid') else 'Gyro unavailable', 30, color)
        text(618, 213, (f"Hold still: {snapshot.get('calibration_progress', 0)*100:.0f}%" if self.calibrating
                       else snapshot['notice'] if snapshot.get('notice_hand') == self.config['selected_hand']
                       else live.get('reason', 'Waiting for controller')), 22, DIM)
        text(560, 243, 'Output, %', 19, DIM)
        text(1100, 243, snapshot.get('output_status', 'Waiting for gamepad'), 19, DIM)
        d.rectangle((GX, CY-GH, GR, CY+GH), fill='#20262E')
        center = (GX+GR)/2
        scale = (GR-GX)/240
        limit, dz = h['angle_range_deg']*scale, h['input_deadzone_deg']*scale
        d.rectangle((GX, CY-GH, center-limit, CY+GH), fill='#20302C')
        d.rectangle((center+limit, CY-GH, GR, CY+GH), fill='#20302C')
        if dz:
            d.rectangle((center-dz, CY-GH, center+dz, CY+GH), fill='#332A30')
        a = h['anti_deadzone']*GH
        if a:
            d.rectangle((GX, CY-a, GR, CY+a), fill='#2D2C36')
        for deg, tint in [(-h['angle_range_deg'], TEAL), (h['angle_range_deg'], TEAL),
                          (-h['input_deadzone_deg'], ROSE), (h['input_deadzone_deg'], ROSE)]:
            x = center+deg*scale
            d.line((x, CY-GH, x, CY+GH), fill=tint, width=1)
        for val in (-1, -.5, 0, .5, 1):
            yy = CY-val*GH
            d.line((GX, yy, GR, yy), fill='#46515D' if val else '#ABB6C6', width=1 if val else 2)
        for val in (-h['anti_deadzone'], h['anti_deadzone']):
            d.line((GX, CY-val*GH, GR, CY-val*GH), fill=LAV, width=1)
        angle = live.get('angle') if active else None
        self.live_drawn = angle is not None and self.on
        if self.live_drawn:
            end = center+max(-120, min(120, angle))*scale
            for x in range(int(min(center, end)), int(max(center, end))+1):
                deg = (x-center)/scale
                variable = h['input_deadzone_deg'] < abs(deg) < h['angle_range_deg']
                d.line((x, CY, x, CY-response(h, deg)*GH), fill='#705032' if variable else '#3B332A')
        previous = None
        for x in range(GX, GR+1):
            deg = (x-center)/scale
            p = (x, CY-response(h, deg)*GH)
            if previous:
                working = h['input_deadzone_deg'] < abs(deg) < h['angle_range_deg']
                d.line((previous, p), fill=BLUE if working else '#939FAB', width=3)
            previous = p
        for i, (u, v) in enumerate(h['points']):
            if i == 0:
                continue
            for sign in (-1, 1):
                x, y = self.point_xy(u, v, sign)
                d.ellipse((x-7, y-7, x+7, y+7), fill=BLUE if i < len(h['points'])-1 else '#939FAB')
                if i == self.selected:
                    d.ellipse((x-13, y-13, x+13, y+13), outline=FG, width=2)
        if self.live_drawn:
            x = center+max(-120, min(120, angle))*scale
            y = CY-response(h, angle)*GH
            tint = AMBER if h['input_deadzone_deg'] < abs(angle) < h['angle_range_deg'] else '#B3A08B'
            d.line((x, CY-GH, x, CY+GH), fill=tint, width=3)
            d.polygon([(x,y-15),(x+15,y),(x,y+15),(x-15,y)], fill=tint, outline='#172029', width=2)
        for deg in (-120, 0, 120):
            text(center+deg*scale-20, 858, f'{deg:+g}' if deg else '0', 22, DIM)
        for deg in (-h['angle_range_deg'], h['angle_range_deg']):
            if abs(deg) < 115:
                text(center+deg*scale-22, 858, f'{deg:+g}', 22, TEAL)
        for val in (-100, 0, 100):
            text(565, CY-val/100*GH-15, f'{val:+g}' if val else '0', 22, DIM)
        if 0 < h['anti_deadzone'] < 1:
            for val in (-h['anti_deadzone'], h['anti_deadzone']):
                text(565, CY-val*GH-15, f'{val*100:+g}', 22, LAV)
        d.line((648, CY+GH, 648, CY-GH-20), fill='#8395A8', width=2)
        d.line((648, CY+GH, GR+32, CY+GH), fill='#8395A8', width=2)
        d.line((640, CY-GH-10, 648, CY-GH-20, 656, CY-GH-10), fill='#8395A8', width=2)
        d.line((GR+22, CY+GH-6, GR+32, CY+GH, GR+22, CY+GH+6), fill='#8395A8', width=2)
        text(1280, 900, 'Left Stick X, degrees', 19, DIM)
        custom = any(abs(v-base(h['base_preset'], u)) > 1e-6 for u, v in h['points'])
        text(560, 902, ('Custom. ' if custom else '')+'Click to add. Drag a mirrored pair.', 22, DIM)
        d.line((557, 947, 1564, 947), fill='#8395A8', width=2)
        for x, label, value, fmt, tint in [
            (572, 'Stick input', live.get('stick') if self.on else None, 'percent', FG),
            (905, 'Filtered gyro' if h['smoothing_ms'] else 'Live gyro', angle, 'angle', AMBER),
            (1244, 'Gyro output', live.get('output') if active else None, 'percent', FG)]:
            text(x, 966, label, 22, tint)
            text(x, 1001, 'Unavailable' if value is None else
                 f'{value:+.1f} deg' if fmt == 'angle' else f'{value*100:+.0f}%', 30, tint)
        status = snapshot.get('save_status', '')
        text(560, 1048, (self.message or (status if status.startswith('Not saved') else
                                       ('Stick + gyro. Close this panel to drive.' if self.config['output_mode'] == 'frame_controller'
                                        else 'Gamepad: keep steering stick centered while gyro is active.')))[:88], 17, DIM)
        text(1400, 1048, snapshot.get('save_status', '')[:16], 17, DIM)
        if self.selected is not None and 0 < self.selected < len(h['points'])-1:
            button((1310, 176, 1530, 226), 'Delete point')
        if not self.on:
            gray = img.convert('L').convert('RGBA')
            img.paste(gray.crop((37, 154, 1564, 1040)), (37, 154))
            d = ImageDraw.Draw(img)
            d.rectangle((772, 455, 1360, 621), fill=PANEL, outline='#8395A8', width=2)
            text(813, 483, 'Utility OFF', 34)
            text(813, 545, 'Turn ON above to enable controls.', 24, DIM)
            d.rectangle((560, 997, 1560, 1040), fill=BG)
        if self.focus:
            for name, rect in self.controls():
                if name == self.focus:
                    d.rectangle(rect, outline=FG, width=3)
        if snapshot.get('save_blocked') and self.on:
            button((560, 1022, 1080, 1070), 'Back up file and use defaults')
        if self.editor:
            d.rectangle((750, 290, 1170, 830), fill=PANEL, outline=FG, width=2)
            text(780, 312, 'Exact value', 28)
            text(790, 362, self.editor['text'] or '0', 30, AMBER)
            for label, rect in self.keypad():
                button(rect, {'Backspace': 'Del', 'Enter': 'Apply', 'Escape': 'Cancel'}.get(label, label))
        if snapshot.get('simulated'):
            d.rectangle((890, 2, 1564, 44), fill='#663D1F')
            text(910, 9, 'UI CHECK: SIMULATED INPUT / NO OUTPUT', 22)
        return img
