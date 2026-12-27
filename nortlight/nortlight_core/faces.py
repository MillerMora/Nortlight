# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the faces of a photo, their eyes, brows and lips, and the parts of each person, with small neural networks. No GIMP imports.

They are the ones that Google made for MediaPipe (Apache-2.0): one finds the faces, another one puts 468 points on each, a third
one draws the outline of the eyes, and the last one tells hair, skin and clothes. See networks.py.
All the places are given in lengths of the long side of the photo, so that a circle is a circle.
"""
import math
from array import array

from .networks import floats, network
from .pauses import breathe
from .subject import spread

FIND, POINTS, EYES, PARTS = 128, 192, 64, 256        # the size of the picture that each network looks at
KINDS = ("other", "hair", "body", "face", "clothes", "things")
MOST = 12                                    # faces of one photo
BYTES = [v / 255.0 for v in range(256)]

LIPS = 61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185
INSIDE = 78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308, 415, 310, 311, 312, 13, 82, 81, 80, 191
BROWS = (46, 53, 52, 65, 55, 107, 66, 105, 63, 70), (276, 283, 282, 295, 285, 336, 296, 334, 293, 300)
CORNERS = (33, 133), (263, 362)              # of each eye: the outer one, and the one at the nose
OVAL = (10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136, 172, 58, 132, 93,
        234, 127, 162, 21, 54, 103, 67, 109)
AROUND = 0, 1, 2, 3, 4, 5, 6, 7, 8, 15, 14, 13, 12, 11, 10, 9       # the outline of the eye, in order, among the points of its network
PLACES = [((x + 0.5) / cells, (y + 0.5) / cells) for cells, each in ((16, 2), (8, 6)) for y in range(cells) for x in range(cells) for _n in range(each)]


class Picture:
    """A photo in several sizes, to look at a piece of it, from near or from far, turned or not."""

    def __init__(self, sizes):
        """sizes: [(three bytes per pixel, width, height)...], from large to small."""
        self.sizes = sizes
        _pixels, width, height = sizes[0]
        self.long = max(width, height)
        self.width, self.height = width / self.long, height / self.long

    def piece(self, x, y, size, turn, cells, mirror=False):
        """A square around a place, as red, green and blue from 0 to 1. What is outside of the photo is black."""
        wanted = cells / size                # the size where one pixel is about one cell
        pixels, width, height = min(self.sizes, key=lambda one: abs(math.log(max(one[1:]) / wanted)) + (0.5 if max(one[1:]) < 0.8 * wanted else 0))
        long, breath = max(width, height), breathe
        step = size * long / cells
        c, s = math.cos(turn) * step, math.sin(turn) * step
        middle = (cells - 1) / 2
        ax, ay = (-c, -s) if mirror else (c, s)
        result, empty = array("f"), (0.0, 0.0, 0.0)
        add = result.extend
        for row in range(cells):
            breath()
            d = row - middle
            px, py = x * long - 0.5 - s * d - ax * middle, y * long - 0.5 + c * d - ay * middle
            for _column in range(cells):
                left, top = math.floor(px), math.floor(py)
                if -1 <= left < width and -1 <= top < height:
                    u, v = px - left, py - top
                    if 0 <= left < width - 1 and 0 <= top < height - 1:
                        i = 3 * (top * width + left)
                        j = i + 3 * width
                        a, b, e, f = (1 - u) * (1 - v) / 255, u * (1 - v) / 255, (1 - u) * v / 255, u * v / 255
                        add((pixels[i] * a + pixels[i + 3] * b + pixels[j] * e + pixels[j + 3] * f,
                             pixels[i + 1] * a + pixels[i + 4] * b + pixels[j + 1] * e + pixels[j + 4] * f,
                             pixels[i + 2] * a + pixels[i + 5] * b + pixels[j + 2] * e + pixels[j + 5] * f))
                    else:
                        i = 3 * (min(height - 1, max(0, top)) * width + min(width - 1, max(0, left)))
                        add((BYTES[pixels[i]], BYTES[pixels[i + 1]], BYTES[pixels[i + 2]]))
                else:
                    add(empty)
                px += ax
                py += ay
        return result

    def tiles(self, level):
        """Squares of the photo as the network that finds faces needs them: the whole photo, or pieces of it that overlap."""
        pixels, width, height = next(one for one in self.sizes if max(one[1:]) == FIND * level)

        def starts(length):
            if length <= FIND:
                return [(length - FIND) // 2]
            count = math.ceil((length - FIND) / (FIND / 2)) + 1
            return [round(n * (length - FIND) / (count - 1)) for n in range(count)]
        for top in starts(height):
            for left in starts(width):
                breathe()
                data = bytearray(3 * FIND * FIND)
                first, last = max(0, left), min(width, left + FIND)
                for row in range(max(0, top), min(height, top + FIND)):
                    at = 3 * ((row - top) * FIND + first - left)
                    data[at:at + 3 * (last - first)] = pixels[3 * (row * width + first):3 * (row * width + last)]
                yield array("f", [BYTES[v] for v in data]), left / (FIND * level), top / (FIND * level), 1 / level


class Face:
    """The points of a face: self.points, and the outline of each eye and its iris."""

    def __init__(self, picture, folder, x, y, size, turn):
        self.sure = 0.0
        for again in range(3):               # the first look says where to look from closer
            answer, sure = network(folder, "face", 1).run({"photo": ((1, POINTS, POINTS, 3), picture.piece(x, y, size, turn, POINTS))},
                                                          {"points": 1404, "sure": 1})
            self.sure = floats(sure)[0]
            if self.sure < 0.5:
                return
            self.points = placed(floats(answer), x, y, size, turn, POINTS)
            turn = angle(self.points[33], self.points[263])
            c, s = math.cos(turn), math.sin(turn)
            across, down = [p[0] * c + p[1] * s for p in self.points], [p[1] * c - p[0] * s for p in self.points]
            u, v = (min(across) + max(across)) / 2, (min(down) + max(down)) / 2
            x, y, size = u * c - v * s, u * s + v * c, 1.5 * max(max(across) - min(across), max(down) - min(down))
        self.turn, self.x, self.y = turn, x, y
        self.width, self.height = max(across) - min(across), max(down) - min(down)
        self.eyes = [self.eye(picture, folder, side) for side in (0, 1)]

    def eye(self, picture, folder, side):
        """(outline, middle of the iris, its radius)"""
        (x0, y0), (x1, y1) = (self.points[i] for i in CORNERS[side])
        x, y, size = (x0 + x1) / 2, (y0 + y1) / 2, 2.3 * math.hypot(x1 - x0, y1 - y0)
        given = picture.piece(x, y, size, self.turn, EYES, bool(side))           # the network knows only one of the two eyes
        outline, iris = network(folder, "face", 2).run({"photo": ((1, EYES, EYES, 3), given)}, {"eye": 213, "iris": 15})
        outline, iris = (placed(floats(v), x, y, size, self.turn, EYES, bool(side)) for v in (outline, iris))
        return [outline[i] for i in AROUND], iris[0], sum(math.dist(iris[0], p) for p in iris[1:]) / 4

    def own(self, x, y):
        """A place as the face sees it: to its side and down, from its middle, in lengths of its width."""
        c, s = math.cos(self.turn), math.sin(self.turn)
        x, y = x - self.x, y - self.y
        return (x * c + y * s) / self.width, (y * c - x * s) / self.width


def angle(a, b):
    return math.atan2(b[1] - a[1], b[0] - a[0])


def placed(values, x, y, size, turn, cells, mirror=False):
    """The points that a network found in a square, in the photo."""
    c, s, result = math.cos(turn) * size, math.sin(turn) * size, []
    for i in range(0, len(values), 3):
        u, v = values[i] / cells - 0.5, values[i + 1] / cells - 0.5
        if mirror:
            u = -u
        result.append((x + u * c - v * s, y + u * s + v * c))
    return result


def find(folder, picture):
    """The faces of a photo, the largest first."""
    seen = []
    for level in (1, 2, 4):
        for data, left, top, size in picture.tiles(level):
            places, sure = network(folder, "face").run({"photo": ((1, FIND, FIND, 3), data)}, {"places": 896 * 16, "sure": 896})
            sure = floats(sure)
            chosen = [i for i, v in enumerate(sure) if v > 0.6]
            if chosen:
                places = floats(places)
            for i in chosen:
                one, (px, py) = places[16 * i:16 * i + 16], PLACES[i]
                spot = [((one[n] / FIND + px) * size + left, (one[n + 1] / FIND + py) * size + top) for n in (0, 4, 6)]
                seen.append((sure[i], *spot[0], max(one[2], one[3]) / FIND * size, angle(spot[1], spot[2])))
    seen.sort(reverse=True)
    result = []
    for _sure, x, y, size, turn in seen:
        if len(result) >= MOST:
            break
        if any(math.hypot(x - one.x, y - one.y) < 0.5 * max(size, one.width) for one in result):
            continue
        face = Face(picture, folder, x, y, 1.5 * size, turn)
        if face.sure >= 0.5 and not any(math.hypot(face.x - one.x, face.y - one.y) < 0.4 * max(face.width, one.width) for one in result):
            result.append(face)
    result.sort(key=lambda one: -one.width * one.height)
    return result


# The parts of a person

def look(folder, picture, box, columns, rows):
    """How much each cell of a box (left, top, size) belongs to each kind of thing: one list for each kind."""
    left, top, size = box
    data = picture.piece(left + size / 2, top + size / 2, size, 0.0, PARTS)
    answer = floats(network(folder, "parts").run({"photo": ((1, PARTS, PARTS, 3), data)}, {"parts": PARTS * PARTS * len(KINDS)})[0])
    return [answer[n::len(KINDS)] for n in range(len(KINDS))]


def parts(folder, picture, faces, width, height):
    """The share of each kind in each cell of a grid: a list for each one of KINDS.

    First the whole photo. Then each person from closer, if it is small, and each head, where the hair is."""
    side = max(width, height)
    result = [array("f", bytes(4 * width * height)) for _kind in KINDS]

    def put(box, strength):
        left, top, size = box
        found = look(folder, picture, box, width, height)
        x0, y0, cells = round(left * side), round(top * side), max(1, round(size * side))
        first, last, high, low = max(0, x0), min(width, x0 + cells), max(0, y0), min(height, y0 + cells)
        if first >= last or high >= low:
            return
        breathe()
        shares = [strength(x, y, result[0][y * width + x]) for y in range(high, low) for x in range(first, last)]
        for old, new in zip(result, found):
            breathe()
            new = spread(new.tolist(), PARTS, PARTS, cells, cells)
            n = 0
            for y in range(high, low):
                line, from_new = y * width, (y - y0) * cells - x0
                row = old[line + first:line + last]
                part = new[from_new + first:from_new + last]
                old[line + first:line + last] = array("f", [a + k * (b - a) for a, b, k in zip(row, part, shares[n:n + last - first])])
                n += last - first
    put(((picture.width - 1) / 2, (picture.height - 1) / 2, 1.0), lambda _x, _y, _other: 1.0)
    for x0, y0, x1, y1 in bodies(result[0], width, height):
        size = 1.25 * max(x1 - x0, y1 - y0)
        if size < 0.75 * side:
            x, y = (x0 + x1) / 2, (y0 + y1) / 2

            def inside(cx, cy, _other):
                away = max(abs(cx - x), abs(cy - y)) / (size / 2)
                return min(1.0, max(0.0, (1.0 - away) * 8))
            put(((x - size / 2) / side, (y - size / 2) / side, size / side), inside)
    for face in faces[:6]:
        wide = max(face.width, face.height)
        if wide > 0.6:
            continue
        c, s = math.cos(face.turn), math.sin(face.turn)
        x, y = face.x + 0.1 * wide * s, face.y - 0.1 * wide * c                  # a bit up, for the hair

        def near(cx, cy, other):
            away = math.hypot(cx / side - x, cy / side - y) / wide
            share = min(1.0, max(0.0, (1.35 - away) * 2.5))
            # From here the one beside counts as background: what the wider look took for a person stays.
            return share if away < 0.75 or other > 0.5 else share * max(0.0, 1.0 - 2.5 * (away - 0.75))
        put((x - 1.5 * wide, y - 1.5 * wide, 3.0 * wide), near)
    return result


def bodies(other, width, height):
    """The boxes of the people that were found, the largest first: (left, top, right, bottom), in cells."""
    from .focus import components
    groups = sorted(components([v < 0.5 for v in other], width, height), key=len, reverse=True)
    result = []
    for group in groups[:3]:
        if len(group) > 0.001 * width * height:
            xs = [i % width for i in group]
            result.append((min(xs), min(group) // width, max(xs) + 1, max(group) // width + 1))
    return result


def rounded(points, times=4):
    """The same closed line, without corners."""
    result, count = [], len(points)
    for i in range(count):
        p, q, r, s = (points[(i + n) % count] for n in (-1, 0, 1, 2))
        for n in range(times):
            t = n / times
            result.append(tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3) for a, b, c, d in zip(p, q, r, s)))
    return result


def filled(points, columns, rows):
    """A closed line, filled, with soft borders: from 0 to 1 for each cell. points: in cells."""
    result, count, fine = [0.0] * (columns * rows), len(points), 4
    for line in range(rows * fine):
        y, crossings = (line + 0.5) / fine, []
        for i in range(count):
            (x0, y0), (x1, y1) = points[i], points[(i + 1) % count]
            if (y0 <= y) != (y1 <= y):
                crossings.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
        crossings.sort()
        base = line // fine * columns
        for a, b in zip(crossings[::2], crossings[1::2]):
            a, b = max(0.0, a), min(float(columns), b)
            for x in range(int(a), min(columns, math.ceil(b))):
                result[base + x] += max(0.0, min(b, x + 1.0) - max(a, x)) / fine
    return result


class Shape:
    """Something small of a face, such as its lips, in a grid of its own: self.values, from 0 to 1."""
    CELLS = 160

    def __init__(self, outline, margin=0.12):
        xs, ys = [p[0] for p in outline], [p[1] for p in outline]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) * (1 + 2 * margin) or 1e-6
        self.k = self.CELLS / size           # cells in one length of the photo
        self.left, self.top = min(xs) - margin * size, min(ys) - margin * size
        self.columns, self.rows = (max(4, math.ceil((max(v) - low + margin * size) * self.k)) for v, low in ((xs, self.left), (ys, self.top)))
        self.values = self.fill(outline)

    def fill(self, outline):
        return filled([((x - self.left) * self.k, (y - self.top) * self.k) for x, y in rounded(outline)], self.columns, self.rows)

    def times(self, others):
        self.values = [a * b for a, b in zip(self.values, others)]
        return self

    def soften(self, radius):
        from .focus import box
        if radius >= 0.5:
            r = round(radius)
            self.values = box(box(self.values, self.columns, self.rows, r), self.columns, self.rows, r)
        return self

    def colors(self, picture):
        """The photo in each cell, as red, green and blue one after another."""
        cells = max(self.columns, self.rows)
        data = picture.piece(self.left + cells / 2 / self.k, self.top + cells / 2 / self.k, cells / self.k, 0.0, cells)
        if self.columns == cells:
            return data[:3 * self.columns * self.rows]
        result = array("f")
        for row in range(self.rows):
            result.extend(data[3 * row * cells:3 * (row * cells + self.columns)])
        return result

    def lay(self, target, columns, rows, part, long, sign=1):
        """Adds it to a mask of bytes that covers a part of the photo (left, top, right, bottom, from 0 to 1), or takes it away.

        long: the width and the height of the photo, in lengths of its long side."""
        left, top, right, bottom = part
        kx, ky = (right - left) * long[0] / columns, (bottom - top) * long[1] / rows
        first, last = (int((v / long[0] - left) / (right - left) * columns) for v in (self.left, self.left + self.columns / self.k))
        high, low = (int((v / long[1] - top) / (bottom - top) * rows) for v in (self.top, self.top + self.rows / self.k))
        first, last, high, low = max(0, first), min(columns, last + 1), max(0, high), min(rows, low + 1)
        if first >= last:
            return
        across = []
        for x in range(first, last):
            p = min(self.columns - 1.001, max(0.0, ((x + 0.5) * kx + left * long[0] - self.left) * self.k - 0.5))
            across.append((int(p), p - int(p)))
        for y in range(high, low):
            breathe()
            p = min(self.rows - 1.001, max(0.0, ((y + 0.5) * ky + top * long[1] - self.top) * self.k - 0.5))
            a, share = int(p) * self.columns, p - int(p)
            row = [u + share * (v - u) for u, v in zip(self.values[a:a + self.columns], self.values[a + self.columns:a + 2 * self.columns])]
            line = y * columns
            for n, (i, u) in enumerate(across, line + first):
                v = row[i] + u * (row[i + 1] - row[i])
                if v > 0.002:
                    old = target[n]
                    target[n] = int(old + (255 - old) * v + 0.5) if sign > 0 else int(old * (1 - v) + 0.5)


SMALL = "brows", "eyes", "iris", "lips", "teeth"


def shapes(picture, face, name):
    """The outlines of one of the small parts, as [Shape...]."""
    if name == "eyes":
        return [Shape(outline).soften(1) for outline, _middle, _radius in face.eyes]
    if name == "iris":
        result = []
        for outline, (x, y), radius in face.eyes:
            circle = [(x + radius * math.cos(n * math.pi / 8), y + radius * math.sin(n * math.pi / 8)) for n in range(16)]
            one = Shape(circle)
            result.append(one.times(one.fill(outline)).soften(1))
        return result
    if name == "lips":
        one = Shape([face.points[i] for i in LIPS])
        inside = one.fill([face.points[i] for i in INSIDE]) if is_open(face) else [0.0] * len(one.values)
        return [one.times([1.0 - v for v in inside]).soften(1)]
    if name == "teeth":
        if not is_open(face):
            return []
        one = Shape([face.points[i] for i in INSIDE])
        data = one.colors(picture)
        light = [0.3 * r + 0.59 * g + 0.11 * b for r, g, b in zip(data[0::3], data[1::3], data[2::3])]
        inside = sorted(v for v, w in zip(light, one.values) if w > 0.5)
        if not inside:
            return []
        white = inside[int(0.9 * (len(inside) - 1))]
        marks = []
        for r, g, b, v in zip(data[0::3], data[1::3], data[2::3], light):       # light, and not red as the tongue or the gums
            red = (r - max(g, 0.8 * b)) / (r + 1e-3)
            marks.append(min(1.0, max(0.0, (v / (white + 1e-6) - 0.45) * 5)) * min(1.0, max(0.0, (0.32 - red) * 7)))
        return [one.times(marks).soften(2)]
    result = []
    for side, ids in enumerate(BROWS):       # the points go a bit above the hair, and the hair is what is darker than the skin
        outline = [face.points[i] for i in ids]
        eye = face.eyes[side][0]
        middle, center = sum(p[1] for p in outline) / len(outline), sum(p[0] for p in outline) / len(outline)
        ex, ey = sum(p[0] for p in eye) / len(eye), sum(p[1] for p in eye) / len(eye)
        lower = [(x + 0.18 * (ex - center), y + 0.18 * (ey - middle)) for x, y in outline[:5]]
        one = Shape(lower + outline[5:], 0.25)
        data = one.colors(picture)
        light = [0.3 * r + 0.59 * g + 0.11 * b for r, g, b in zip(data[0::3], data[1::3], data[2::3])]
        area = [v > 0.5 for v in one.values]
        values = sorted(v for v, w in zip(light, area) if w)
        dark, skin = values[int(0.12 * (len(values) - 1))], values[int(0.92 * (len(values) - 1))]
        if skin - dark > 0.06:
            one.times([min(1.0, max(0.0, ((skin - v) / (skin - dark) - 0.22) * 2.2)) for v in light])
        result.append(one.soften(2))
    return result


def is_open(face):
    """Whether something is seen between the lips."""
    points = face.points
    return math.dist(points[13], points[14]) > 0.035 * math.dist(points[61], points[291])
