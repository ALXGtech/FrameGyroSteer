"""Pixel geometry for the 1600 x 1080 hand dashboard, in pointer coordinates."""

HANDS = ('left', 'right')
OUTPUTS = tuple(s + '_' + c for s in ('Left', 'Right') for c in 'XYZ')
CARD_X = {'left': 28, 'right': 1326}
FOCUS_GRID = (350, 373, 1284, 897)
PROFILE = (632, 90, 1034, 161)
MASTER = (1296, 90, 1552, 161)
MODE_GROUP = (48, 90, 613, 161)
PICKER_BOX = (360, 260, 1240, 816)


def mode_segment(i):
    # Include the outer padding and every pixel between segments in hit testing.
    edges = (MODE_GROUP[0], 238, 424, MODE_GROUP[2]+1)
    return edges[i], MODE_GROUP[1], edges[i+1]-1, MODE_GROUP[3]


def rect(x, y, w, h):
    return x, y, x+w-1, y+h-1


def selectors(axes=None):
    items = OUTPUTS if axes is None else tuple(axes)[:6]
    for i, axis in enumerate(items):
        yield axis, 304+124*i+(12 if i>=3 else 0)


def hand_cells(hand):
    x = CARD_X[hand]+15
    for i, (button, mode) in enumerate((('grip','hold'), ('grip','toggle'),
                                         ('bumper','hold'), ('bumper','toggle'))):
        yield f'activate:{hand}:{button}:{mode}', rect(x+i%2*112, 291+i//2*44, 105, 38)
    for row_i, comp in enumerate('XYZ'):
        row_y = 418 + row_i * 94
        yield f'invert_motion:{hand}:{comp}', rect(x+131, row_y-1, 86, 30)
        yield f'pick_axis:{hand}:{comp}', rect(x, row_y+34, 217, 44)
    yield f'neutral:{hand}:grip', rect(x,756,138,35)
    yield f'neutral:{hand}:calibrated', rect(x,797,138,35)
    yield 'cal:'+hand, rect(x+145,797,72,35)


def picker_cells(hand, comp, pc_selected):
    yield 'close_axis_picker', rect(1118, 282, 92, 42)
    yield f'set_axis:{hand}:{comp}:off', rect(392, 360, 200, 44)
    yield f'set_axis:{hand}:{comp}:Left_{comp}', rect(392, 456, 396, 66)
    yield f'set_axis:{hand}:{comp}:Right_{comp}', rect(812, 456, 396, 66)
    for i, axis in enumerate(('Joy_X', 'Joy_Y', 'Joy_Z', 'Joy_Rx', 'Joy_Ry', 'Joy_Rz')):
        yield f'set_axis:{hand}:{comp}:{axis}', rect(392 + i * 138, 604, 126, 82)
    if pc_selected:
        yield 'scan_pc_bridge', rect(1032, 738, 176, 46)


def rail(i):
    x = 304+250*i
    return x+12, x+228, 1052


def plots(views):
    if not views:
        return []
    if len(views)==1:
        return [(views[0], (298,331,1302,955))]
    if all(a in OUTPUTS for a in views):
        rows = [c for c in 'XYZ' if any(a.endswith(c) for a in views)]
        result = []
        for i, component in enumerate(rows):
            y = 350+610*i//len(rows)
            bottom = 350+610*(i+1)//len(rows)-14
            for stick, x in (('Left',304), ('Right',810)):
                axis = stick+'_'+component
                if axis in views:
                    result.append((axis,(x,y,x+484,bottom)))
        return result
    num_rows = (len(views) + 1) // 2
    result = []
    for i, axis in enumerate(views):
        row = i // 2
        col = i % 2
        y = 350 + 610 * row // num_rows
        bottom = 350 + 610 * (row + 1) // num_rows - 14
        x = 304 if col == 0 else 810
        result.append((axis, (x, y, x + 484, bottom)))
    return result
