# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Selections by tone, color and sharpness."""
from gi.repository import Gimp

from .adjustments import COLORS, color_range_layer
from .engine import add_filter, make_free_curve, mask_value, stack, without_selection
from .i18n import _
from .looks import smooth_band

TONES = {"highlights": (0.6, 0.85, 2, 3), "midtones": (0.2, 0.4, 0.6, 0.8), "shadows": (-2, -1, 0.15, 0.4)}


def output_gray(image, build, result="selection", name=""):
    """Turn the gray layer that build(copy, flat) returns into a selection, mask, channel or layer."""
    target = None
    if result == "mask":
        selected = image.get_selected_layers()
        if len(selected) != 1:
            raise ValueError(_("Select one layer."))
        target = selected[0]
    copy = image.duplicate()
    try:
        copy.undo_disable()
        Gimp.Selection.none(copy)
        gray = build(copy, copy.flatten())
        if (gray.get_width(), gray.get_height()) != (image.get_width(), image.get_height()):
            gray.scale(image.get_width(), image.get_height(), False)
        if result != "layer":
            add_filter(gray, "gimp:curves", "To mask", bake=True, curve=make_free_curve(mask_value))
        layer = Gimp.Layer.new_from_drawable(gray, image)
    finally:
        copy.delete()
    image.insert_layer(layer, None, 0)
    layer.set_mode(Gimp.LayerMode.NORMAL)
    layer.set_opacity(100)
    if result == "layer":
        layer.set_name(name)
        image.set_selected_layers([layer])
        return
    if target:
        x, y = target.get_offsets()[1:]
        with without_selection(image):
            layer.resize(target.get_width(), target.get_height(), -x, -y)
        mask = layer.create_mask(Gimp.AddMaskType.COPY)
        image.remove_layer(layer)
        if target.get_mask():
            target.remove_mask(Gimp.MaskApplyMode.DISCARD)
        target.add_mask(mask)
        image.set_selected_layers([target])
        return
    mask = layer.create_mask(Gimp.AddMaskType.COPY)
    layer.add_mask(mask)
    previous = None if result == "selection" or Gimp.Selection.is_empty(image) else Gimp.Selection.save(image)
    image.select_item(Gimp.ChannelOps.REPLACE, mask)
    if result == "channel":
        Gimp.Selection.save(image).set_name(name)
        Gimp.Selection.none(image)
        if previous:
            image.select_item(Gimp.ChannelOps.REPLACE, previous)
            image.remove_channel(previous)
    image.remove_layer(layer)


def color_range(image, config):
    name, reach = config.get_property("range"), config.get_property("fuzziness") / 100.0

    def build(copy, flat):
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
                                    ("hsv-s", (0.08, 0.18, 0.5 + 0.2 * reach, 0.65 + 0.2 * reach)),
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
        gain = 1.0 + 9.0 * reach
        add_filter(weight, "gimp:curves", "Gain", bake=True, curve=make_free_curve(lambda x: x * gain))
        return weight
    output_gray(image, build)


def focus_area(image, config):
    """Select what is in focus: areas with strong fine detail."""
    sensitivity = config.get_property("sensitivity") / 100.0

    def build(copy, flat):
        side = max(copy.get_width(), copy.get_height())
        k = min(1.0, 1200.0 / side)
        if k < 1.0:
            copy.scale(max(1, round(copy.get_width() * k)), max(1, round(copy.get_height() * k)))
        layer = sharpness(flat, 1200.0 / 45)
        middle = 0.16 - 0.14 * sensitivity
        add_filter(layer, "gimp:curves", "Limit", bake=True,
                   curve=make_free_curve(smooth_band(middle * 0.7, middle * 1.3, 2, 3)))
        soft = 1.0 + config.get_property("softness") / 8.0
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
    "focus-area":  ("Selection", "Focus area...", focus_area, "Select what is in focus"),
}
SELECTION_ARGUMENTS = {
    "color-range": [("choice", "range", "Select", {"highlights": "Highlights", "midtones": "Midtones", "shadows": "Shadows",
                                                   "skin": "Skin tones", **{c: c.capitalize() for c in COLORS}}, "highlights"),
                    ("scale", "fuzziness", "Fuzziness", 0, 100, 40)],
    "focus-area": [("scale", "sensitivity", "Sensitivity", 0, 100, 50), ("scale", "softness", "Soft edges", 0, 100, 20)],
}
