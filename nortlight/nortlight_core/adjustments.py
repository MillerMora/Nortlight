# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adjustments with a dialog: light, clarity, dehaze, photo filter, black and white by color,
gradient map and match color. They only use GIMP's own filters, so the result stays editable."""
import functools
import os

from gi.repository import Gimp, Gio

from .engine import (BW_MIX, add_filter, add_mask, adjustment_group, color, make_curve,
                     scale_of, stamp_visible, to_srgb)
from .i18n import _
from .looks import filter_gains, is_identity, light_curve, match_curve

COLORS = ("reds", "yellows", "greens", "cyans", "blues", "magentas")
TINTS = {"warm": ("Warm", "#ec8a00"), "cool": ("Cool", "#0078ff"), "sepia": ("Sepia", "#ac7a33"),
         "underwater": ("Underwater", "#00c2b1"), "green": ("Green", "#19c919"),
         "magenta": ("Magenta", "#e318e3"), "custom": ("Custom color", None)}
# Chroma below the first value counts as gray, above the second as full color.
CHROMA_RANGE = (0.05, 0.17)
CHANNELS = (("RED", "Red curve"), ("GREEN", "Green curve"), ("BLUE", "Blue curve"))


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
    selection = None if Gimp.Selection.is_empty(image) else Gimp.Selection.save(image)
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
    selection = None if Gimp.Selection.is_empty(image) else Gimp.Selection.save(image)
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
        if not Gimp.Selection.is_empty(image):   # leave everything outside the selection alone
            selection = Gimp.Selection.save(image)
            Gimp.Selection.invert(image)
            Gimp.context_push()
            Gimp.context_set_foreground(color("black"))
            mask.edit_fill(Gimp.FillType.FOREGROUND)
            Gimp.context_pop()
            image.select_item(Gimp.ChannelOps.REPLACE, selection)
            image.remove_channel(selection)
    group = adjustment_group(image, _("Black and white by color"))
    add_filter(group, "gimp:desaturate", _("Black and white"), mode=Gimp.DesaturateMode.LUMA)
    image.set_selected_layers([group])


def gradient_map(image, config):
    gradient = config.get_property("gradient") or Gimp.context_get_gradient()
    samples = [to_srgb(c, "black") for c in gradient.get_uniform_samples(17, config.get_property("reverse"))]
    group = adjustment_group(image, _("Gradient map"))
    add_filter(group, "gegl:mono-mixer", _("Black and white"), **BW_MIX)
    for i, (channel, label) in enumerate(CHANNELS):
        add_filter(group, "gimp:curves", _(label), channel=getattr(Gimp.HistogramChannel, channel),
                   curve=make_curve(lambda x, i=i: samples[round(x * 16)][i], 17))
    image.set_selected_layers([group])


def color_statistics(layer):
    """Mean and standard deviation (0-1) of each channel."""
    result = []
    for channel, _label in CHANNELS:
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
        return color_statistics(reference.flatten())
    finally:
        reference.delete()


def match_color(image, config):
    file = config.get_property("reference")
    if file is None:
        raise ValueError(_("Choose the reference photo."))
    path = file.get_path()
    target = reference_statistics(file.get_uri(), os.path.getmtime(path) if path and os.path.exists(path) else 0)
    copy = image.duplicate()
    try:
        Gimp.Selection.none(copy)
        source = color_statistics(copy.flatten())
    finally:
        copy.delete()
    strength = config.get_property("strength") / 100.0
    group = adjustment_group(image, _("Match color"))
    for (channel, label), now, wanted in zip(CHANNELS, source, target):
        fn = match_curve(now, wanted, strength)
        if not is_identity(fn):
            add_filter(group, "gimp:curves", _(label), channel=getattr(Gimp.HistogramChannel, channel),
                       curve=make_curve(fn, 17))
    image.set_selected_layers([group])


# procedure suffix: (submenu, menu label, function, description)
ADJUSTMENTS = {
    "light":        ("Adjustment layer", "Light...", light, "Exposure, contrast, highlights, shadows, whites and blacks"),
    "clarity":      ("Adjustment layer", "Clarity...", clarity, "Local contrast in the midtones"),
    "dehaze":       ("Adjustment layer", "Dehaze...", dehaze, "Remove haze, mist or smoke"),
    "photo-filter": ("Adjustment layer", "Photo filter...", photo_filter, "Colored glass filter in front of the lens"),
    "bw-color":     ("Adjustment layer", "Black and white by color...", bw_by_color, "Choose how light each color turns out"),
    "gradient-map": ("Adjustment layer", "Gradient map...", gradient_map, "Map brightness to a gradient"),
    "match-color":  ("Adjustment layer", "Match color...", match_color, "Copy the color mood of another photo"),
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
}
