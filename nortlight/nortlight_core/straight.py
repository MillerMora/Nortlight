# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding how a photo is turned and leaning, from its straight lines. Pure Python, no GIMP imports.

What is upright in the world has parallel lines. When the camera looks up, those lines meet far above the photo. From the place
where they meet comes how the camera was held, and from that, the photo that it would have taken upright.
"""
import math

from .pauses import breathe

SIDE = 800                                   # pixels of the long side of the photo where the lines are looked for
STRONG = 5.2                                 # how much the gray changes across an edge, at least
TURN = math.radians(22.5)                    # how different the direction of the pixels of an edge can be


def segments(gray, width, height, shortest=0.03):
    """The straight edges of a photo, as [(x0, y0, x1, y1)...], the longest first. gray: a number from 0 to 255 for each pixel."""
    strong, angle, order = STRONG * STRONG * 4, {}, []
    for y in range(height - 1):
        breathe()
        a, b = gray[y * width:(y + 1) * width], gray[(y + 1) * width:(y + 2) * width]
        base = y * width
        for x, (p, q, r, s) in enumerate(zip(a, a[1:], b, b[1:])):
            gx, gy = q + s - p - r, r + s - p - q
            size = gx * gx + gy * gy
            if size > strong:
                angle[base + x] = math.atan2(gy, gx)
                order.append((size, base + x))
    order.sort(reverse=True)
    weight = {i: math.sqrt(size) for size, i in order}
    around = -width - 1, -width, -width + 1, -1, 1, width - 1, width, width + 1
    shortest, found, turn = max(12.0, shortest * max(width, height)), [], 2 * math.pi

    def grow(start, tolerance, free):
        main = angle[start]
        region, sx, sy = [start], math.cos(main), math.sin(main)
        del free[start]
        for i in region:
            for step in around:
                j = i + step
                if j in free:
                    off = abs(free[j] - main)
                    if off < tolerance or turn - off < tolerance:
                        value = free.pop(j)
                        region.append(j)
                        sx += math.cos(value)
                        sy += math.sin(value)
                        main = math.atan2(sy, sx)
        return region
    free = dict(angle)
    for n, (_size, start) in enumerate(order):
        if not n & 63:
            breathe()
        if start not in free:
            continue
        region = grow(start, TURN, free)
        for again in range(2):
            if len(region) < shortest:
                break
            line = fitted(region, weight, width)
            if line[5] > 0.6:
                if line[4] >= shortest:
                    found.append(line[:5])
                break
            if again:
                break
            part = {i: angle[i] for i in region}              # two edges that touch, or a curve: only what is closest to the start
            region = grow(start, TURN / 2, part)
            free.update(part)
    found.sort(key=lambda one: -one[4])
    return [one[:4] for one in found]


def fitted(region, weight, width):
    """The line of some pixels: its two ends, its length, and how full its rectangle is."""
    total = mx = my = 0.0
    points = []
    for i in region:
        y, x = divmod(i, width)
        w = weight[i]
        points.append((x, y, w))
        total += w
        mx += w * x
        my += w * y
    mx, my = mx / total, my / total
    xx = yy = xy = 0.0
    for x, y, w in points:
        x -= mx
        y -= my
        xx += w * x * x
        yy += w * y * y
        xy += w * x * y
    along = 0.5 * math.atan2(2 * xy, xx - yy)
    c, s = math.cos(along), math.sin(along)
    far = [(x - mx) * c + (y - my) * s for x, y, _w in points]
    side = [(y - my) * c - (x - mx) * s for x, y, _w in points]
    low, high = min(far), max(far)
    wide = max(side) - min(side) + 1.0
    mx, my = mx + 1.0, my + 1.0              # each value is between four pixels: at their common corner
    return mx + low * c, my + low * s, mx + high * c, my + high * s, high - low + 1.0, len(region) / ((high - low + 1.0) * wide)


# How the camera was held: down is a direction (x to the right, y down, z to the front), and lens is its distance to the photo in pixels.

LENS = 0.78                                  # of a usual photo (28 mm), over its long side
MOST_ROLL, MOST_PITCH = 20.0, 40.0           # degrees that can come from a photo taken by hand


class Line:
    """One edge, from the middle of the photo and in lengths of the lens."""

    def __init__(self, ends, width, height, lens):
        x0, y0, x1, y1 = ends
        self.x, self.y = ((x0 + x1) / 2 - width / 2) / lens, ((y0 + y1) / 2 - height / 2) / lens
        self.length = math.dist(ends[:2], ends[2:])
        self.dx, self.dy = (x1 - x0) / self.length, (y1 - y0) / self.length
        self.reach = self.length / max(width, height)
        self.place = self.x * lens / max(width, height)          # from side to side, in lengths of the long side
        self.sure = math.radians(0.35) + 0.35 / self.length      # how much its direction can be wrong
        self.ends = ends

    def off(self, to):
        """The angle between the line and the way to a place where parallel lines meet, given as a direction."""
        x, y = to[0] - self.x * to[2], to[1] - self.y * to[2]
        return (self.dx * y - self.dy * x) / (math.hypot(x, y) or 1.0)


def down_of(roll, pitch):
    return math.sin(roll) * math.cos(pitch), math.cos(roll) * math.cos(pitch), math.sin(pitch)


def cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def unit(v):
    size = math.sqrt(sum(c * c for c in v)) or 1.0
    return tuple(c / size for c in v)


def support(lines, to, loose=1.0):
    total = 0.0
    for one in lines:
        off = one.off(to) / (one.sure * loose)
        if -3.0 < off < 3.0:
            total += one.reach * math.exp(-0.5 * off * off)
    return total


def meeting(lines, to, turn=8):
    """Moves the place where some lines meet to where it is closest to all of them."""
    for n in range(turn):
        loose = max(1.0, 2.5 - 0.4 * n)
        side = unit(cross(to, (0.0, 0.0, 1.0) if abs(to[2]) < 0.9 else (1.0, 0.0, 0.0)))
        other = cross(to, side)
        aa = ab = bb = ar = br = 0.0
        step = 1e-4
        for one in lines:
            off = one.off(to)
            scaled = off / (one.sure * loose)
            if not -3.0 < scaled < 3.0:
                continue
            w = one.reach / one.sure ** 2 * math.exp(-0.5 * scaled * scaled)
            a, b = ((one.off(tuple(t + step * d for t, d in zip(to, way))) - off) / step for way in (side, other))
            aa += w * a * a
            ab += w * a * b
            bb += w * b * b
            ar += w * a * off
            br += w * b * off
        keep = 1e-3 * (aa + bb) + 1e-9
        aa, bb = aa + keep, bb + keep
        det = aa * bb - ab * ab
        p, q = -(ar * bb - br * ab) / det, -(br * aa - ar * ab) / det
        to = unit(tuple(t + p * s + q * o for t, s, o in zip(to, side, other)))
    return to


def angles_of(down):
    return math.atan2(down[0], down[1]), math.asin(max(-1.0, min(1.0, down[2])))


def upright(lines):
    """The way down, from what is upright: (direction, lines that agree) or None."""
    near = [one for one in lines if abs(one.dy) > 0.85][:250]
    best = [(0.0, None)]
    chosen = near[:45]
    normals = [cross((one.x, one.y, 1.0), (one.dx, one.dy, 0.0)) for one in chosen]
    roll, pitch = math.radians(MOST_ROLL), math.radians(MOST_PITCH)
    for i, a in enumerate(normals):
        breathe()
        tries = [cross(a, b) for b in normals[:i]] + [(chosen[i].dx, chosen[i].dy, 0.0)]
        for to in tries:
            if abs(to[0]) + abs(to[1]) + abs(to[2]) < 1e-9:
                continue
            to = unit(to)
            if to[1] < 0:
                to = tuple(-c for c in to)
            r, p = angles_of(to)
            if abs(r) < roll and abs(p) < pitch:
                value = support(near, to, 1.5) * math.exp(-0.5 * ((r / math.radians(12)) ** 2 + (p / math.radians(25)) ** 2))
                if value > best[-1][0]:
                    best.append((value, to))
    results = []
    for value, to in best[:0:-1][:4]:
        to = meeting(near, to)
        if to[1] < 0:
            to = tuple(-c for c in to)
        results.append((support(near, to), to))
    if not results:
        return None
    value, to = max(results)
    return to, [one for one in near if abs(one.off(to)) < 2.5 * one.sure], value


def level(lines):
    """How much the photo is turned, from what is level: (angle, lines that agree, how much they are) or None.

    It can be a horizon, in one piece or in several, or many lines at the same angle, as in a wall seen from the front."""
    near = [(math.atan(one.dy / one.dx), one) for one in lines if abs(one.dx) > 0.96][:250]
    best = 0.0, 0.0
    for angle, _one in near[:60]:
        breathe()
        for _again in range(3):
            total = share = turned = 0.0
            for own, other in near:
                off = (own - angle) / other.sure
                if -3.0 < off < 3.0:
                    w = other.reach * math.exp(-0.5 * off * off)
                    total += w
                    share += w / other.sure
                    turned += w / other.sure * own
            angle = turned / share
        best = max(best, (total, angle))
    if not best[0]:
        return None
    return best[1], [one for own, one in near if abs(own - best[1]) < 2.5 * one.sure], best[0]


def is_sure(found, lines):
    """Whether what upright() found is something built, and not a tree, an animal or a coincidence."""
    if not found:
        return False
    down, agree, value = found
    roll, pitch = (abs(math.degrees(a)) for a in angles_of(down))
    share = value / (sum(one.reach for one in lines if abs(one.dy) > 0.85) or 1.0)
    wanted = 0.47 - 0.05 * min(1.0, max(0.0, value - 1.0)) + 0.008 * max(0.0, pitch - 12) + 0.01 * max(0.0, roll - 6)
    places = [one.place for one in agree]
    return (share >= wanted and (value >= 0.4 and len(agree) >= 8 or value >= 0.25 and len(agree) >= 6 and share >= 0.65)
            and max(places) - min(places) >= 0.15)


def in_a_row(agree):
    """How much of the photo is crossed by the pieces of a single line."""
    best = 0.0
    for one in agree[:40]:
        best = max(best, sum(other.reach for other in agree
                             if abs((other.x - one.x) * one.dy - (other.y - one.y) * one.dx) < 0.008 + 0.01 * abs(other.x - one.x)))
    return best


def is_level_sure(found, lines):
    """The same for level(): a horizon crosses a good part of the photo, and little else goes in another direction."""
    if not found:
        return False
    angle, agree, value = found
    share = value / (sum(one.reach for one in lines if abs(one.dx) > 0.96) or 1.0)
    turned = abs(math.degrees(angle))
    return value >= 0.5 and share >= 0.45 and turned < 12 and in_a_row(agree) >= (0.35 if turned < 3 else 0.6)


LENSES = (0.62, 0.78, 1.0, 1.3, 1.7, 2.3)


def sideways(ends, width, height, down, usual=LENS, known=False):
    """How much the main wall is turned, seen from above: (how many lines say so, the angle, the lens, their share, and how clear the wall
    at its side is, compared with it).

    The way down comes from the usual lens. With another one, the lines of the walls would not be at right angles with it: the
    lens is the one where most lines are, unless the photo says which one it was."""
    long, best = max(width, height), (0.0, 0.0, 0.0, usual, 0.0, 0.0)
    for lens in (usual,) if known else LENSES:
        lines = [Line(one, width, height, lens * long) for one in ends[:250]]
        # The same place of the photo, with this lens.
        own = unit((down[0], down[1], down[2] * lens / usual))
        lines = [one for one in lines if abs(one.off(own)) > 3 * one.sure and abs(one.dy) < 0.9]
        right = unit(cross(own, (0.0, 0.0, 1.0)))
        front = cross(right, own)
        values, everything = [], sum(one.reach for one in lines) or 1.0
        for degrees in range(-90, 90):
            breathe()
            a = math.radians(degrees)
            values.append(support(lines, tuple(math.cos(a) * r + math.sin(a) * f for r, f in zip(right, front)), 2.0))
        base = sorted(values)[len(values) // 2]                  # the lines at the height of the horizon go with any angle
        values = [max(0.0, value - base) for value in values]
        for n, value in enumerate(values):
            other = values[(n + 90) % 180]
            turned = n - 90
            if abs(turned) <= 57 and value >= other * (1.0 if abs(turned) <= 45 else 2.0):
                total = (value + 0.5 * other) * math.exp(-0.5 * (math.log(lens / usual) / 0.8) ** 2)
                # Between two walls, the one that is more in front.
                best = max(best, (total * math.exp(-0.5 * (turned / 90) ** 2), value, turned, lens, value / everything, other / (value or 1.0)))
    return best[1:]


# From how the camera was held to the photo that it would have taken upright. The matrices are 9 numbers, for pixels.

def times(a, b):
    return [sum(a[3 * r + k] * b[3 * k + c] for k in range(3)) for r in range(3) for c in range(3)]


def inverse(m):
    a, b, c, d, e, f, g, h, i = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    return [v / det for v in (e * i - f * h, c * h - b * i, b * f - c * e, f * g - d * i, a * i - c * g, c * d - a * f,
                              d * h - e * g, b * g - a * h, a * e - b * d)]


def goes_to(m, x, y):
    w = m[6] * x + m[7] * y + m[8]
    return (m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w


def held(roll, pitch, yaw):
    """The turn that undoes how the camera was held, all in radians."""
    a, b, c, s, u, v = math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw)
    first = [a, -b, 0.0, b, a, 0.0, 0.0, 0.0, 1.0]
    second = [1.0, 0.0, 0.0, 0.0, c, s, 0.0, -s, c]
    third = [u, 0.0, v, 0.0, 1.0, 0.0, -v, 0.0, u]
    return times(third, times(second, first))


def frame_in(corners, middle, width, height):
    """The largest frame with the shape of the photo inside of a quadrilateral: (left, top, scale).

    What was in the middle of the photo stays about there. Otherwise it would go to the far end of a wall, which is made larger."""
    turned = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1]))
    if turned < 0:
        corners = corners[::-1]
    sides = []                               # a * x + b * y >= c inside
    for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1]):
        a, b = y0 - y1, x1 - x0
        size = math.hypot(a, b) or 1.0
        sides.append((a / size, b / size, (a * x0 + b * y0) / size))

    def place(scale):
        """Where the left top corner can be, if the frame has this scale."""
        x0, x1 = (middle[0] - part * width * scale for part in (0.7, 0.3))
        y0, y1 = (middle[1] - part * height * scale for part in (0.7, 0.3))
        area = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for a, b, c in sides:                # one pixel inside, where the border is not mixed with what is empty
            least = c + scale - min(0.0, a * width * scale) - min(0.0, b * height * scale)
            kept = []
            for (x0, y0), (x1, y1) in zip(area, area[1:] + area[:1]):
                p, q = a * x0 + b * y0 - least, a * x1 + b * y1 - least
                if p >= 0:
                    kept.append((x0, y0))
                if (p < 0) != (q < 0):
                    t = p / (p - q)
                    kept.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))
            area = kept
            if not area:
                return None
        return sum(x for x, _y in area) / len(area), sum(y for _x, y in area) / len(area)
    low, high, best = 0.0, 4.0, None
    for _again in range(40):
        scale = (low + high) / 2
        found = place(scale)
        if found:
            low, best = scale, (*found, scale)
        else:
            high = scale
    return best


def limited(width, height, roll, pitch, yaw, lens):
    """Smaller angles, if with these ones a part of the photo would be stretched too much. In degrees."""
    x, y = width / 2 / (lens * max(width, height)), height / 2 / (lens * max(width, height))
    for _again in range(60):
        m = held(*(math.radians(v) for v in (roll, pitch, yaw)))
        far = [m[6] * a + m[7] * b + m[8] for a in (-x, x) for b in (-y, y)]
        if min(far) > 0.15 and max(far) / min(far) < 8:
            break
        pitch, yaw = 0.95 * pitch, 0.95 * yaw
    return roll, pitch, yaw


def correction(width, height, roll, pitch, yaw, lens=LENS, fill=True):
    """The matrix that takes the photo to the corrected one, with angles in degrees. fill: no empty corners."""
    f = lens * max(width, height)
    out, back = [f, 0.0, width / 2, 0.0, f, height / 2, 0.0, 0.0, 1.0], [1 / f, 0.0, -width / 2 / f, 0.0, 1 / f, -height / 2 / f, 0.0, 0.0, 1.0]
    m = times(out, times(held(*(math.radians(v) for v in (roll, pitch, yaw))), back))
    if fill:
        left, top, scale = frame_in([goes_to(m, *p) for p in ((0, 0), (width, 0), (width, height), (0, height))], goes_to(m, width / 2, height / 2), width, height)
        k = 1 / scale
        return times([k, 0.0, -left * k, 0.0, k, -top * k, 0.0, 0.0, 1.0], m)
    # What is in the middle stays there, with its size.
    x, y = goes_to(m, width / 2, height / 2)
    (ax, ay), (bx, by) = (goes_to(m, width / 2 + 1, height / 2), goes_to(m, width / 2, height / 2 + 1))
    k = 1 / math.sqrt(abs((ax - x) * (by - y) - (ay - y) * (bx - x)))
    return times([k, 0.0, width / 2 - x * k, 0.0, k, height / 2 - y * k, 0.0, 0.0, 1.0], m)


def from_lines(ends, width, height, lens=LENS):
    """The angles (in degrees) that leave some lines drawn by hand upright or level, with the least change."""
    long = lens * max(width, height)
    drawn = [[((x - width / 2) / long, (y - height / 2) / long, 1.0) for x, y in (one[:2], one[2:])] for one in ends]
    upright_ones = [abs(one[3] - one[1]) > abs(one[2] - one[0]) for one in ends]
    angles = [0.0, 0.0, 0.0]
    calm = [1e-6, 1e-4, 1e-4]                # turning is the most natural change

    def errors(values):
        m, result = held(*values), []
        for (a, b), up in zip(drawn, upright_ones):
            (x0, y0), (x1, y1) = (goes_to(m, *p[:2]) for p in (a, b))
            across, along = (x1 - x0, y1 - y0) if up else (y1 - y0, x1 - x0)
            result.append(math.atan2(across, along) if along > 0 else math.atan2(-across, -along))
        return result
    for _again in range(30):
        now = errors(angles)
        slopes = []
        for k in range(3):
            moved = list(angles)
            moved[k] += 1e-5
            slopes.append([(b - a) / 1e-5 for a, b in zip(now, errors(moved))])
        table = [[sum(p * q for p, q in zip(slopes[i], slopes[j])) + (calm[i] if i == j else 0.0) for j in range(3)] for i in range(3)]
        step = times(inverse([v for row in table for v in row]), [-sum(p * e for p, e in zip(slopes[i], now)) - calm[i] * angles[i] if j == 0 else 0.0
                                                                  for i in range(3) for j in range(3)])[::3]
        angles = [max(-0.8, min(0.8, a + max(-0.2, min(0.2, s)))) for a, s in zip(angles, step)]
        if max(map(abs, step)) < 1e-7:
            break
    return tuple(map(math.degrees, angles))


class Study:
    """The lines of a photo, and what can be corrected with them. Everything is worked out once."""

    def __init__(self, gray, width, height, lens=None):
        self.width, self.height, self.lens, self.known = width, height, lens or LENS, bool(lens)
        edge = 0.012 * max(width, height)    # the border of a frame, or of a scan, is not of the scene
        self.ends = [one for one in segments(gray, width, height)
                     if not (max(one[0], one[2]) < edge or min(one[0], one[2]) > width - edge
                             or max(one[1], one[3]) < edge or min(one[1], one[3]) > height - edge)]
        self.lines = [Line(one, width, height, self.lens * max(width, height)) for one in self.ends]
        self.upright, self.level = upright(self.lines), level(self.lines)
        self.sure, self.level_sure = is_sure(self.upright, self.lines), is_level_sure(self.level, self.lines)
        self.side = None

    def close_to(self, drawn):
        """The edge of the photo that is under a line drawn by hand, with the ends of the drawn one. Without any, the same line."""
        x0, y0, x1, y1 = drawn
        size, best = math.dist(drawn[:2], drawn[2:]) or 1.0, None
        near = 0.012 * max(self.width, self.height)
        for ends, one in zip(self.ends, self.lines):
            nx, ny = -one.dy, one.dx
            a, b = (x0 - ends[0]) * nx + (y0 - ends[1]) * ny, (x1 - ends[0]) * nx + (y1 - ends[1]) * ny
            along = sorted(((x - ends[0]) * one.dx + (y - ends[1]) * one.dy) for x, y in ((x0, y0), (x1, y1)))
            shared = min(along[1], one.length) - max(along[0], 0.0)
            if max(abs(a), abs(b)) < near and abs(a - b) / size < 0.06 and shared > 0.35 * size:
                value = shared - 4 * (abs(a) + abs(b))
                if best is None or value > best[0]:
                    best = value, (x0 - a * nx, y0 - a * ny, x1 - b * nx, y1 - b * ny)
        return best[1] if best else drawn

    def angles(self, mode):
        """(turn, vertical, horizontal, lens, lines that were used), or None if there is nothing clear enough. mode: auto, level, vertical or full."""
        some = self.upright and self.upright[2] >= 0.15 and len(self.upright[1]) >= 3
        flat = self.level and self.level[2] >= 0.15
        if mode == "auto" and not self.sure:
            some, flat = False, self.level_sure
        if mode == "level" and not self.sure and flat and (self.level_sure or not some):
            some = False
        if some and not (mode in ("vertical", "full") and not self.sure and self.level_sure and self.upright[2] < 0.3):
            down, agree, _value = self.upright
            roll, pitch = map(math.degrees, angles_of(down))
            if mode == "level":
                return roll, 0.0, 0.0, self.lens, agree
            if mode == "auto":               # as much as it still looks natural
                places = [one.place for one in agree]
                pitch *= min(1.0, max(0.0, (max(places) - min(places) - 0.2) / 0.25))      # one tower alone can be like that
                if abs(pitch) > 10:
                    pitch = math.copysign(10 + 0.5 * (abs(pitch) - 10), pitch)
            if mode == "full":
                if self.side is None:
                    self.side = sideways(self.ends, self.width, self.height, down, self.lens, self.known)
                value, yaw, lens, share, beside = self.side
                # In a corner there is no wall in front: choosing one would leave the other out.
                if ((value >= 0.5 and share >= 0.18 or value >= 0.25 and share >= 0.5) and (abs(yaw) <= 45 or share >= 0.35 and abs(yaw) < 56)
                        and (abs(yaw) < 30 or beside < 0.25)):
                    pitch = math.degrees(math.asin(unit((down[0], down[1], down[2] * lens / self.lens))[2]))
                    return roll, pitch, yaw, lens, agree
            return roll, pitch, 0.0, self.lens, agree
        if flat:
            return -math.degrees(self.level[0]), 0.0, 0.0, self.lens, self.level[1]
        return None
