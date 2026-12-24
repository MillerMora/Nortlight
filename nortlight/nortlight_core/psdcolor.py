# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the adjustment layers of a Photoshop file do to colors. Pure Python, no GIMP imports.

Everything works on colors from 0 to 1, as they are saved in the image. The numbers of brightness, contrast, exposure
and the ranges of black and white come from what the psd-tools project measured in Photoshop (MIT license).
"""
import bisect
import json
import struct

from .psd import BadFile, Reader

HUES = ("red", "yellow", "green", "cyan", "blue", "magenta")
INKS = HUES + ("white", "neutral", "black")


def clip(x):
    return min(1.0, max(0.0, x))


def light(rgb):
    return 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2]


# Reading

def read_levels(r):
    r.take("H")
    return {"levels": [tuple(v / 255.0 for v in record[:4]) + (min(9.99, max(0.01, record[4] / 100.0)),)
                       for record in (r.take("5H") for _i in range(4))]}


def read_points(r, as_map):
    if as_map:
        return [(i / 255.0, v / 255.0) for i, v in enumerate(r.take("256B"))]
    points = [r.take("2H") for _i in range(r.take("H")[0])]
    return sorted((x / 255.0, y / 255.0) for y, x in points)


def read_curves(r):
    as_map, version, which = r.take("BHI")
    channels = [i for i in range(32) if which >> i & 1] if version == 1 else list(range(min(which, 64)))
    curves = {channel: read_points(r, as_map) for channel in channels}
    if r.data[r.at:r.at + 4] == b"Crv ":     # the same again, in a safer way
        _sign, _version, count = r.take("4sHI")
        curves = {r.take("H")[0]: read_points(r, as_map) for _i in range(count)}
    curves = {channel: sorted(dict(points).items()) for channel, points in curves.items() if channel < 4}
    return {"curves": {channel: points for channel, points in curves.items() if len(points) > 1}}


def read_hue(r):
    _version, colorize, _none = r.take("HBB")
    tint, master = r.take("3h"), r.take("3h")
    ranges = [(r.take("4h"), r.take("3h")) for _i in range(6)]
    return {"colorize": tint if colorize else None, "master": master, "ranges": ranges}


def read_gradient(r):
    version, reverse, _dither = r.take("HBB")
    if version == 3:
        r.bytes(4)
    r.words()
    stops = []
    for _i in range(r.take("H")[0]):
        place, middle, space, *parts, _none = r.take("2I6H")
        stops.append((place / 4096.0, middle / 100.0, to_rgb(space, parts)))
    for _i in range(r.take("H")[0]):
        r.take("2IH")
    return {"stops": sorted(stops), "reverse": bool(reverse), "smooth": r.take("2H")[1] / 4096.0}


def to_rgb(space, parts):
    """A color as Photoshop saves it: RGB, HSB, CMYK, Lab or gray."""
    parts = [v / 65535.0 for v in parts]
    if space == 1:
        h, s, v = parts[:3]
        return tuple(v - v * s * max(0.0, min(k, 4 - k, 1)) for k in ((5 + 6 * h) % 6, (3 + 6 * h) % 6, (1 + 6 * h) % 6))
    if space == 2:                           # inks are saved upside down
        return tuple(v * parts[3] for v in parts[:3])
    if space == 7:
        return lab_to_rgb(*parts)
    if space == 8:
        return (1 - parts[0] * 65535.0 / 10000.0,) * 3
    return tuple(parts[:3])


def lab_to_rgb(*parts):
    parts = [round(v * 65535.0) for v in parts[:3]]
    l, a, b = ((v - 65536 if v > 32767 else v) / 100.0 for v in parts)
    y = (l + 16) / 116
    x, z = y + a / 500, y - b / 200
    x, y, z = (w * (t ** 3 if t > 6 / 29 else (t - 16 / 116) / 7.787) for t, w in ((x, 0.9642), (y, 1.0), (z, 0.8249)))
    linear = (3.1338561 * x - 1.6168667 * y - 0.4906146 * z, -0.9787684 * x + 1.9161415 * y + 0.0334540 * z,
              0.0719453 * x - 0.2289914 * y + 1.4052427 * z)
    return tuple(clip(12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055) for v in linear)


def read_filter(r):
    version, = r.take("H")
    if version == 3:                         # a color as XYZ, in units of 1/100
        x, y, z = (v / 32768.0 for v in r.take("3I"))
        linear = (3.1338561 * x - 1.6168667 * y - 0.4906146 * z, -0.9787684 * x + 1.9161415 * y + 0.0334540 * z,
                  0.0719453 * x - 0.2289914 * y + 1.4052427 * z)
        shade = tuple(clip(12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055) for v in linear)
    else:
        space, *parts = r.take("5h")
        shade = to_rgb(space, [v & 0xFFFF if space != 7 else v for v in parts])
    density, keep = r.take("IB")
    return {"color": shade, "density": density / 100.0, "luminosity": bool(keep)}


def read_bw(r):
    r.take("I")
    d = r.descriptor()
    names = ("Rd", "Yllw", "Grn", "Cyn", "Bl", "Mgnt")
    tint = d.get("tintColor") if d.get("useTint") else None
    return {"weights": [d.get(name, 0) / 100.0 for name in names],
            "tint": tuple(tint.get(k, 0.0) / 255.0 for k in ("Rd", "Grn", "Bl")) if tint else None}


def read_brightness(blocks):
    if "CgEd" in blocks:
        r = Reader(blocks["CgEd"])
        r.take("I")
        d = r.descriptor()
        return {"brightness": d.get("Brgh", 0), "contrast": d.get("Cntr", 0), "legacy": bool(d.get("useLegacy"))}
    brightness, contrast = Reader(blocks["brit"]).take("2h")
    return {"brightness": brightness, "contrast": contrast, "legacy": True}


def read_vibrance(r):
    r.take("I")
    d = r.descriptor()
    return {"vibrance": d.get("vibrance", 0) / 100.0, "saturation": d.get("Strt", 0) / 100.0}


def read_mixer(r):
    _version, gray = r.take("2H")
    rows = [r.take("5h") for _i in range(1 if gray else 3)]
    return {"rows": [tuple(row[i] / 100.0 for i in (0, 1, 2, 4)) for row in (rows * 3 if gray else rows)], "gray": bool(gray)}


def read_lookup(r):
    r.take("HI")
    return {"link": DeviceLink(r.descriptor().get("profile") or b"")}


READERS = {
    "levl": ("levels", read_levels), "curv": ("curves", read_curves), "hue2": ("hue", read_hue), "grdm": ("gradient", read_gradient),
    "phfl": ("filter", read_filter), "blwh": ("bw", read_bw), "vibA": ("vibrance", read_vibrance), "mixr": ("mixer", read_mixer),
    "clrL": ("lookup", read_lookup), "nvrt": ("invert", lambda r: {}),
    "post": ("posterize", lambda r: {"levels": max(2, min(255, r.take("H")[0]))}),
    "thrs": ("threshold", lambda r: {"level": r.take("H")[0]}),
    "expA": ("exposure", lambda r: dict(zip(("stops", "offset", "gamma"), r.take("H3f")[1:]))),
    "blnc": ("balance", lambda r: {"tones": [r.take("3h") for _i in range(3)], "luminosity": bool(r.take("B")[0])}),
    "selc": ("selective", lambda r: {"absolute": r.take("2H")[1] == 1, "inks": [tuple(v / 100.0 for v in r.take("4h")) for _i in range(10)][1:]}),
}


def read_adjustment(blocks):
    """(kind, its options), or None if these blocks have no adjustment that is known."""
    try:
        if "brit" in blocks or "CgEd" in blocks:
            return "brightness", read_brightness(blocks)
        for key, (kind, read) in READERS.items():
            if key in blocks:
                return kind, read(Reader(blocks[key]))
    except (struct.error, LookupError, TypeError, ValueError, ArithmeticError, RecursionError):
        pass
    return None


# Lines

def natural_spline(points):
    """The curve that Photoshop draws through some points. Flat before the first one and after the last one."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    n = len(xs)
    bends = [0.0] * n                        # second derivatives, 0 at both ends
    if n > 2:
        steps = [b - a for a, b in zip(xs, xs[1:])]
        diagonal, right = [], []
        for i in range(1, n - 1):
            d, v = 2 * (steps[i - 1] + steps[i]), 6 * ((ys[i + 1] - ys[i]) / steps[i] - (ys[i] - ys[i - 1]) / steps[i - 1])
            if diagonal:
                k = steps[i - 1] / diagonal[-1]
                d, v = d - k * steps[i - 1], v - k * right[-1]
            diagonal.append(d)
            right.append(v)
        for i in range(n - 2, 0, -1):
            bends[i] = (right[i - 1] - steps[i] * bends[i + 1]) / diagonal[i - 1]

    def fn(x):
        x = min(xs[-1], max(xs[0], x))
        i = min(n - 2, max(0, bisect.bisect_right(xs, x) - 1))
        h = xs[i + 1] - xs[i]
        a, b = (xs[i + 1] - x) / h, (x - xs[i]) / h
        return clip(a * ys[i] + b * ys[i + 1] + ((a ** 3 - a) * bends[i] + (b ** 3 - b) * bends[i + 1]) * h * h / 6)
    return fn


def straight(points):
    """Lines from point to point."""
    xs = [p[0] for p in points]

    def fn(x):
        i = min(len(xs) - 2, max(0, bisect.bisect_right(xs, x) - 1))
        (x0, y0), (x1, y1) = points[i], points[i + 1]
        return y0 if x <= x0 else y1 if x >= x1 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return fn


def brightness_curve(brightness, contrast, legacy):
    if legacy:
        pivot = 127 / 255.0
        slope = 100.0 / max(0.01, 100.0 - contrast) if contrast > 0 else (100.0 + contrast) / 100.0
        inside, outside = (brightness / 255.0, 0.0) if contrast > 0 else (0.0, brightness / 255.0)
        return lambda x: clip((x + inside - pivot) * slope + pivot + outside)
    b, c = brightness / 150.0, contrast / 100.0
    bend = natural_spline([(0, 0), (63 / 255, 63 / 255 - c * 25 / 255), (191 / 255, 191 / 255 + c * 25 / 255), (1, 1)])

    def push(t):
        size = abs(b)
        shape = size * (1.65 * t ** 0.35 - t ** 10) + (1 - size) * (1.96 * t ** 0.4 + t ** 4) + t ** 1.25
        return b * t * (1 - t) * 0.5 * shape
    samples = [i / 1023 for i in range(1024)]
    return straight(sorted((t - push(t), clip(bend(t) + push(t))) for t in samples))


def exposure_curve(stops, offset, gamma):
    stops, gamma = min(20.0, max(-20.0, stops)), min(9.99, max(0.01, gamma))
    return lambda x: clip(x ** 2.2 * 2 ** stops + offset) ** (1 / gamma / 2.2)


def gradient_curves(stops, reverse, smooth=1.0):
    """The three channels of a gradient, by brightness."""
    points = []
    for i, (place, middle, shade) in enumerate(stops):
        if i and abs(middle - 0.5) > 0.001:  # the diamond between two colors
            before = stops[i - 1]
            points.append((before[0] + (place - before[0]) * middle, tuple((a + b) / 2 for a, b in zip(before[2], shade))))
        points.append((place, shade))
    clean = []
    for point in points:
        if not clean or point[0] > clean[-1][0] + 1e-6:
            clean.append(point)
    if len(clean) == 1:
        clean.append((clean[0][0] + 1e-3, clean[0][1]))
    lines = []
    for c in range(3):
        fn = straight([(place, shade[c]) for place, shade in clean])
        lines.append((lambda x, fn=fn: fn(1 - x)) if reverse else fn)
    return lines


# Colors

def mix(rows):
    return lambda rgb: tuple(clip(row[0] * rgb[0] + row[1] * rgb[1] + row[2] * rgb[2] + row[3]) for row in rows)


def to_hsl(rgb):
    """Hue in degrees, saturation and lightness."""
    low, high = min(rgb), max(rgb)
    span, both = high - low, high + low
    if span <= 1e-9:
        return 0.0, 0.0, both / 2
    r, g, b = rgb
    h = (g - b) / span % 6 if high == r else (b - r) / span + 2 if high == g else (r - g) / span + 4
    return 60.0 * h, span / (both if both <= 1 else 2 - both), both / 2


def from_hsl(h, s, l):
    span, h = s * (1 - abs(2 * l - 1)), h % 360 / 60.0
    low = l - span / 2
    return tuple(low + span * clip(min(k, 4 - k)) for k in ((h + 2) % 6, h % 6, (h - 2) % 6))


def lighten(value, amount):
    return value * (1 - amount) + amount if amount > 0 else value * (1 + amount)


def gain(saturation):
    """How many times larger the saturation becomes."""
    s = saturation / 100.0
    return 1 / (1.01 - s) if s >= 1 else 1 / (1 - s) if s > 0 else 1 + s


def share(h, area):
    """How much a hue belongs to a range: its four numbers are where it begins, is whole, stops being whole, and ends."""
    start = area[0]
    h, full, fades, end = ((v - start) % 360 for v in (h, *area[1:]))
    if h < full:
        return h / full
    if h <= fades:
        return 1.0
    return (end - h) / (end - fades) if h < end else 0.0


def hue_saturation(colorize, master, ranges):
    if colorize:
        return lambda rgb: from_hsl(colorize[0], colorize[1] / 100.0, lighten(to_hsl(rgb)[2], colorize[2] / 100.0))
    ranges = [entry for entry in ranges if any(entry[1])]

    def fn(rgb):
        rgb = [lighten(v, master[2] / 100.0) for v in rgb]
        h = to_hsl(rgb)[0]
        turn, grow, change = master[0], 1.0, 0.0
        for area, (hue, saturation, lightness) in ranges:
            part = share(h, area)
            turn += hue * part
            grow += (gain(saturation) - 1) * part
            change = min(1.0, max(-1.0, change + lightness / 100.0 * part))
        if change:                           # the darkest channel goes up to the lightest one, or the lightest one goes down
            still = max(rgb) if change > 0 else min(rgb)
            rgb = [still + (v - still) * (1 - abs(change)) for v in rgb]
        h, s, l = to_hsl(rgb)
        return from_hsl(h + turn, clip(clip(s * gain(master[1])) * max(0.0, grow)), l)
    return fn


def black_and_white(weights, tint):
    def fn(rgb):
        order = sorted(range(3), key=lambda i: rgb[i])
        low, middle, high = (rgb[i] for i in order)
        main = 2 * order[2]                  # red, green, blue
        second = {0: 3, 1: 5, 2: 1}[order[0]]                    # without red: cyan, without green: magenta, without blue: yellow
        gray = clip(low + (middle - low) * weights[second] + (high - middle) * weights[main])
        return with_light(tint, gray) if tint else (gray,) * 3
    return fn


def with_light(rgb, wanted):
    """The same color with another brightness."""
    change = wanted - light(rgb)
    rgb = [v + change for v in rgb]
    now, low, high = light(rgb), min(rgb), max(rgb)
    if low < 0:
        rgb = [now + (v - now) * now / (now - low) for v in rgb]
    if high > 1:
        rgb = [now + (v - now) * (1 - now) / (high - now) for v in rgb]
    return tuple(clip(v) for v in rgb)


RANGE_NAMES = ("reds", "yellows", "greens", "cyans", "blues", "magentas", "whites", "neutrals", "blacks")


def range_inks(memo, current, inks):
    """The inks of each color range that changes something: {range: (cyan, magenta, yellow, black)}, from -100 to 100.

    memo: those of all of them, as text. inks: what the sliders say now, for the current one.
    """
    try:
        kept = json.loads(memo or "{}")
    except ValueError:
        kept = {}
    kept = dict(kept if isinstance(kept, dict) else {}, **{current: list(inks)})
    result = {}
    for name in RANGE_NAMES:
        values = kept.get(name)
        if isinstance(values, list) and len(values) == 4 and all(isinstance(v, (int, float)) for v in values) and any(values):
            result[name] = tuple(min(100.0, max(-100.0, float(v))) for v in values)
    return result


def selective(inks, absolute):
    """inks: cyan, magenta, yellow and black to add to each range, in the order of INKS."""
    def fn(rgb):
        low, middle, high = sorted(rgb)
        top, bottom = max(range(3), key=lambda i: rgb[i]), min(range(3), key=lambda i: rgb[i])
        parts = [0.0] * 9
        parts[2 * top] = high - middle
        parts[{0: 3, 1: 5, 2: 1}[bottom]] = middle - low
        parts[6] = max(0.0, 2 * low - 1)
        parts[8] = max(0.0, 1 - 2 * high)
        parts[7] = max(0.0, 1 - abs(high - 0.5) - abs(low - 0.5))
        result = []
        for c, value in enumerate(rgb):
            change = 0.0
            for part, ink in zip(parts, inks):
                if part > 0:
                    amount = (-1 - ink[c]) * ink[3] - ink[c]
                    if not absolute:
                        amount *= 1 - value
                    change += part * min(1 - value, max(-value, amount))
            result.append(clip(value + change))
        return tuple(result)
    return fn


class DeviceLink:
    """The table of a color lookup layer: an ICC profile from RGB to RGB. Call it with a color."""

    def __init__(self, data):
        if data[12:24] != b"linkRGB RGB ":
            raise BadFile("no table")
        r = Reader(data, 128)
        places = {name: (at, size) for name, at, size in (r.take("4s2I") for _i in range(r.take("I")[0]))}
        at, size = places[b"A2B0"]
        data = data[at:at + size]
        if data[:4] != b"mAB " or data[8:10] != b"\x03\x03":
            raise BadFile("unknown table")
        after, matrix, middle, table, before = struct.unpack_from(">5I", data, 12)
        self.before, self.middle, self.after = (self.curves(data, place) if place else None for place in (before, middle, after))
        self.matrix = [v / 65536.0 for v in struct.unpack_from(">12i", data, matrix)] if matrix else None
        self.table = None
        if table:
            self.grid, wide = tuple(data[table:table + 3]), data[table + 16] == 2
            if min(self.grid) < 2:
                raise BadFile("unknown table")
            count = 3 * self.grid[0] * self.grid[1] * self.grid[2]
            top = 65535.0 if wide else 255.0
            self.table = [v / top for v in struct.unpack_from(">%d%s" % (count, "H" if wide else "B"), data, table + 20)]

    @staticmethod
    def curves(data, at):
        result = []
        for _i in range(3):
            kind = data[at:at + 4]
            if kind == b"curv":
                count, = struct.unpack_from(">I", data, at + 8)
                values = struct.unpack_from(">%dH" % count, data, at + 12)
                at += (12 + 2 * count + 3) & ~3
                if count == 0:
                    result.append(lambda x: x)
                elif count == 1:
                    result.append(lambda x, g=values[0] / 256.0: x ** g)
                else:
                    result.append(straight([(i / (count - 1), v / 65535.0) for i, v in enumerate(values)]))
            elif kind == b"para":
                form, = struct.unpack_from(">H", data, at + 8)
                count = (1, 3, 4, 5, 7)[form]
                values = [v / 65536.0 for v in struct.unpack_from(">%di" % count, data, at + 12)]
                at += 12 + 4 * count
                result.append(parametric(form, *values))
            else:
                raise BadFile("unknown curve")
        return result

    def __call__(self, rgb):
        if self.before:
            rgb = [fn(clip(v)) for fn, v in zip(self.before, rgb)]
        if self.table:
            rgb = self.look_up(rgb)
        if self.middle:
            rgb = [fn(clip(v)) for fn, v in zip(self.middle, rgb)]
        if self.matrix:
            m = self.matrix
            rgb = [m[3 * i] * rgb[0] + m[3 * i + 1] * rgb[1] + m[3 * i + 2] * rgb[2] + m[9 + i] for i in range(3)]
        if self.after:
            rgb = [fn(clip(v)) for fn, v in zip(self.after, rgb)]
        return tuple(clip(v) for v in rgb)

    def look_up(self, rgb):
        """Between the four closest corners, as Photoshop does."""
        cells = []
        for value, size in zip(rgb, self.grid):
            x = clip(value) * (size - 1)
            i = min(int(x), size - 2)
            cells.append((x - i, i))
        steps = (self.grid[1] * self.grid[2] * 3, self.grid[2] * 3, 3)
        at = sum(i * step for (_part, i), step in zip(cells, steps))
        order = sorted(range(3), key=lambda c: -cells[c][0])
        parts = [cells[c][0] for c in order]
        result = [(1 - parts[0]) * v for v in self.table[at:at + 3]]
        for k, c in enumerate(order):
            at += steps[c]
            weight = parts[k] - (parts[k + 1] if k < 2 else 0.0)
            for channel in range(3):
                result[channel] += weight * self.table[at + channel]
        return result


def parametric(form, g, a=1.0, b=0.0, c=0.0, d=0.0, e=0.0, f=0.0):
    if form == 0:
        return lambda x: x ** g
    if form in (1, 2):
        return lambda x: max(0.0, a * x + b) ** g + (c if form == 2 else 0.0)
    extra = (0.0, 0.0) if form == 3 else (e, f)
    return lambda x: max(0.0, a * x + b) ** g + extra[0] if x >= d else c * x + extra[1]
