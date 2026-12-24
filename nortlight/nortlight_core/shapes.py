# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shapes that remember how they were made, so they can be changed later, and masks made from a path."""
import json
import math

from gi.repository import Gimp

from . import engine
from .engine import MARK_FLAGS, color, every_layer, give_id, layer_id, picked_color, select_layers, without_selection
from .geometry import SHAPES, affine_between, from_flat, regular, round_corners, to_flat, transform
from .i18n import _
from .vectors import drawn_path, vector_layer

SHAPE = "nortlight-shape"                    # parasite: the options a shape was made with
MASK = "nortlight-vector-mask"               # parasite: the path that a mask comes from
SHAPE_NAMES = {"rectangle": "Rectangle", "rounded": "Rounded rectangle", "ellipse": "Ellipse", "polygon": "Polygon",
               "star": "Star", "burst": "Burst", "heart": "Heart", "arrow": "Arrow", "bubble": "Speech bubble",
               "bolt": "Lightning", "check": "Check mark", "cross": "Plus sign", "drop": "Drop"}
NUMBERS = ("points", "inner", "corner", "rotation")


def outline(values):
    """The strokes of a shape around the point 0, 0. values: shape, points, inner, corner, rotation, width, height."""
    points, width, height = int(values["points"]), values["width"], values["height"]
    strokes = [regular(points, values["inner"] / 100.0)] if values["shape"] == "star" else SHAPES[values["shape"]](points)
    strokes = transform(strokes, lambda u, v: ((u - 0.5) * width, (v - 0.5) * height))
    if values["corner"]:
        strokes = [round_corners(s, values["corner"] / 100.0) for s in strokes]
    if values.get("flip"):                   # it was mirrored with GIMP's tools
        strokes = transform(strokes, lambda x, y: (x, -y))
    angle = math.radians(values["rotation"])
    c, s = math.cos(angle), math.sin(angle)
    return transform(strokes, lambda x, y: (x * c - y * s, x * s + y * c))


def options(config):
    return {"shape": config.get_property("shape"), **{name: config.get_property(name) for name in NUMBERS}}


def paint(layer, config):
    """Fill and outline of a shape."""
    line = config.get_property("outline") * engine.preview_scale
    fill = config.get_property("fill") if config.find_property("fill") else True
    if not fill and not line:
        raise ValueError(_("Without a fill, give the shape an outline."))
    layer.set_enable_fill(fill)
    layer.set_fill_color(picked_color(config.get_property("color"), "#c0392b"))
    if line:
        if not layer.get_enable_stroke():
            layer.set_enable_stroke(True)
        layer.set_stroke_color(picked_color(config.get_property("line-color"), "#ffffff"))
    layer.set_stroke_width(line)             # GIMP 3.2 ignores set_enable_stroke(False)


def remember(layer, values):
    layer.attach_parasite(Gimp.Parasite.new(SHAPE, MARK_FLAGS, json.dumps(values).encode()))


def draw_shape(image, config):
    if Gimp.Selection.is_empty(image):
        width = height = min(image.get_width(), image.get_height()) * 0.5
        cx, cy = image.get_width() / 2, image.get_height() / 2
    else:
        x0, y0, x1, y1 = Gimp.Selection.bounds(image)[2:]
        cx, cy, width, height = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0
    values = {**options(config), "width": width, "height": height}
    strokes = transform(outline(values), lambda x, y: (cx + x, cy + y))
    layer = vector_layer(image, _(SHAPE_NAMES[values["shape"]]), strokes, picked_color(config.get_property("color"), "#c0392b"))
    paint(layer, config)
    remember(layer, values)
    image.set_selected_layers([layer])


def selected_shape(image):
    """The selected shape and its options as it is now, also if it was moved, scaled or rotated with GIMP's tools.

    Returns (layer, options, center x, center y).
    """
    layers = image.get_selected_layers()
    mark = layers[0].get_parasite(SHAPE) if len(layers) == 1 and layers[0].is_vector_layer() else None
    if not mark:
        raise ValueError(_("Select a shape made with \"Draw a shape\"."))
    layer, values = layers[0], json.loads(bytes(mark.get_data()).decode())
    path = layer.get_path()
    now = [from_flat(*path.stroke_get_points(s)[1:]) for s in path.get_strokes()]
    before = outline(values)
    a, b, c, d, cx, cy = affine_between([p[1] for s in before for p in s[0]], [p[1] for s in now for p in s[0]])
    # What was done to it since, on top of its own rotation, as a width, a height and an angle.
    angle = math.radians(values["rotation"])
    u, v = math.cos(angle), math.sin(angle)
    right, down = (a * u + b * v, c * u + d * v), (-a * v + b * u, -c * v + d * u)
    if a * d - b * c < 0:
        values["flip"] = not values.get("flip", False)
    values["width"] *= math.hypot(*right)
    values["height"] *= math.hypot(*down)
    values["rotation"] = (math.degrees(math.atan2(right[1], right[0])) + 180) % 360 - 180
    return layer, values, cx, cy


def load_shape(image, config):
    """Before the dialog opens: show the options of the selected shape instead of the last ones used."""
    layer, values, _x, _y = selected_shape(image)
    for name in ("shape", "width", "height", *NUMBERS):
        config.set_property(name, values[name])
    config.set_property("fill", layer.get_enable_fill())
    config.set_property("color", layer.get_fill_color())
    config.set_property("outline", layer.get_stroke_width() if layer.get_enable_stroke() else 0.0)
    config.set_property("line-color", layer.get_stroke_color() if config.get_property("outline") else color("#ffffff"))


def edit_shape(image, config):
    """Change a shape in place: its position, mask, effects and name stay."""
    layer, old, cx, cy = selected_shape(image)
    k = engine.preview_scale
    values = {**options(config), "width": config.get_property("width") * k, "height": config.get_property("height") * k,
              "flip": old.get("flip", False)}
    path = layer.get_path()
    gone = path.get_strokes()
    for stroke in transform(outline(values), lambda x, y: (cx + x, cy + y)):
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, to_flat(stroke), stroke[1])
    for stroke in gone:
        path.remove_stroke(stroke)
    paint(layer, config)
    layer.refresh()
    if layer.get_name().startswith(_(SHAPE_NAMES[old["shape"]])):
        layer.set_name(_(SHAPE_NAMES[values["shape"]]))
    remember(layer, values)


def mask_data(layer):
    mark = layer.get_parasite(MASK)
    return json.loads(bytes(mark.get_data()).decode()) if mark else None


def make_mask(image, layer, path, data):
    """Turn a path into the mask of a layer, instead of the one it has."""
    with without_selection(image):
        image.select_item(Gimp.ChannelOps.REPLACE, path)
        if Gimp.Selection.is_empty(image):  # an open line of two points encloses nothing: the layer would vanish
            raise ValueError(_("The path does not enclose any area. Close it, or give it at least three points."))
        if data["feather"]:
            Gimp.Selection.feather(image, data["feather"] * engine.preview_scale)
        if data["invert"]:
            Gimp.Selection.invert(image)
        if layer.get_mask():
            layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
        layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
        Gimp.Selection.none(image)


def path_of(image, wanted):
    return next((path for path in image.get_paths() if layer_id(path) == wanted), None)


def vector_mask(image, config):
    """A mask with the shape of a path. The path stays, so the mask can be made again after changing it."""
    layers = image.get_selected_layers()
    if len(layers) != 1:
        raise ValueError(_("Select one layer."))
    layer, known = layers[0], mask_data(layers[0])
    path = path_of(image, known["path"]) if known else None
    path = path or drawn_path(image)
    data = {"path": layer_id(path) or give_id(path), "feather": config.get_property("feather"), "invert": config.get_property("invert")}
    make_mask(image, layer, path, data)
    layer.attach_parasite(Gimp.Parasite.new(MASK, MARK_FLAGS, json.dumps(data).encode()))
    image.set_selected_layers([layer])


def update_masks(image, _config):
    """Make the vector masks again, after their paths were changed."""
    selected, count = image.get_selected_layers(), 0
    for layer in every_layer(image.get_layers()):
        data = mask_data(layer)
        path = path_of(image, data["path"]) if data and layer.get_mask() else None
        if path and path.get_strokes():
            try:
                make_mask(image, layer, path, data)
                count += 1
            except ValueError:               # that path no longer encloses anything: its mask stays as it was
                pass
    if not count:
        raise ValueError(_("No layer has a vector mask."))
    select_layers(image, selected)


LOOK = [("scale", "points", "Points or sides", 3, 30, 5), ("scale", "inner", "Inner size of the star (%)", 5, 95, 45),
        ("scale", "corner", "Round corners (%)", 0, 100, 0), ("scale", "rotation", "Rotation", -180, 180, 0)]
LINE = [("color", "color", "Color", "#c0392b"), ("scale", "outline", "Outline (px)", 0, 200, 0),
        ("color", "line-color", "Outline color", "#ffffff")]
SHAPE_TOOLS = {
    "shape":        ("Shapes", "Draw a shape...", draw_shape, "Vector shape in the selection or the center of the image"),
    "edit-shape":   ("Shapes", "Edit shape...", edit_shape, "Change the corners, points, size or colors of a shape that is already drawn"),
    "vector-mask":  ("Layers", "Vector mask...", vector_mask, "Mask with the shape of a path; the path can still be edited"),
    "update-masks": ("Layers", "Update vector masks", update_masks, "After you change a path, make its masks again"),
}
SHAPE_ARGUMENTS = {
    "shape": [("choice", "shape", "Shape", SHAPE_NAMES, "star"), *LOOK, *LINE],
    "edit-shape": [("choice", "shape", "Shape", SHAPE_NAMES, "star"), ("scale", "width", "Width (px)", 1, 20000, 300),
                   ("scale", "height", "Height (px)", 1, 20000, 300), *LOOK, ("switch", "fill", "Fill", True), *LINE],
    "vector-mask": [("scale", "feather", "Soft edges (px)", 0, 200, 0), ("switch", "invert", "Hide the inside", False)],
}
