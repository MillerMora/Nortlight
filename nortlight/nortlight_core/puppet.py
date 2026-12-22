# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bending a picture with pins. Pure Python, no GIMP imports.

Moving least squares (Schaefer et al., 2006): around each point, the pins are followed as well as a rotation, or a
rotation and a change of size, or any straight change can do it. Near pins count much more than far ones.
"""
import math

MODES = ("rigid", "normal", "flexible")


def follow_pins(pins, mode="rigid"):
    """A function (x, y) to (x, y) that takes the first point of each pair to the second one."""
    pins = [(tuple(a), tuple(b)) for a, b in pins]
    if not pins:
        return lambda x, y: (x, y)
    if len(pins) == 1:
        (ax, ay), (bx, by) = pins[0]
        return lambda x, y: (x + bx - ax, y + by - ay)

    def fn(x, y):
        total = px = py = qx = qy = 0.0
        weights = []
        for (ax, ay), (bx, by) in pins:
            away = (ax - x) ** 2 + (ay - y) ** 2
            if away < 1e-9:
                return bx, by
            w = 1.0 / away
            weights.append(w)
            total += w
            px, py, qx, qy = px + w * ax, py + w * ay, qx + w * bx, qy + w * by
        px, py, qx, qy = px / total, py / total, qx / total, qy / total
        dx, dy = x - px, y - py
        if mode == "flexible" and len(pins) > 2:
            xx = xy = yy = ux = uy = vx = vy = 0.0
            for w, ((ax, ay), (bx, by)) in zip(weights, pins):
                ax, ay, bx, by = ax - px, ay - py, bx - qx, by - qy
                xx, xy, yy = xx + w * ax * ax, xy + w * ax * ay, yy + w * ay * ay
                ux, uy, vx, vy = ux + w * bx * ax, uy + w * bx * ay, vx + w * by * ax, vy + w * by * ay
            size = xx * yy - xy * xy
            if size > 1e-9 * (xx + yy) ** 2:
                a, b = (ux * yy - uy * xy) / size, (uy * xx - ux * xy) / size
                c, d = (vx * yy - vy * xy) / size, (vy * xx - vx * xy) / size
                return qx + a * dx + b * dy, qy + c * dx + d * dy
        size = turn = side = 0.0
        for w, ((ax, ay), (bx, by)) in zip(weights, pins):
            ax, ay, bx, by = ax - px, ay - py, bx - qx, by - qy
            size += w * (ax * ax + ay * ay)
            turn += w * (ax * bx + ay * by)
            side += w * (ax * by - ay * bx)
        if mode == "rigid":
            size = math.hypot(turn, side)
        if size < 1e-12:
            return qx + dx, qy + dy
        c, s = turn / size, side / size
        return qx + c * dx - s * dy, qy + s * dx + c * dy
    return fn


def source_shifts(pins, mode, columns, rows, width, height):
    """For each cell of a grid over a picture, how far away is the point that has to be shown there: (dx, dy) lists."""
    fn = follow_pins([(b, a) for a, b in pins], mode)            # from where it ends up to where it comes from
    across, down = [], []
    for row in range(rows):
        y = (row + 0.5) * height / rows
        for column in range(columns):
            x = (column + 0.5) * width / columns
            u, v = fn(x, y)
            across.append(u - x)
            down.append(v - y)
    return across, down


def reach(fn, width, height):
    """The box that a picture may take after bending it: left, top, right, bottom."""
    points = []
    for i in range(17):
        t = i / 16
        points += [fn(t * width, 0), fn(t * width, height), fn(0, t * height), fn(width, t * height)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)
