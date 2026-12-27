# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""How each control of Liquify face moves the points of a face. Pure Python, no GIMP imports.

Everything is measured as the face sees it: u to its side, v down, in lengths of its width. Each movement fades away before it
reaches something else, so the background and the hair do not bend.
"""
import math

from .faces import CORNERS, INSIDE, LIPS
from .pauses import breathe

CONTROLS = ("eye-size", "eye-height", "eye-width", "eye-tilt", "eye-distance", "nose-width", "nose-height", "smile", "mouth-width", "upper-lip", "lower-lip",
            "face-width", "jaw", "chin", "forehead")
CELLS = 96                                   # of the grid that covers a face and what is around it
REACH = 1.25                                 # how far from the middle of the face something can move, in lengths of its width


def bump(r):
    """1 in the middle, 0 from a distance of 1."""
    return (1.0 - r * r) ** 2 if -1.0 < r < 1.0 else 0.0


def rise(x, a, b):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3.0 - 2.0 * t)


class Form:
    """The measures of a face, from its points, and the grid where its movements are worked out."""

    def __init__(self, face):
        self.face, self.known = face, {}
        own = [face.own(*p) for p in face.points]
        self.own = own
        self.eyes = []
        for side, (outline, _iris, _radius) in enumerate(face.eyes):
            points = [face.own(*p) for p in outline]
            outer, inner = (own[i] for i in CORNERS[side])
            self.eyes.append((sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points), math.dist(outer, inner) / 2, -1.0 if side == 0 else 1.0))
        apart = math.dist(self.eyes[0][:2], self.eyes[1][:2])
        self.reach = [min(2.2 * eye[2], 0.5 * apart) for eye in self.eyes]
        # The middle line of the face, from the forehead to the chin: when it looks to a side it is not in the middle.
        self.line = [own[i] for i in (10, 168, 164, 152)]
        self.top, self.bottom = own[10][1], own[152][1]
        self.brow, self.mouth = own[168][1], (own[13][1] + own[14][1]) / 2
        self.sides = [max(0.08, self.middle(v) - u) if n == 0 else max(0.08, u - self.middle(v)) for n, (u, v) in enumerate((own[234], own[454]))]
        self.jaws = [max(0.06, self.middle(v) - u) if n == 0 else max(0.06, u - self.middle(v)) for n, (u, v) in enumerate((own[172], own[397]))]
        self.corners = own[61], own[291]
        self.half = max(0.05, math.dist(*self.corners) / 2)
        self.lips = (sum(u for u, _v in self.corners) / 2, sum(v for _u, v in self.corners) / 2)
        self.outer = sorted(own[i] for i in LIPS[11:] + LIPS[:1]), sorted(own[i] for i in LIPS[:11])
        self.inner = sorted(own[i] for i in INSIDE[11:] + INSIDE[:1]), sorted(own[i] for i in INSIDE[:11])
        self.wings, self.tip, self.root = (own[129], own[358]), own[4], own[168]
        self.box, self.cell = (face.x - REACH * face.width, face.y - REACH * face.width), 2 * REACH * face.width / CELLS

    def middle(self, v):
        line = self.line
        for (u0, v0), (u1, v1) in zip(line, line[1:]):
            if v < v1:
                break
        t = (v - v0) / (v1 - v0) if v1 > v0 else 0.0
        return u0 + (u1 - u0) * min(1.5, max(-1.0, t))

    @staticmethod
    def height(line, u):
        """The height of a line of points at one place across."""
        for (u0, v0), (u1, v1) in zip(line, line[1:]):
            if u <= u1:
                return v0 + (v1 - v0) * min(1.0, max(0.0, (u - u0) / ((u1 - u0) or 1.0)))
        return line[-1][1]

    def move(self, name, u, v):
        """Where a control at its most takes a place: how far to the side and down."""
        if name.startswith("eye"):
            for (x, y, half, side), reach in zip(self.eyes, self.reach):
                dx, dy = u - x, v - y
                share = bump(math.hypot(dx, dy) / reach)
                if share:
                    if name == "eye-size":
                        return 0.26 * dx * share, 0.26 * dy * share
                    if name == "eye-height":
                        return 0.0, 0.42 * dy * share
                    if name == "eye-width":
                        return 0.24 * dx * share, 0.0
                    if name == "eye-tilt":       # the outer corner goes up
                        turn = 0.2 * share * side
                        return dy * turn, -dx * turn
                    return 0.16 * half * 2 * side * share, 0.0
            return 0.0, 0.0
        if name.startswith("nose"):
            (left, a), (right, b) = self.wings
            half, long = max(0.05, (right - left) / 2), max(0.1, self.tip[1] - self.root[1])
            if name == "nose-width":
                x, y = (left + right) / 2, (a + b) / 2 - 0.12 * long
                dx = u - x
                return 0.34 * dx * bump(math.hypot(dx / (2.1 * half), (v - y) / (0.75 * long))), 0.0
            y = self.tip[1]
            return 0.0, -0.13 * long * bump(math.hypot((u - (left + right) / 2) / (2.0 * half), (v - y) / (0.62 * long)))
        if name == "smile":
            for (x, y), side in zip(self.corners, (-1.0, 1.0)):
                share = bump(math.hypot(u - x, v - y) / (0.95 * self.half))
                if share:
                    return 0.09 * self.half * side * share, -0.21 * self.half * share
            return 0.0, 0.0
        if name == "mouth-width":
            x, y = self.lips
            return 0.24 * (u - x) * bump(math.hypot((u - x) / (1.9 * self.half), (v - y) / (1.0 * self.half))), 0.0
        if name in ("upper-lip", "lower-lip"):
            n = name == "lower-lip"
            away = abs(u - self.lips[0]) / (1.05 * self.half)
            if away >= 1.0:
                return 0.0, 0.0
            edge, border = self.height(self.inner[n], u), self.height(self.outer[n], u)
            thick = max(0.05 * self.half, abs(border - edge))
            far = (v - edge if n else edge - v) / thick       # 0 inside of the mouth, 1 where the lip ends
            if far <= 0.0:
                return 0.0, 0.0
            share = (far if far < 1.0 else bump((far - 1.0) / 2.2)) * (1.0 - away * away)
            return 0.0, (1.0 if n else -1.0) * 0.5 * thick * share
        middle = self.middle(v)
        if name in ("face-width", "jaw"):
            off = u - middle
            # The ears and the cheeks are at the sides; the jaw, closer to the middle.
            low = rise(v, self.brow, self.bottom)
            n = int(off > 0)
            half = self.sides[n] + (self.jaws[n] - self.sides[n]) * low * 0.8
            x = abs(off) / half
            share = x * (1.0 - rise(x, 0.85, 1.75)) * half * (1.0 if off > 0 else -1.0)
            if name == "face-width":
                window = rise(v, self.top - 0.45, self.brow) * (1.0 - rise(v, self.bottom - 0.12, self.bottom + 0.4))
                return 0.13 * share * window, 0.0
            place = self.mouth + 0.25 * (self.bottom - self.mouth)
            return 0.2 * share * bump((v - place) / (0.62 if v < place else 0.5)), 0.0
        x = abs(u - middle) / (1.25 * max(self.jaws if name == "chin" else self.sides))
        if name == "chin":
            low = self.height(self.outer[1], self.lips[0])
            share = rise(v, low, self.bottom) if v < self.bottom else 1.0 - rise(v, self.bottom, self.bottom + 0.32)
            return 0.0, 0.075 * share * bump(x)
        share = 1.0 - rise(v, self.top, self.brow - 0.04) if v > self.top else 1.0 - rise(v, self.top - 0.5, self.top)
        return 0.0, -0.085 * (share if v > self.top else rise(v, self.top - 0.5, self.top)) * bump(x)

    def moved(self, name):
        """The movement of every point of the grid for a control at its most: (across, down), in lengths of the photo."""
        if name not in self.known:
            face, across, down = self.face, [], []
            c, s, wide = math.cos(face.turn), math.sin(face.turn), face.width
            for row in range(CELLS + 1):
                breathe()
                y = self.box[1] + row * self.cell
                for column in range(CELLS + 1):
                    du, dv = self.move(name, *face.own(self.box[0] + column * self.cell, y))
                    across.append((du * c - dv * s) * wide)
                    down.append((du * s + dv * c) * wide)
            self.known[name] = across, down
        return self.known[name]

    def field(self, values):
        """From where each point of the grid has to be taken, for some controls {name: from -1 to 1}: (across, down)."""
        side = CELLS + 1
        across, down = [0.0] * (side * side), [0.0] * (side * side)
        for name, value in values.items():
            if value:
                one, other = self.moved(name)
                across = [a + value * b for a, b in zip(across, one)]
                down = [a + value * b for a, b in zip(down, other)]
        # That says where each place goes. What is needed is the other way round: from where what is here has come.
        k, last = 1.0 / self.cell, CELLS - 1e-6
        x, y = [0.0] * len(across), [0.0] * len(across)
        for _again in range(4):
            breathe()
            i = 0
            for row in range(side):
                for column in range(side):
                    if across[i] or down[i] or x[i] or y[i]:
                        px, py = min(last, max(0.0, column + x[i] * k)), min(last, max(0.0, row + y[i] * k))
                        n, m = int(px), int(py)
                        u, v, j = px - n, py - m, m * side + n
                        a, b, c, d = (1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v
                        x[i] = -(across[j] * a + across[j + 1] * b + across[j + side] * c + across[j + side + 1] * d)
                        y[i] = -(down[j] * a + down[j + 1] * b + down[j + side] * c + down[j + side + 1] * d)
                    i += 1
        return x, y
