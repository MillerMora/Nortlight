# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the main subject of a photo, or the object inside a box, with small neural networks. No GIMP imports.

For the subject, U2-Net in its small version (Qin et al., 2020; Apache-2.0). For the object, EfficientSAM in its tiny
version (Xiong et al., 2023; Apache-2.0). See networks.py.
"""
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
    """How much each point belongs to the subject (0-1). pixels: 320 x 320, three bytes per pixel."""
    return floats(network(folder, "subject").run({"input.1": ((1, 3, SIDE, SIDE), prepare(pixels))}, {"1959": SIDE * SIDE})[0]).tolist()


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


def object_at(folder, seen, marks, width, height):
    """The object that some marks point at: (how sure the network is, a number per cell, above 0 inside).

    marks: [(x, y, kind)], from 0 to 1. kind: 1 this is part of it, 0 this is not, 2 and 3 the corners of a box around it.
    """
    points = array("f", [v for x, y, _kind in marks for v in (x * width, y * height)])
    answer = network(folder, "object", 1).run(
        {"image_embeddings": ((1, 256, 64, 64), seen), "batched_point_coords": ((1, 1, len(marks), 2), points),
         "batched_point_labels": ((1, 1, len(marks)), array("f", [kind for _x, _y, kind in marks])), "orig_im_size": ((2,), array("q", [height, width]))},
        {"output_masks": 3 * width * height, "iou_predictions": 3})
    masks, sure = floats(answer[0]), floats(answer[1])
    best = max(range(3), key=lambda i: sure[i])
    return sure[best], masks[best * width * height:(best + 1) * width * height].tolist()


def find_object(folder, seen, area, points, width, height):
    """area: two corners or nothing. points: [(x, y, whether it is part of the object)]. Returns the grid, from 0 to 1."""
    corners = [(min(area[0], area[2]), min(area[1], area[3]), 2), (max(area[0], area[2]), max(area[1], area[3]), 3)] if area else []
    marks = corners + [(x, y, int(keep)) for x, y, keep in points]
    found = object_at(folder, seen, marks, width, height)
    if area and not points:                  # often the middle of the box helps, but not when there is a hole there
        middle = (area[0] + area[2]) / 2, (area[1] + area[3]) / 2, 1
        found = max(found, object_at(folder, seen, corners + [middle], width, height), key=lambda answer: answer[0])
    return fill([min(1.0, max(0.0, 0.5 + v / 4)) for v in found[1]], width, height)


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
