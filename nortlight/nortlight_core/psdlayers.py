# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adjustment layers of a Photoshop file. GIMP opens each one as an empty layer that keeps its name, place and mask."""
import contextlib
import re
import struct

from gi.repository import Gegl, Gimp

from . import psd, psdcolor
from .engine import add_by_channel, add_filter, every_layer, make_curve, make_free_curve, new_layer, visible_copy, without_selection
from .i18n import _
from .lut import make_profile
from .masks import form_of, read_mask, write_mask
from .psdtext import file_of

CHANNEL = Gimp.HistogramChannel
CHANNELS = (CHANNEL.VALUE, CHANNEL.RED, CHANNEL.GREEN, CHANNEL.BLUE)
GRID = 33


# One function for each kind: it adds filters to a group. The ones that are in FIXED cannot be a filter in GIMP.

def levels(group, name, o):
    channels = {}
    for channel, (low, high, out_low, out_high, gamma) in zip(CHANNELS, o["levels"]):
        if (low, high, out_low, out_high, gamma) != (0.0, 1.0, 0.0, 1.0, 1.0):
            channels[channel] = {"trc": Gimp.TRCType.PERCEPTUAL, "low_input": low, "high_input": high, "gamma": gamma,
                                 "low_output": out_low, "high_output": out_high, "clamp_input": True, "clamp_output": True}
    return add_by_channel(group, "gimp:levels", name, channels)


def curves(group, name, o):
    channels = {}
    for number, points in o["curves"].items():
        if points != [(0.0, 0.0), (1.0, 1.0)]:
            channels[CHANNELS[number]] = {"curve": own_curve(points)}
    return add_by_channel(group, "gimp:curves", name, channels)


def own_curve(points):
    """The same points as in Photoshop if GIMP draws nearly the same line; if not, as many as needed."""
    wanted = psdcolor.natural_spline(points)
    curve = Gimp.Curve.new()
    curve.set_curve_type(Gimp.CurveType.SMOOTH)
    curve.clear_points()
    for x, y in points:
        curve.add_point(x, y)
    return curve if distance(curve, wanted) < 0.008 else closest_curve(wanted)


def distance(curve, fn):
    """The most that a curve goes away from a function. GIMP only tells what a smooth curve does by using it."""
    ramp = Gimp.Image.new_with_precision(256, 1, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_NON_LINEAR)
    try:
        ramp.undo_disable()
        layer = Gimp.Layer.new(ramp, "ramp", 256, 1, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        ramp.insert_layer(layer, None, 0)
        area, buffer = Gegl.Rectangle.new(0, 0, 256, 1), layer.get_buffer()
        buffer.set(area, "R'G'B' float", struct.pack("768f", *(i // 3 / 255 for i in range(768))))
        buffer.flush()
        add_filter(layer, "gimp:curves", "Try", bake=True, curve=curve)
        result = struct.unpack("768f", layer.get_buffer().get(area, 1.0, "R'G'B' float", Gegl.AbyssPolicy.NONE))
    finally:
        ramp.delete()
    return max(abs(result[3 * i] - fn(i / 255)) for i in range(256))


def closest_curve(fn):
    """A line that can be edited by its points, or else the 256 exact values."""
    for points in (9, 17):
        curve = make_curve(fn, points)
        if distance(curve, fn) < 0.006:
            return curve
    return make_free_curve(fn)


def one_line(group, name, fn):
    return add_filter(group, "gimp:curves", name, curve=closest_curve(fn))


def by_curves(group, name, lines):
    return add_by_channel(group, "gimp:curves", name, {channel: {"curve": closest_curve(fn)} for channel, fn in zip(CHANNELS[1:], lines)})


def brightness(group, name, o):
    return one_line(group, name, psdcolor.brightness_curve(**o))


def exposure(group, name, o):
    return one_line(group, name, psdcolor.exposure_curve(**o))


def grey(group):
    """Photoshop weighs red, green and blue as television does: 30, 59 and 11 %."""
    add_filter(group, "gegl:component-extract", _("Black and white"), component="ycbcr-y")


def posterize(group, name, o):
    n = o["levels"]
    return add_filter(group, "gimp:curves", name, curve=make_free_curve(lambda x: min(n - 1, int(x * 255 / 256 * n)) / (n - 1)))


def threshold(group, name, o):
    grey(group)
    return add_filter(group, "gimp:curves", name, curve=make_free_curve(lambda x: float(round(x * 255) >= o["level"])))


def gradient(group, name, o):
    grey(group)
    return by_curves(group, name, psdcolor.gradient_curves(**o))


def invert(group, name, _o):
    return add_filter(group, "gegl:invert-gamma", name)


def hue(group, name, o):
    if o["colorize"]:
        # GIMP's own filter colors in linear light; from a grey, one curve for each channel does what Photoshop does.
        add_filter(group, "gimp:desaturate", _("Black and white"), mode=Gimp.DesaturateMode.LIGHTNESS)
        color = psdcolor.hue_saturation(**o)
        return by_curves(group, name, [lambda x, n=n: color((x, x, x))[n] for n in range(3)])
    return add_filter(group, "gimp:hue-saturation", name, hue=o["master"][0] / 180.0, saturation=psdcolor.gain(o["master"][1]) - 1)


def hue_is_live(o):
    """GIMP has other ranges of colors, saturates only up to twice as much, and lightens in another way."""
    return bool(o["colorize"]) or (not any(any(values) for _area, values in o["ranges"]) and o["master"][1] <= 50 and not o["master"][2])


def balance(group, name, o):
    f = None
    for part, values in zip((Gimp.TransferMode.SHADOWS, Gimp.TransferMode.MIDTONES, Gimp.TransferMode.HIGHLIGHTS), o["tones"]):
        if f is None or any(values):
            f = add_filter(group, "gimp:color-balance", name, range=part, cyan_red=values[0] / 100.0, magenta_green=values[1] / 100.0,
                           yellow_blue=values[2] / 100.0, preserve_luminosity=o["luminosity"])
    return f


def vibrance(group, name, o):
    return add_filter(group, "gegl:vibrance", name, vibrance=o["vibrance"], saturation=1.0 + o["saturation"])


def photo_filter(group, name, o):
    from .looks import filter_gains
    red, green, blue = filter_gains(o["color"], o["density"])
    return add_filter(group, "gegl:channel-mixer", name, rr_gain=red, gg_gain=green, bb_gain=blue)


LIVE = {"levels": levels, "curves": curves, "brightness": brightness, "exposure": exposure, "posterize": posterize, "threshold": threshold,
        "gradient": gradient, "invert": invert, "hue": hue, "balance": balance, "vibrance": vibrance, "filter": photo_filter}
FIXED = {"bw": lambda o: psdcolor.black_and_white(o["weights"], o["tint"]), "selective": lambda o: psdcolor.selective(o["inks"], o["absolute"]),
         "hue": lambda o: psdcolor.hue_saturation(**o), "lookup": lambda o: o["link"], "mixer": lambda o: psdcolor.mix(o["rows"])}


@contextlib.contextmanager
def only_below(image, layer):
    """Leave only what an adjustment layer changes for a moment: what is under it, up to the first group that is isolated."""
    hidden, shown, item, isolated = [], [], layer, False
    while item:
        parent, above = item.get_parent(), True
        for sibling in parent.get_children() if parent else image.get_layers():
            own = sibling.get_id() == item.get_id()
            if sibling.get_visible() and (item is layer if own else above or isolated):
                hidden.append(sibling)
                sibling.set_visible(False)
            above = above and not own
        if parent:
            isolated = isolated or parent.get_mode() != Gimp.LayerMode.PASS_THROUGH
            if not parent.get_visible():
                shown.append(parent)
                parent.set_visible(True)
        item = parent
    try:
        yield
    finally:
        for sibling in hidden:
            sibling.set_visible(True)
        for parent in shown:
            parent.set_visible(False)


def fixed_layer(image, spot, fn=None):
    """A layer with the colors that come out of what is below. GIMP's color management does the work: see lut.py."""
    srgb, intent = Gimp.ColorProfile.new_rgb_srgb(), Gimp.ColorRenderingIntent.RELATIVE_COLORIMETRIC
    with only_below(image, spot):
        copy, visible = visible_copy(image, False, False)
    try:
        if fn:
            copy.set_color_profile(Gimp.ColorProfile.new_from_icc_profile(make_profile(fn, GRID)))
            copy.convert_color_profile(srgb, intent, False)      # the numbers as they are, like Photoshop
            copy.set_color_profile(image.get_color_profile() or srgb)
        if visible.has_alpha():              # soft edges have to change as much as the rest
            add_filter(visible, "gimp:levels", "Solid", bake=True, channel=CHANNEL.ALPHA, high_input=0.004, clamp_output=True)
        made = Gimp.Layer.new_from_drawable(visible, image)
        made.set_composite_mode(Gimp.LayerCompositeMode.CLIP_TO_BACKDROP)
        return made
    finally:
        copy.delete()


def take_mask(image, made, spot):
    if not spot.get_mask():
        return
    made.add_mask(made.create_mask(Gimp.AddMaskType.WHITE))
    form = form_of(image)
    write_mask(made.get_mask(), form, read_mask(spot.get_mask(), form))


def is_empty(layer):
    area = Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height())
    data = layer.get_buffer().get(area, 1.0, "A u8", Gegl.AbyssPolicy.NONE)
    return bytes(data).count(0) == area.width * area.height


def spots_of(image, entries):
    """The empty layer of each adjustment, from the lowest to the highest."""
    size = image.get_width(), image.get_height()

    def simple(name):
        return re.sub(r"\s+", " ", re.sub(r" #\d+$", "", name)).strip()
    free = [layer for layer in every_layer(image.get_layers()) if not layer.is_group() and not layer.is_text_layer()
            and (layer.get_width(), layer.get_height()) == size and not layer.get_filters()][::-1]
    result = []
    for entry in entries:
        found = next((layer for layer in free if simple(layer.get_name()) == simple(entry["name"]) and is_empty(layer)), None)
        if found:
            free.remove(found)
        result.append((entry, found))
    return result


def free_clipped(spot):
    """GIMP isolates an adjustment together with the layers clipped to it, and then there is nothing under them to change."""
    group = spot.get_parent()
    inside = group.get_children() if group else []
    if len(inside) > 1 and inside[-1].get_id() == spot.get_id() and group.get_mode() == Gimp.LayerMode.NORMAL \
            and all(layer.get_composite_mode() == Gimp.LayerCompositeMode.CLIP_TO_BACKDROP for layer in inside[:-1]):
        group.set_mode(Gimp.LayerMode.PASS_THROUGH)
        if not group.get_mask():                 # the limits of the first one are the limits of all
            take_mask(spot.get_image(), group, spot)
            if spot.get_mask():
                spot.get_mask().fill(Gimp.FillType.WHITE)
            group.set_opacity(spot.get_opacity())
            spot.set_opacity(100)


def entries_of(image, config):
    path = file_of(image, config)
    try:
        colors, entries = psd.color_mode(path), [entry for entry in psd.read_layers(path) if entry["blocks"]]
    except (OSError, psd.BadFile):
        raise ValueError(_("This Photoshop file could not be read.")) from None
    if colors != psd.RGB:
        raise ValueError(_("The adjustments of this file were made for other colors than RGB, and here they would look different."))
    if not entries:
        raise ValueError(_("This file has no adjustment layers."))
    return entries


def is_live(kind, options):
    return kind in LIVE and (kind != "hue" or hue_is_live(options))


def make_live(image, spot, kind, options):
    """A group that changes what is below it, or nothing if its blend mode asks for more than one filter can do."""
    made = Gimp.GroupLayer.new(image, spot.get_name())
    image.insert_layer(made, spot.get_parent(), image.get_item_position(spot))
    new_layer(image, _("base (do not delete)"), made)
    made.set_mode(Gimp.LayerMode.PASS_THROUGH)
    take_mask(image, made, spot)             # before the filters: with them, GIMP would not use it
    LIVE[kind](made, spot.get_name(), options)
    if spot.get_mode() != Gimp.LayerMode.NORMAL:
        filters = made.get_filters()
        if len(filters) > 1:
            image.remove_layer(made)
            return None
        for f in filters:
            f.set_blend_mode(spot.get_mode())
            f.update()
    return made


def make_fixed(image, spot, kind, options):
    if is_live(kind, options):
        made = fixed_layer(image, spot)
        LIVE[kind](made, spot.get_name(), options)
    else:
        made = fixed_layer(image, spot, FIXED[kind](options))
    image.insert_layer(made, spot.get_parent(), image.get_item_position(spot))
    made.set_mode(spot.get_mode())
    take_mask(image, made, spot)
    return made


def place_adjustments(image, entries):
    """Returns the new layers that can be edited, the ones that cannot, and the names of the ones that were not understood."""
    live, fixed, unknown = [], [], []
    with without_selection(image):
        places = [(entry, spot) for entry, spot in spots_of(image, entries) if spot]
        for _entry, spot in places:
            free_clipped(spot)
        for entry, spot in places:
            found, name = psdcolor.read_adjustment(entry["blocks"]), spot.get_name()
            if not found:
                unknown.append(name)
                continue
            made = make_live(image, spot, *found) if is_live(*found) else None
            (live if made else fixed).append(made or make_fixed(image, spot, *found))
            made = (live if made else fixed)[-1]
            made.set_blend_space(spot.get_blend_space())
            made.set_composite_space(spot.get_composite_space())
            made.set_opacity(spot.get_opacity())
            made.set_visible(spot.get_visible())
            image.remove_layer(spot)
            made.set_name(name)
    return live, fixed, unknown


def bring_adjustments(image, config):
    """The adjustment layers of the Photoshop file, in the empty layers that GIMP has left in their places."""
    live, fixed, unknown = place_adjustments(image, entries_of(image, config))
    if not live and not fixed and not unknown:
        raise ValueError(_("No empty layer of this image matches the adjustments of the file. Maybe they are already here."))
    if live or fixed:
        image.set_selected_layers((live or fixed)[-1:])
    Gimp.message("\n".join(report(len(live), [layer.get_name() for layer in fixed], unknown)))


def report(live, fixed, unknown):
    lines = [_("Adjustments that you can edit: %d. Double-click the filter in the fx column of its layer.") % live] if live else []
    if fixed:
        lines += [_("Adjustments that GIMP does not have, added as layers with their colors. They do not follow later changes below them:")]
        lines += ["    " + name for name in fixed]
    if unknown:
        lines += [_("Adjustments that could not be read, left empty:")] + ["    " + name for name in unknown]
    return lines


def describe(image, config):
    """Before accepting: what the file has."""
    try:
        entries = entries_of(image, config)
    except ValueError as e:
        return str(e)
    kinds = [psdcolor.read_adjustment(entry["blocks"]) for entry in entries]
    fixed = sum(1 for found in kinds if found and not is_live(*found))
    lines = [_("Adjustment layers in the file: %d") % len(entries)]
    if fixed:
        lines.append(_("Of them, that GIMP does not have and will be layers with their colors: %d") % fixed)
    return "\n".join(lines)


PSD_LAYER_TOOLS = {"psd-adjustments": ("Adjustment layer", "Adjustment layers from PSD...", bring_adjustments,
                                       "Brings back the adjustment layers of a Photoshop file, which GIMP opens empty")}
