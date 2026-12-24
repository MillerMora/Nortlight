# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adjustments with a dialog: light, clarity, dehaze, photo filter, black and white by color,
gradient map and match color. They only use GIMP's own filters, so the result stays editable."""
import functools
import os

from gi.repository import Gimp, Gio

from .engine import (BW_MIX, add_by_channel, add_curves, add_filter, add_mask, adjustment_group, color, make_curve, make_free_curve,
                     mask_value, restrict_to_selection, save_selection, scale_of, shrink, stack, stamp_visible, to_srgb, visible_copy)
from .i18n import _
from .looks import filter_gains, is_identity, light_curve, match_curve
from .lut import make_profile, parse_cube
from .psdcolor import RANGE_NAMES, range_inks

COLORS = ("reds", "yellows", "greens", "cyans", "blues", "magentas")
TINTS = {"warm": ("Warm", "#ec8a00"), "cool": ("Cool", "#0078ff"), "sepia": ("Sepia", "#ac7a33"),
         "underwater": ("Underwater", "#00c2b1"), "green": ("Green", "#19c919"),
         "magenta": ("Magenta", "#e318e3"), "custom": ("Custom color", None)}
# Chroma below the first value counts as gray, above the second as full color.
CHROMA_RANGE = (0.05, 0.17)
# range: (its channel, the other two, whether it is a primary color)
RANGES = {"reds": ("r", "gb", True), "greens": ("g", "rb", True), "blues": ("b", "rg", True),
          "cyans": ("r", "gb", False), "magentas": ("g", "rb", False), "yellows": ("b", "rg", False)}
CHANNELS = ("RED", "GREEN", "BLUE")


def light(image, config):
    values = {k: config.get_property(k) for k in ("contrast", "highlights", "shadows", "whites", "blacks")}
    group = adjustment_group(image, _("Light"))
    if config.get_property("exposure"):
        add_filter(group, "gegl:exposure", _("Exposure"), exposure=config.get_property("exposure") / 60.0)
    add_filter(group, "gimp:curves", _("Light"), curve=make_curve(light_curve(values), 17))
    image.set_selected_layers([group])


def clarity(image, config):
    group = adjustment_group(image, _("Clarity"))
    add_filter(group, "gegl:unsharp-mask", _("Clarity"), std_dev=max(2.0, 40.0 * scale_of(image)),
               scale=config.get_property("amount") / 160.0)
    image.set_selected_layers([group])


def dehaze(image, config):
    """Haze is light added on top of the scene, and it shows in the darkest channel of each area.

    With h = haze (0-1) the clean photo is (photo - h) / (1 - h), which is exactly what a layer
    holding 1 - h does in Burn mode. The amount is the "Low output" of its Levels filter.
    """
    w, h = image.get_width(), image.get_height()
    selection = None if Gimp.Selection.is_empty(image) else save_selection(image)
    Gimp.Selection.none(image)                   # the map needs the whole photo
    layer = stamp_visible(image, _("Dehaze"))
    k = min(1.0, 700.0 / max(w, h))              # the map is smooth: small is enough, and fast
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
    if k < 1.0:
        layer.scale(max(1, round(w * k)), max(1, round(h * k)), False)
    add_filter(layer, "gegl:invert-gamma", "Invert", bake=True)
    add_filter(layer, "gimp:desaturate", "Darkest channel", bake=True, mode=Gimp.DesaturateMode.VALUE)
    side = max(layer.get_width(), layer.get_height())
    add_filter(layer, "gegl:median-blur", "Area", bake=True, radius=max(1, round(side / 90)), percentile=92.0)
    add_filter(layer, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=side / 60.0, std_dev_y=side / 60.0)
    if k < 1.0:
        layer.scale(w, h, False)
    Gimp.context_pop()
    if selection:
        image.select_item(Gimp.ChannelOps.REPLACE, selection)
        image.remove_channel(selection)
    add_filter(layer, "gimp:levels", _("Amount"), trc=Gimp.TRCType.PERCEPTUAL,
               low_output=1.0 - 0.9 * config.get_property("amount") / 100.0)
    layer.set_mode(Gimp.LayerMode.BURN)
    add_mask(image, layer)
    image.set_selected_layers([layer])


def photo_filter(image, config):
    css = TINTS[config.get_property("tint")][1]
    rgb = to_srgb(color(css) if css else config.get_property("color"), TINTS["warm"][1])
    red, green, blue = filter_gains(rgb, config.get_property("density") / 100.0)
    group = adjustment_group(image, _("Photo filter"))
    add_filter(group, "gegl:channel-mixer", _("Photo filter"), rr_gain=red, gg_gain=green, bb_gain=blue)
    image.set_selected_layers([group])


def colorfulness_mask(image):
    """A mask that is white where there is real color and black on neutral tones."""
    selection = None if Gimp.Selection.is_empty(image) else save_selection(image)
    Gimp.Selection.none(image)
    layer = stamp_visible(image, "Chroma")
    add_filter(layer, "gegl:component-extract", "Chroma", bake=True, component="lch-c", linear=False)
    add_filter(layer, "gimp:levels", "Stretch", bake=True, trc=Gimp.TRCType.PERCEPTUAL,
               low_input=CHROMA_RANGE[0], high_input=CHROMA_RANGE[1])
    soft = max(0.8, 3.0 * scale_of(image))       # evens out sensor noise
    add_filter(layer, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=soft, std_dev_y=soft)
    mask = layer.create_mask(Gimp.AddMaskType.COPY)
    image.remove_layer(layer)
    if selection:
        image.select_item(Gimp.ChannelOps.REPLACE, selection)
        image.remove_channel(selection)
    return mask


def bw_by_color(image, config):
    values = [(name, config.get_property(name)) for name in COLORS]
    if any(value for _name, value in values):
        # Hue is random noise on near-gray tones, so the change must fade out there.
        mask = colorfulness_mask(image)
        weights = adjustment_group(image, _("Brightness of each color"), with_mask=False)
        for name, value in values:
            if value:
                add_filter(weights, "gimp:hue-saturation", _(name.capitalize()),
                           range=getattr(Gimp.HueRange, name[:-1].upper()), lightness=value / 100.0, overlap=0.5)
        weights.add_mask(mask)
        restrict_to_selection(image, mask)
    group = adjustment_group(image, _("Black and white by color"))
    add_filter(group, "gimp:desaturate", _("Black and white"), mode=Gimp.DesaturateMode.LUMA)
    image.set_selected_layers([group])


def gradient_map(image, config):
    gradient = config.get_property("gradient") or Gimp.context_get_gradient()
    samples = [to_srgb(c, "black") for c in gradient.get_uniform_samples(17, config.get_property("reverse"))]
    group = adjustment_group(image, _("Gradient map"))
    add_filter(group, "gegl:mono-mixer", _("Black and white"), **BW_MIX)
    add_curves(group, _("Curves"), {getattr(Gimp.HistogramChannel, channel): lambda x, i=i: samples[round(x * 16)][i]
                                    for i, channel in enumerate(CHANNELS)}, 17)
    image.set_selected_layers([group])


SAMPLE = 1600.0                              # long side, in pixels: more of them give the same average


def color_statistics(layer):
    """Mean and standard deviation (0-1) of each channel."""
    result = []
    for channel in CHANNELS:
        histogram = layer.histogram(getattr(Gimp.HistogramChannel, channel), 0.0, 1.0)
        result.append((histogram.mean / 255.0, histogram.std_dev / 255.0))
    return result


@functools.lru_cache(8)
def reference_statistics(uri, _modified):
    """Opening a large reference takes seconds, so each one is read only once per dialog."""
    reference = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_uri(uri))
    if reference is None:
        raise ValueError(_("Could not open that image."))
    try:
        if reference.get_base_type() != Gimp.ImageBaseType.RGB:
            reference.convert_rgb()
        Gimp.Selection.none(reference)
        reference.flatten()
        shrink(reference, SAMPLE, True)
        return color_statistics(reference.get_layers()[0])
    finally:
        reference.delete()


def match_color(image, config):
    file = config.get_property("reference")
    if file is None:
        raise ValueError(_("Choose the reference photo."))
    path = file.get_path()
    target = reference_statistics(file.get_uri(), os.path.getmtime(path) if path and os.path.exists(path) else 0)
    copy, _flat = visible_copy(image)
    try:
        shrink(copy, SAMPLE, True)
        source = color_statistics(copy.get_layers()[0])
    finally:
        copy.delete()
    strength = config.get_property("strength") / 100.0
    group = adjustment_group(image, _("Match color"))
    curves = {getattr(Gimp.HistogramChannel, channel): match_curve(now, wanted, strength)
              for channel, now, wanted in zip(CHANNELS, source, target)}
    if not all(is_identity(fn) for fn in curves.values()):
        add_curves(group, _("Curves"), curves, 17)
    image.set_selected_layers([group])


def color_range_layer(copy, flat, name):
    """How much each pixel belongs to a color range, with Photoshop's kind of weights.

    Reds, for example, weigh red - max(green, blue): pure red is 1 and any gray is 0.
    """
    mode = Gimp.LayerMode

    def channel(letter):
        layer = flat.copy()
        copy.insert_layer(layer, None, 0)
        add_filter(layer, "gegl:component-extract", "Channel", bake=True, component="rgb-" + letter, linear=False)
        return layer

    def extreme(letters, how):
        result = channel(letters[0])
        for letter in letters[1:]:
            result = stack(copy, result, channel(letter), how)
        return result

    if name in RANGES:
        own, others, primary = RANGES[name]
        if primary:
            return stack(copy, channel(own), extreme(others, mode.LIGHTEN_ONLY), mode.SUBTRACT)
        return stack(copy, extreme(others, mode.DARKEN_ONLY), channel(own), mode.SUBTRACT)
    if name == "whites":
        weight = extreme("rgb", mode.DARKEN_ONLY)
        add_filter(weight, "gimp:levels", "Upper half", bake=True, trc=Gimp.TRCType.PERCEPTUAL, low_input=0.5)
    elif name == "blacks":
        weight = extreme("rgb", mode.LIGHTEN_ONLY)
        add_filter(weight, "gimp:levels", "Lower half", bake=True, trc=Gimp.TRCType.PERCEPTUAL,
                   high_input=0.5, low_output=1.0, high_output=0.0, clamp_output=True, clamp_input=True)
    else:                                    # neutrals: far from both black and white, and with little color
        distances = []
        for how in (mode.LIGHTEN_ONLY, mode.DARKEN_ONLY):
            layer = extreme("rgb", how)
            add_filter(layer, "gimp:curves", "Distance to gray", bake=True, curve=make_free_curve(lambda x: abs(x - 0.5)))
            distances.append(layer)
        weight = stack(copy, *distances, mode.ADDITION)
        add_filter(weight, "gegl:invert-gamma", "Invert", bake=True)
    return weight


def color_range_masks(image, names):
    """One mask for each range. All of them come from the photo as it is now, before any of the changes."""
    copy, flat = visible_copy(image)
    masks = []
    try:
        for name in names:
            weight = color_range_layer(copy, flat, name)
            add_filter(weight, "gimp:curves", "To mask", bake=True, curve=make_free_curve(mask_value))
            layer = Gimp.Layer.new_from_drawable(weight, image)
            copy.remove_layer(weight)
            image.insert_layer(layer, None, 0)
            masks.append(layer.create_mask(Gimp.AddMaskType.COPY))
            image.remove_layer(layer)
        return masks
    finally:
        copy.delete()


INKS = ("cyan", "magenta", "yellow", "black")


def chosen_inks(config):
    return range_inks(config.get_property("ranges"), config.get_property("range"), [config.get_property(ink) for ink in INKS])


def selective_color(image, config):
    # Partly affected colors differ slightly from Photoshop: GIMP blends these groups in linear light.
    ranges = chosen_inks(config) or {config.get_property("range"): (0.0,) * 4}
    groups = []
    for (name, inks), mask in zip(ranges.items(), color_range_masks(image, ranges)):
        *inks, black = (ink / 100.0 for ink in inks)
        label = "%s: %s" % (_("Selective color"), _(name.capitalize()))
        group = adjustment_group(image, label, with_mask=False)
        changes = {getattr(Gimp.HistogramChannel, channel): {"curve": make_free_curve(lambda x, ink=ink, black=black: x - ink - black)}
                   for channel, ink in zip(CHANNELS, inks) if ink + black}
        if changes:
            add_by_channel(group, "gimp:curves", _("Curves"), changes)
        group.add_mask(mask)
        restrict_to_selection(image, mask)
        groups.append(group)
    image.set_selected_layers(groups)


@functools.lru_cache(4)
def lut_profile(path, _modified):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            cube = parse_cube(f.read())
    except (OSError, ValueError, IndexError):
        raise ValueError(_("This is not a usable .cube file.")) from None
    grid = 33 if cube.one_dimensional else min(65, max(33, cube.size))
    return Gimp.ColorProfile.new_from_icc_profile(make_profile(cube, grid))


def color_lookup(image, config):
    """GIMP's color management applies the table: see lut.py."""
    file = config.get_property("table")
    path = file.get_path() if file else None
    if not path or not os.path.exists(path):
        raise ValueError(_("Choose a .cube file."))
    profile = lut_profile(path, os.path.getmtime(path))
    srgb, intent = Gimp.ColorProfile.new_rgb_srgb(), Gimp.ColorRenderingIntent.RELATIVE_COLORIMETRIC
    copy, visible = visible_copy(image, False, False)
    try:
        if copy.get_color_profile():
            copy.convert_color_profile(srgb, intent, False)
        copy.set_color_profile(profile)      # "these numbers mean the colors of the table"
        if not copy.convert_color_profile(srgb, intent, False):
            raise ValueError(_("This is not a usable .cube file."))
        layer = Gimp.Layer.new_from_drawable(visible, image)
    finally:
        copy.delete()
    image.insert_layer(layer, None, 0)
    layer.set_name("LUT: " + os.path.splitext(os.path.basename(path))[0])
    layer.set_opacity(config.get_property("strength"))
    add_mask(image, layer)
    image.set_selected_layers([layer])


# procedure suffix: (submenu, menu label, function, description)
ADJUSTMENTS = {
    "light":        ("Adjustment layer", "Light...", light, "Exposure, contrast, highlights, shadows, whites and blacks"),
    "clarity":      ("Adjustment layer", "Clarity...", clarity, "Local contrast in the midtones"),
    "dehaze":       ("Adjustment layer", "Dehaze...", dehaze, "Remove haze, mist or smoke"),
    "photo-filter": ("Adjustment layer", "Photo filter...", photo_filter, "Colored glass filter in front of the lens"),
    "bw-color":     ("Adjustment layer", "Black and white by color...", bw_by_color, "Choose how light each color turns out"),
    "gradient-map": ("Adjustment layer", "Gradient map...", gradient_map, "Map brightness to a gradient"),
    "match-color":  ("Adjustment layer", "Match color...", match_color, "Copy the color mood of another photo"),
    "selective":    ("Adjustment layer", "Selective color...", selective_color, "Add or remove ink in each color range"),
    "lookup":       ("Adjustment layer", "Color lookup (LUT)...", color_lookup, "Apply the look of a .cube file"),
}

# procedure suffix: arguments, as (kind, name, label, ...)
ARGUMENTS = {
    "light": [("scale", "exposure", "Exposure", -100, 100, 0), ("scale", "contrast", "Contrast", -100, 100, 0),
              ("scale", "highlights", "Highlights", -100, 100, 0), ("scale", "shadows", "Shadows", -100, 100, 0),
              ("scale", "whites", "Whites", -100, 100, 0), ("scale", "blacks", "Blacks", -100, 100, 0)],
    "clarity": [("scale", "amount", "Amount", 0, 100, 35)],
    "dehaze": [("scale", "amount", "Amount", 0, 100, 60)],
    "photo-filter": [("choice", "tint", "Filter", {k: v[0] for k, v in TINTS.items()}, "warm"),
                     ("color", "color", "Custom color", TINTS["warm"][1]), ("scale", "density", "Density", 0, 100, 30)],
    "bw-color": [("scale", name, name.capitalize(), -100, 100, 0) for name in COLORS],
    "gradient-map": [("gradient", "gradient", "Gradient"), ("switch", "reverse", "Reverse", False)],
    "match-color": [("file", "reference", "Reference photo"), ("scale", "strength", "Strength", 0, 100, 70)],
    "selective": [("choice", "range", "Colors", {k: k.capitalize() for k in RANGE_NAMES}, "reds"),
                  ("scale", "cyan", "Cyan", -100, 100, 0), ("scale", "magenta", "Magenta", -100, 100, 0),
                  ("scale", "yellow", "Yellow", -100, 100, 0), ("scale", "black", "Black", -100, 100, 0),
                  ("memo", "ranges", "Inks of each color range")],
    "lookup": [("file", "table", "Table (.cube)"), ("scale", "strength", "Strength", 0, 100, 100)],
}
