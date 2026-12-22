# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Formatted text. GIMP keeps what the floating bar changes (size, color, font) as Pango markup, and it
wins over the settings of the layer. No GIMP imports."""
import html
import re

TAG = re.compile(r"(<[^>]*>)")
ATTRIBUTE = re.compile(r"""\s([\w-]+)\s*=\s*("[^"]*"|'[^']*')""")
PANGO_SCALE = 1024.0                          # sizes are written in 1024ths of a point
COLOR, SIZE, FONT = ("foreground", "fgcolor", "color"), ("size", "font_size"), ("font", "font_desc", "face", "font_family")
SPACING = ("letter_spacing", "rise")


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def map_text(markup, fn):
    """Change the words and leave the tags alone."""
    return "".join(piece if piece.startswith("<") else fn(piece) for piece in TAG.split(markup))


def plain(markup):
    return html.unescape(TAG.sub("", markup))


def scale(markup, k):
    """The same text k times larger."""
    def change(match):
        name, value = match[1], match[2][1:-1]
        if name in SIZE + SPACING and re.fullmatch(r"-?\d+", value):
            return ' %s="%d"' % (name, round(int(value) * k))
        return match[0]
    return "".join(ATTRIBUTE.sub(change, piece) if piece.startswith("<") else piece for piece in TAG.split(markup))


def strip(markup, names):
    """Remove some attributes, so that the settings of the layer apply again."""
    result, stack = [], []
    for piece in TAG.split(markup):
        if piece.startswith("</"):
            if stack.pop() if stack else True:
                result.append(piece)
            continue
        if piece.startswith("<") and not piece.endswith("/>"):
            new = ATTRIBUTE.sub(lambda m: "" if m[1] in names else m[0], piece)
            keep = not re.fullmatch(r"<span\s*>", new)
            stack.append(keep)
            if keep:
                result.append(new)
            continue
        result.append(piece)
    return "".join(result)


def set_features(markup, features):
    """Give the whole text some OpenType features, such as "smcp=1", instead of the ones it has."""
    text = strip(markup, ("font_features",))
    if not features:
        return text
    outer = re.fullmatch(r"\s*<markup>(.*)</markup>\s*", text, re.S)
    return '<markup><span font_features="%s">%s</span></markup>' % (", ".join(features), outer[1] if outer else text)


def get_features(markup):
    """The OpenType features of a text, as {name: number}."""
    found = {}
    for piece in TAG.split(markup or ""):
        for name, value in ATTRIBUTE.findall(piece) if piece.startswith("<") else ():
            if name == "font_features":
                for part in value[1:-1].split(","):
                    key, _equals, number = part.strip().partition("=")
                    found[key.strip("'\" ")] = int(number) if number.strip().isdigit() else 1
    return found


def main_values(markup):
    """The attributes that cover most of the letters, by kind: color, size and font."""
    totals, stack = {"color": {}, "size": {}, "font": {}}, [{}]
    for piece in TAG.split(markup):
        if piece.startswith("</"):
            if len(stack) > 1:
                stack.pop()
        elif piece.startswith("<"):
            if not piece.endswith("/>"):
                current = dict(stack[-1])
                for name, value in ATTRIBUTE.findall(piece):
                    for kind, names in (("color", COLOR), ("size", SIZE), ("font", FONT)):
                        if name in names:
                            current[kind] = html.unescape(value[1:-1])
                stack.append(current)
        else:
            letters = len(re.sub(r"\s", "", html.unescape(piece)))
            for kind in totals:
                value = stack[-1].get(kind)
                totals[kind][value] = totals[kind].get(value, 0) + letters
    return {kind: max(values, key=values.get) if values else None for kind, values in totals.items()}


def append(markup, text):
    """Add text at the end, with the format of the last letters."""
    end = re.search(r"(?:</[^>]+>\s*)*$", markup).start()
    return markup[:end] + escape(text) + markup[end:]
