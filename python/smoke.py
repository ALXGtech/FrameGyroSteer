"""Exercise the shipping UI with labeled synthetic input and no native imports."""
import argparse
import copy
import json
from pathlib import Path

from core import defaults, response
from settings import Store, load
from ui import UI


class NativeScenario:
    """Post events only to our own test overlay; never to Steam or a game."""
    def __init__(self, vr, handle):
        self.vr, self.handle = vr, handle
        self.view = vr.IVROverlayView()
        self.step = 0
        self.results = []

    def mouse(self, kind, x, y):
        e = self.vr.VREvent_t()
        e.eventType = {'down': self.vr.VREvent_MouseButtonDown,
                       'up': self.vr.VREvent_MouseButtonUp, 'move': self.vr.VREvent_MouseMove}[kind]
        e.data.mouse.x, e.data.mouse.y = x, y
        e.data.mouse.button = self.vr.VRMouseButton_Left
        self.view.postOverlayEvent(self.handle, e)

    def click(self, x, y):
        self.mouse('down', x, y)
        self.mouse('up', x, y)

    def tick(self, elapsed, ui):
        if hasattr(ui, 'view_axis'):
            return self.tick_v10(elapsed, ui)
        if elapsed < 1+self.step*.45 or self.step >= 23:
            return
        h = ui.hand
        checks = {
            1: ('ON event', lambda: ui.on),
            2: ('Wide event', lambda: h['base_preset'] == 'wide'),
            3: ('Aggressive event', lambda: h['base_preset'] == 'aggressive'),
            4: ('Point insertion event', lambda: len(h['points']) == 4),
            5: ('Point drag event', lambda: abs(h['points'][1][0]-.3) < .001),
            6: ('Delete event', lambda: len(h['points']) == 3),
            7: ('Right hand event', lambda: ui.config['selected_hand'] == 'right'),
            8: ('Toggle event', lambda: h['grip_mode'] == 'toggle'),
            9: ('Neutral event', lambda: h['neutral_mode'] == 'calibrated'),
            10: ('Left hand event', lambda: ui.config['selected_hand'] == 'left'),
            11: ('Slider event', lambda: h['anti_deadzone'] > .3),
            12: ('Open keypad event', lambda: ui.editor is not None),
            13: ('Apply keypad event', lambda: h['angle_range_deg'] == 72 and ui.editor is None),
            14: ('OFF event', lambda: not ui.on),
            15: ('Blocked OFF control', lambda: h['base_preset'] == 'aggressive'),
            16: ('Re-enable event', lambda: ui.on),
            17: ('Reset curve event', lambda: h['base_preset'] == 'aggressive'),
            20: ('Native output automatic OFF', lambda: not ui.on and ui.config['output_mode'] == 'frame_controller'),
            21: ('Native output explicit ON', lambda: ui.on),
            22: ('Gamepad output automatic OFF', lambda: not ui.on and ui.config['output_mode'] == 'gamepad'),
        }
        if self.step in checks:
            name, check = checks[self.step]
            if not check():
                raise AssertionError(name + ' did not change the shipping UI')
            self.results.append(name)
        if self.step == 0:
            self.click(1070, 90)
        elif self.step == 1:
            self.click(300, 470)
        elif self.step == 2:
            self.click(420, 470)
        elif self.step == 3:
            self.click(*ui.point_xy(.25, .65))
        elif self.step == 4:
            self.mouse('down', *ui.point_xy(.25, .65))
            self.mouse('move', *ui.point_xy(.3, .75))
            self.mouse('up', *ui.point_xy(.3, .75))
        elif self.step == 5:
            self.click(1400, 200)
        elif self.step == 6:
            self.click(420, 200)
        elif self.step == 7:
            self.click(420, 330)
        elif self.step == 8:
            self.click(420, 397)
        elif self.step == 9:
            self.click(260, 200)
        elif self.step == 10:
            self.click(240, 578)
        elif self.step == 11:
            self.click(410, 650)
        elif self.step == 12:
            for x, y in [(1070, 678), (1070, 678), (840, 450), (960, 600), (1040, 770)]:
                self.click(x, y)
        elif self.step == 13:
            self.click(1180, 90)
        elif self.step == 14:
            self.click(300, 470)
        elif self.step == 15:
            self.click(1070, 90)
        elif self.step == 16:
            self.click(330, 975)
        elif self.step == 17:
            self.click(130, 975)
        elif self.step == 18:
            self.click(1400, 90)
        elif self.step == 19:
            self.click(650, 24)
        elif self.step == 20:
            self.click(1070, 90)
        elif self.step == 21:
            self.click(350, 24)
        self.step += 1

    def tick_v10(self, elapsed, ui):
        if elapsed < 1+self.step*.45 or self.step>20:
            return
        left=lambda: ui.config['axes']['Left_X']
        route=lambda: ui.config['sticks']['Left']
        z=lambda: ui.config['axes']['Left_Z']
        enabled=lambda: {name for name, axis in ui.config['axes'].items() if axis['enabled']}
        steps=[('on',lambda: ui.on),
               ('preset:wide',lambda: left()['base_preset']=='wide'),
               ('preset:aggressive',lambda: left()['base_preset']=='aggressive'),
               ('invert:Left_X',lambda: left()['inverted']),
               ('invert:Left_X',lambda: not left()['inverted']),
               ('activate:Left:bumper:toggle',lambda: route()['activation']=='bumper' and route()['grip_mode']=='toggle'),
               ('neutral:Left:calibrated',lambda: route()['neutral_mode']=='calibrated'),
               ('source:Left:right',lambda: route()['source']=='right'),
               ('source:Left:left',lambda: route()['source']=='left'),
               ('emulate:Left_Z',lambda: z()['enabled'] and 'Right_Z' not in ui.available),
               ('invert:Left_Z',lambda: z()['inverted']),
               ('view:all',lambda: set(ui.views)==enabled()),
               ('select:all',lambda: set(ui.targets)==enabled()),
               ('view:Left_Z',lambda: ui.views==['Left_Z'] and set(ui.targets)==enabled()),
               ('view:Left_X',lambda: ui.views==['Left_X']),
               ('select:none',lambda: not ui.targets and ui.views==['Left_X']),
               ('emulate:Left_Z',lambda: not z()['enabled'] and 'Left_Z' not in ui.available),
               ('output:frame_controller',lambda: not ui.on and ui.config['output_mode']=='frame_controller'),
               ('on',lambda: ui.on),
               ('output:gamepad',lambda: not ui.on and ui.config['output_mode']=='gamepad')]
        if self.step:
            label, check=steps[self.step-1]
            if not check():
                raise AssertionError(label+' v10 event did not change UI')
            self.results.append(label)
        if self.step<len(steps):
            name=steps[self.step][0]
            x,y,r,b=dict(ui.controls())[name]
            self.click((x+r)/2,(y+b)/2)
        self.step+=1


def run(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    store = Store(out/'smoke-current.json')
    ui = UI(defaults(), store.update)
    checks = []
    def click(x, y):
        ui.pointer('down', x, y)
        ui.pointer('up', x, y)
    def save(name, angle=None, active=False):
        value = response(ui.hand, angle) if angle is not None else None
        snap = dict(simulated=True, output_status='SIMULATED / no device writer',
                    hands={'left': dict(valid=True, active=active, reason='Synthetic UI check',
                                        angle=angle, output=value, stick=.18)})
        ui.render(snap).save(out/(name+'.png'))
        checks.append(name)
    save('01-off')
    assert not ui.on
    click(1070, 90)
    assert ui.on
    ui.hand.update(input_deadzone_deg=10., anti_deadzone=.2)
    store.update(ui.config)
    save('02-active', 36, True)
    save('03-deadzone', 5, True)
    save('04-saturated', 105, True)
    click(*ui.point_xy(.25, .65))
    assert len(ui.hand['points']) == 4
    save('05-custom', 36, True)
    ui.key('Delete')
    assert len(ui.hand['points']) == 3
    for x, preset in [(300, 'wide'), (420, 'aggressive'), (195, 'linear')]:
        click(x, 470)
        assert ui.hand['base_preset'] == preset
        assert ui.hand['input_deadzone_deg'] == 10
        checks.append('preset-'+preset)
    click(410, 650)
    ui.editor['text'] = '72.5'
    ui.key('Enter')
    assert ui.hand['angle_range_deg'] == 72.5
    click(260, 682)
    click(270, 578)
    click(150, 786)
    click(220, 888)
    checks.append('all-sliders-and-numeric-editor')
    click(420, 330)
    click(420, 397)
    assert ui.hand['grip_mode'] == 'toggle' and ui.hand['neutral_mode'] == 'calibrated'
    click(410, 650)
    save('06-keypad')
    ui.key('Escape')
    click(130, 975)
    click(330, 975)
    click(1400, 90)
    click(440, 975)
    commands = ui.take_commands()
    assert all(name in [c[0] for c in commands] for name in ('on', 'calibrate', 'back', 'quit'))
    checks.append('calibrate-reset-back-quit-actions')
    click(420, 265)
    click(420, 200)
    click(260, 265)
    assert ui.hand['enabled']
    expected = copy.deepcopy(ui.config)
    assert store.close()
    assert load(store.path)[0] == expected
    reopened = UI(load(store.path)[0], lambda *a, **kw: None)
    assert not reopened.on
    checks.append('two-hand-persistence-and-relaunch-off')
    (out/'report.json').write_text(json.dumps(dict(checks=checks, output_writes=0,
                                                telemetry='synthetic', result='PASS'), indent=2), encoding='utf-8')
    print(json.dumps(dict(result='PASS', checks=len(checks), output_writes=0, path=str(out))))


def run_curves(out):
    """Click and render the multi-axis editor without creating a runtime or writer."""
    from PIL import Image, ImageChops, ImageDraw
    from multi import axis_response, migrate
    from multi_ui import BG, UI as MultiUI

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    config = migrate(defaults())
    config['axes']['Left_X'].update(base_preset='relaxed', angle_range_deg=120.,
                                   points=[[0,0],[.35,.145],[.499,.072],[.5,.297],
                                           [.65,.477],[.842,.31],[1,1]])
    ui = MultiUI(config, lambda *args, **kwargs: None)
    checks = []

    def click(name):
        x, y, r, b = next(rect for key, rect, *_ in ui.buttons() if key == name)
        ui.pointer('down', (x+r)/2, (y+b)/2)
        ui.pointer('up', (x+r)/2, (y+b)/2)

    def save(name):
        angle = 69.
        axes = {a: dict(active=True, angle=angle, output=axis_response(ui.config['axes'][a], angle))
                for a in ui.views}
        ui.render(dict(axes=axes, output_status='SIMULATED / no device writer')).save(out/(name+'.png'))
        checks.append(name)

    def step_crop():
        x, y = ui.point_xy(.5, .297)
        _, low_y = ui.point_xy(.499, .072)
        return ui.render({}).crop((int(x)-32, int(y)-15, int(x)+32, int(low_y)+15)).convert('RGB')

    click('on')
    before = copy.deepcopy(ui.config)
    angles = [120*u for u in (.495, .499, .4995, .5, .505)]
    raw = [axis_response(ui.hand, a) for a in angles]
    save('smooth-off')
    click('select:none')
    raw_crop = step_crop()
    click('select:Left_X')
    click('curve:smooth')
    assert ui.hand['curve_smooth'] and ui.hand['points'] == before['axes']['Left_X']['points']
    soft = [axis_response(ui.hand, a) for a in angles]
    delta = max(abs(a-b) for a,b in zip(raw,soft))
    assert delta > .005
    save('smooth-on')
    click('off')
    click('curve:smooth')
    assert not ui.on and ui.hand['curve_smooth']
    save('master-off')
    click('on')
    click('select:none')
    click('curve:smooth')
    assert ui.hand['curve_smooth'] and not ui.targets
    save('no-targets')
    soft_crop = step_crop()
    assert ImageChops.difference(raw_crop, soft_crop).getbbox(), 'Smooth did not change the step pixels'

    click('select:Left_X')
    click('curve:smooth')
    assert ui.config == before and [axis_response(ui.hand, a) for a in angles] == raw
    click('select:none')
    assert step_crop().tobytes() == raw_crop.tobytes(), 'Smooth OFF did not restore the trace'
    checks.append('step-response-and-pixels-restored')

    w, h = raw_crop.width*4, raw_crop.height*4
    comparison = Image.new('RGB', (2*w+30, h+50), BG)
    draw = ImageDraw.Draw(comparison)
    for x, name, crop in ((10, 'Smooth OFF', raw_crop), (w+20, 'Smooth ON', soft_crop)):
        draw.text((x, 8), name, font=ui.f[19], fill='white')
        comparison.paste(crop.resize((w, h), Image.Resampling.NEAREST), (x, 40))
    comparison.save(out/'step-comparison.png')

    click('select:Left_X')
    click('curve:smooth')
    click('emulate:Right_X')
    click('view:all')
    click('select:Right_X')
    assert ui.targets == ['Left_X', 'Right_X'] and ui.group_value('curve_smooth') is None
    save('group-mixed')
    click('curve:smooth')
    click('preset:relaxed')
    assert ui.group_value('curve_smooth') is True and ui.group_value('base_preset') == 'relaxed'
    save('group-relaxed')
    report = dict(result='PASS', checks=checks, output_writes=0, telemetry='synthetic', step_output_delta=delta)
    (out/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(dict(result='PASS', checks=len(checks), output_writes=0, path=str(out))))
