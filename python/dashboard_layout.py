"""Pixel geometry for the 1600 x 1080 hand dashboard, in pointer coordinates."""

HANDS = ('left', 'right')
OUTPUTS = tuple(s + '_' + c for s in ('Left', 'Right') for c in 'XYZ')
CARD_X = {'left': 28, 'right': 1326}
FOCUS_GRID = (350, 373, 1284, 897)
PROFILE = (632, 90, 1034, 161)
MASTER = (1296, 90, 1552, 161)
MODE_GROUP = (48, 90, 613, 161)


def mode_segment(i):
    # Include the outer padding and every pixel between segments in hit testing.
    edges = (MODE_GROUP[0], 238, 424, MODE_GROUP[2]+1)
    return edges[i], MODE_GROUP[1], edges[i+1]-1, MODE_GROUP[3]


def rect(x, y, w, h):
    return x, y, x+w-1, y+h-1


def selectors():
    for i, axis in enumerate(OUTPUTS):
        yield axis, 304+124*i+(12 if i>=3 else 0)


def hand_cells(hand):
    x = CARD_X[hand]+15
    for i, (button, mode) in enumerate((('grip','hold'), ('grip','toggle'),
                                         ('bumper','hold'), ('bumper','toggle'))):
        yield f'activate:{hand}:{button}:{mode}', rect(x+i%2*112, 291+i//2*44, 105, 38)
    for i, axis in enumerate(OUTPUTS):
        for action, y in (('assign',415), ('invert',585)):
            yield f'{action}:{hand}:{axis}', rect(x+i//3*112, y+i%3*44, 105, 38)
    yield f'neutral:{hand}:grip', rect(x,756,138,35)
    yield f'neutral:{hand}:calibrated', rect(x,797,138,35)
    yield 'cal:'+hand, rect(x+145,797,72,35)


def rail(i):
    x = 304+250*i
    return x+12, x+228, 1052


def plots(views):
    if len(views)==1:
        return [(views[0], (298,331,1302,955))]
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
