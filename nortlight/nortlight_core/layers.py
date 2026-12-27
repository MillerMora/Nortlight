# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Layer tools: fill layers, clipping masks and Blend If."""
import math

from gi.repository import Gegl, Gimp

from . import engine
from .engine import (MARK_FLAGS, add_filter, add_mask, make_free_curve, mask_value, new_layer, picked_color, select_layers, stack,
                     without_selection)
from .i18n import _
from .looks import blend_if_curve

CLIP_GROUP = "nortlight-clip-group"          # parasite that marks the groups made by clipping_mask


def fill_color(image, config):
    with without_selection(image):
        layer = new_layer(image, _("Color fill"))
        layer.fill(Gimp.FillType.WHITE)
        add_filter(layer, "gegl:color-overlay", _("Color"), value=picked_color(config.get_property("color"), "#c0392b"))
    finish_fill(image, layer, config)


def fill_gradient(image, config):
    w, h = image.get_width(), image.get_height()
    with without_selection(image):
        layer = new_layer(image, _("Gradient fill"))
        Gimp.context_push()
        gradient = config.get_property("gradient")
        if gradient:
            Gimp.context_set_gradient(gradient)
        Gimp.context_set_gradient_reverse(config.get_property("reverse"))
        if config.get_property("shape") == "radial":
            shape, start = Gimp.GradientType.RADIAL, (w / 2, h / 2)
            end = (w / 2 + math.hypot(w, h) / 2, h / 2)
        else:
            angle = math.radians(config.get_property("angle"))
            dx, dy = math.cos(angle), math.sin(angle)
            reach = (abs(w * dx) + abs(h * dy)) / 2
            shape = Gimp.GradientType.LINEAR
            start, end = (w / 2 - dx * reach, h / 2 - dy * reach), (w / 2 + dx * reach, h / 2 + dy * reach)
        layer.edit_gradient_fill(shape, 0, False, 1, 0, True, *start, *end)
        Gimp.context_pop()
    finish_fill(image, layer, config)


def fill_pattern(image, config):
    w, h = image.get_width(), image.get_height()
    # Patterns have a size in pixels, so a small preview must shrink them as much as the photo.
    k = config.get_property("scale") / 100.0 * engine.preview_scale
    if k < 0.75:
        repeat_small(image, config, k)
        return
    with without_selection(image):
        layer = Gimp.Layer.new(image, _("Pattern fill"), max(1, math.ceil(w / k)), max(1, math.ceil(h / k)),
                               Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        Gimp.context_push()
        pattern = config.get_property("pattern")
        if pattern:
            Gimp.context_set_pattern(pattern)
        Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
        layer.fill(Gimp.FillType.PATTERN)
        if (layer.get_width(), layer.get_height()) != (w, h):
            layer.scale(w, h, False)
        Gimp.context_pop()
    finish_fill(image, layer, config)


def repeat_small(image, config, k):
    """Filling a layer many times larger than the photo and shrinking it would be slow: only a few repetitions are shrunk."""
    pattern = config.get_property("pattern") or Gimp.context_get_pattern()
    _ok, wide, high, _depth = pattern.get_info()

    def block(length):                       # as many repetitions as needed to end up, almost exactly, in whole pixels
        few = range(max(1, math.ceil(48 / (length * k))), max(1, math.ceil(48 / (length * k))) + 24)
        times = min(few, key=lambda n: abs(max(1, round(n * length * k)) / (n * length * k) - 1.0))
        return times * length, max(1, round(times * length * k))
    (across, columns), (down, rows) = block(wide), block(high)
    bench = Gimp.Image.new(across, down, Gimp.ImageBaseType.RGB)
    try:
        piece = Gimp.Layer.new(bench, "Pattern", across, down, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
        bench.insert_layer(piece, None, 0)
        Gimp.context_push()
        Gimp.context_set_pattern(pattern)
        Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
        piece.fill(Gimp.FillType.PATTERN)
        piece.scale(columns, rows, False)
        Gimp.context_pop()
        w, h = image.get_width(), image.get_height()
        layer = Gimp.Layer.new(image, _("Pattern fill"), w, h, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        buffer = layer.get_buffer()
        buffer.set_pattern(Gegl.Rectangle.new(0, 0, w, h), piece.get_buffer(), 0, 0)
        buffer.flush()
        layer.update(0, 0, w, h)
    finally:
        bench.delete()
    finish_fill(image, layer, config)


def finish_fill(image, layer, config):
    layer.set_opacity(config.get_property("opacity"))
    add_mask(image, layer)
    image.set_selected_layers([layer])


def siblings_of(image, layer):
    parent = layer.get_parent()
    return parent, (parent.get_children() if parent else image.get_layers())


def is_clip_group(layer):
    return bool(layer and layer.is_group() and layer.get_parasite(CLIP_GROUP))


def clipping_mask(image, config):
    """Clip the selected layers to the one below, or release them if they are already clipped."""
    selected = [layer for layer in image.get_selected_layers()]
    if not selected:
        raise ValueError(_("Select the layer you want to clip."))
    parent, siblings = siblings_of(image, selected[0])
    ids = {layer.get_id() for layer in selected}
    selected = [layer for layer in siblings if layer.get_id() in ids]        # same level, top to bottom

    if is_clip_group(parent):
        release(image, parent, [layer for layer in selected if layer.get_id() != siblings[-1].get_id()])
        return
    lowest = max(i for i, layer in enumerate(siblings) if layer.get_id() in ids)
    if lowest + 1 >= len(siblings):
        raise ValueError(_("There is no layer below to clip to."))
    base = siblings[lowest + 1]
    group = base
    if not is_clip_group(base):
        # A group of its own: GIMP clips to everything below, and inside it that is only the base.
        group = Gimp.GroupLayer.new(image, base.get_name())
        image.insert_layer(group, parent, image.get_item_position(base))
        group.attach_parasite(Gimp.Parasite.new(CLIP_GROUP, MARK_FLAGS, b"1"))
        group.set_mode(base.get_mode())
        group.set_opacity(base.get_opacity())
        base.set_mode(Gimp.LayerMode.NORMAL)
        base.set_opacity(100)
        image.reorder_item(base, group, 0)
    for layer in reversed(selected):
        image.reorder_item(layer, group, 0)
        if layer.get_mode() != Gimp.LayerMode.PASS_THROUGH:      # those already stay inside the group
            layer.set_composite_mode(Gimp.LayerCompositeMode.CLIP_TO_BACKDROP)
    select_layers(image, selected)


def release(image, group, layers):
    if not layers:
        raise ValueError(_("Select the clipped layer, not its base."))
    parent = group.get_parent()
    for layer in reversed(layers):
        if layer.get_mode() != Gimp.LayerMode.PASS_THROUGH:
            layer.set_composite_mode(Gimp.LayerCompositeMode.AUTO)
        image.reorder_item(layer, parent, image.get_item_position(group))
    rest = group.get_children()
    if len(rest) == 1:                       # only the base is left: undo the group too
        base = rest[0]
        base.set_mode(group.get_mode())
        base.set_opacity(group.get_opacity())
        image.reorder_item(base, parent, image.get_item_position(group))
        image.remove_layer(group)
    select_layers(image, layers)


def same_layer(image, layer, copy):
    """The layer of a duplicated image that corresponds to this one, by its place in the tree."""
    path = []
    while layer:
        path.append(image.get_item_position(layer))
        layer = layer.get_parent()
    twin = copy.get_layers()[path.pop()]
    while path:
        twin = twin.get_children()[path.pop()]
    return twin


def blend_if(image, config):
    """Hide a layer where it, or what lies below it, is too dark or too light."""
    selected = image.get_selected_layers()
    if len(selected) != 1:
        raise ValueError(_("Select one layer."))
    target = selected[0]
    fn = blend_if_curve(*(config.get_property(k) / 255.0 for k in
                          ("shadows", "shadow-softness", "highlights", "highlight-softness")))
    copy = image.duplicate()
    try:
        copy.undo_disable()
        if not Gimp.Selection.is_empty(copy):
            Gimp.Selection.none(copy)
        twin = same_layer(image, target, copy)
        if config.get_property("source") == "this":
            tones = Gimp.Layer.new_from_drawable(twin, copy)
            copy.insert_layer(tones, None, 0)
            tones.set_offsets(*twin.get_offsets()[1:])
            tones.resize_to_image_size()
        else:
            layer = twin                     # hide it, and everything above it at every level
            while layer:
                parent, siblings = siblings_of(copy, layer)
                for sibling in siblings:
                    if sibling.get_id() == layer.get_id():
                        break
                    sibling.set_visible(False)
                layer = parent
            twin.set_visible(False)
            tones = Gimp.Layer.new_from_visible(copy, copy, "Below")
            copy.insert_layer(tones, None, 0)
        add_filter(tones, "gimp:desaturate", "Luminosity", bake=True, mode=Gimp.DesaturateMode.LUMA)
        add_filter(tones, "gimp:curves", "Range", bake=True, curve=make_free_curve(lambda x: mask_value(fn(x))))
        with without_selection(image):
            matte = Gimp.Layer.new_from_drawable(tones, image)
            image.insert_layer(matte, None, 0)
            x, y = target.get_offsets()[1:]
            matte.resize(target.get_width(), target.get_height(), -x, -y)
            old = target.get_mask()
            if old and config.get_property("keep-mask"):
                previous = Gimp.Layer.new_from_drawable(old, image)
                image.insert_layer(previous, None, 0)
                previous.set_offsets(x, y)
                matte = stack(image, matte, previous, Gimp.LayerMode.MULTIPLY, Gimp.LayerColorSpace.RGB_LINEAR)
            mask = matte.create_mask(Gimp.AddMaskType.COPY)
            image.remove_layer(matte)
            if old:
                target.remove_mask(Gimp.MaskApplyMode.DISCARD)
            target.add_mask(mask)
    finally:
        copy.delete()
    image.set_selected_layers([target])


# procedure suffix: (submenu, menu label, function, description)
LAYER_TOOLS = {
    "fill-color":    ("Layers", "Color fill...", fill_color, "A layer of one color that you can change later"),
    "fill-gradient": ("Layers", "Gradient fill...", fill_gradient, "A layer with a gradient"),
    "fill-pattern":  ("Layers", "Pattern fill...", fill_pattern, "A layer with a pattern"),
    "clip":          ("Layers", "Clipping mask (create or release)", clipping_mask, "Show the selected layers only where the layer below has content"),
    "blend-if":      ("Layers", "Blend If...", blend_if, "Hide a layer in the darkest or lightest areas"),
}

OPACITY = ("scale", "opacity", "Opacity", 0, 100, 100)
LAYER_ARGUMENTS = {
    "fill-color": [("color", "color", "Color", "#c0392b"), OPACITY],
    "fill-gradient": [("gradient", "gradient", "Gradient"),
                      ("choice", "shape", "Shape", {"linear": "Linear", "radial": "Radial"}, "linear"),
                      ("scale", "angle", "Angle", -180, 180, 90), ("switch", "reverse", "Reverse", False), OPACITY],
    "fill-pattern": [("pattern", "pattern", "Pattern"), ("scale", "scale", "Scale (%)", 10, 400, 100), OPACITY],
    "blend-if": [("choice", "source", "Look at", {"below": "Layers below", "this": "This layer"}, "below"),
                 ("scale", "shadows", "Hide darker than", 0, 255, 0), ("scale", "shadow-softness", "Shadow softness", 0, 255, 40),
                 ("scale", "highlights", "Hide lighter than", 0, 255, 255), ("scale", "highlight-softness", "Highlight softness", 0, 255, 40),
                 ("switch", "keep-mask", "Combine with the current mask", True)],
}
