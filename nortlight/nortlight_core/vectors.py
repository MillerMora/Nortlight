# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Text and shapes made of outlines: warp text, text on a path, shapes, and text helpers."""
import bisect
import math
import re

from gi.repository import Gimp

from . import engine
from .engine import every_layer, give_id, layer_id, picked_color, selected_in_order
from .geometry import (SHAPES, WARPS, along_curve, bounds, from_flat, subdivide, to_flat, transform,
                       warp_function)
from .i18n import _

SOURCE = "nortlight-source"                  # parasite: which text layer an outline was made from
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


def text_strokes(image, layer):
    """Outline of a text layer, in image coordinates."""
    path = Gimp.Path.new_from_text_layer(image, layer)
    strokes = [from_flat(*path.stroke_get_points(s)[1:]) for s in path.get_strokes()]
    if not strokes:
        raise ValueError(_("The text layer is empty."))
    return strokes


def vector_layer(image, name, strokes, fill, parent=None, position=0):
    path = Gimp.Path.new(image, name)
    image.insert_path(path, None, 0)
    path.attach_parasite(Gimp.Parasite.new(SOURCE, Gimp.PARASITE_PERSISTENT, b"0"))
    for stroke in strokes:
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, to_flat(stroke), stroke[1])
    layer = Gimp.VectorLayer.new(image, path)
    image.insert_layer(layer, parent, position)
    layer.set_name(name)
    layer.set_enable_fill(True)
    layer.set_fill_color(fill)
    layer.set_stroke_width(0.0)              # GIMP 3.2 ignores set_enable_stroke(False)
    layer.refresh()
    return layer


def replace_text(image, source, previous, name, strokes):
    """Show the outline instead of its text. The text layer stays hidden, to edit it and apply again."""
    parent, position = source.get_parent(), image.get_item_position(source)
    if previous:
        position = image.get_item_position(previous)
        parent = previous.get_parent()
        image.remove_layer(previous)
    layer = vector_layer(image, name, strokes, source.get_color(), parent, position)
    layer.attach_parasite(Gimp.Parasite.new(SOURCE, Gimp.PARASITE_PERSISTENT, (layer_id(source) or give_id(source)).encode()))
    source.set_visible(False)
    image.set_selected_layers([layer])


def title(source):
    words = (source.get_text() or source.get_name()).replace("\n", " ")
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
    warped = transform([subdivide(s, 6) for s in strokes], move)
    replace_text(image, source, previous, "%s (%s)" % (title(source), _(style.capitalize())), warped)


def drawn_path(image):
    """The selected path, or the newest one, leaving out the outlines that Nortlight made."""
    for paths in (image.get_selected_paths(), image.get_paths()):
        for path in paths:
            if path.get_strokes() and not path.get_parasite(SOURCE):
                return path
    raise ValueError(_("Draw a path with the Paths tool first."))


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
    points = path_points(image)
    closed = math.dist(points[0], points[-1]) < 0.01
    distances = [0.0]
    for a, b in zip(points, points[1:]):
        distances.append(distances[-1] + math.dist(a, b))
    length = distances[-1]
    strokes = text_strokes(image, source)
    x0, _y0, x1, _y1 = bounds(strokes)
    baseline = source.get_offsets()[2] + ascent(image, source) + config.get_property("distance") * engine.preview_scale
    start = max(0.0, length - (x1 - x0)) * config.get_property("position") / 100.0
    curve = polyline_point(points, distances, closed)
    if config.get_property("inside"):        # run backwards, so the letters stand on the other side
        forward = curve

        def curve(d):
            x, y, angle = forward(length - d)
            return x, y, angle + math.pi
    fn = along_curve(curve, start)
    warped = transform([subdivide(s, 4) for s in strokes], lambda x, y: fn(x - x0, y - baseline))
    replace_text(image, source, previous, "%s (%s)" % (title(source), _("on a path")), warped)


def ascent(image, source):
    """Height of the baseline inside the text layer: the feet of an H, which has no tail."""
    probe = source.copy()
    image.insert_layer(probe, None, 0)
    try:
        probe.set_text("H")
        return bounds(text_strokes(image, probe))[3] - probe.get_offsets()[2]
    finally:
        image.remove_layer(probe)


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


def draw_shape(image, config):
    kind = config.get_property("shape")
    empty = Gimp.Selection.is_empty(image)
    if empty:
        side = min(image.get_width(), image.get_height()) * 0.5
        x, y = (image.get_width() - side) / 2, (image.get_height() - side) / 2
        w = h = side
    else:
        x0, y0, x1, y1 = Gimp.Selection.bounds(image)[2:]
        x, y, w, h = x0, y0, x1 - x0, y1 - y0
    strokes = transform(SHAPES[kind](int(config.get_property("points"))), lambda u, v: (x + u * w, y + v * h))
    layer = vector_layer(image, _(SHAPE_NAMES[kind]), strokes, picked_color(config.get_property("color"), "#c0392b"))
    image.set_selected_layers([layer])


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
    extra = config.get_property("text") or ""
    markup = layer.get_markup()
    if markup:
        end = markup.rfind("</markup>")
        extra = extra.replace("&", "&amp;").replace("<", "&lt;")
        layer.set_markup(markup[:end] + extra + markup[end:] if end >= 0 else markup + extra)
    else:
        layer.set_text((layer.get_text() or "") + extra)


def swap_words(text, find, new, match_case):
    """Replace in plain text or in Pango markup, leaving the tags alone. Returns (text, count)."""
    flags = 0 if match_case else re.IGNORECASE
    total = 0
    pieces = re.split(r"(<[^>]*>)", text) if text.lstrip().startswith("<") else [text]
    for i, piece in enumerate(pieces):
        if not piece.startswith("<"):
            pieces[i], count = re.subn(re.escape(find), lambda _m: new, piece, flags=flags)
            total += count
    return "".join(pieces), total


def find_and_replace(image, config):
    find, new = config.get_property("find") or "", config.get_property("replace") or ""
    if not find:
        raise ValueError(_("Type the text to find."))

    def escape(text):
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    total = 0
    for layer in every_layer(image.get_layers()):
        if not layer.is_text_layer():
            continue
        markup = layer.get_markup()
        if markup:
            text, count = swap_words(markup, escape(find), escape(new), config.get_property("match-case"))
            if count:
                layer.set_markup(text)
        else:
            text, count = swap_words(layer.get_text() or "", find, new, config.get_property("match-case"))
            if count:
                layer.set_text(text)
        total += count
    Gimp.message(_("Replaced: %d") % total)


def placeholder_text(image, config):
    layer, _previous = selected_text(image)
    words = ((config.get_property("text") or "").strip() or LOREM).split()
    count = int(config.get_property("words"))
    layer.set_text(" ".join((words * (count // len(words) + 1))[:count]))


def fit_text(image, config):
    """Largest font size with which the text fits in the selection, or in the image."""
    layer, _previous = selected_text(image)
    if Gimp.Selection.is_empty(image):
        x0, y0, x1, y1 = 0, 0, image.get_width(), image.get_height()
    else:
        x0, y0, x1, y1 = Gimp.Selection.bounds(image)[2:]
    k = 1 - config.get_property("margin") / 50.0
    width, height = max(1, (x1 - x0) * k), max(1, (y1 - y0) * k)
    pixel = Gimp.Unit.pixel()
    low, high = 1.0, 2.0 * height
    for _step in range(14):
        size = (low + high) / 2
        layer.set_font_size(size, pixel)
        if layer.get_width() <= width and layer.get_height() <= height:
            low = size
        else:
            high = size
    layer.set_font_size(low, pixel)
    layer.set_offsets(round((x0 + x1 - layer.get_width()) / 2), round((y0 + y1 - layer.get_height()) / 2))


SHAPE_NAMES = {"rectangle": "Rectangle", "rounded": "Rounded rectangle", "ellipse": "Ellipse", "polygon": "Polygon",
               "star": "Star", "burst": "Burst", "heart": "Heart", "arrow": "Arrow", "bubble": "Speech bubble",
               "bolt": "Lightning", "check": "Check mark", "cross": "Plus sign", "drop": "Drop"}

# procedure suffix: (submenu, menu label, function, description)
VECTOR_TOOLS = {
    "warp-text":    ("Text", "Warp text...", warp_text, "Bend a text layer; the result is a vector layer"),
    "text-on-path": ("Text", "Text on a path...", text_on_path, "Make a text layer follow a path"),
    "fit-text":     ("Text", "Fit text to the area...", fit_text, "Largest size that fits in the selection or the image"),
    "find-text":    ("Text", "Find and replace text...", find_and_replace, "In every text layer of the image"),
    "placeholder":  ("Text", "Placeholder text...", placeholder_text, "Fill a text layer with sample words"),
    "glyphs":       ("Text", "Glyphs...", insert_glyphs, "Special characters; click to add them to the text"),
    "shape-ops":    ("Shapes", "Join or cut shapes...", shape_operation, "Unite, subtract, intersect or exclude vector layers"),
    "shape":        ("Shapes", "Draw a shape...", draw_shape, "Vector shape in the selection or the center of the image"),
}
VECTOR_ARGUMENTS = {
    "warp-text": [("choice", "style", "Style", {k: k.capitalize() for k in WARPS}, "arc"),
                  ("scale", "bend", "Bend", -100, 100, 40), ("scale", "height", "Taller or flatter", -80, 200, 0)],
    "text-on-path": [("scale", "position", "Position on the path (%)", 0, 100, 50),
                     ("scale", "distance", "Distance to the path (px)", -200, 200, 0), ("switch", "inside", "Other side", False)],
    "fit-text": [("scale", "margin", "Margin (%)", 0, 40, 5)],
    "find-text": [("text", "find", "Find"), ("text", "replace", "Replace with"), ("switch", "match-case", "Match case", False)],
    "placeholder": [("text", "text", "Your text (empty: Lorem ipsum)"), ("scale", "words", "Words", 1, 300, 30)],
    "glyphs": [("text", "text", "Characters")],
    "shape-ops": [("choice", "operation", "Operation", OPERATIONS, "union")],
    "shape": [("choice", "shape", "Shape", SHAPE_NAMES, "star"), ("scale", "points", "Points or sides", 3, 30, 5),
              ("color", "color", "Color", "#c0392b")],
}
