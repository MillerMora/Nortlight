# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the main subject of a photo, or the object inside a box, with small neural networks. No GIMP imports.

For the subject, U2-Net in its small and its large version (Qin et al., 2020; Apache-2.0; the large one reduced by rembg). For the object, EfficientSAM in its tiny
version (Xiong et al., 2023; Apache-2.0). See networks.py.
"""
import math
from array import array

from .focus import box, components
from .networks import floats, network

SIDE = 320                                   # the size of picture that the network of the subject was trained with


def prepare(pixels):
    """What the network expects of a picture of 320 x 320: three planes, around zero."""
    top = max(1, max(pixels)) / 255.0
    planes = array("f")
    for channel, (middle, spread) in enumerate(((0.485, 0.229), (0.456, 0.224), (0.406, 0.225))):
        table = [(v / 255.0 / top - middle) / spread for v in range(256)]
        planes.extend([table[v] for v in pixels[channel::3]])
    return planes


def find(folder, pixels):
    """How much each point belongs to the subject (0-1), and what the large network alone says. pixels: 320 x 320, three bytes per pixel.

    Two versions of U2-Net look at it. The small one finds the whole subject but loses hair, and in close-ups also the
    body; the large one keeps them, but in groups leaves people half gray. Where the large one is sure there is nothing,
    that stands (it does not take the statues behind someone); elsewhere the higher of the two counts.
    """
    given = {"input.1": ((1, 3, SIDE, SIDE), prepare(pixels))}
    small = floats(network(folder, "subject").run(given, {"1959": SIDE * SIDE})[0]).tolist()
    large = floats(network(folder, "subject", 1).run(given, {"1959": SIDE * SIDE})[0]).tolist()
    low, high = min(large), max(large)
    k = 1.0 / max(1e-6, high - low)
    # Its grays are a body it is unsure of, not background: they are lifted so they are kept.
    large = [(b - low) * k for b in large]
    return [b if b < 0.25 else max(a, min(1.0, b * 1.6)) for a, b in zip(small, large)], large


# What is done with the answer of the network.

def spread(values, columns, rows, width, height):
    """The same grid with another number of cells, without steps."""
    def line(n, cells):
        result = []
        for x in range(n):
            p = min(max(0.0, (x + 0.5) * cells / n - 0.5), cells - 1.0)
            left = min(int(p), max(0, cells - 2))
            result.append((left, min(left + 1, cells - 1), p - left))
        return result
    across, result = line(width, columns), []
    for top, bottom, share in line(height, rows):
        a, b = values[top * columns:(top + 1) * columns], values[bottom * columns:(bottom + 1) * columns]
        mixed = [m + (n - m) * share for m, n in zip(a, b)]
        result += [mixed[i] + (mixed[j] - mixed[i]) * u for i, j, u in across]
    return result


def closer(values, width, height):
    """Where to look again, if the subject is small in the photo: left, top, right, bottom. Or nothing."""
    cells = [i for i, v in enumerate(values) if v > 0.5]
    if not cells:
        return None
    xs, ys = [i % SIDE for i in cells], [i // SIDE for i in cells]
    left, right, top, bottom = min(xs) * width / SIDE, (max(xs) + 1) * width / SIDE, min(ys) * height / SIDE, (max(ys) + 1) * height / SIDE
    more = 0.35 * max(right - left, bottom - top)
    area = max(0, int(left - more)), max(0, int(top - more)), min(width, int(right + more)), min(height, int(bottom + more))
    small = (area[2] - area[0]) * (area[3] - area[1]) <= 0.7 * width * height
    return area if small and min(area[2] - area[0], area[3] - area[1]) >= 16 else None


def tidy(values, width, height):
    """Without the loose pieces that are small next to the subject, and with firmer borders."""
    groups = components([v > 0.35 for v in values], width, height)
    worth = [sum(values[i] for i in group) for group in groups]
    near, best = [0.0] * len(values), max(worth, default=0.0)
    for group, value in zip(groups, worth):
        if value >= 0.08 * best:
            for i in group:
                near[i] = 1.0
    near = box(near, width, height, max(1, round(max(width, height) / 100)))
    return [min(1.0, max(0.0, (v - 0.2) / 0.6)) if n > 0 else 0.0 for v, n in zip(values, near)]


def depths(cells, width, height):
    """How far each cell that is true is from one that is not, or from the edge of the photo."""
    wide = width + 2
    d = [0.0] * wide
    for y in range(height):
        d += [0.0, *(1e9 if c else 0.0 for c in cells[y * width:(y + 1) * width]), 0.0]
    d += [0.0] * wide
    places = [i for i, v in enumerate(d) if v]
    for order, side in ((places, -1), (reversed(places), 1)):
        near, down = side, side * wide
        for i in order:
            d[i] = min(d[i], d[i + near] + 1.0, d[i + down] + 1.0, d[i + down + 1] + 1.414, d[i + down - 1] + 1.414)
    return [v for y in range(height) for v in d[(y + 1) * wide + 1:(y + 1) * wide + 1 + width]]


def inner_points(group, depth, width, count):
    """Some points well inside a group of cells, and far from each other."""
    most = max(depth[i] for i in group)
    cells = [(i % width, i // width, math.sqrt(depth[i])) for i in group if depth[i] >= max(1.0, 0.35 * most)]
    cells = cells[::max(1, len(cells) // 4000)] or [(group[0] % width, group[0] // width, 1.0)]
    points, far = [], [6 * most] * len(cells)
    for _again in range(count):
        best = max(range(len(cells)), key=lambda k: (far[k] if points else 1.0) * cells[k][2])
        if points and not far[best]:
            break
        x, y, _depth = cells[best]
        points.append((x, y))
        far = [min(f, math.hypot(cx - x, cy - y)) for f, (cx, cy, _d) in zip(far, cells)]
    return points


def around(cells, width, height, reach):
    """The cells that are true, and those at this distance from them."""
    return [v > 1e-9 for v in box([float(c) for c in cells], width, height, max(1, round(reach)))]


def holes(cells, width, height):
    """What is not in the selection, but has it all around."""
    result, edge = [False] * len(cells), {0, width - 1}
    for group in components([not c for c in cells], width, height):
        if not any(i % width in edge or i < width or i >= width * (height - 1) for i in group):
            for i in group:
                result[i] = True
    return result


def complete(folder, seen, values, large, width, height):
    """The whole of each thing that was found, and nothing else.

    The first networks look for what catches the eye: they can lose a knee in front of a fence, and keep a statue behind it.
    The one that finds objects does not know who matters, but it knows where each thing ends. So the first ones say who, and
    this one how far. Where it is not sure, or does not agree, what was found stays as it was.
    """
    long, core = max(width, height), [v > 0.9 for v in values]
    groups = sorted(components(core, width, height), key=len, reverse=True)
    if not groups:
        return values
    depth, result = depths(core, width, height), [0.0] * len(values)
    for group in [g for g in groups if len(g) >= 0.08 * len(groups[0])][:5]:
        if group is not groups[0] and sum(large[i] for i in group) < 0.6 * len(group):
            continue                         # the large network did not believe in it: it was only lifted
        mine = [False] * len(values)
        for i in group:
            mine[i] = True
        first = [v if n else 0.0 for v, n in zip(values, around(mine, width, height, 0.02 * long))]
        answers = []
        for count in (3, 5):
            marks = [((x + 0.5) / width, (y + 0.5) / height, 1) for x, y in inner_points(group, depth, width, count)]
            for sure, found in objects_at(folder, seen, marks, width, height):
                kept = sum(found[i] > 0.5 for i in group) / len(group)
                if sure > 0.8 and kept > 0.8 and sum(v > 0.5 for v in found) < 2.2 * len(group):
                    answers.append((sure + 0.5 * kept, found))
        if answers:
            found = max(answers, key=lambda answer: answer[0])[1]
            # Close to it stays what only the first ones see, such as hair. Farther, what is thin: a rope, a stick.
            near = around([v > 0.5 for v in found], width, height, 0.015 * long)
            left = [v > 0.35 and not n for v, n in zip(first, near)]
            thick = depths(left, width, height)
            for piece in components(left, width, height):
                if max(thick[i] for i in piece) <= 0.012 * long:
                    for i in piece:
                        near[i] = True
            # And no loose specks that only the last one sees.
            joined = [max(a, b) if n else 0.0 for a, b, n in zip(found, first, near)]
            for piece in components([v > 0.05 for v in joined], width, height):
                if not any(first[i] > 0.5 for i in piece):
                    for i in piece:
                        joined[i] = 0.0
            # What the subject surrounds, such as the hole of a wheel, was background and goes on being so.
            first = [min(a, b) if h else a for a, b, h in zip(joined, first, holes(around([v > 0.5 for v in first], width, height, 1), width, height))]
        result = [max(a, b) for a, b in zip(result, first)]
    return result


def correct(values, painted, grown, wanted):
    """What the user painted is as they say. What goes on from it too, unless the network was sure of the opposite."""
    goal = float(wanted)
    return [goal if p or g and abs(v - goal) < 0.97 else v for v, p, g in zip(values, painted, grown)]


# Objects

FEATURES = 256 * 64 * 64


def look(folder, pixels, width, height):
    """What the network sees in a photo, to be asked about its objects afterwards."""
    photo = array("f", [v / 255.0 for v in pixels])
    return floats(network(folder, "object").run({"photo": ((1, height, width, 3), photo)}, {"image_embeddings": FEATURES})[0])


def objects_at(folder, seen, marks, width, height):
    """The three objects that some marks can point at, from the surest: (how sure the network is, a grid from 0 to 1).

    marks: [(x, y, kind)], from 0 to 1. kind: 1 this is part of it, 2 and 3 the corners of a box around it.
    """
    size, points = width * height, array("f", [v for x, y, _kind in marks for v in (x * width, y * height)])
    answer = network(folder, "object", 1).run(
        {"image_embeddings": ((1, 256, 64, 64), seen), "batched_point_coords": ((1, 1, len(marks), 2), points),
         "batched_point_labels": ((1, 1, len(marks)), array("f", [kind for _x, _y, kind in marks])), "orig_im_size": ((2,), array("q", [height, width]))},
        {"output_masks": 3 * size, "iou_predictions": 3})
    masks, sure = floats(answer[0]), floats(answer[1])
    return [(sure[i], [min(1.0, max(0.0, 0.5 + v / 4)) for v in masks[i * size:(i + 1) * size]]) for i in sorted(range(3), key=lambda i: -sure[i])]


def surrounds(found, box, width, height):
    """How much an answer looks like what is around the object: (it is that, how much of the edge it takes).

    The background runs along several sides of the box and leaves a hole in it. An object reaches
    a side here and there, unless it is a rectangle, which also fills the box.
    """
    x0, x1 = (min(width - 1, max(0, int(round(v * width)))) for v in (box[0], box[2]))
    y0, y1 = (min(height - 1, max(0, int(round(v * height)))) for v in (box[1], box[3]))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return False, 0.0
    step = max(1, int(0.02 * max(x1 - x0, y1 - y0)))
    across, down = range(x0, x1), range(y0, y1)
    sides = [[found[y * width + min(x1 - 1, x0 + step)] > 0.5 for y in down], [found[y * width + max(x0, x1 - step - 1)] > 0.5 for y in down],
             [found[min(y1 - 1, y0 + step) * width + x] > 0.5 for x in across], [found[max(y0, y1 - step - 1) * width + x] > 0.5 for x in across]]
    if sum(found[y * width + x] > 0.5 for y in down for x in across) >= 0.85 * len(across) * len(down):
        return False, 0.0
    parts = sorted(sum(side) / len(side) for side in sides)
    return parts[2] > 0.45, sum(map(sum, sides)) / sum(map(len, sides))


def in_box(folder, seen, box, width, height):
    """The object inside a box, never what is around it."""
    left, right, top, bottom = min(box[0], box[2]), max(box[0], box[2]), min(box[1], box[3]), max(box[1], box[3])
    objects, others = [], []
    # A loose box can make the network choose the background: then it is asked again with a smaller one.
    for inset in (0.0, 0.06):
        x, y = (right - left) * inset, (bottom - top) * inset
        near = (left + x, top + y, right - x, bottom - y)
        corners = [(near[0], near[1], 2), (near[2], near[3], 3)]
        # Often the middle of the box helps, but not when there is a hole there.
        for more in ([], [((left + right) / 2, (top + bottom) / 2, 1)]):
            for sure, found in objects_at(folder, seen, corners + more, width, height):
                around, edge = surrounds(found, near, width, height)
                (others if around else objects).append((sure - 0.5 * edge, found))
        if objects and max(a[0] for a in objects) >= max((a[0] for a in others), default=-9.0):
            break
    return fill(max(objects or others, key=lambda answer: answer[0])[1], width, height)


def under_click(folder, seen, x, y, now, keep, width, height):
    """What a click points at, in one piece. A click that takes away never takes nearly all: for that there is a button."""
    spot = min(height - 1, int(y * height)) * width + min(width - 1, int(x * width))
    before = sum(v > 0.5 for v in now)
    for sure, found in objects_at(folder, seen, [(x, y, 1)], width, height):
        if not keep:
            found = [min(v, n) for v, n in zip(found, now)]
        if sure < 0.4 or found[spot] <= 0.5:
            continue
        piece = next(group for group in components([v > 0.5 for v in found], width, height) if spot in group)
        if keep or len(piece) < 0.95 * before:
            result = [0.0] * len(found)
            for i in piece:
                result[i] = found[i]
            return fill(result, width, height)
    reach = 0.025 * max(width, height)       # the network sees nothing there: a round spot, as with a brush
    return [1.0 if (i % width - x * width) ** 2 + (i // width - y * height) ** 2 <= reach * reach else 0.0 for i in range(width * height)]


def follow(folder, seen, marks, width, height, now=None):
    """The selection after some marks, one after another: [(whether it stays, a box or a point)].

    What stays only adds and what goes only takes away, so nothing else changes.
    """
    now = now or [0.0] * (width * height)
    for keep, place in marks:
        if not keep and max(now) <= 0.5:
            continue
        found = in_box(folder, seen, place, width, height) if len(place) == 4 else under_click(folder, seen, *place, now, keep, width, height)
        now = [max(n, v) for n, v in zip(now, found)] if keep else [min(n, 1.0 - v) for n, v in zip(now, found)]
    return now


def fill(values, width, height):
    """Without loose specks or small holes."""
    values = list(values)
    size = sum(v > 0.5 for v in values)
    for inside, value in ((True, 0.0), (False, 1.0)):
        for group in components([(v > 0.5) == inside for v in values], width, height):
            if len(group) < 0.02 * size:
                for i in group:
                    values[i] = value
    return values
