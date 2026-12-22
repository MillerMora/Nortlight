# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read .cube color lookup tables and pack them into an ICC profile. No GIMP imports.

GIMP has no filter for 3D tables, and doing it pixel by pixel in Python would take minutes.
But its color management engine does exactly this job, in C: an ICC profile may describe a
device with a 3D table. So the table becomes a profile that says "this RGB value looks like
that color", and converting the photo from it to sRGB applies the look.
"""
import struct

MAX_SIZE = 129
# sRGB to XYZ, adapted to the D50 white that ICC profiles use.
SRGB_TO_XYZ = ((0.4360747, 0.3850649, 0.1430804), (0.2225045, 0.7168786, 0.0606169), (0.0139322, 0.0971045, 0.7141733))
WHITE = (0.9642, 1.0, 0.8249)


class Cube:
    """A lookup table: call it with (r, g, b) from 0 to 1."""

    def __init__(self, size, values, one_dimensional=False, low=(0, 0, 0), high=(1, 1, 1)):
        self.size, self.values, self.one_dimensional = size, values, one_dimensional
        self.low, self.high = low, high

    def __call__(self, rgb):
        cells = []
        for value, low, high in zip(rgb, self.low, self.high):
            x = min(1.0, max(0.0, (value - low) / (high - low))) * (self.size - 1)
            i = min(int(x), self.size - 2)
            cells.append((i, x - i))
        if self.one_dimensional:
            return tuple(self.values[i][c] * (1 - f) + self.values[i + 1][c] * f for c, (i, f) in enumerate(cells))
        (r, fr), (g, fg), (b, fb) = cells
        result = [0.0, 0.0, 0.0]
        for db, wb in ((0, 1 - fb), (1, fb)):
            for dg, wg in ((0, 1 - fg), (1, fg)):
                for dr, wr in ((0, 1 - fr), (1, fr)):
                    weight = wr * wg * wb
                    if weight:
                        entry = self.values[(r + dr) + self.size * ((g + dg) + self.size * (b + db))]
                        for c in range(3):
                            result[c] += weight * entry[c]
        return tuple(result)


def parse_cube(text):
    """Read the text of a .cube file. Raises ValueError if it is not a usable table."""
    size, one_dimensional, low, high, values = 0, False, (0.0,) * 3, (1.0,) * 3, []
    for line in text.lstrip("\ufeff").splitlines():
        words = line.split("#")[0].split()
        if not words or words[0].upper() == "TITLE":
            continue
        key = words[0].upper()
        if key in ("LUT_3D_SIZE", "LUT_1D_SIZE"):
            size, one_dimensional = int(words[1]), key == "LUT_1D_SIZE"
        elif key == "DOMAIN_MIN":
            low = tuple(float(w) for w in words[1:4])
        elif key == "DOMAIN_MAX":
            high = tuple(float(w) for w in words[1:4])
        elif key in ("LUT_3D_INPUT_RANGE", "LUT_1D_INPUT_RANGE"):
            low, high = (float(words[1]),) * 3, (float(words[2]),) * 3
        elif len(words) == 3:
            values.append(tuple(float(w) for w in words))
    if size < 2 or (not one_dimensional and size > MAX_SIZE):
        raise ValueError("unsupported table size")
    if len(values) != (size if one_dimensional else size ** 3) or any(h <= l for l, h in zip(low, high)):
        raise ValueError("incomplete table")
    return Cube(size, values, one_dimensional, low, high)


def srgb_to_lab(rgb):
    linear = [min(1.0, max(0.0, v)) for v in rgb]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in linear]
    f = []
    for row, white in zip(SRGB_TO_XYZ, WHITE):
        t = (row[0] * linear[0] + row[1] * linear[1] + row[2] * linear[2]) / white
        f.append(t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116)
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


def _text(words):
    data = words.encode("ascii") + b"\0"
    return b"desc" + bytes(4) + struct.pack(">I", len(data)) + data + bytes(4 + 4 + 2 + 1 + 67)


def make_profile(transform, grid=33):
    """An ICC v2 input profile whose colors are the result of transform((r, g, b))."""
    table = bytearray()
    step = 1.0 / (grid - 1)
    for r in range(grid):
        for g in range(grid):
            for b in range(grid):
                l, a, bb = srgb_to_lab(transform((r * step, g * step, b * step)))
                table += struct.pack(">3H", *(min(65535, max(0, round(v))) for v in
                                              (l * 652.8, (a + 128) * 256, (bb + 128) * 256)))
    identity = struct.pack(">3i3i3i", 65536, 0, 0, 0, 65536, 0, 0, 0, 65536)
    ramp = struct.pack(">2H", 0, 65535) * 3
    lut = b"mft2" + bytes(4) + bytes((3, 3, grid, 0)) + identity + struct.pack(">2H", 2, 2) + ramp + bytes(table) + ramp
    tags = [(b"desc", _text("Nortlight color lookup")), (b"cprt", b"text" + bytes(4) + b"Public domain\0"),
            (b"wtpt", b"XYZ " + bytes(4) + struct.pack(">3i", *(round(v * 65536) for v in WHITE))), (b"A2B0", lut)]
    offset, directory, body = 128 + 4 + 12 * len(tags), struct.pack(">I", len(tags)), b""
    for name, data in tags:
        directory += name + struct.pack(">2I", offset + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    header = struct.pack(">I4sI4s4s4s", offset + len(body), b"lcms", 0x02400000, b"scnr", b"RGB ", b"Lab ")
    header += struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + bytes(28)
    header += struct.pack(">3i", *(round(v * 65536) for v in WHITE))
    return header + bytes(128 - len(header)) + directory + body
