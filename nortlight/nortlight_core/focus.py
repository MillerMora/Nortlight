# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""What is in focus in a photo, and its exact outline. Pure Python, no GIMP imports.

Noise is everywhere and just as strong in the blurred background, so fine detail alone proves nothing.
Two things tell them apart: noise is even across the photo, so its level can be measured and removed;
and a blurred edge has much less fine detail than coarse detail, while a sharp one has plenty of both.
"""
from itertools import accumulate
from operator import sub

from .pauses import breathe


def sum_rows(data, width, height, r):
    """Sum of the 2 r + 1 cells around each one along its row, with the edges repeated."""
    result, size = [], 2 * r + 1
    for start in range(0, width * height, width):
        row = data[start:start + width]
        sums = list(accumulate([row[0]] * r + row + [row[-1]] * r, initial=0.0))
        result += map(sub, sums[size:], sums)
    return result


def turn(data, width, height):
    """Swap rows and columns."""
    result = []
    for x in range(width):
        result += data[x::width]
    return result


def box(data, width, height, r):
    breathe()
    r = max(1, min(int(r), width - 1, height - 1))
    across = turn(sum_rows(data, width, height, r), width, height)
    share = 1.0 / (2 * r + 1) ** 2
    return [v * share for v in turn(sum_rows(across, height, width, r), height, width)]


def smooth(data, width, height, r):
    return box(box(data, width, height, r), width, height, r)


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


def components(cells, width, height):
    """Groups of touching cells that are true, as lists of indexes."""
    seen, groups = bytearray(width * height), []
    for start in range(width * height):
        if not cells[start] or seen[start]:
            continue
        seen[start], group = 1, [start]
        for i in group:
            if not i & 255:
                breathe()
            x = i % width
            for j, inside in ((i - 1, x > 0), (i + 1, x < width - 1), (i - width, i >= width), (i + width, i < width * (height - 1))):
                if inside and cells[j] and not seen[j]:
                    seen[j] = 1
                    group.append(j)
        groups.append(group)
    return groups


def clean(cells, width, height, smallest):
    """Drop loose specks, and fill the holes that do not reach the edge of the photo."""
    cells = list(cells)
    groups = components(cells, width, height)
    largest = max(map(len, groups), default=0)
    for group in groups:
        if len(group) < max(smallest, largest * 0.06):
            for i in group:
                cells[i] = False
    for group in components([not c for c in cells], width, height):
        on_edge = any(i % width in (0, width - 1) or i < width or i >= width * (height - 1) for i in group)
        if not on_edge and len(group) < width * height * 0.2 or len(group) < smallest:
            for i in group:
                cells[i] = True
    return cells


def is_noisy(fine):
    """Whether even the plainest parts have fine detail, which can only be noise."""
    return percentile(fine, 0.08) > 0.025


def focus_map(fine, coarse, width, height, sensitivity=0.5):
    """True where the photo is in focus. fine and coarse: strength of the detail at two sizes (0-1)."""
    side = max(width, height)
    area = max(1, round(side / 90))
    fine, coarse = smooth(fine, width, height, area), smooth(coarse, width, height, area)
    noise_fine, noise_coarse = percentile(fine, 0.08), percentile(coarse, 0.08)
    detail = []
    for f, c in zip(fine, coarse):
        f, c = max(0.0, f - 1.25 * noise_fine), max(0.0, c - 1.1 * noise_coarse)
        detail.append(f * min(1.0, max(0.0, (f / (c + 1e-6) - 0.12) / 0.2)))
    strong = percentile(detail, 0.97)
    if strong <= 1e-6:
        return [False] * (width * height)
    # Compared with the sharpest part of the photo, not with a fixed amount.
    limit = strong * (0.01 + 0.3 * (1 - sensitivity) ** 1.2)
    spread = smooth([min(1.0, d / limit) for d in detail], width, height, max(1, round(side / 140)))
    cells = [v > 0.45 for v in spread]
    # Clouds, or a soft shape behind, have some detail but nowhere as much as what is in focus.
    for group in components(cells, width, height):
        if max(detail[i] for i in group) < min(strong * 0.3, limit * 4):
            for i in group:
                cells[i] = False
    # Close the gaps that a plain stretch leaves in the outline, so that what it surrounds can be filled.
    r = max(1, round(side / 42))
    wide = [float(v > 0.001) for v in box([float(c) for c in cells], width, height, r)]
    closed = box(wide, width, height, r)
    cells = [c or closed[i] > 0.999 and r <= i % width < width - r and r <= i // width < height - r for i, c in enumerate(cells)]
    return clean(cells, width, height, width * height * 0.004)


def sharpness(fine, coarse, width, height):
    """How sharp each cell is (0-1), and how much of the photo is clearly blurred (0-1)."""
    area = max(1, round(max(width, height) / 90))
    fine, coarse = smooth(fine, width, height, area), smooth(coarse, width, height, area)
    noise_fine, noise_coarse = percentile(fine, 0.08), percentile(coarse, 0.08)
    fine, coarse = [max(0.0, f - 1.25 * noise_fine) for f in fine], [max(0.0, c - 1.1 * noise_coarse) for c in coarse]
    strong = percentile(fine, 0.97) or 1.0
    rich = percentile(coarse, 0.97) or 1.0
    # A blurred shape has far less fine detail than a sharp one of the same photo. Plain areas say nothing.
    shapes = sorted(f / (c + 1e-6) for f, c in zip(fine, coarse) if c > rich * 0.03) or [1.0]
    unlike = shapes[int(len(shapes) * 0.15)] / (shapes[int(len(shapes) * 0.8)] + 1e-6)
    cells = focus_map(fine, coarse, width, height, 0.8)
    near = smooth([float(c) for c in cells], width, height, 2)
    return [n * (0.55 + 0.45 * min(1.0, f / (strong * 0.3))) for n, f in zip(near, fine)], min(1.0, max(0.0, 0.26 - unlike) / 0.16)


ALL = 0.0, 0.0, 1.0, 1.0


def resample(values, width, height, columns, rows, part=ALL):
    """The same grid, or a part of it (left, top, right, bottom, from 0 to 1), with another number of cells."""
    breathe()
    left, top, across, down = part[0] * width, part[1] * height, (part[2] - part[0]) * width, (part[3] - part[1]) * height
    xs = [min(width - 1, int(left + (x + 0.5) * across / columns)) for x in range(columns)]
    ys = [min(height - 1, int(top + (y + 0.5) * down / rows)) * width for y in range(rows)]
    return [values[y + x] for y in ys for x in xs]


def local_means(colors, weights, width, height, radii):
    """Average color around each cell, counting only some cells, from the nearest ones that can tell."""
    result = None
    for r in radii:
        total = smooth(weights, width, height, r)
        means = [smooth([c * w for c, w in zip(channel, weights)], width, height, r) for channel in colors]
        if result is None:
            result = [[0.0] * (width * height) for _c in colors]
            sure = [0.0] * (width * height)
        breathe()
        for i, t in enumerate(total):
            if sure[i] < 1.0 and t > 1e-4:
                share = min(1.0 - sure[i], min(1.0, t / 0.04))
                for channel, mean in zip(result, means):
                    channel[i] += share * mean[i] / t
                sure[i] += share
    for channel in result:
        breathe()
        for i, s in enumerate(sure):
            if s:
                channel[i] /= s
    return result, sure


class Matte:
    """Turns a rough mask into an exact one, by color.

    Detail is measured over an area, so the rough mask always reaches past the edge of things. Near its
    border, each pixel is compared with the colors of both sides: that also works for hair.
    """

    def __init__(self, colors, cells, width, height, exact=False):
        """exact: the mask is already on the border of things, not past it."""
        self.width, self.height = width, height
        rough = [float(c) for c in cells]
        side = max(width, height)
        inner, outer = max(3, round(side / 24)), max(2, round(side / 130))
        if exact:
            inner, outer = max(2, round(side / 75)), max(3, round(side / 45))
        self.inside = [v > 0.999 for v in box(rough, width, height, inner)]
        self.outside = [v < 0.001 for v in box(rough, width, height, outer)]
        radii = [max(2, round(max(width, height) * k)) for k in (0.012, 0.04, 0.15)]
        behind = [float(v) for v in self.outside]
        both = colors + [[c * c for c in channel] for channel in colors]       # the squares tell how much a side varies
        means, sure_back = local_means(both, behind, width, height, radii)
        self.back, squares = means[:3], means[3:]
        spread_back = [sum(max(0.0, sq[i] - b[i] * b[i]) for sq, b in zip(squares, self.back)) for i in range(width * height)]
        breathe()
        # What does not look like the background is the subject, also in thin things such as a pole.
        subject = [1.0 if inside or not out and sum((c[i] - b[i]) ** 2 for c, b in zip(colors, self.back)) > 0.012 + 5 * spread_back[i] else 0.0
                   for i, (inside, out) in enumerate(zip(self.inside, self.outside))]
        means, sure_front = local_means(both, subject, width, height, radii[:2])
        self.front, squares = means[:3], means[3:]
        spread_front = [sum(max(0.0, sq[i] - f[i] * f[i]) for sq, f in zip(squares, self.front)) for i in range(width * height)]
        # Color decides only as far as both sides are farther from each other than within themselves.
        self.known = []
        for i, (a, b) in enumerate(zip(sure_back, sure_front)):
            if not i & 4095:
                breathe()
            apart = sum((f[i] - k[i]) ** 2 for f, k in zip(self.front, self.back))
            self.known.append(min(a, b) * min(1.0, max(0.0, apart / (0.012 + 1.2 * spread_back[i] + 0.5 * spread_front[i]) - 0.3) / 1.2))
        self.loose = [0.03 + 4 * v for v in spread_back]
        if exact:                                  # beyond the mask, color counts less and less
            close = smooth(rough, width, height, max(1, outer // 2))
            self.known = [k if inside > 0.5 else k * min(1.0, inside / 0.22) for k, inside in zip(self.known, close)]
        # Where both sides have the same color, only the detail can decide: its border, without the excess.
        self.plan = smooth(rough, width, height, 1) if exact else smooth([1.0 if v > 0.999 else 0.0 for v in box(rough, width, height, max(1, inner // 2))], width, height, max(1, inner // 4))

    def alpha(self, pixels, columns, rows, part=ALL):
        """How much of each pixel belongs to the subject (0-255). pixels: bytes, three per pixel, of the photo or of a part."""
        width, height = self.width, self.height
        first, across, start, down = part[0] * width, (part[2] - part[0]) * width, part[1] * height, (part[3] - part[1]) * height
        result = bytearray(columns * rows)
        near = [min(width - 1, int(first + x * across / columns + 1e-9)) for x in range(columns)]
        spots = []
        for x in range(columns):
            p = min(max(0.0, first + (x + 0.5) * across / columns - 0.5), width - 1.0)
            left = min(int(p), max(0, width - 2))
            spots.append((left, p - left))
        planes = self.back + self.front + [self.known, self.plan, self.loose]
        for y in range(rows):
            breathe()
            base = min(height - 1, int(start + y * down / rows + 1e-9)) * width
            states = [255 if self.inside[base + n] else 0 if self.outside[base + n] else None for n in near]
            line = y * columns
            if None not in states:
                result[line:line + columns] = bytes(states)
                continue
            p = min(max(0.0, start + (y + 0.5) * down / rows - 0.5), height - 1.0)
            top = min(int(p), max(0, height - 2))
            v, a = p - top, top * width
            b = a + width
            mixed = [[m + (n - m) * v for m, n in zip(plane[a:a + width], plane[b:b + width])] for plane in planes]
            for x, state in enumerate(states):
                if state is not None:
                    result[line + x] = state
                    continue
                i, u = spots[x]
                b0, b1, b2, f0, f1, f2, known, plan, loose = [m[i] + (m[i + 1] - m[i]) * u for m in mixed]
                at = (line + x) * 3
                f0, f1, f2 = f0 - b0, f1 - b1, f2 - b2
                apart = f0 * f0 + f1 * f1 + f2 * f2
                r, g, k = pixels[at] / 255 - b0, pixels[at + 1] / 255 - b1, pixels[at + 2] / 255 - b2
                off = r * r + g * g + k * k
                along = (r * f0 + g * f1 + k * f2) / (apart + 1e-6)
                # On the line between both colors, how far along; off the line, a color that the background lacks.
                away = off - along * along * apart
                value = max(along, min(1.0, away / loose)) if along < 1 else 1.0
                value = min(1.0, max(0.0, (value - 0.12) / 0.55))
                trust = known
                value = value * trust + plan * (1.0 - trust)
                result[line + x] = round(255 * value)
        return bytes(result)
