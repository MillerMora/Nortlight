# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""What is in focus in a photo. Pure Python, no GIMP imports.

Noise is everywhere and just as strong in the blurred background, so fine detail alone proves nothing.
Two things tell them apart: noise is even across the photo, so its level can be measured and removed;
and a blurred edge has much less fine detail than coarse detail, while a sharp one has plenty of both.
"""
from itertools import accumulate


def blur_rows(data, width, height, r):
    """Average along each row, with the edges repeated."""
    result, size = [], 2 * r + 1
    for y in range(height):
        row = data[y * width:(y + 1) * width]
        sums = list(accumulate([row[0]] * r + row + [row[-1]] * r, initial=0.0))
        result += [(b - a) / size for a, b in zip(sums, sums[size:])]
    return result


def turn(data, width, height):
    """Swap rows and columns."""
    result = []
    for x in range(width):
        result += data[x::width]
    return result


def box(data, width, height, r):
    r = max(1, min(int(r), width - 1, height - 1))
    across = turn(blur_rows(data, width, height, r), width, height)
    return turn(blur_rows(across, height, width, r), height, width)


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
    limit = strong * (0.42 - 0.38 * sensitivity)
    spread = smooth([min(1.0, d / limit) for d in detail], width, height, max(1, round(side / 50)))
    return clean([v > 0.45 for v in spread], width, height, width * height * 0.004)


def follow_edges(mask, guide, width, height, r, softness=0.0005):
    """Guided filter: move the border of a rough mask to the nearest edges of the picture."""
    mean_g, mean_m = box(guide, width, height, r), box(mask, width, height, r)
    both = box([g * m for g, m in zip(guide, mask)], width, height, r)
    square = box([g * g for g in guide], width, height, r)
    a = [(gm - g * m) / (gg - g * g + softness) for gm, g, m, gg in zip(both, mean_g, mean_m, square)]
    b = [m - k * g for m, k, g in zip(mean_m, a, mean_g)]
    a, b = box(a, width, height, r), box(b, width, height, r)
    return [min(1.0, max(0.0, k * g + c)) for k, g, c in zip(a, guide, b)]
