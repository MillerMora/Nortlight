# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bezier outlines: warps, text along a curve and ready-made shapes. No GIMP imports.

A stroke is a list of anchors, each (handle_in, point, handle_out) with (x, y) pairs, plus
whether it is closed. That is how GIMP stores paths, only grouped.
"""
import math


def from_flat(values, closed):
    points = [(values[i], values[i + 1]) for i in range(0, len(values), 2)]
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)], closed


def to_flat(stroke):
    return [v for anchor in stroke[0] for point in anchor for v in point]


def polyline(points, closed=True):
    return [(p, p, p) for p in points], closed


def _mix(a, b, t):
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def subdivide(stroke, parts, handles=False):
    """Same outline with every segment cut in equal parts, so that it can bend smoothly.

    With handles, straight lines get theirs also when they are left in one part."""
    anchors, closed = stroke
    count = len(anchors) if closed else len(anchors) - 1
    if (parts < 2 and not handles) or count < 1:
        return stroke
    result = [list(anchors[0])]
    for i in range(count):
        p0, p1 = anchors[i][1], anchors[i][2]
        p2, p3 = anchors[(i + 1) % len(anchors)][0], anchors[(i + 1) % len(anchors)][1]
        after = anchors[(i + 1) % len(anchors)][2]
        if p0 == p1 and p2 == p3:            # straight line: give it handles, or it could not bend
            p1, p2 = _mix(p0, p3, 1 / 3), _mix(p0, p3, 2 / 3)
        for left in range(parts, 0, -1):
            t = 1 / left
            a, b, c = _mix(p0, p1, t), _mix(p1, p2, t), _mix(p2, p3, t)
            d, e = _mix(a, b, t), _mix(b, c, t)
            middle = _mix(d, e, t)
            result[-1][2] = a
            result.append([d, middle, e if left > 1 else after])
            p0, p1, p2 = middle, e, c
    if closed:                               # the last anchor is the first one again
        result[0][0] = result.pop()[0]
    return [tuple(a) for a in result], closed


def transform(strokes, fn):
    return [([tuple(fn(*p) for p in anchor) for anchor in anchors], closed) for anchors, closed in strokes]


def bend(strokes, fn, tolerance=0.05):
    """The outlines moved by fn, which may bend them. Every segment gets only the anchors that it needs to stay
    within the tolerance, in pixels: painting a vector layer gets much slower with every anchor."""
    def at(p0, p1, p2, p3, t):
        u = 1 - t
        a, b, c, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
        return a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]

    def off(piece):
        moved = [fn(*p) for p in piece]
        return max(math.dist(at(*moved, t), fn(*at(*piece, t))) for t in (0.25, 0.5, 0.75))

    result = []
    for anchors, closed in strokes:
        out = []
        for i in range(len(anchors) if closed else len(anchors) - 1):
            pair = [anchors[i], anchors[(i + 1) % len(anchors)]]
            for parts in (1, 2, 3, 4, 6, 8):
                cut = subdivide((pair, False), max(parts, 1), True)[0]
                if all(off((a[1], a[2], b[0], b[1])) <= tolerance for a, b in zip(cut, cut[1:])):
                    break
            if out:
                out[-1][2] = cut[0][2]
                cut = cut[1:]
            out += [list(a) for a in cut]
        if not out:
            out = [list(a) for a in anchors]
        elif closed:                         # the last anchor is the first one again
            last = out.pop()
            if out:
                out[0][0] = last[0]
            else:
                out = [last]
        result.append((out, closed))
    return transform(result, fn)


def bounds(strokes):
    xs = [a[1][0] for anchors, _closed in strokes for a in anchors]
    ys = [a[1][1] for anchors, _closed in strokes for a in anchors]
    return min(xs), min(ys), max(xs), max(ys)


WARPS = ("arc", "arch", "bulge", "flag", "wave", "fish", "rise", "squeeze", "inflate", "perspective")


def warp_function(style, bend, width, height):
    """A function (x, y) to (x, y), measured from the center of a width x height box. Bend: -1 to 1."""
    w, h = width / 2.0, height / 2.0

    def arc(x, y):
        if abs(bend) < 1e-6:
            return x, y
        radius = w / (bend * math.pi / 2)
        angle, r = x / radius, radius - y
        return r * math.sin(angle), radius - r * math.cos(angle)

    def warp(x, y):
        u, v = x / w, y / h
        if style == "arch":
            return x, y - bend * height * (1 - u * u)
        if style == "bulge":
            return x, y * (1 + bend * (1 - u * u))
        if style == "flag":
            return x, y + bend * h * math.sin(math.pi * u)
        if style == "wave":
            return x + bend * h * 0.5 * math.sin(math.pi * v), y + bend * h * math.sin(2 * math.pi * u)
        if style == "fish":
            return x, y * (1 + bend * math.sin(math.pi * u))
        if style == "rise":
            t = (u + 1) / 2
            return x, y - bend * height * (t * t * (3 - 2 * t) - 0.5)
        if style == "squeeze":
            return x * (1 - 0.6 * bend * (1 - v * v)), y
        if style == "inflate":
            k = 1 + 0.6 * bend * max(0.0, 1 - (u * u + v * v) / 2)
            return x * k, y * k
        return x, y * (1 + 0.8 * bend * u)   # perspective
    return arc if style == "arc" else warp


def along_curve(point_at, start, side=1):
    """Map text laid on a straight baseline (y = 0) onto a curve.

    point_at(distance) returns (x, y, angle) in radians.
    """
    def fn(x, y):
        px, py, angle = point_at(start + x)
        return px - side * y * math.sin(angle), py + side * y * math.cos(angle)
    return fn


K = 0.5522847498                             # handle length of a quarter circle


def ellipse(cx, cy, rx, ry):
    return [((cx - K * rx, cy - ry), (cx, cy - ry), (cx + K * rx, cy - ry)),
            ((cx + rx, cy - K * ry), (cx + rx, cy), (cx + rx, cy + K * ry)),
            ((cx + K * rx, cy + ry), (cx, cy + ry), (cx - K * rx, cy + ry)),
            ((cx - rx, cy + K * ry), (cx - rx, cy), (cx - rx, cy - K * ry))], True


def regular(sides, inner=None):
    """A regular polygon, or a star if there is an inner radius. Fits in the unit square."""
    count = sides * 2 if inner else sides
    points = []
    for i in range(count):
        radius = 0.5 * (inner if inner and i % 2 else 1)
        angle = -math.pi / 2 + 2 * math.pi * i / count
        points.append((0.5 + radius * math.cos(angle), 0.5 + radius * math.sin(angle)))
    return polyline(points)


def rounded_box(x0, y0, x1, y1, r):
    k = r * (1 - K)
    corners = []
    for (cx, cy), (ax, ay), (bx, by) in (((x1, y0), (-1, 0), (0, 1)), ((x1, y1), (0, -1), (-1, 0)),
                                         ((x0, y1), (1, 0), (0, -1)), ((x0, y0), (0, 1), (1, 0))):
        p, q = (cx + ax * r, cy + ay * r), (cx + bx * r, cy + by * r)
        corners += [(p, p, (cx + ax * k, cy + ay * k)), ((cx + bx * k, cy + by * k), q, q)]
    return corners, True


def round_corners(stroke, share):
    """Round the corners between straight lines. share: 1 uses up half of the shorter line of each corner."""
    anchors, closed = stroke
    count, result = len(anchors), []
    for i, (_in, here, _out) in enumerate(anchors):
        before, after = anchors[i - 1], anchors[(i + 1) % count]
        a, b = math.dist(before[1], here), math.dist(here, after[1])
        straight = tuple(before[2]) == tuple(before[1]) and tuple(_in) == tuple(here) == tuple(_out) and tuple(after[0]) == tuple(after[1])
        if not closed and i in (0, count - 1) or not straight or min(a, b) < 1e-9:
            result.append(anchors[i])
            continue
        p = [(before[1][k] - here[k]) / a for k in (0, 1)]
        q = [(after[1][k] - here[k]) / b for k in (0, 1)]
        between = math.acos(max(-1.0, min(1.0, p[0] * q[0] + p[1] * q[1])))
        if math.pi - between < 1e-3 or between < 1e-3:
            result.append(anchors[i])
            continue
        cut = share * min(a, b) / 2
        # A quarter of a circle for right angles, and the matching arc for the others.
        keep = cut - 4 / 3 * math.tan((math.pi - between) / 4) * cut * math.tan(between / 2)
        start, end = tuple(here[k] + p[k] * cut for k in (0, 1)), tuple(here[k] + q[k] * cut for k in (0, 1))
        result.append((start, start, tuple(here[k] + p[k] * keep for k in (0, 1))))
        result.append((tuple(here[k] + q[k] * keep for k in (0, 1)), end, end))
    return result, closed


def affine_between(points, moved):
    """The matrix a, b, c, d and the shift that take some points to others: (a x + b y + e, c x + d y + f)."""
    if len(points) != len(moved) or not points:
        raise ValueError("different shapes")
    n = len(points)
    (px, py), (qx, qy) = ((sum(p[0] for p in part) / n, sum(p[1] for p in part) / n) for part in (points, moved))
    xx = xy = yy = ux = uy = vx = vy = 0.0
    for (x, y), (u, v) in zip(points, moved):
        x, y, u, v = x - px, y - py, u - qx, v - qy
        xx, xy, yy = xx + x * x, xy + x * y, yy + y * y
        ux, uy, vx, vy = ux + u * x, uy + u * y, vx + v * x, vy + v * y
    size = xx * yy - xy * xy
    if size < 1e-9:
        return 1.0, 0.0, 0.0, 1.0, qx - px, qy - py
    a, b = (ux * yy - uy * xy) / size, (uy * xx - ux * xy) / size
    c, d = (vx * yy - vy * xy) / size, (vy * xx - vx * xy) / size
    return a, b, c, d, qx - a * px - b * py, qy - c * px - d * py


def _bubble():
    anchors, _closed = rounded_box(0, 0, 1, 0.78, 0.16)
    tail = [((x, y),) * 3 for x, y in ((0.42, 0.78), (0.2, 1.0), (0.24, 0.78))]
    return anchors[:4] + tail + anchors[4:], True


SHAPES = {
    "rectangle": lambda n: [polyline([(0, 0), (1, 0), (1, 1), (0, 1)])],
    "rounded": lambda n: [rounded_box(0, 0, 1, 1, 0.15)],
    "ellipse": lambda n: [ellipse(0.5, 0.5, 0.5, 0.5)],
    "polygon": lambda n: [regular(n)],
    "star": lambda n: [regular(n, 0.45)],
    "burst": lambda n: [regular(max(8, n * 3), 0.78)],
    "heart": lambda n: [([((0.5, 0.05), (0.5, 0.28), (0.5, 0.05)), ((1.0, 0.0), (1.0, 0.3), (1.0, 0.6)),
                          ((0.62, 0.82), (0.5, 1.0), (0.38, 0.82)), ((0.0, 0.6), (0.0, 0.3), (0.0, 0.0))], True)],
    "arrow": lambda n: [polyline([(0, 0.3), (0.55, 0.3), (0.55, 0), (1, 0.5), (0.55, 1), (0.55, 0.7), (0, 0.7)])],
    "bubble": lambda n: [_bubble()],
    "bolt": lambda n: [polyline([(0.6, 0), (0.1, 0.58), (0.45, 0.58), (0.35, 1), (0.9, 0.38), (0.53, 0.38)])],
    "check": lambda n: [polyline([(0, 0.55), (0.15, 0.4), (0.37, 0.62), (0.85, 0.1), (1, 0.25), (0.37, 0.92)])],
    "cross": lambda n: [polyline([(0.35, 0), (0.65, 0), (0.65, 0.35), (1, 0.35), (1, 0.65), (0.65, 0.65),
                                  (0.65, 1), (0.35, 1), (0.35, 0.65), (0, 0.65), (0, 0.35), (0.35, 0.35)])],
    "drop": lambda n: [([((0.5, 0),) * 3, ((0.92, 0.4), (0.92, 0.62), (0.92, 0.85)), ((0.73, 1), (0.5, 1), (0.27, 1)),
                         ((0.08, 0.85), (0.08, 0.62), (0.08, 0.4))], True)],
}
