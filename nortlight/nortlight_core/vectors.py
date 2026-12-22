# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Text and shapes made of outlines: warp text, text on a path, shapes, and text helpers."""
import bisect
import contextlib
import json
import math
import re

from gi.repository import Gimp

from . import engine, markup
from .engine import MARK_FLAGS, color, every_layer, give_id, layer_id, selected_in_order
from .geometry import (WARPS, along_curve, bend, bounds, from_flat, to_flat, transform,
                       warp_function)
from .i18n import _

SOURCE = "nortlight-source"                  # parasite: which text layer an outline was made from
LONGEST = 30000
LOREM = ("Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt ut labore et "
         "dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip "
         "ex ea commodo consequat.")


def selected_text(image):
    """The selected text layer, or the one that the selected outline was made from."""
    for layer in image.get_selected_layers():
        if layer.is_text_layer():
            return layer, None
        mark = layer.get_parasite(SOURCE)
        if mark:
            wanted = bytes(mark.get_data()).decode()
            for source in every_layer(image.get_layers()):
                if source.is_text_layer() and layer_id(source) == wanted:
                    return source, layer
    raise ValueError(_("Select a text layer."))


def change_words(layer, fn):
    """Change the words of a text layer and keep its format."""
    text = layer.get_markup()
    if text:
        layer.set_markup(markup.map_text(text, fn))
    else:
        layer.set_text(fn(layer.get_text() or ""))


def replace_words(layer, text):
    """Put another text with the format of the first letters."""
    pending = [markup.escape(text) if layer.get_markup() else text]
    change_words(layer, lambda t: pending.pop() if pending and t.strip() else "")
    if pending:
        layer.set_text(text)


@contextlib.contextmanager
def trial(image, layer):
    """A copy of a text layer to measure with. It lives in another image: in the one of the user, every
    try would stay in the undo history and be painted on the screen."""
    bench = Gimp.Image.new(1, 1, Gimp.ImageBaseType.RGB)
    try:
        bench.undo_disable()
        _ok, across, down = image.get_resolution()
        bench.set_resolution(across, down)
        probe = Gimp.Layer.new_from_drawable(layer, bench)
        bench.insert_layer(probe, None, 0)
        yield probe
    finally:
        bench.delete()


def has_fixed_box(image, layer):
    """Whether the text wraps inside a box that was dragged, instead of growing with the words."""
    with trial(image, layer) as probe:
        sizes = [(layer.get_width(), layer.get_height())]
        for text in ("i", "iiiiii\ni"):
            probe.set_text(text)
            sizes.append((probe.get_width(), probe.get_height()))
    return len(set(sizes)) == 1


def resize_text(layer, k, unit=None):
    """Make the letters k times larger, also the ones with a size of their own."""
    size, own = layer.get_font_size()
    layer.set_font_size(max(0.1, size * k), unit or own)
    text = layer.get_markup()
    if text and markup.scale(text, k) != text:
        layer.set_markup(markup.scale(text, k))


def shown_color(layer):
    """The color that is seen: the one of most letters, if they have one of their own."""
    text = layer.get_markup()
    own = markup.main_values(text)["color"] if text else None
    return color(own) if own else layer.get_color()


def text_strokes(image, layer):
    """Outline of a text layer, in image coordinates."""
    path = Gimp.Path.new_from_text_layer(image, layer)
    strokes = [from_flat(*path.stroke_get_points(s)[1:]) for s in path.get_strokes()] if path else []
    if not strokes:
        raise ValueError(_("The text layer is empty."))
    return strokes


def letter_size(image, layer):
    """Size of the largest letters of a text layer, in pixels."""
    size, unit = layer.get_font_size()
    text = layer.get_markup()
    points = max([size] + [int(v) / 1024 for v in re.findall(r'(?:font_)?size="(\d+)"', text or "")])
    return points if unit.get_id() == Gimp.Unit.pixel().get_id() else points / unit.get_factor() * image.get_resolution()[2]


def line_of_text(image, layer):
    """Outline of a text as a single line, and the height of its baseline."""
    shrunk = 1.0

    def grown(strokes):
        return strokes if shrunk == 1.0 else transform(strokes, lambda x, y: (x / shrunk, y / shrunk))
    with trial(image, layer) as probe:
        change_words(probe, lambda t: re.sub(r"\s*\n\s*", " ", t))
        # GIMP cannot paint more than 32767 pixels: longer lines are measured with smaller letters.
        letters = len(markup.plain(probe.get_markup() or "") or probe.get_text() or "")
        shrunk = min(1.0, LONGEST / (letters * letter_size(image, probe) + 1))
        if shrunk < 1.0:
            resize_text(probe, shrunk)
        if has_fixed_box(image, layer):      # make the box so wide that nothing wraps
            # One pixel high is enough, the outline is not cut. At full height this took gigabytes.
            probe.resize(LONGEST, 1)
            probe.set_justification(Gimp.TextJustification.LEFT)
        strokes = grown(text_strokes(probe.get_image(), probe))
        # The feet of an H: they stand on the baseline, and it has no tail.
        change_words(probe, lambda t: re.sub(r"&\w+;|\S", "H", t))
        return strokes, bounds(grown(text_strokes(probe.get_image(), probe)))[3]


def vector_layer(image, name, strokes, fill, parent=None, position=0):
    # The order matters. In the image already, GIMP would keep a copy of the whole path in the undo history
    # for every stroke, and paint the whole layer again for every property.
    path = Gimp.Path.new(image, name)
    for stroke in strokes:
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, to_flat(stroke), stroke[1])
    image.insert_path(path, None, 0)
    path.attach_parasite(Gimp.Parasite.new(SOURCE, MARK_FLAGS, b"0"))
    layer = Gimp.VectorLayer.new(image, path)
    layer.set_name(name)
    layer.set_enable_fill(True)
    layer.set_fill_color(fill)
    layer.set_stroke_width(0.0)              # GIMP 3.2 ignores set_enable_stroke(False)
    image.insert_layer(layer, parent, position)
    return layer


def touches(box, width, height):
    """Whether some of a box is inside the image. Bends may go a little past the points of an outline."""
    x0, y0, x1, y1 = box
    spare = max(x1 - x0, y1 - y0) / 2 + 2
    return x0 - spare < width and x1 + spare > 0 and y0 - spare < height and y1 + spare > 0


def replace_text(image, source, previous, name, strokes):
    """Show the outline instead of its text. The text layer stays hidden, to edit it and apply again."""
    parent, position = source.get_parent(), image.get_item_position(source)
    if previous:
        position = image.get_item_position(previous)
        parent = previous.get_parent()
        image.remove_layer(previous)
    if engine.preview_scale != 1.0:          # a preview shows nothing beyond the edges, and painting it takes long
        strokes = [s for s in strokes if touches(bounds([s]), image.get_width(), image.get_height())] or strokes[:1]
    layer = vector_layer(image, name, strokes, shown_color(source), parent, position)
    layer.attach_parasite(Gimp.Parasite.new(SOURCE, MARK_FLAGS, (layer_id(source) or give_id(source)).encode()))
    source.set_visible(False)
    image.set_selected_layers([layer])


def title(source):
    text = source.get_markup()
    words = ((markup.plain(text) if text else source.get_text()) or source.get_name()).replace("\n", " ")
    return words[:30]


def warp_text(image, config):
    source, previous = selected_text(image)
    style = config.get_property("style")
    strokes = text_strokes(image, source)
    x0, y0, x1, y1 = bounds(strokes)
    cx, cy, width, height = (x0 + x1) / 2, (y0 + y1) / 2, max(1, x1 - x0), max(1, y1 - y0)
    fn = warp_function(style, config.get_property("bend") / 100.0, width, height)
    stretch = 1 + config.get_property("height") / 100.0

    def move(x, y):
        nx, ny = fn(x - cx, (y - cy) * stretch)
        return cx + nx, cy + ny
    warped = bend(strokes, move)
    replace_text(image, source, previous, "%s (%s)" % (title(source), _(style.capitalize())), warped)


def drawn_path(image):
    """The selected path, or the newest one, leaving out the outlines that Nortlight made."""
    for paths in (image.get_selected_paths(), image.get_paths()):
        for path in paths:
            if path.get_strokes() and not path.get_parasite(SOURCE):
                return path
    raise ValueError(_("Draw a path with the Paths tool first."))


def ready_curve(kind, width, height, length):
    """Points of a curve for text, centered in the image and with room for this length."""
    cx, cy, steps = width / 2, height / 2, 240
    if kind == "circle":                     # starts on the left, so that the top is the middle
        r = max(length * 1.15 / (2 * math.pi), min(width, height) * 0.3)
        return [(cx - r * math.cos(2 * math.pi * i / steps), cy - r * math.sin(2 * math.pi * i / steps)) for i in range(steps + 1)]
    reach = max(length * 1.02, width * 0.6)
    if kind == "wave":
        reach *= 0.93                        # the bends make it longer
        return [(cx + reach * (i / steps - 0.5), cy - reach * 0.07 * math.sin(2 * math.pi * i / steps)) for i in range(steps + 1)]
    sign = -1 if kind == "arc-down" else 1
    half = math.radians(60)
    r = reach / (2 * half)
    return [(cx + r * math.sin(a), cy + sign * (r * 0.6 - r * math.cos(a)))
            for a in (half * (2 * i / steps - 1) for i in range(steps + 1))]


def path_points(image):
    """Points along the first stroke of the path. A closed one ends where it starts."""
    path = drawn_path(image)
    outline, closed = path.stroke_interpolate(path.get_strokes()[0], 0.5)
    points = [(outline[i], outline[i + 1]) for i in range(0, len(outline), 2)]
    if closed and points[-1] != points[0]:
        points.append(points[0])
    if len(points) < 2:
        raise ValueError(_("Draw a path with the Paths tool first."))
    return points


def text_on_path(image, config):
    source, previous = selected_text(image)
    strokes, baseline = line_of_text(image, source)
    x0, _y0, x1, _y1 = bounds(strokes)
    kind = config.get_property("follow")
    if kind == "path":
        points = path_points(image)
    else:
        points = ready_curve(kind, image.get_width(), image.get_height(), x1 - x0)
    closed = math.dist(points[0], points[-1]) < 0.01
    distances = [0.0]
    for a, b in zip(points, points[1:]):
        distances.append(distances[-1] + math.dist(a, b))
    length = distances[-1]
    baseline += config.get_property("distance") * engine.preview_scale
    start = max(0.0, length - (x1 - x0)) * config.get_property("position") / 100.0
    if closed and kind == "circle":
        start = length * (config.get_property("position") / 100.0 - 0.25) - (x1 - x0) / 2
    curve = polyline_point(points, distances, closed)
    if config.get_property("inside"):        # run backwards, so the letters stand on the other side
        forward = curve

        def curve(d):
            x, y, angle = forward(length - d)
            return x, y, angle + math.pi
    fn = along_curve(curve, start)
    warped = bend(strokes, lambda x, y: fn(x - x0, y - baseline))
    replace_text(image, source, previous, "%s (%s)" % (title(source), _("on a path")), warped)


def polyline_point(points, distances, closed):
    """A function distance -> (x, y, angle). Past an open end it goes on in a straight line."""
    total = distances[-1]
    window = max(1.0, total / 400)           # average the direction a little, or letters would jitter

    def at(d):
        if closed:
            d %= total
        i = min(max(1, bisect.bisect_right(distances, d)), len(points) - 1)
        a, b = points[i - 1], points[i]
        size = max(1e-9, distances[i] - distances[i - 1])
        t = (d - distances[i - 1]) / size
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

    def curve(d):
        x, y = at(d)
        (ax, ay), (bx, by) = at(d - window), at(d + window)
        return x, y, math.atan2(by - ay, bx - ax)
    return curve


def shape_operation(image, config):
    """Join or cut vector layers. The result is traced again, so its curves are very close, not identical."""
    how = config.get_property("operation")
    selected = [layer for layer in selected_in_order(image) if layer.is_vector_layer()]
    if len(selected) < 2:
        raise ValueError(_("Select two or more vector layers."))
    lowest, ops = selected[-1], Gimp.ChannelOps
    parent, position, fill = lowest.get_parent(), image.get_item_position(selected[0]), lowest.get_fill_color()
    names = [layer.get_name() for layer in reversed(selected)]
    w, h = image.get_width(), image.get_height()
    copy = Gimp.Image.new(w, h, Gimp.ImageBaseType.RGB)
    try:
        copy.undo_disable()
        paths = []
        for layer in reversed(selected):     # the lowest one is the shape that the others change
            path = Gimp.Path.new(copy, "shape")
            copy.insert_path(path, None, 0)
            for stroke in layer.get_path().get_strokes():
                kind, points, closed = layer.get_path().stroke_get_points(stroke)
                path.stroke_new_from_points(kind, points, closed)
            paths.append(path)
        # Traced at a larger size, corners stay sharp.
        k = max(1.0, min(4.0, 6000.0 / max(w, h)))
        copy.scale(round(w * k), round(h * k))
        copy.select_item(ops.REPLACE, paths[0])
        for path in paths[1:]:
            if how == "exclude":
                before = Gimp.Selection.save(copy)
                copy.select_item(ops.INTERSECT, path)
                both = Gimp.Selection.save(copy)
                copy.select_item(ops.REPLACE, before)
                copy.select_item(ops.ADD, path)
                copy.select_item(ops.SUBTRACT, both)
            else:
                copy.select_item({"union": ops.ADD, "subtract": ops.SUBTRACT, "intersect": ops.INTERSECT}[how], path)
        if Gimp.Selection.is_empty(copy):
            raise ValueError(_("Nothing would be left of these shapes."))
        blank = Gimp.Layer.new(copy, "blank", copy.get_width(), copy.get_height(), Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
        copy.insert_layer(blank, None, 0)
        before = {path.get_id() for path in copy.get_paths()}
        trace = Gimp.get_pdb().lookup_procedure("plug-in-sel2path")
        options = trace.create_config()
        options.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
        options.set_property("image", copy)
        options.set_core_object_array("drawables", [blank])
        trace.run(options)
        traced = [path for path in copy.get_paths() if path.get_id() not in before]
        strokes = [from_flat(*path.stroke_get_points(s)[1:]) for path in traced for s in path.get_strokes()]
        if not strokes:
            raise ValueError(_("Nothing would be left of these shapes."))
        strokes = transform(strokes, lambda x, y: (x / k, y / k))
    finally:
        copy.delete()
    layer = vector_layer(image, "%s: %s" % (_(OPERATIONS[how]), ", ".join(names))[:60], strokes, fill, parent, position)
    for old in selected:
        old.set_visible(False)
    image.set_selected_layers([layer])


OPERATIONS = {"union": "Unite", "subtract": "Subtract front", "intersect": "Intersect", "exclude": "Exclude overlap"}


def insert_glyphs(image, config):
    layer, _previous = selected_text(image)
    extra, text = config.get_property("text") or "", layer.get_markup()
    if not extra:
        raise ValueError(_("Click the characters you want to add."))
    if text:
        layer.set_markup(markup.append(text, extra))
    else:
        layer.set_text((layer.get_text() or "") + extra)


def count_words(layer, find, match_case):
    text = layer.get_markup()
    words = "".join(markup.TAG.split(text)[::2]) if text else layer.get_text() or ""
    return len(re.findall(re.escape(markup.escape(find) if text else find), words, 0 if match_case else re.IGNORECASE))


def search_note(image, config):
    """How many times the text appears, in words. Returns (count, sentence)."""
    find, match_case = config.get_property("find") or "", config.get_property("match-case")
    if not find:
        return 0, _("Type the text to find.")
    layers = [layer for layer in every_layer(image.get_layers()) if layer.is_text_layer()]
    count = sum(count_words(layer, find, match_case) for layer in layers)
    if count:
        return count, _("Found: %d") % count
    other = sum(count_words(layer, find, False) for layer in layers)
    if other:
        return 0, _("Not found with these exact capitals. Turn off \"Match case\" to find %d.") % other
    return 0, _("That text is not in any text layer.")


def find_and_replace(image, config):
    find, new = config.get_property("find") or "", config.get_property("replace") or ""
    count, note = search_note(image, config)
    if not count:
        raise ValueError(note)
    flags = 0 if config.get_property("match-case") else re.IGNORECASE
    for layer in every_layer(image.get_layers()):
        if layer.is_text_layer() and count_words(layer, find, config.get_property("match-case")):
            escape = markup.escape if layer.get_markup() else str
            change_words(layer, lambda t: re.sub(re.escape(escape(find)), lambda _m: escape(new), t, flags=flags))
    Gimp.message(_("Replaced: %d") % count)


def placeholder_text(image, config):
    layer, _previous = selected_text(image)
    words = ((config.get_property("text") or "").strip() or LOREM).split()
    count = int(config.get_property("words"))
    fixed = has_fixed_box(image, layer)
    replace_words(layer, " ".join((words * (count // len(words) + 1))[:count]))
    x, y = layer.get_offsets()[1:]
    margin = image.get_width() // 20
    if fixed or x + layer.get_width() <= image.get_width():
        return
    # Without a box it would be one endless line: give it one, up to the edge of the image.
    x = min(max(x, margin), image.get_width() // 2)
    width = image.get_width() - x - margin
    layer.resize(width, needed_height(image, layer, width))
    layer.set_offsets(x, y)


def needed_height(image, layer, width):
    """Height that a text takes when it wraps at a width."""
    with trial(image, layer) as probe:
        tall = max(layer.get_height(), 1) * (2 + layer.get_width() * 2 // width) + image.get_height()
        probe.resize(width, tall)
        size, unit = probe.get_font_size()
        return min(tall, math.ceil(bounds(text_strokes(probe.get_image(), probe))[3] - probe.get_offsets()[2] + size * 0.3))


def fit_text(image, config):
    """Largest letters with which the text fits in the selection, or in the image."""
    layer, _previous = selected_text(image)
    if Gimp.Selection.is_empty(image):
        x0, y0, x1, y1 = 0, 0, image.get_width(), image.get_height()
    else:
        x0, y0, x1, y1 = Gimp.Selection.bounds(image)[2:]
    k = 1 - config.get_property("margin") / 50.0
    width, height = max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k))
    fixed = has_fixed_box(image, layer)
    with trial(image, layer) as probe, trial(image, layer) as word:
        if fixed:                            # the outline is not cut, so a low box is enough
            probe.resize(width, 1)
            longest = max((markup.plain(layer.get_markup() or "") or layer.get_text() or "").split(), key=len, default="")
            replace_words(word, longest)
            word.resize(width * 4, 1)

        def fits(scale, done):
            for part in (probe, word) if fixed else (probe,):
                resize_text(part, scale / done)
            if not fixed:
                return probe.get_width() <= width and probe.get_height() <= height
            left, _top, right, _bottom = bounds(text_strokes(word.get_image(), word))
            return right - left <= width and bounds(text_strokes(probe.get_image(), probe))[3] - probe.get_offsets()[2] <= height
        low, high, done = 0.0, 1.0, 1.0
        while high < 4096:                   # find a size that is too large, then close in on the limit
            good, done = fits(high, done), high
            if not good:
                break
            low, high = high, high * 2
        for _step in range(9):
            middle = (low + high) / 2
            good, done = fits(middle, done), middle
            low, high = (middle, high) if good else (low, middle)
    resize_text(layer, max(low, 0.01))
    if fixed:
        layer.resize(width, height)
    layer.set_offsets(round((x0 + x1 - layer.get_width()) / 2), round((y0 + y1 - layer.get_height()) / 2))


FEATURES_MARK = "nortlight-features"
# option: (OpenType names, whether fonts use it by default)
FEATURES = {"ligatures": (("liga", "clig"), True), "decorative": (("dlig",), False), "small-caps": (("smcp",), False),
            "fractions": (("frac",), False), "superscript": (("sups",), False), "ordinals": (("ordn",), False),
            "old-figures": (("onum",), False), "even-figures": (("tnum",), False), "zero": (("zero",), False),
            "swash": (("swsh",), False), "kerning": (("kern",), True)}


def wanted_features(config):
    result = []
    for option, (names, usual) in FEATURES.items():
        if config.get_property(option) != usual:
            result += ["%s=%d" % (name, not usual) for name in names]
    style = int(config.get_property("style"))
    return result + (["ss%02d=1" % style] if style else [])


def give_features(layer, features):
    text = layer.get_markup() or markup.escape(layer.get_text() or "")
    layer.set_markup(markup.set_features(text, features) or text)


def opentype(image, config):
    """GIMP's text tool drops these options when the text is edited, so the layer also remembers them."""
    layer, _previous = selected_text(image)
    features = wanted_features(config)
    give_features(layer, features)
    layer.attach_parasite(Gimp.Parasite.new(FEATURES_MARK, MARK_FLAGS, json.dumps(features).encode()))


def load_features(image, config):
    """Before the dialog opens: the features that the text has now, or had before it was edited."""
    layer, _previous = selected_text(image)
    found, mark = markup.get_features(layer.get_markup()), layer.get_parasite(FEATURES_MARK)
    if not found and mark:
        found = {name: int(number) for name, number in (item.split("=") for item in json.loads(bytes(mark.get_data()).decode()))}
    for option, (names, usual) in FEATURES.items():
        config.set_property(option, bool(found.get(names[0], usual)))
    config.set_property("style", float(next((int(name[2:]) for name in found if re.fullmatch(r"ss\d\d", name)), 0)))


def useful_features(image):
    """Which options change this text with its font, as labels. Most fonts have only a few."""
    layer, _previous = selected_text(image)

    def shape(probe, features):
        give_features(probe, features)
        path = Gimp.Path.new_from_text_layer(probe.get_image(), probe)
        return [[round(v, 1) for v in path.stroke_get_points(s)[1]] for s in path.get_strokes()] if path else []
    with trial(image, layer) as probe:
        change_words(probe, lambda t: t[:60])        # enough to tell, also in a long text
        resize_text(probe, 40.0 / max(1.0, probe.get_font_size()[0]))
        probe.resize(1600, 100)                      # outlines do not need a large box, and it is painted each time
        usual, result = shape(probe, []), []
        labels = {item[1]: item[2] for item in VECTOR_ARGUMENTS["opentype"]}
        for option, (names, on) in FEATURES.items():
            if shape(probe, ["%s=%d" % (name, not on) for name in names]) != usual:
                result.append(_(labels[option]))
        styles = [n for n in range(1, 11) if shape(probe, ["ss%02d=1" % n]) != usual]
    return result + ([_("Alternative style") + " " + ", ".join(map(str, styles))] if styles else [])


# procedure suffix: (submenu, menu label, function, description)
VECTOR_TOOLS = {
    "warp-text":    ("Text", "Warp text...", warp_text, "Bend a text layer; the result is a vector layer"),
    "text-on-path": ("Text", "Text on a path...", text_on_path, "Make a text layer follow a path"),
    "fit-text":     ("Text", "Fit text to the area...", fit_text, "Largest size that fits in the selection or the image"),
    "find-text":    ("Text", "Find and replace text...", find_and_replace, "In every text layer of the image"),
    "placeholder":  ("Text", "Placeholder text...", placeholder_text, "Fill a text layer with sample words"),
    "opentype":     ("Text", "OpenType features...", opentype, "Ligatures, small capitals, fractions and other forms that a font has"),
    "glyphs":       ("Text", "Glyphs...", insert_glyphs, "Special characters; click to add them to the text"),
    "shape-ops":    ("Shapes", "Join or cut shapes...", shape_operation, "Unite, subtract, intersect or exclude vector layers"),
}
VECTOR_ARGUMENTS = {
    "warp-text": [("choice", "style", "Style", {k: k.capitalize() for k in WARPS}, "arc"),
                  ("scale", "bend", "Bend", -100, 100, 40), ("scale", "height", "Taller or flatter", -80, 200, 0)],
    "text-on-path": [("choice", "follow", "Follow", {"arc-up": "Arc upwards", "arc-down": "Arc downwards", "circle": "Circle",
                                                     "wave": "Wave", "path": "The path I drew"}, "arc-up"),
                     ("scale", "position", "Position on the path (%)", 0, 100, 50),
                     ("scale", "distance", "Distance to the path (px)", -200, 200, 0), ("switch", "inside", "Other side", False)],
    "fit-text": [("scale", "margin", "Margin (%)", 0, 40, 5)],
    "find-text": [("text", "find", "Find"), ("text", "replace", "Replace with"), ("switch", "match-case", "Match case", False)],
    "placeholder": [("text", "text", "Your text (empty: Lorem ipsum)"), ("scale", "words", "Words", 1, 300, 30)],
    "opentype": [("switch", "ligatures", "Ligatures", True), ("switch", "decorative", "Decorative ligatures", False),
                 ("switch", "small-caps", "Small capitals", False), ("switch", "fractions", "Fractions", False),
                 ("switch", "superscript", "Superscript", False), ("switch", "ordinals", "Ordinals", False),
                 ("switch", "old-figures", "Old-style figures", False), ("switch", "even-figures", "Figures of the same width", False),
                 ("switch", "zero", "Slashed zero", False), ("switch", "swash", "Swashes", False),
                 ("switch", "kerning", "Kerning", True), ("scale", "style", "Alternative style (0: none)", 0, 20, 0)],
    "glyphs": [("text", "text", "Characters")],
    "shape-ops": [("choice", "operation", "Operation", OPERATIONS, "union")],
}
