# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""The texts and adjustments inside a Photoshop file (.psd, .psb). Pure Python, no GIMP imports.

For each text, Photoshop saves its picture and also its letters, fonts, sizes and colors. Only the headers of the
layers are read, never their pixels. Format: Adobe Photoshop File Formats Specification, 2019.
"""
import math
import re
import struct

LONG_KEYS = {b"LMsk", b"Lr16", b"Lr32", b"Layr", b"Mt16", b"Mt32", b"Mtrn", b"Alph", b"FMsk", b"lnk2", b"FEid", b"FXid", b"PxSD"}
ADJUSTMENT_KEYS = {b"levl", b"curv", b"brit", b"CgEd", b"blnc", b"hue2", b"expA", b"vibA", b"nvrt", b"post", b"thrs", b"mixr", b"blwh", b"phfl", b"selc",
               b"grdm", b"clrL"}
RGB = 3
WORD = re.compile(rb"[^\s\0/()<>\[\]]+")


class BadFile(ValueError):
    pass


def parse_engine(data):
    """The language that Photoshop's text engine is saved in: << /Name value >>, [lists], (strings), numbers."""
    stack, keys, at, top = [], [], 0, None

    def put(value):
        nonlocal top
        if not stack:
            top = value if top is None else top
        elif isinstance(stack[-1], list):
            stack[-1].append(value)
        elif keys[-1] is not None:
            stack[-1][keys[-1]] = value
            keys[-1] = None

    while at < len(data):
        c = data[at:at + 1]
        if c in (b" ", b"\t", b"\r", b"\n", b"\0"):
            at += 1
        elif data.startswith(b"<<", at) or c == b"[":
            new = [] if c == b"[" else {}
            put(new)
            stack.append(new)
            keys.append(None)
            at += 1 if c == b"[" else 2
        elif data.startswith(b">>", at) or c == b"]":
            if stack:
                stack.pop()
                keys.pop()
            at += 1 if c == b"]" else 2
        elif c == b"/":
            found = WORD.match(data, at + 1)
            name = found[0].decode("latin-1") if found else ""
            at = found.end() if found else at + 1
            if stack and isinstance(stack[-1], dict) and keys[-1] is None:
                keys[-1] = name
            else:
                put(name)
        elif c == b"(":
            text, at = bytearray(), at + 1
            while at < len(data) and data[at] != 0x29:
                if data[at] == 0x5C:         # a backslash before ( ) or itself
                    at += 1
                text += data[at:at + 1]
                at += 1
            at += 1
            put(text[2:].decode("utf-16-be", "replace") if text[:2] == b"\xfe\xff" else text.decode("latin-1"))
        else:
            found = WORD.match(data, at)
            if not found:
                at += 1
                continue
            word, at = found[0], found.end()
            try:
                put({b"true": True, b"false": False}[word] if word in (b"true", b"false") else float(word))
            except ValueError:
                put(word.decode("latin-1"))
    return top


def dig(value, *path):
    """Follow names and numbers through dictionaries and lists. None if something is missing."""
    for step in path:
        try:
            value = value[step]
        except (KeyError, IndexError, TypeError):
            return None
    return value


def read_type(data):
    """What a "TySh" block says about a text."""
    matrix = struct.unpack_from(">6d", data, 2)
    found = re.search(rb"EngineDatatdta(....)", data, re.S)
    if not found:
        return None
    size, = struct.unpack(">I", found[1])
    engine = parse_engine(data[found.end():found.end() + size])
    text = dig(engine, "EngineDict", "Editor", "Text")
    if not text:
        return None
    resources = dig(engine, "ResourceDict") or {}
    fonts = [font.get("Name", "") for font in resources.get("FontSet", [])]
    normal = dig(resources, "StyleSheetSet", int(resources.get("TheNormalStyleSheet", 0)), "StyleSheetData") or {}
    grow, across = math.hypot(matrix[2], matrix[3]), math.hypot(matrix[0], matrix[1])
    runs = []
    for run, length in zip(dig(engine, "EngineDict", "StyleRun", "RunArray") or [], dig(engine, "EngineDict", "StyleRun", "RunLengthArray") or []):
        style = {**normal, **(dig(run, "StyleSheet", "StyleSheetData") or {})}
        size = style.get("FontSize", 12.0) * grow
        values = dig(style, "FillColor", "Values") or [1, 0, 0, 0]
        if len(values) == 2:                 # gray
            values = [values[0]] + [values[1]] * 3
        if len(values) == 5:                 # inks
            values = [values[0]] + [(1 - v) * (1 - values[4]) for v in values[1:4]]
        runs.append((int(length), {
            "font": dig(fonts, int(style.get("Font", 0))) or "", "size": size,
            "color": "#" + "".join("%02x" % round(255 * min(1.0, max(0.0, v))) for v in values[1:4]),
            "bold": bool(style.get("FauxBold")), "italic": bool(style.get("FauxItalic")),
            "underline": bool(style.get("Underline")), "strike": bool(style.get("Strikethrough")),
            "caps": int(style.get("FontCaps", 0)), "tracking": style.get("Tracking", 0) / 1000.0 * size,
            "leading": 1.2 * size if style.get("AutoLeading", True) else style.get("Leading", 0) * grow,
            "shift": style.get("BaselineShift", 0.0) * grow}))
    box = dig(engine, "EngineDict", "Rendered", "Shapes", "Children", 0, "Cookie", "Photoshop", "BoxBounds")
    paragraph = dig(engine, "EngineDict", "ParagraphRun", "RunArray", 0, "ParagraphSheet", "Properties") or {}
    align = int(paragraph.get("Justification", 0))
    return {"text": text.replace("\x03", "\n").replace("\r", "\n"), "runs": runs,
            "align": {0: "left", 1: "right", 2: "center"}.get(align, "justify"),
            "box": ((box[2] - box[0]) * across, (box[3] - box[1]) * grow) if box and box[2] > box[0] else None,
            "angle": math.degrees(math.atan2(matrix[1], matrix[0])),
            "warped": b"warpNone" not in data and b"warpStyle" in data}


def read_layer_records(f, wide):
    """The texts and adjustments of a layer section, as they were in the file: from the lowest layer to the highest."""
    def number(form):
        size = struct.calcsize(">" + form)
        data = f.read(size)
        if len(data) != size:
            raise BadFile("short file")
        return struct.unpack(">" + form, data)
    result = []
    for _i in range(abs(number("h")[0])):
        top, left, bottom, right, channels = number("4iH")
        f.seek(channels * (10 if wide else 6), 1)
        signature, _blend, _opacity, _clip, _flags, _none, extra = number("4s4s4BI")
        if signature != b"8BIM":
            raise BadFile("unexpected data")
        end = f.tell() + extra
        for _j in range(2):                  # mask, blending ranges
            f.seek(number("I")[0], 1)
        length, = number("B")
        name = f.read(length).decode("mac-roman", "replace")
        f.seek(-(length + 1) % 4, 1)
        text, blocks = None, {}
        while f.tell() + 12 <= end:
            signature, key = number("4s4s")
            if signature not in (b"8BIM", b"8B64"):
                break
            size, = number("Q" if wide and key in LONG_KEYS else "I")
            if key == b"TySh":
                text = read_type(f.read(size))
            elif key == b"luni":
                data = f.read(size)
                name = data[4:4 + 2 * struct.unpack(">I", data[:4])[0]].decode("utf-16-be", "replace").rstrip("\0")
            elif key in ADJUSTMENT_KEYS:
                blocks[key.decode()] = f.read(size)
            else:
                f.seek(size, 1)
        f.seek(end)
        if text or blocks:
            result.append({**(text or {}), "blocks": blocks, "name": name, "bounds": (left, top, right, bottom)})
    return result


class Reader:
    """Numbers and descriptors one after another."""

    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def take(self, form):
        values = struct.unpack_from(">" + form, self.data, self.at)
        self.at += struct.calcsize(">" + form)
        return values

    def bytes(self, size):
        self.at += size
        return self.data[self.at - size:self.at]

    def words(self):
        """A text with its length in front, in UTF-16."""
        return self.bytes(2 * self.take("I")[0]).decode("utf-16-be", "replace").rstrip("\0")

    def key(self):
        return self.bytes(self.take("I")[0] or 4).decode("latin-1").strip()

    def descriptor(self):
        """Photoshop's way to save options by name."""
        self.words()
        self.key()
        return {self.key(): self.value() for _i in range(self.take("I")[0])}

    def value(self):
        kind = self.bytes(4)
        if kind in (b"Objc", b"GlbO"):
            return self.descriptor()
        if kind == b"VlLs":
            return [self.value() for _i in range(self.take("I")[0])]
        if kind == b"UntF":
            return self.take("4sd")[1]
        if kind == b"TEXT":
            return self.words()
        if kind == b"enum":
            return self.key(), self.key()
        if kind == b"tdta":
            return self.bytes(self.take("I")[0])
        simple = {b"long": "i", b"doub": "d", b"bool": "?"}.get(kind)
        if not simple:
            raise BadFile("unknown value %r" % kind)
        return self.take(simple)[0]


def read_texts(path):
    """All the texts of a file, as dictionaries. Raises BadFile if it is not a Photoshop file."""
    return [layer for layer in read_layers(path) if "text" in layer]


def color_mode(path):
    with open(path, "rb") as f:
        head = f.read(26)
    if len(head) != 26 or head[:4] != b"8BPS":
        raise BadFile("not a Photoshop file")
    return struct.unpack(">H", head[24:])[0]


def read_layers(path):
    """The layers with a text or an adjustment."""
    with open(path, "rb") as f:
        try:
            signature, version = struct.unpack(">4sH", f.read(6))
            if signature != b"8BPS" or version not in (1, 2):
                raise BadFile("not a Photoshop file")
            wide = version == 2
            long, bytes_long = ("Q", 8) if wide else ("I", 4)
            f.seek(26)
            for _i in range(2):              # colors, resources
                f.seek(struct.unpack(">I", f.read(4))[0], 1)
            end = struct.unpack(">" + long, f.read(bytes_long))[0]
            end += f.tell()
            size, = struct.unpack(">" + long, f.read(bytes_long))
            if size:
                return read_layer_records(f, wide)
            if f.tell() + 4 <= end:          # files with 16 and 32 bits keep their layers further on
                f.seek(struct.unpack(">I", f.read(4))[0], 1)
            while f.tell() + 12 <= end:
                signature, key = struct.unpack(">4s4s", f.read(8))
                if signature not in (b"8BIM", b"8B64"):
                    break
                form, many = ("Q", 8) if wide and key in LONG_KEYS else ("I", 4)
                size, = struct.unpack(">" + form, f.read(many))
                if key in (b"Lr16", b"Lr32"):
                    return read_layer_records(f, wide)
                f.seek(size + -size % 4, 1)
            return []
        except struct.error:
            raise BadFile("short file") from None
