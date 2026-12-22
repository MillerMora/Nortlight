# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Masks that can be changed again and again without wearing out, and bending a layer with pins.

GIMP 3.2 does not keep live filters on masks. Instead, the layer remembers the mask as it was painted, and each change
starts from it. If somebody paints on the mask afterwards, what is painted becomes the new starting point.
"""
import array
import base64
import hashlib
import json
import math
import zlib

from gi.repository import Gegl, Gimp

from . import engine
from .engine import MARK_FLAGS, add_filter, without_selection
from .i18n import _
from .puppet import follow_pins, reach, source_shifts

KEPT = "nortlight-mask"                      # parasite: the mask as it was painted, and the options
NUMBERS = ("feather", "grow", "contrast", "density")
STEP = 100.0                                 # pixels that a displacement map moves for each half of its range


def one_layer(image, mask=False):
    layers = image.get_selected_layers()
    if len(layers) != 1:
        raise ValueError(_("Select one layer."))
    if mask and not layers[0].get_mask():
        raise ValueError(_("Choose a layer that has a mask."))
    return layers[0]


def form_of(image):
    """How GIMP keeps the masks of layers. Unlike channels, they are always linear."""
    precision = image.get_precision()
    return "Y u8" if precision < Gimp.Precision.U16_LINEAR else "Y u16" if precision < Gimp.Precision.HALF_LINEAR else "Y float"


def read_mask(mask, form):
    area = Gegl.Rectangle.new(0, 0, mask.get_width(), mask.get_height())
    return mask.get_buffer().get(area, 1.0, form, Gegl.AbyssPolicy.NONE)


def write_mask(mask, form, data):
    """Through the shadow buffer, so that it can be undone."""
    area = Gegl.Rectangle.new(0, 0, mask.get_width(), mask.get_height())
    buffer = mask.get_shadow_buffer()
    buffer.set(area, form, data)
    buffer.flush()
    mask.merge_shadow(True)
    mask.update(0, 0, area.width, area.height)


def kept(layer):
    mark = layer.get_parasite(KEPT)
    return json.loads(bytes(mark.get_data()).decode()) if mark else None


def digest(data):
    return hashlib.sha1(data).hexdigest()


def through(mask, fn):
    """Change the values of a mask, from 0 to 1, with a function."""
    table = bytes(round(255 * min(1.0, max(0.0, fn(i / 255.0)))) for i in range(256))
    if table != bytes(range(256)):
        write_mask(mask, "Y u8", read_mask(mask, "Y u8").translate(table))


def load_mask_options(image, config):
    """Before the dialog opens: the options that this mask has now."""
    layer = one_layer(image, True)
    data = kept(layer)
    same = data and digest(read_mask(layer.get_mask(), data["form"])) == data["now"]
    for name, plain in zip(NUMBERS, (0.0, 0.0, 0.0, 100.0)):
        config.set_property(name, float(data["options"][name]) if same else plain)
    config.set_property("invert", bool(same and data["options"]["invert"]))


def mask_properties(image, config):
    layer = one_layer(image, True)
    mask, k = layer.get_mask(), engine.preview_scale
    options = {**{name: config.get_property(name) for name in NUMBERS}, "invert": config.get_property("invert")}
    form, data = form_of(image), kept(layer)
    current = read_mask(mask, form)
    size = [mask.get_width(), mask.get_height()]
    if k == 1.0:
        if data and data["form"] == form and data["size"] == size and data["now"] == digest(current):
            painted = zlib.decompress(base64.b64decode(data["mask"]))
        else:
            painted, data = current, None
        original = data["mask"] if data else base64.b64encode(zlib.compress(painted, 1)).decode()
    else:                                    # a preview starts from a copy that as_painted() made
        painted = current
    with without_selection(image):
        if painted != current:
            write_mask(mask, form, painted)
        grow = options["grow"] * k
        if abs(grow) >= 0.5:
            # A hard border turns into a slope when it is blurred. Its new place is where the slope has another height.
            add_filter(mask, "gegl:gaussian-blur", "Spread", bake=True, std_dev_x=abs(grow), std_dev_y=abs(grow))
            level, steep = 0.1587 if grow > 0 else 0.8413, max(1.0, abs(grow) / (0.242 * 1.5))
            through(mask, lambda v: (v - level) * steep + 0.5)
        if options["feather"] * k >= 0.3:
            add_filter(mask, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=options["feather"] * k, std_dev_y=options["feather"] * k)
        strength, density = 1.0 / (1.0 - options["contrast"] / 101.0), options["density"] / 100.0

        def finish(v):
            v = min(1.0, max(0.0, (v - 0.5) * strength + 0.5))
            return 1.0 - (v if options["invert"] else 1.0 - v) * density
        through(mask, finish)
    if k == 1.0:
        now = {"form": form, "size": size, "options": options, "now": digest(read_mask(mask, form)), "mask": original}
        layer.attach_parasite(Gimp.Parasite.new(KEPT, MARK_FLAGS, json.dumps(now).encode()))
    image.set_selected_layers([layer])


def as_painted(image):
    """Before a preview copies the image: a copy where the mask is the one that was painted, or None if it already is."""
    layer = one_layer(image, True)
    data = kept(layer)
    if not data or digest(read_mask(layer.get_mask(), data["form"])) != data["now"]:
        return None
    copy = image.duplicate()
    copy.undo_disable()
    if not Gimp.Selection.is_empty(copy):
        Gimp.Selection.none(copy)
    write_mask(copy.get_selected_layers()[0].get_mask(), data["form"], zlib.decompress(base64.b64decode(data["mask"])))
    return copy


# Puppet warp

def read_pins(config, width, height):
    """Pairs of points in pixels: where each pin was put, and where it is now."""
    try:
        found = json.loads(config.get_property("pins") or "[]")
        return [((a * width, b * height), (c * width, d * height)) for (a, b), (c, d) in found]
    except (ValueError, TypeError):
        return []


def puppet_warp(image, config):
    """Bend a layer with pins. The result is a new layer; the original stays below it, hidden."""
    layer = one_layer(image)
    if layer.is_group():
        raise ValueError(_("Select one layer that is not a group."))
    width, height, mode = layer.get_width(), layer.get_height(), config.get_property("mode")
    pins = read_pins(config, width, height)
    if not any(math.dist(a, b) > 0.01 for a, b in pins):
        raise ValueError(_("Click to put some pins, and drag one of them."))
    bench = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_NON_LINEAR)
    try:
        bench.undo_disable()
        profile = image.get_color_profile()
        if profile:
            bench.set_color_profile(profile)
        work = Gimp.Layer.new_from_drawable(layer, bench)
        bench.insert_layer(work, None, 0)
        if isinstance(work, Gimp.Rasterizable) and not work.is_rasterized():
            work.rasterize()
        if work.get_mask():
            work.remove_mask(Gimp.MaskApplyMode.APPLY)
        work.merge_filters()
        work.set_mode(Gimp.LayerMode.NORMAL)
        work.set_opacity(100)
        work.set_visible(True)
        if not work.has_alpha():
            work.add_alpha()
        work.set_offsets(0, 0)
        # Bend only the part that is not empty, with room for what goes out of the layer.
        bench.select_item(Gimp.ChannelOps.REPLACE, work)
        _ok, some, x0, y0, x1, y1 = Gimp.Selection.bounds(bench)
        Gimp.Selection.none(bench)
        if not some:
            raise ValueError(_("This layer is empty."))
        fn = follow_pins(pins, mode)
        a, b, c, d = reach(lambda x, y: fn(x + x0, y + y0), x1 - x0, y1 - y0)
        left, top = max(-width, math.floor(min(a, x0)) - 8), max(-height, math.floor(min(b, y0)) - 8)
        right, bottom = min(2 * width, math.ceil(max(c, x1)) + 8), min(2 * height, math.ceil(max(d, y1)) + 8)
        w, h = right - left, bottom - top
        bench.resize(w, h, -left, -top)
        work.resize_to_image_size()
        pins = [((a - left, b - top), (c - left, d - top)) for (a, b), (c, d) in pins]
        fine = (110 if engine.preview_scale == 1.0 else 56) / max(w, h)
        columns, rows = max(4, round(w * fine)), max(4, round(h * fine))
        maps = [displacement_map(bench, values, columns, rows) for values in source_shifts(pins, mode, columns, rows, w, h)]
        bend = Gimp.DrawableFilter.new(work, "gegl:displace", "Bend")
        options = bend.get_config()
        for name, value in (("amount-x", STEP), ("amount-y", STEP), ("abyss-policy", "none")):
            options.set_property(name, value)
        bend.set_aux_input("aux", maps[0])
        bend.set_aux_input("aux2", maps[1])
        bend.update()
        work.merge_filter(bend)
        for item in maps:
            bench.remove_layer(item)
        result = Gimp.Layer.new_from_drawable(work, image)
    finally:
        bench.delete()
    image.insert_layer(result, layer.get_parent(), image.get_item_position(layer))
    x, y = layer.get_offsets()[1:]
    result.set_offsets(x + left, y + top)
    result.set_name("%s (%s)" % (layer.get_name(), _("bent")))
    result.set_mode(layer.get_mode())
    result.set_opacity(layer.get_opacity())
    layer.set_visible(False)
    image.set_selected_layers([result])


def displacement_map(image, values, columns, rows):
    """A layer whose gray says how far away each pixel has to look: 0.5 is nowhere. It may go below 0 and above 1."""
    item = Gimp.Layer.new(image, "map", columns, rows, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(item, None, 0)
    data = array.array("f", [1.0]) * (4 * len(values))
    gray = array.array("f", [0.5 + v / (2 * STEP) for v in values])
    data[0::4] = data[1::4] = data[2::4] = gray
    buffer = item.get_buffer()
    buffer.set(Gegl.Rectangle.new(0, 0, columns, rows), "R'G'B'A float", data.tobytes())
    buffer.flush()
    item.update(0, 0, columns, rows)
    engine.stretch(item, image.get_width(), image.get_height())
    return item


MASK_TOOLS = {
    "mask-options": ("Layers", "Mask properties...", mask_properties, "Soften, grow or lighten a mask, and change it again later"),
    "puppet-warp":  ("Retouch", "Puppet warp...", puppet_warp, "Bend a layer by moving pins"),
}
MASK_ARGUMENTS = {
    "mask-options": [("scale", "feather", "Soft edges (px)", 0, 250, 0), ("scale", "grow", "Shrink or grow (px)", -100, 100, 0),
                     ("scale", "contrast", "Contrast", 0, 100, 0), ("scale", "density", "Density (%)", 0, 100, 100),
                     ("switch", "invert", "Invert", False)],
    "puppet-warp": [("choice", "mode", "How it bends", {"rigid": "Rigid", "normal": "Normal", "flexible": "Flexible"}, "rigid"),
                    ("memo", "pins", "Pins")],
}
