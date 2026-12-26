# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Even out the tone of the skin without touching its texture.

Pores are small and the shape of a face is large. What is uneven is in between: the average of the skin close to a point,
less the average of a wider area. That difference goes in a layer that is added to the photo, so the pores stay as they are,
and the strength is the opacity of the layer. The averages count only skin: nothing leaks from an eye or from the hair.
"""
from array import array

from gi.repository import Gegl, Gimp

from .engine import add_filter, make_free_curve, shrink, stack, stretch, visible_copy, without_selection
from .i18n import _
from .looks import smooth_band
from .selections import Strokes, Study, layer_of, put_mask, read_strokes, skin_layer

FORM, NEUTRAL = "R'G'B' float", 128 / 255.0      # what Grain merge adds nothing with
SIDE = 1200.0                                # the tone changes slowly: it is worked out in small
LIMIT = 22 / 255.0                           # a larger difference is not unevenness: a shadow, the lips, a beard


def limited(x):
    d = x - NEUTRAL
    return NEUTRAL + d / (1 + (d / LIMIT) ** 4)


class Skin:
    """Where the skin is, and what has to be added to it."""
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def __init__(self, image):
        self.bench, self.photo = visible_copy(image, True)
        self.cut = None
        self.marks, self.across, self.mask, self.made = None, 0.0, b"", (None, None)
        try:
            chosen = not Gimp.Selection.is_empty(self.bench)
            self.k = shrink(self.bench, SIDE)
            self.size = self.bench.get_width(), self.bench.get_height()
            self.area = Gegl.Rectangle.new(0, 0, *self.size)
            self.selected = bytes(self.bench.get_selection().get_buffer().get(self.area, 1.0, "Y u8", Gegl.AbyssPolicy.NONE)) if chosen else None
            Gimp.Selection.none(self.bench)
            self.colors = Study.ready or Study(self.bench, True)
            if self.bench.get_precision() != Gimp.Precision.FLOAT_NON_LINEAR:
                self.bench.convert_precision(Gimp.Precision.FLOAT_NON_LINEAR)
            self.calm = self.again(self.photo)
            add_filter(self.calm, "gegl:median-blur", "Less noise", bake=True, radius=2)
            gray = skin_layer(self.bench, self.again(self.calm), 0.5)
            self.tones = self.values(gray)
            self.bench.remove_layer(gray)
        except Exception:
            self.close()
            raise

    def choose(self, strokes):
        """strokes: what the user painted. Without them, what was selected, and otherwise everything with the color of skin."""
        if self.marks == strokes:
            return
        self.marks, self.made, self.across, wanted = strokes, (None, None), 0.0, self.selected
        if any(s["keep"] for s in read_strokes(Strokes(strokes))):
            chosen, width, height, _exact = self.colors.choose(Strokes(strokes))
            layer = layer_of(self.bench, [bytes(255 if c else 0 for c in chosen)] * 3, width, height)
            stretch(layer, *self.size)
            soft = max(self.size) / 150.0    # on even skin the area just ends somewhere: that must not be seen
            add_filter(layer, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=soft, std_dev_y=soft)
            wanted = self.values(layer)
            self.bench.remove_layer(layer)
        found = self.tones
        if wanted:                           # only the skin in it, if there is any
            both = bytes(a * b // 255 for a, b in zip(found, wanted))
            found = both if sum(both) > 0.05 * sum(wanted) else wanted
        for _turn in range(2):               # an eyebrow has the color of a darker skin, but not of the one around it
            if not self.keep(found):
                return
            apart = stack(self.bench, self.again(self.calm), self.average(0.12 * self.across), Gimp.LayerMode.DIFFERENCE)
            add_filter(apart, "gegl:component-extract", "Largest", bake=True, component="hsv-v", linear=False)
            add_filter(apart, "gimp:curves", "Close", bake=True, curve=make_free_curve(smooth_band(-1, 0, 0.17, 0.30)))
            found = bytes(a * b // 255 for a, b in zip(found, self.values(apart)))
            self.bench.remove_layer(apart)
        self.keep(found)

    def values(self, gray):
        return bytes(gray.get_buffer().get(self.area, 1.0, "Y' u8", Gegl.AbyssPolicy.NONE))

    def again(self, layer):
        copy = layer.copy()
        self.bench.insert_layer(copy, None, 0)
        return copy

    def keep(self, found):
        """The photo with only the skin, and the rest transparent. Returns whether there is any."""
        self.mask, self.across = found, (sum(found) / 255.0) ** 0.5
        if self.across < 0.015 * max(self.size):
            self.across = 0.0
            return False
        if self.cut:
            self.bench.remove_layer(self.cut)
        self.cut = self.again(self.photo)
        self.cut.add_alpha()
        put_mask(self.bench, found, "Y u8", self.area, None, "selection", "")
        self.cut.add_mask(self.cut.create_mask(Gimp.AddMaskType.SELECTION))
        self.cut.remove_mask(Gimp.MaskApplyMode.APPLY)
        Gimp.Selection.none(self.bench)
        return True

    def average(self, radius):
        layer = self.again(self.cut)
        add_filter(layer, "gegl:gaussian-blur", "Average", bake=True, std_dev_x=radius, std_dev_y=radius)
        add_filter(layer, "gimp:levels", "Cover", bake=True, channel=Gimp.HistogramChannel.ALPHA, high_input=0.002, clamp_output=True)
        return layer

    def correction(self, size):
        """What has to be added to the photo, in small. size: how large the uneven areas are, from 1 to 100."""
        if self.made[0] != size:
            wide = max(1.5, self.across * size / 1000.0)
            layer = stack(self.bench, self.average(wide), self.average(wide / 8), Gimp.LayerMode.GRAIN_EXTRACT)
            ground = Gimp.Layer.new(self.bench, "Neutral", *self.size, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
            self.bench.insert_layer(ground, None, 0)
            ground.get_buffer().set(self.area, FORM, array("f", [NEUTRAL]).tobytes() * (3 * self.size[0] * self.size[1]))
            ground.update(0, 0, *self.size)
            layer = stack(self.bench, ground, layer, Gimp.LayerMode.NORMAL)
            add_filter(layer, "gimp:curves", "Limit", bake=True, curve=make_free_curve(limited))
            self.made = size, bytes(layer.get_buffer().get(self.area, 1.0, FORM, Gegl.AbyssPolicy.NONE))
            self.bench.remove_layer(layer)
        return self.made[1]

    def place(self, image, size, left=0, top=0, scale=1.0):
        """The layer for an image that is the whole photo, or a piece of it that starts there, at that scale."""
        width, height, k = image.get_width(), image.get_height(), self.k / scale
        if not self.across:
            raise ValueError(_("No skin was found. Paint over it."))
        x0, y0 = max(0, int(left * k) - 1), max(0, int(top * k) - 1)
        x1, y1 = min(self.size[0], int((left + width) * k) + 2), min(self.size[1], int((top + height) * k) + 2)
        columns, rows, across = x1 - x0, y1 - y0, self.size[0]
        values, area = self.correction(size), Gegl.Rectangle.new(0, 0, columns, rows)
        layer = Gimp.Layer.new(image, _("Smooth skin"), columns, rows, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        layer.get_buffer().set(area, FORM, b"".join(values[12 * (y * across + x0):12 * (y * across + x1)] for y in range(y0, y1)))
        layer.update(0, 0, columns, rows)
        gray = layer_of(image, [b"".join(self.mask[y * across + x0:y * across + x1] for y in range(y0, y1))] * 3, columns, rows)
        for one in (layer, gray):
            stretch(one, max(1, round(columns / k)), max(1, round(rows / k)))
            one.resize(width, height, round(x0 / k) - left, round(y0 / k) - top)
            one.set_offsets(0, 0)
        everything = Gegl.Rectangle.new(0, 0, width, height)
        cover = gray.get_buffer().get(everything, 1.0, "Y' u8", Gegl.AbyssPolicy.NONE)
        image.remove_layer(gray)
        put_mask(image, cover, "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8", everything, layer, "mask", "")
        layer.set_mode(Gimp.LayerMode.GRAIN_MERGE)
        layer.set_blend_space(Gimp.LayerColorSpace.RGB_PERCEPTUAL)
        return layer

    def close(self):
        if self.bench:
            self.bench.delete()
        self.bench = Skin.ready = None


def smooth_skin(image, config):
    skin = Skin.ready or Skin(image)
    try:
        skin.choose(config.get_property("strokes"))
        with without_selection(image):
            layer = skin.place(image, config.get_property("size"))
        layer.set_opacity(config.get_property("amount"))
        image.set_selected_layers([layer])
        layer.set_edit_mask(False)
    finally:
        skin.close()


SKIN_TOOLS = {
    "smooth-skin": ("Retouch", "Smooth skin...", smooth_skin, "Evens out the tone of the skin and keeps its pores"),
}
SKIN_ARGUMENTS = {
    "smooth-skin": [("scale", "amount", "Amount", 0, 100, 70), ("scale", "size", "Size of the uneven areas", 1, 100, 40),
                    ("memo", "strokes", "Brush strokes")],
}
