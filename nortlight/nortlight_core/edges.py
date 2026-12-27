# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""The exact border of a selection that was made roughly, also through hair. Pure Python, no GIMP imports.

Two things say how much of a pixel belongs to the subject: its color, compared with the colors of both sides,
and how far it is from the border that the user drew. Color decides near that border, and distance where both
sides look alike. Then a guided filter (He et al., 2013) follows the photo: within a small area, how opaque a
pixel is depends on its color in a simple way, so single hairs appear and noise does not.
"""
from itertools import compress
from operator import mul

from .focus import ALL, box, local_means, resample
from .pauses import breathe, needed


def clamp(v):
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


class Guide:
    """The guided filter for one photo. What only depends on its colors is worked out once."""

    def __init__(self, colors, width, height, r, faint=1e-3):
        self.colors, self.size = colors, (width, height, r)
        self.means = [box(c, width, height, r) for c in colors]
        squares = [box(list(map(mul, a, b)), width, height, r) for i, a in enumerate(colors) for b in colors[i:]]
        self.inverse = []
        for n, (mr, mg, mb, rr, rg, rb, gg, gb, bb) in enumerate(zip(*self.means, *squares)):
            if not n & 8191:
                breathe()
            rr, rg, rb = rr - mr * mr + faint, rg - mr * mg, rb - mr * mb
            gg, gb, bb = gg - mg * mg + faint, gb - mg * mb, bb - mb * mb + faint
            a, b, c = gg * bb - gb * gb, rb * gb - rg * bb, rg * gb - rb * gg
            k = 1.0 / (rr * a + rg * b + rb * c)
            self.inverse.append((a * k, b * k, c * k, (rr * bb - rb * rb) * k, (rb * rg - rr * gb) * k, (rr * gg - rg * rg) * k))

    def follow(self, values):
        """Four planes that turn a color into a value: red, green, blue and constant."""
        size = self.size
        mean = box(values, *size)
        mixed = [box(list(map(mul, c, values)), *size) for c in self.colors]
        rows, none = [], (0.0, 0.0, 0.0)
        for n, (m, mr, mg, mb, vr, vg, vb, (a, b, c, d, e, f)) in enumerate(zip(mean, *self.means, *mixed, self.inverse)):
            if not n & 8191:
                breathe()
            if m < 1e-4 or m > 0.9999:       # everything around is the same: nothing to follow
                rows.append((*none, m))
                continue
            vr, vg, vb = vr - mr * m, vg - mg * m, vb - mb * m
            x, y, z = a * vr + b * vg + c * vb, b * vr + d * vg + e * vb, c * vr + e * vg + f * vb
            rows.append((x, y, z, m - x * mr - y * mg - z * mb))
        return [box(list(p), *size) for p in zip(*rows)]


def guide_of(colors, width, height):
    with needed():
        return Guide(colors, width, height, max(2, round(max(width, height) / 140)))


class Edge:
    """What is found out about a border once. Then alpha() gives the selection for a photo of any size."""

    def __init__(self, colors, values, width, height, reach, guide=None):
        """values: the rough selection (0-1), one per cell. reach: cells to each side where the border may be.
        guide: the one of another border of the same photo, which is half of the work."""
        self.width, self.height = width, height
        count, reach = width * height, max(1, reach)
        near = max(1, round(reach / 2))
        side = box(box([float(v > 0.5) for v in values], width, height, near), width, height, near)
        # 0 where only background can be, 1 where only the subject can be, 0.5 on the border that was drawn.
        self.side = side
        inside, outside = [float(v > 0.999) for v in side], [float(v < 0.001) for v in side]
        # The average colors of both sides change slowly: a small grid is enough, and many times faster.
        k = min(1.0, 150 / max(width, height))
        small = max(4, round(width * k)), max(4, round(height * k))
        few = [resample(c, width, height, *small) for c in colors]
        few += [[c * c for c in channel] for channel in few]
        radii = [max(2, round(v * k)) for v in (near, 2 * reach + 2, 6 * reach + 6)]
        sides = [local_means(few, resample(part, width, height, *small), *small, radii)[0] for part in (outside, inside)]
        self.small, self.front = small, sides[1][:3]
        back, front = ([resample(plane, *small, width, height) for plane in part] for part in sides)
        guess = []
        for i in range(count):
            if not i & 4095:
                breathe()
            s = side[i]
            if s > 0.999 or s < 0.001:
                guess.append(float(s > 0.5))
                continue
            b = [plane[i] for plane in back]
            f = [plane[i] for plane in front]
            spread_back = sum(max(0.0, b[k + 3] - b[k] * b[k]) for k in range(3))
            spread_front = sum(max(0.0, f[k + 3] - f[k] * f[k]) for k in range(3))
            apart = off = along = 0.0
            for k in range(3):
                d, v = f[k] - b[k], colors[k][i] - b[k]
                apart, off, along = apart + d * d, off + v * v, along + d * v
            along /= apart + 1e-6
            away = off - along * along * apart
            value = clamp(max(along, min(1.0, away / (0.03 + 4 * spread_back))))
            trust = clamp((apart / (0.012 + 1.2 * spread_back + 0.5 * spread_front) - 0.3) / 1.2)
            trust *= clamp((1 - abs(s - 0.5) * 2) * 2.2)
            guess.append(trust * value + (1 - trust) * clamp((s - 0.5) * 3 + 0.5))
        guide = guide or guide_of(colors, width, height)
        planes = guide.follow(guess)
        again = [v if s > 0.999 or s < 0.001 else clamp(a * x + b * y + c * z + d)
                 for v, s, a, b, c, d, x, y, z in zip(guess, side, *planes, *colors)]
        self.planes = guide.follow(again)

    def alpha(self, pixels, columns, rows, part=ALL):
        """How much of each pixel belongs to the subject (0-255). pixels: bytes, three per pixel, of the photo or of a part."""
        width, height, result = self.width, self.height, bytearray(columns * rows)
        first, across, start, down = part[0] * width, (part[2] - part[0]) * width, part[1] * height, (part[3] - part[1]) * height
        lefts, shares = [], []
        for x in range(columns):
            p = min(max(0.0, first + (x + 0.5) * across / columns - 0.5), width - 1.0)
            left = min(int(p), max(0, width - 2))
            lefts.append(left)
            shares.append(p - left)
        planes = [self.side] + self.planes
        for y in range(rows):
            breathe()
            p = min(max(0.0, start + (y + 0.5) * down / rows - 0.5), height - 1.0)
            top = min(int(p), max(0, height - 2))
            v, a = p - top, top * width
            b = min(a + width, (height - 1) * width)
            side = [m + (n - m) * v for m, n in zip(self.side[a:a + width], self.side[b:b + width])]
            line = y * columns
            sides = [side[i] + (side[min(i + 1, width - 1)] - side[i]) * u for i, u in zip(lefts, shares)]
            result[line:line + columns] = bytes(255 if s > 0.5 else 0 for s in sides)
            here = [0.001 <= s <= 0.999 for s in sides]
            if True not in here:
                continue
            mixed = [[m + (n - m) * v for m, n in zip(plane[a:a + width], plane[b:b + width])] for plane in planes[1:]]
            red, green, blue, one = mixed
            for x in compress(range(columns), here):
                i, u, s = lefts[x], shares[x], sides[x]
                j, w, at = min(i + 1, width - 1), 1 - u, (line + x) * 3
                value = ((red[i] * w + red[j] * u) * pixels[at] + (green[i] * w + green[j] * u) * pixels[at + 1]
                         + (blue[i] * w + blue[j] * u) * pixels[at + 2]) / 255 + one[i] * w + one[j] * u
                value = (value - 0.1) / 0.8
                low, high = (s - 0.8) / 0.2, s / 0.2
                value = low if value < low else high if value > high else value
                result[line + x] = 0 if value <= 0 else 255 if value >= 1 else int(255 * value + 0.5)
        return bytes(result)
