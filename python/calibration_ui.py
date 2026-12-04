"""Hand-route calibration overlay, driven by the local capture worker in both modes."""
from dataclasses import dataclass
import time

from PIL import Image

from dashboard_layout import HANDS
from multi import calibration_required
from ui import AMBER, BG, DIM, FG, PANEL


@dataclass(frozen=True)
class Calibration:
    busy: str | None
    required: tuple
    countdown: str

    def for_axis(self, config, axis):
        # Shared outputs get one action at a time. Cancel always comes first.
        for hand in (self.busy, *self.required):
            if hand and axis in config['routes'][hand]['axes'].values():
                return hand

    def cards(self, ui):
        for axis, box in ui.plots():
            hand = self.for_axis(ui.config, axis)
            if hand:
                x, y = (box[0]+box[2])//2, (box[1]+box[3])//2
                running = hand == self.busy
                name = f'calplot:{hand}:{axis}:' + ('cancel' if running else 'start')
                button = (x-110,y+18,x+110,y+58)
                yield axis, box, hand, name, button, running or (ui.tuning and not self.busy)


def from_worker(ui, worker):
    identities = worker.get('calibration_identity') or {}
    busy = worker.get('calibrating')
    if busy not in HANDS:
        busy = None
    required = tuple(h for h in HANDS if ui.config['routes'][h]['neutral_mode']=='calibrated'
                     and calibration_required(ui.config['hands'][h]['calibration'], identities.get(h)))
    p = worker.get('calibration_progress')
    countdown = 'Hold still'
    if busy and type(p) in (int,float) and 0 <= p <= 1:
        countdown += f': {2*(1-p):.1f} s'
    return Calibration(busy, required, countdown)


def current(ui):
    from hand_dashboard import current_snapshot, worker_sample
    return from_worker(ui, worker_sample(current_snapshot(ui, ui.last_snapshot), time.monotonic()))


def dim_plots(ui, image, cal):
    for _, box, *_ in cal.cards(ui):
        l,t,r,b = box
        crop = image.crop((l,t,r+1,b+1))
        image.paste(Image.blend(crop, Image.new('RGBA',crop.size,PANEL),.88), (l,t))


def draw(ui, d, cal):
    for _, (l,t,r,b), hand, name, button, enabled in cal.cards(ui):
        x,y = (l+r)//2,(t+b)//2
        running = hand == cal.busy
        d.text((x,y-38),cal.countdown if running else 'Calibrate first',font=ui.f[30],fill=AMBER,anchor='mm')
        d.text((x,y-3),hand.title()+' controller',font=ui.f[19],fill=FG,anchor='mm')
        d.rounded_rectangle(button,5,fill=AMBER if enabled else BG,
                            outline=FG if ui.focus==name else DIM,width=2)
        ui.center_label(d,button,'Cancel' if running else 'Calibrate (2 s)',19,BG if enabled else DIM)
