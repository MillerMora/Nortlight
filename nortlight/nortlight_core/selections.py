# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Selections by tone, color and sharpness."""
import json

from gi.repository import Gegl, Gimp

from .adjustments import COLORS, color_range_layer
from . import engine
from .edges import Edge
from .engine import (add_filter, color, empty_copy, make_free_curve, save_selection, select_layers, shrink, stack, stretch,
                     visible_copy)
from .focus import ALL, Matte, focus_map, is_noisy, resample, sharpness as sharp_parts
from .i18n import _
from .looks import smooth_band
from .pauses import needed
from .regions import Regions
from .sky import Sky

TONES = {"highlights": (0.6, 0.85, 2, 3), "midtones": (0.2, 0.4, 0.6, 0.8), "shadows": (-2, -1, 0.15, 0.4)}


def output_gray(image, build, result="selection", name=""):
    """Turn the gray layer that build(copy, flat) returns into a selection, mask, channel or layer."""
    target = None
    if result == "mask":
        selected = image.get_selected_layers()
        if len(selected) != 1:
            raise ValueError(_("Select one layer."))
        target = selected[0]
    copy, flat = visible_copy(image)
    try:
        gray = build(copy, flat)
        stretch(gray, image.get_width(), image.get_height())
        if result == "layer":
            layer = Gimp.Layer.new_from_drawable(gray, image)
        else:
            # Masks hold linear light, so the same numbers are read as gray and written as light.
            depth = "u8" if image.get_precision() < Gimp.Precision.U16_LINEAR else "u16"
            area = Gegl.Rectangle.new(0, 0, gray.get_width(), gray.get_height())
            values = gray.get_buffer().get(area, 1.0, "Y' " + depth, Gegl.AbyssPolicy.NONE)
    finally:
        copy.delete()
    if result != "layer":
        # Except in ordinary 8-bit images, whose channels hold the same numbers as the gray.
        form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y " + depth
        put_mask(image, values, form, area, target, result, name)
        return
    image.insert_layer(layer, None, 0)
    layer.set_mode(Gimp.LayerMode.NORMAL)
    layer.set_opacity(100)
    layer.set_name(name)
    image.set_selected_layers([layer])


def put_mask(image, values, form, area, target, result, name):
    """Use some gray values as the selection, as a channel or as the mask of a layer."""
    channel = Gimp.Channel.new(image, name or "Mask", area.width, area.height, 50, color("black"))
    buffer = channel.get_buffer()
    buffer.set(area, form, values)
    buffer.flush()
    channel.update(0, 0, area.width, area.height)
    layers = image.get_selected_layers()
    image.insert_channel(channel, None, 0)
    if result == "channel":
        select_layers(image, layers)
        return
    if not target:
        use_selection(image, channel, values)
    else:
        previous = None if Gimp.Selection.is_empty(image) else save_selection(image)
        image.select_item(Gimp.ChannelOps.REPLACE, channel)
        mask = target.create_mask(Gimp.AddMaskType.SELECTION)
        Gimp.Selection.none(image)
        if previous:
            image.select_item(Gimp.ChannelOps.REPLACE, previous)
            image.remove_channel(previous)
        if target.get_mask():
            target.remove_mask(Gimp.MaskApplyMode.DISCARD)
        target.add_mask(mask)
    image.remove_channel(channel)
    select_layers(image, layers)


def use_selection(image, channel, values):
    """Make a channel the selection, and see that it really is: a lost selection means doing the work again."""
    something = values.count(0) < len(values)
    for how in (Gimp.ChannelOps.REPLACE, Gimp.ChannelOps.ADD):
        Gimp.Selection.none(image)
        image.select_item(how, channel)
        if not something or not Gimp.Selection.is_empty(image):
            return
    raise ValueError(_("GIMP did not take the new selection. Try again."))


def skin_layer(copy, flat, reach):
    """White where the color is one that skin can have, from the lightest to the darkest. reach: from 0 to 1."""
    parts = []
    for component, band in (("hue", (0.0, 0.02, 0.085 + 0.05 * reach, 0.13 + 0.05 * reach)),
                            ("hsv-s", (0.11 - 0.1 * reach, 0.23 - 0.1 * reach, 0.5 + 0.2 * reach, 0.65 + 0.2 * reach)),
                            ("hsv-v", (0.14 - 0.12 * reach, 0.32 - 0.28 * reach, 2, 3))):
        layer = flat.copy()
        copy.insert_layer(layer, None, 0)
        add_filter(layer, "gegl:component-extract", "Part", bake=True, component=component, linear=False)
        add_filter(layer, "gimp:curves", "Band", bake=True, curve=make_free_curve(smooth_band(*band)))
        parts.append(layer)
    result = stack(copy, parts[0], parts[1], Gimp.LayerMode.MULTIPLY)
    result = stack(copy, result, parts[2], Gimp.LayerMode.MULTIPLY)
    soft = max(copy.get_width(), copy.get_height()) / 900.0
    add_filter(result, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=soft, std_dev_y=soft)
    return result


def color_range(image, config):
    name, reach = config.get_property("range"), config.get_property("fuzziness") / 100.0

    def build(copy, flat):
        # Noise has every color: without this, grays full of specks would be selected.
        shrink(copy, 2000.0)
        calm = max(copy.get_width(), copy.get_height()) / 1000.0
        add_filter(flat, "gegl:median-blur", "Less noise", bake=True, radius=max(1, round(1.6 * calm)))
        add_filter(flat, "gegl:gaussian-blur", "Less noise", bake=True, std_dev_x=calm, std_dev_y=calm)
        if name in TONES:
            a, b, c, d = TONES[name]
            spread = (reach - 0.4) * 0.35
            layer = flat.copy()
            copy.insert_layer(layer, None, 0)
            add_filter(layer, "gimp:desaturate", "Tones", bake=True, mode=Gimp.DesaturateMode.LUMA)
            add_filter(layer, "gimp:curves", "Range", bake=True,
                       curve=make_free_curve(smooth_band(a - spread, b - spread, c + spread, d + spread)))
            return layer
        if name == "skin":
            return skin_layer(copy, flat, reach)
        weight = color_range_layer(copy, flat, name)
        # Almost no gray is perfectly gray, so a faint tint does not count.
        faint, gain = 0.17 - 0.15 * reach, 1.5 + 9.0 * reach
        add_filter(weight, "gimp:curves", "Gain", bake=True, curve=make_free_curve(lambda x: max(0.0, x - faint) * gain))
        return weight
    output_gray(image, build)


def detail_at(copy, flat, inner, outer, width, height):
    """Strength of the detail between two sizes, as numbers from 0 to 1 in a small grid."""
    layer = flat.copy()
    copy.insert_layer(layer, None, 0)
    add_filter(layer, "gegl:gaussian-blur", "Less noise", bake=True, std_dev_x=inner, std_dev_y=inner)
    add_filter(layer, "gegl:high-pass", "Detail", bake=True, std_dev=outer, contrast=1.0)
    add_filter(layer, "gimp:curves", "Strength", bake=True, curve=make_free_curve(lambda x: min(1.0, abs(x - 0.5) * 8)))
    values = color_values(layer, width, height)[0]
    copy.remove_layer(layer)
    return values


def color_values(layer, width, height):
    """Red, green and blue of a small version of the layer, as three lists of numbers from 0 to 1."""
    pixbuf = layer.get_thumbnail(width, height, Gimp.PixbufTransparency.KEEP_ALPHA)
    data, step, row = pixbuf.get_pixels(), pixbuf.get_n_channels(), pixbuf.get_rowstride()
    # GIMP may round the size of a thumbnail differently: read it cell by cell.
    xs = [min(pixbuf.get_width() - 1, x) * step for x in range(width)]
    ys = [min(pixbuf.get_height() - 1, y) * row for y in range(height)]
    return [[data[y + x + c] / 255.0 for y in ys for x in xs] for c in range(3)]


def grid_of(copy, side):
    k = min(1.0, side / max(copy.get_width(), copy.get_height()))
    return max(4, round(copy.get_width() * k)), max(4, round(copy.get_height() * k))


class Study:
    """Everything that is found out about a photo once, however many times the options change afterwards."""
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def __init__(self, image, quick=False):
        """quick: only for strokes, where it does not matter what is in focus."""
        self.quick = quick
        copy, photo = visible_copy(image)
        try:
            shrink(copy, 1000.0)
            self.grid = grid_of(copy, 420.0)
            self.colors = color_values(photo, *self.grid)
            self.small = grid_of(copy, 300.0)
            self.small_colors = color_values(photo, *self.small)
            if copy.get_precision() != Gimp.Precision.FLOAT_NON_LINEAR:      # the detail is faint: 8 bits would lose it
                copy.convert_precision(Gimp.Precision.FLOAT_NON_LINEAR)
            tones = copy.flatten()
            add_filter(tones, "gimp:desaturate", "Tones", bake=True, mode=Gimp.DesaturateMode.LUMA)
            self.fine = detail_at(copy, tones, 0.8, 1.6, *self.grid)
            self.coarse = None if quick else detail_at(copy, tones, 2.0, 5.0, *self.grid)
        finally:
            copy.delete()
        self.noisy = is_noisy(self.fine)
        self.sky = self.regions = None
        self.rough, self.matte = (None, None), (None, None)      # the last ones, each with its options

    def patches(self):
        with needed():
            if self.regions is None and self.quick:
                self.regions = Regions(self.small_colors, *self.small)
            elif self.regions is None:
                sharp, blurred = sharp_parts(self.fine, self.coarse, *self.grid)
                self.regions = Regions(self.small_colors, *self.small, resample(sharp, *self.grid, *self.small), blurred)
        return self.regions

    def choose(self, config):
        """The rough selection; for what is blurred, still what is sharp. Returns (cells, width, height, whether they are already on the border)."""
        options = self.options(config)
        if self.rough[0] != options:
            self.rough = options, self.find(config)
        return self.rough[1]

    @staticmethod
    def options(config):
        mode = mode_of(config)
        if mode == "quick":
            return mode, config.get_property("strokes"), reach_of_strokes(config)
        return mode, config.get_property("strokes"), mode != "subject" and config.get_property("sensitivity")

    def find(self, config):
        strokes = read_strokes(config)
        score = None
        if mode_of(config) == "quick":
            regions = self.patches()
            return regions.cells(regions.quick(*regions.marked(strokes), reach_of_strokes(config) / 100.0)), *self.small, True
        if mode_of(config) == "blurred":     # what stays in the blurred part goes out of the sharp one
            strokes = [{**s, "keep": not s["keep"]} for s in strokes]
        if mode_of(config) != "subject":
            cells = focus_map(self.fine, self.coarse, *self.grid, config.get_property("sensitivity") / 100.0)
            if not strokes:
                return cells, *self.grid, False
            score = self.patches().of_cells([float(c) for c in resample(cells, *self.grid, *self.small)])
        regions = self.patches()
        return regions.cells(regions.select(*regions.marked(strokes), score)), *self.small, True

    def alpha(self, config, pixels, columns, rows, part=ALL):
        """The selection for a photo of any size, or for a part of it: one byte per pixel. pixels: three bytes per pixel.

        None if a part cannot be known by itself: what is a sky is seen in the whole photo.
        """
        cells, width, height, exact = self.choose(config)
        if self.matte[0] != self.rough[0]:
            self.matte = self.rough[0], self.outline(cells, width, height, exact)
        alpha = self.matte[1].alpha(pixels, columns, rows, part)
        if mode_of(config) in ("sharp", "blurred") and config.get_property("no-sky"):
            self.sky = self.sky or Sky(self.colors, *self.grid)
            if self.sky.found and part != ALL:
                return None
            if self.sky.found:
                alpha = self.sky.remove_loose(self.sky.remove(alpha, pixels, columns, rows), columns, rows)
        return bytes(alpha).translate(OPPOSITE) if mode_of(config) == "blurred" else alpha

    def outline(self, cells, width, height, exact):
        side = self.small if exact else (max(4, width * 256 // max(width, height)), max(4, height * 256 // max(width, height)))
        return Matte([resample(c, *self.small, *side) for c in self.small_colors], resample(cells, width, height, *side), *side, exact)


def reach_of_strokes(config):
    return config.get_property("reach") if config.find_property("reach") else 50


class Strokes:
    """The options of a quick selection, for other tools where one can paint."""
    def __init__(self, strokes):
        self.values = {"strokes": strokes, "reach": 35, "feather": 0}

    def find_property(self, name):
        return name in self.values

    def get_property(self, name):
        return self.values[name]


OPPOSITE = bytes(range(255, -1, -1))


def mode_of(config):
    """The main subject is now in Select subject. Only the actions recorded before still ask for it here."""
    if not config.find_property("mode"):
        return "quick"
    return "subject" if config.get_property("mode") == "subject" else config.get_property("area")


def load_focus(_image, config):
    config.set_property("mode", "")


def read_strokes(config):
    try:
        return [s for s in json.loads(config.get_property("strokes") or "[]") if s["points"]]
    except (ValueError, KeyError, TypeError):
        return []


def photo_bytes(layer):
    area = Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height())
    return layer.get_buffer().get(area, 1.0, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP)


def focus_area(image, config):
    """Select what is in focus, what is blurred, or what was painted. See regions.py, focus.py and sky.py."""
    if mode_of(config) == "quick" and not any(s["keep"] for s in read_strokes(config)):
        raise ValueError(_("Paint over what you want to select."))
    study = Study.ready or Study(image, mode_of(config) == "quick")

    def build(copy, flat):
        shrink(copy, 2000.0)
        columns, rows = copy.get_width(), copy.get_height()
        if study.noisy:
            add_filter(flat, "gegl:median-blur", "Less noise", bake=True, radius=1)
        alpha = study.alpha(config, photo_bytes(flat), columns, rows)
        layer = layer_of(copy, [alpha] * 3, columns, rows)
        if mode_of(config) in ("quick", "subject"):          # single pixels that color got wrong along the border
            add_filter(layer, "gegl:median-blur", "Clean", bake=True, radius=1)
        soft = config.get_property("feather") / 100.0 * max(columns, rows) / 50.0
        if soft > 0.3:
            add_filter(layer, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=soft, std_dev_y=soft)
        return layer
    before = None
    if config.find_property("add") and config.get_property("add") and not Gimp.Selection.is_empty(image):
        before = save_selection(image)
    output_gray(image, build)
    if before:
        image.select_item(Gimp.ChannelOps.ADD, before)
        image.remove_channel(before)


def layer_of(image, channels, columns, rows):
    """A layer on top with these values: red, green and blue as bytes, one per pixel."""
    layer = Gimp.Layer.new(image, "Values", columns, rows, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    buffer, data = layer.get_buffer(), bytearray(3 * columns * rows)
    data[0::3], data[1::3], data[2::3] = channels
    buffer.set(Gegl.Rectangle.new(0, 0, columns, rows), "R'G'B' u8", bytes(data))
    buffer.flush()
    layer.update(0, 0, columns, rows)
    return layer


def rough_selection(image):
    """What has to be refined: the selection or, without one, the mask of the selected layer.

    Returns a function (left, top, width, height, columns, rows) that gives a grid of numbers from 0 to 1.
    """
    if not Gimp.Selection.is_empty(image):
        item, dx, dy = image.get_selection(), 0, 0
    else:
        selected = image.get_selected_layers()
        item = selected[0].get_mask() if len(selected) == 1 else None
        if not item:
            raise ValueError(_("Select something first, or choose a layer that has a mask."))
        dx, dy = selected[0].get_offsets()[1:]
    form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8"
    buffer = item.get_buffer()

    def read(left, top, width, height, columns, rows):
        area = Gegl.Rectangle.new(left - dx, top - dy, width, height)
        data = buffer.get(area, 1.0, form, Gegl.AbyssPolicy.NONE)
        xs = [min(width - 1, int((x + 0.5) * width / columns)) for x in range(columns)]
        lines = (min(height - 1, int((y + 0.5) * height / rows)) * width for y in range(rows))
        return [data[line + x] / 255.0 for line in lines for x in xs]
    return read


EDGES = {}                                   # borders already studied while a dialog is open, by size and reach


def refine_edge(image, config):
    """Find the exact border of a rough selection, also through hair. See edges.py."""
    read, result = rough_selection(image), config.get_property("result")
    width, height = image.get_width(), image.get_height()
    # Only the area of the selection is studied: the smaller it is, the finer the detail.
    k = min(1.0, 400.0 / max(width, height))
    columns, rows = max(4, round(width * k)), max(4, round(height * k))
    rough = read(0, 0, width, height, columns, rows)
    xs = [i % columns for i, v in enumerate(rough) if v > 0.5]
    ys = [i // columns for i, v in enumerate(rough) if v > 0.5]
    if not xs:
        raise ValueError(_("Select something first, or choose a layer that has a mask."))
    size = (max(max(xs) - min(xs), max(ys) - min(ys)) + 1) / k
    reach = max(1.0, config.get_property("width") / 100.0 * 0.1 * size)
    margin = 0.15 * size + 8
    left, top = max(0, int(min(xs) / k - margin)), max(0, int(min(ys) / k - margin))
    right = min(width, int((max(xs) + 1) / k + margin) + 1)
    bottom = min(height, int((max(ys) + 1) / k + margin) + 1)
    found = {}

    def build(copy, _flat):
        copy.crop(right - left, bottom - top, left, top)
        shrink(copy, 2000.0)
        flat = copy.get_layers()[0]
        w, h = copy.get_width(), copy.get_height()
        # A preview is smaller, and its draft much more so: they do not show what the largest grid adds.
        side = 420.0 if engine.preview_scale == 1.0 else 300.0 if max(w, h) > 320 else 150.0
        grid = grid_of(copy, side)
        cells = max(1, round(reach * max(grid) / max(right - left, bottom - top)))
        key = (width, height, cells)
        if key not in EDGES:
            rough = read(left, top, right - left, bottom - top, *grid)
            EDGES[key] = Edge(color_values(flat, *grid), rough, *grid, cells)
        edge = found["edge"] = EDGES[key]
        layer = layer_of(copy, [edge.alpha(photo_bytes(flat), w, h)] * 3, w, h)
        smooth = config.get_property("smooth") / 100.0 * max(w, h) / 120.0
        if smooth > 0.2:
            add_filter(layer, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=smooth, std_dev_y=smooth)
        shift, steep = config.get_property("shift") / 100.0 * 0.45, 2.5 if smooth > 0.2 else 1.0
        if shift or steep > 1.0:
            add_filter(layer, "gimp:curves", "Border", bake=True,
                       curve=make_free_curve(lambda x: 0.0 if x <= 0 else (x - 0.5 + shift) * steep / (1 - abs(shift)) + 0.5))
        soft = config.get_property("feather") / 100.0 * max(w, h) / 50.0
        if soft > 0.3:
            add_filter(layer, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=soft, std_dev_y=soft)
        stretch(layer, right - left, bottom - top)
        Gimp.context_push()
        Gimp.context_set_background(color("black"))
        layer.resize(width, height, left, top)
        Gimp.context_pop()
        return layer
    if result != "layer":
        output_gray(image, build, result)
        return
    source = image.get_selected_layers()
    output_gray(image, build)
    cut_out(image, source, found["edge"], (left, top, right, bottom))


def cut_out(image, source, edge, area):
    """A new layer with the selection as its mask, where the border no longer has the color of the old background."""
    left, top, right, bottom = area
    single = len(source) == 1 and not source[0].is_group()
    bench = empty_copy(image)
    try:
        if single:
            layer = Gimp.Layer.new_from_drawable(source[0], bench)
            bench.insert_layer(layer, None, 0)
            if layer.get_mask():
                layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
        else:
            layer = Gimp.Layer.new_from_visible(image, bench, "Visible")
            bench.insert_layer(layer, None, 0)
        if hasattr(layer, "merge_filters"):
            layer.merge_filters()
        layer.set_mode(Gimp.LayerMode.NORMAL)
        layer.set_opacity(100)
        # Under each transparent pixel goes the color that the subject has nearby.
        front = layer_of(bench, [bytes(min(255, max(0, round(v * 255))) for v in c) for c in edge.front], *edge.small)
        stretch(front, right - left, bottom - top)
        front.set_offsets(left, top)
        area = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
        ordinary = image.get_precision() == Gimp.Precision.U8_NON_LINEAR
        form = "Y' u8" if ordinary else "Y u8"
        values = image.get_selection().get_buffer().get(area, 1.0, form, Gegl.AbyssPolicy.NONE)
        put_mask(bench, values.translate(bytes(range(255, -1, -1))), form, area, front, "mask", "")
        layer = bench.merge_down(front, Gimp.MergeType.CLIP_TO_BOTTOM_LAYER)
        layer = Gimp.Layer.new_from_drawable(layer, image)
    finally:
        bench.delete()
    image.insert_layer(layer, source[0].get_parent() if single else None, image.get_item_position(source[0]) if single else 0)
    layer.set_name(_("Cutout"))
    if not layer.has_alpha():
        layer.add_alpha()
    layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
    Gimp.Selection.none(image)
    for old in source:                       # the original stays below, hidden
        old.set_visible(False)
    image.set_selected_layers([layer])


def sharpness(layer, area, rest=1.0):
    """Turn a layer into a map of its fine detail, averaged over an area in pixels.

    rest: how many times smaller the map can be. The area is then counted in pixels of the map.
    """
    add_filter(layer, "gimp:desaturate", "Tones", bake=True, mode=Gimp.DesaturateMode.LUMA)
    add_filter(layer, "gegl:high-pass", "Detail", bake=True, std_dev=2.0, contrast=1.0)
    add_filter(layer, "gimp:curves", "Strength", bake=True, curve=make_free_curve(lambda x: min(1.0, abs(x - 0.5) * 4)))
    if rest > 1.0:
        stretch(layer, max(1, round(layer.get_width() / rest)), max(1, round(layer.get_height() / rest)))
    add_filter(layer, "gegl:gaussian-blur", "Average", bake=True, std_dev_x=area / 2, std_dev_y=area / 2)
    return layer


SELECTION_TOOLS = {
    "color-range": ("Selection", "Color range...", color_range, "Select highlights, midtones, shadows, skin or one color"),
    "focus-area":  ("Selection", "Focus area...", focus_area, "Select what is in focus, or what is blurred"),
    "quick-select": ("Selection", "Quick selection...", focus_area, "Paint over something and it finds its border"),
    "refine-edge": ("Selection", "Refine edge and hair...", refine_edge, "Find the exact border of a rough selection or mask"),
}
SELECTION_ARGUMENTS = {
    "quick-select": [("scale", "reach", "How far each stroke reaches", 0, 100, 50), ("scale", "feather", "Soft edges", 0, 100, 0),
                     ("switch", "add", "Add to the current selection", False), ("memo", "strokes", "Brush strokes")],
    "refine-edge": [("scale", "width", "Width of the border (more for hair)", 1, 100, 30), ("scale", "smooth", "Smooth outline", 0, 100, 0),
                    ("scale", "shift", "Shrink or grow", -100, 100, 0), ("scale", "feather", "Soft edges", 0, 100, 0),
                    ("choice", "result", "Result", {"selection": "Selection", "mask": "Mask of the selected layer",
                                                    "layer": "New layer with clean colors"}, "selection")],
    "color-range": [("choice", "range", "Select", {"highlights": "Highlights", "midtones": "Midtones", "shadows": "Shadows",
                                                   "skin": "Skin tones", **{c: c.capitalize() for c in COLORS}}, "highlights"),
                    ("scale", "fuzziness", "Fuzziness", 0, 100, 40)],
    "focus-area": [("choice", "area", "Select", {"sharp": "Everything in focus", "blurred": "Everything out of focus"}, "sharp"),
                   ("scale", "feather", "Soft edges", 0, 100, 0),
                   ("scale", "sensitivity", "Sensitivity", 0, 100, 80),
                   ("switch", "no-sky", "Count the sky as out of focus", True), ("memo", "strokes", "Brush strokes"), ("memo", "mode", "Select")],
}
