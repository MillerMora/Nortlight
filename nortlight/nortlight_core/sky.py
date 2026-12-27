# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding a blue sky and taking it out of a mask. Pure Python, no GIMP imports.

In a sharp photo the clouds, or the net of a fence in front of the sky, are as sharp as the subject.
Color tells them apart: a sky changes little by little across the photo, and clouds are that same blue mixed with white.
"""
from .focus import box, components
from .matching import solve
from .pauses import breathe

TERMS = 5


def terms(x, y):
    return 1.0, x, y, x * x, y * y


def fit(colors, chosen, width, height):
    """The color of the sky at each place, as a smooth surface through some cells: coefficients per channel."""
    matrix = [[0.0] * TERMS for _i in range(TERMS)]
    values = [[0.0] * TERMS for _c in range(3)]
    for i in chosen:
        breathe()
        t = terms(i % width / width, i // width / height)
        for row in range(TERMS):
            for column in range(TERMS):
                matrix[row][column] += t[row] * t[column]
            for channel in range(3):
                values[channel][row] += t[row] * colors[channel][i]
    for row in range(1, TERMS):              # few cells must not make the surface bend wildly
        matrix[row][row] += 0.002 * len(chosen)
    return [solve(matrix, v) for v in values]


def likeness(r, g, b, sr, sg, sb):
    """From 0 to 1, how much a color is this sky, or a cloud in it."""
    wr, wg, wb = 1.0 - sr, 1.0 - sg, 1.0 - sb                # the way from the sky to white
    dr, dg, db = r - sr, g - sg, b - sb
    size = wr * wr + wg * wg + wb * wb + 1e-6
    t = min(1.0, max(-0.12, (dr * wr + dg * wg + db * wb) / size))
    er, eg, eb = dr - t * wr, dg - t * wg, db - t * wb
    off = (er * er + eg * eg + eb * eb) ** 0.5
    return min(1.0, max(0.0, (0.15 - off) / 0.07))


class Sky:
    """The sky of a photo: where it is, and its color at each place. found is False if there is none."""

    def __init__(self, colors, width, height):
        self.width, self.height, self.found = width, height, False
        red, green, blue = colors
        bluish = [b - r > 0.1 and b >= g and b > 0.3 for r, g, b in zip(red, green, blue)]
        # Seeds: blue areas without edges that touch the top of the photo.
        soft = [box(channel, width, height, 2) for channel in colors]
        plain = [blue_one and max(abs(c[i] - s[i]) for c, s in zip(colors, soft)) < 0.03 for i, blue_one in enumerate(bluish)]
        seeds = [i for group in components(plain, width, height)
                 if min(group) < width * max(2, height // 20) and len(group) > width * height * 0.01 for i in group]
        if len(seeds) < width * height * 0.03:
            return
        self.found = True
        for _again in range(3):              # each time the surface reaches farther
            self.surface = fit(colors, seeds, width, height)
            self.lowest = max(seeds) // width / height + 0.12
            like = []
            for y in range(height):
                breathe()
                row = slice(y * width, y * width + width)
                like += [likeness(r, g, b, *shade) for r, g, b, shade in zip(red[row], green[row], blue[row], self.row_colors(y / height))]
            marked = set(seeds)
            zone, seeds = [False] * (width * height), []
            for group in components([v > 0.35 for v in like], width, height):
                # Either it joins the sky, or it is a piece seen through a gap, which must match very well.
                if any(i in marked for i in group) or len(group) > width * height * 0.0015 and sum(like[i] for i in group) > 0.85 * len(group):
                    for i in group:
                        zone[i] = True
                        if like[i] > 0.8:
                            seeds.append(i)
        reach = max(1, round(max(width, height) / 200))
        self.zone = [v > 0.001 for v in box([float(z) for z in zone], width, height, reach)]
        self.share = box([float(z) for z in zone], width, height, max(2, round(max(width, height) / 40)))

    def color(self, x, y):
        t = terms(x, min(y, self.lowest))
        return [min(1.0, max(0.0, sum(a * b for a, b in zip(row, t)))) for row in self.surface]

    def row_colors(self, y):
        """The color of the sky along a row of cells: the same as color(), many times faster."""
        width, y = self.width, min(y, self.lowest)
        rows = [(a + c * y + e * y * y, b / width, d / width / width) for a, b, c, d, e in self.surface]
        return list(zip(*([min(1.0, max(0.0, base + slope * i + curve * i * i)) for i in range(width)]
                          for base, slope, curve in rows)))

    def remove(self, alpha, pixels, columns, rows):
        """The mask without the sky. Works pixel by pixel, so it also goes through a fence."""
        result, width, height = bytearray(alpha), self.width, self.height
        near = [min(width - 1, x * width // columns) for x in range(columns)]
        for y in range(rows):
            breathe()
            base, line = min(height - 1, y * height // rows) * width, y * columns
            shades = None
            for x, n in enumerate(near):
                if not result[line + x] or not self.zone[base + n]:
                    continue
                if shades is None:
                    shades = self.row_colors(y / rows)
                at = (line + x) * 3
                like = likeness(pixels[at] / 255, pixels[at + 1] / 255, pixels[at + 2] / 255, *shades[n])
                if like:
                    left = result[line + x] * (1.0 - like)
                    result[line + x] = round(left) if left > 48 else 0       # no faint veil
        return bytes(result)

    def remove_loose(self, alpha, columns, rows):
        """Take out what is left hanging in the sky: scraps of cloud, wires, thin poles and nets."""
        width, height = self.width, self.height
        side = max(width, height)
        counts, filled = [0] * (width * height), [0] * (width * height)
        near = [min(width - 1, x * width // columns) for x in range(columns)]
        for y in range(rows):
            base, row = min(height - 1, y * height // rows) * width, alpha[y * columns:(y + 1) * columns]
            for n, a in zip(near, row):
                counts[base + n] += 1
                filled[base + n] += a
        full = [float(f > 128 * c) for f, c in zip(filled, counts)]
        thin = max(2, round(side / 100))
        solid = [v > 0.999 for v in box(full, width, height, thin)]
        groups = components(solid, width, height)
        largest = max(map(len, groups), default=0)
        body = [0.0] * (width * height)
        for group in groups:
            if len(group) >= largest * 0.03:
                for i in group:
                    body[i] = 1.0
        near_body = [v > 0.0005 for v in box(body, width, height, thin + 1)]
        reach = [v > 0.0003 for v in box(body, width, height, thin + max(2, round(side / 45)))]
        # What sticks out only a little stays: that is how hair survives. What goes on far into the sky, like
        # a pole or a branch, goes away whole, and not cut halfway.
        drop = [not r and s > 0.12 for r, s in zip(reach, self.share)]
        for group in components([f and not n for f, n in zip(full, near_body)], width, height):
            if any(not reach[i] for i in group) and sum(self.share[i] for i in group) > 0.08 * len(group):
                for i in group:
                    drop[i] = True
        edge = box([float(d) for d in drop], width, height, 2)
        drop = [d or e > 0.001 and not n for d, e, n in zip(drop, edge, near_body)]
        # Specks: a few pixels in the open sky, with nothing next to them.
        touched = box(full, width, height, 2)
        drop = [d or t < 0.001 and s > 0.12 for d, t, s in zip(drop, touched, self.share)]
        result = bytearray(alpha)
        for y in range(rows):
            breathe()
            base, line = min(height - 1, y * height // rows) * width, y * columns
            for x, n in enumerate(near):
                if drop[base + n]:
                    result[line + x] = 0
        return bytes(result)
