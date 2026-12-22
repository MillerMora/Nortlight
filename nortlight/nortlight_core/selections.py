# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Selections by tone, color and sharpness."""
import json

from gi.repository import Gegl, Gimp

from .adjustments import COLORS, color_range_layer
from .engine import add_filter, color, make_free_curve, shrink, stack, stretch, visible_copy
from .focus import Matte, focus_map, is_noisy, resample, sharpness as sharp_parts
from .i18n import _
from .looks import smooth_band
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
        image.set_selected_layers(layers)
        return
    if not target:
        image.select_item(Gimp.ChannelOps.REPLACE, channel)
    else:
        previous = None if Gimp.Selection.is_empty(image) else Gimp.Selection.save(image)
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
    image.set_selected_layers(layers)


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
            parts = []
            for component, band in (("hue", (0.0, 0.02, 0.085 + 0.05 * reach, 0.13 + 0.05 * reach)),
                                    ("hsv-s", (0.15, 0.27, 0.5 + 0.2 * reach, 0.65 + 0.2 * reach)),
                                    ("hsv-v", (0.2, 0.4, 2, 3))):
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

    def __init__(self, image):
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
            self.fine, self.coarse = (detail_at(copy, tones, *sizes, *self.grid) for sizes in ((0.8, 1.6), (2.0, 5.0)))
        finally:
            copy.delete()
        self.noisy = is_noisy(self.fine)
        self.sky = self.regions = None
        self.rough, self.matte = (None, None), (None, None)      # the last ones, each with its options

    def patches(self):
        if self.regions is None:
            sharp, blurred = sharp_parts(self.fine, self.coarse, *self.grid)
            self.regions = Regions(self.small_colors, *self.small, resample(sharp, *self.grid, *self.small), blurred)
        return self.regions

    def choose(self, config):
        """The rough selection. Returns (cells, width, height, whether they are already on the border)."""
        options = self.options(config)
        if self.rough[0] != options:
            self.rough = options, self.find(config)
        return self.rough[1]

    @staticmethod
    def options(config):
        mode = config.get_property("mode")
        return mode, config.get_property("strokes"), mode == "sharp" and config.get_property("sensitivity")

    def find(self, config):
        strokes = read_strokes(config)
        score = None
        if config.get_property("mode") == "sharp":
            cells = focus_map(self.fine, self.coarse, *self.grid, config.get_property("sensitivity") / 100.0)
            if not strokes:
                return cells, *self.grid, False
            score = self.patches().of_cells([float(c) for c in resample(cells, *self.grid, *self.small)])
        regions = self.patches()
        return regions.cells(regions.select(*regions.marked(strokes), score)), *self.small, True

    def alpha(self, config, pixels, columns, rows):
        """The selection for a photo of any size: one byte per pixel. pixels: three bytes per pixel."""
        cells, width, height, exact = self.choose(config)
        if self.matte[0] != self.rough[0]:
            self.matte = self.rough[0], self.outline(cells, width, height, exact)
        alpha = self.matte[1].alpha(pixels, columns, rows)
        if config.get_property("mode") == "sharp" and config.get_property("no-sky"):
            self.sky = self.sky or Sky(self.colors, *self.grid)
            if self.sky.found:
                alpha = self.sky.remove_loose(self.sky.remove(alpha, pixels, columns, rows), columns, rows)
        return alpha

    def outline(self, cells, width, height, exact):
        side = self.small if exact else (max(4, width * 256 // max(width, height)), max(4, height * 256 // max(width, height)))
        return Matte([resample(c, *self.small, *side) for c in self.small_colors], resample(cells, width, height, *side), *side, exact)


def read_strokes(config):
    try:
        return [s for s in json.loads(config.get_property("strokes") or "[]") if s["points"]]
    except (ValueError, KeyError, TypeError):
        return []


def photo_bytes(layer):
    area = Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height())
    return layer.get_buffer().get(area, 1.0, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP)


def focus_area(image, config):
    """Select the subject, or everything in focus. See regions.py, focus.py and sky.py."""
    study = Study.ready or Study(image)

    def build(copy, flat):
        shrink(copy, 2000.0)
        columns, rows = copy.get_width(), copy.get_height()
        if study.noisy:
            add_filter(flat, "gegl:median-blur", "Less noise", bake=True, radius=1)
        alpha = study.alpha(config, photo_bytes(flat), columns, rows)
        layer = Gimp.Layer.new(copy, "Mask", columns, rows, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        copy.insert_layer(layer, None, 0)
        buffer, data = layer.get_buffer(), bytearray(3 * len(alpha))
        data[0::3] = data[1::3] = data[2::3] = alpha
        buffer.set(Gegl.Rectangle.new(0, 0, columns, rows), "R'G'B' u8", bytes(data))
        buffer.flush()
        layer.update(0, 0, columns, rows)
        if config.get_property("mode") == "subject":     # single pixels that color got wrong along the border
            add_filter(layer, "gegl:median-blur", "Clean", bake=True, radius=1)
        soft = config.get_property("feather") / 100.0 * max(columns, rows) / 50.0
        if soft > 0.3:
            add_filter(layer, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=soft, std_dev_y=soft)
        return layer
    output_gray(image, build)


def sharpness(layer, area):
    """Turn a layer into a map of its fine detail, averaged over an area in pixels."""
    add_filter(layer, "gimp:desaturate", "Tones", bake=True, mode=Gimp.DesaturateMode.LUMA)
    add_filter(layer, "gegl:high-pass", "Detail", bake=True, std_dev=2.0, contrast=1.0)
    add_filter(layer, "gimp:curves", "Strength", bake=True, curve=make_free_curve(lambda x: min(1.0, abs(x - 0.5) * 4)))
    add_filter(layer, "gegl:gaussian-blur", "Average", bake=True, std_dev_x=area / 2, std_dev_y=area / 2)
    return layer


SELECTION_TOOLS = {
    "color-range": ("Selection", "Color range...", color_range, "Select highlights, midtones, shadows, skin or one color"),
    "focus-area":  ("Selection", "Focus area...", focus_area, "Select the subject or what is in focus, and correct it with a brush"),
}
SELECTION_ARGUMENTS = {
    "color-range": [("choice", "range", "Select", {"highlights": "Highlights", "midtones": "Midtones", "shadows": "Shadows",
                                                   "skin": "Skin tones", **{c: c.capitalize() for c in COLORS}}, "highlights"),
                    ("scale", "fuzziness", "Fuzziness", 0, 100, 40)],
    "focus-area": [("choice", "mode", "Select", {"subject": "The main subject", "sharp": "Everything in focus"}, "subject"),
                   ("scale", "feather", "Soft edges", 0, 100, 0),
                   ("scale", "sensitivity", "Sensitivity (everything in focus)", 0, 100, 80),
                   ("switch", "no-sky", "Leave out the sky (everything in focus)", True), ("memo", "strokes", "Brush strokes")],
}
