"""Local quadratic fillets, in the response preset's interpolation space."""
from bisect import bisect_left
from functools import lru_cache
from math import hypot


@lru_cache(maxsize=128)
def geometry(power, points):
    z = tuple(x**power for x, _ in points)
    corners = []
    for i, (x, y) in enumerate(points[1:-1], 1):
        trims = []
        for n in (i-1, i+1):
            nx, ny = points[n]
            t = min(.47, 65/hypot(600*(x-nx), 300*(y-ny)))*.50
            trims.append((z[i]+(z[n]-z[i])*t, y+(ny-y)*t))
        corners.append((trims[0], (z[i], y), trims[1]))
    return tuple(c[2][0] for c in corners), tuple(corners)


def rounded_value(power, points, x):
    if not 0 < x < 1 or len(points) < 3:
        return None
    ends, corners = geometry(power, tuple((a, b) for a, b in points))
    z = x**power
    i = bisect_left(ends, z)
    if i == len(corners) or z < corners[i][0][0]:
        return None
    (a, ay), (b, by), (c, cy) = corners[i]
    # Invert a normalized z so even nearly coincident knots get a full solve.
    target, mid = (z-a)/(c-a), (b-a)/(c-a)
    lo, hi = 0., 1.
    for _ in range(32):
        t = (lo+hi)*.5
        if t*(2*(1-t)*mid+t) < target:
            lo = t
        else:
            hi = t
    t = (lo+hi)*.5
    return (1-t)**2*ay + 2*(1-t)*t*by + t*t*cy
