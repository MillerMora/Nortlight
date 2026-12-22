# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Combine several aligned photos of the same scene."""
from gi.repository import Gimp

from .engine import add_filter, empty_copy, make_free_curve, mask_value, selected_in_order, stack, stretch
from .i18n import _
from .looks import smooth_band
from .selections import sharpness

MAX_MEDIAN = 9


def chosen_layers(image, least=2):
    layers = [layer for layer in selected_in_order(image) if not layer.is_group()]
    if len(layers) < least:
        raise ValueError(_("Select two or more layers, one per photo."))
    return layers


def image_stack(image, config):
    layers = chosen_layers(image)
    mode, modes = config.get_property("mode"), Gimp.LayerMode
    copy = empty_copy(image)
    try:
        copy.convert_precision(Gimp.Precision.FLOAT_LINEAR if copy.get_precision() != Gimp.Precision.FLOAT_LINEAR
                               else copy.get_precision())
        frames = []
        for layer in layers:
            frame = Gimp.Layer.new_from_drawable(layer, copy)
            copy.insert_layer(frame, None, 0)
            frame.set_mode(modes.NORMAL)
            frame.set_opacity(100)
            frame.set_offsets(*layer.get_offsets()[1:])
            frame.resize_to_image_size()
            frames.append(frame)
        if mode == "mean":
            result = frames[0]
            for i, frame in enumerate(frames[1:], 2):
                copy.reorder_item(result, None, 0)
                copy.reorder_item(frame, None, 0)
                frame.set_composite_space(Gimp.LayerColorSpace.RGB_LINEAR)
                frame.set_opacity(100.0 / i)
                result = copy.merge_down(frame, Gimp.MergeType.EXPAND_AS_NECESSARY)
        elif mode == "median":
            if len(frames) > MAX_MEDIAN:
                raise ValueError(_("The median works with up to %d photos.") % MAX_MEDIAN)
            result = median(copy, frames)
        else:
            result = frames[0]
            for frame in frames[1:]:
                result = stack(copy, result, frame, modes.LIGHTEN_ONLY if mode == "lightest" else modes.DARKEN_ONLY)
        layer = Gimp.Layer.new_from_drawable(result, image)
    finally:
        copy.delete()
    image.insert_layer(layer, None, 0)
    layer.set_name("%s: %s" % (_("Image stack"), _(mode.capitalize())))
    layer.set_mode(Gimp.LayerMode.NORMAL)
    image.set_selected_layers([layer])


def median(image, frames):
    """Median of each pixel: sort the photos with minimum and maximum until the middle one is known."""
    frames = list(frames)
    wanted = (len(frames) - 1) // 2
    for last in range(len(frames) - 1, wanted - 1, -1):
        for i in range(last):                # moves the largest value to position "last"
            a, b = frames[i], frames[i + 1]
            a2, b2 = a.copy(), b.copy()
            image.insert_layer(a2, None, 0)
            image.insert_layer(b2, None, 0)
            frames[i] = stack(image, a, b, Gimp.LayerMode.DARKEN_ONLY)
            frames[i + 1] = stack(image, a2, b2, Gimp.LayerMode.LIGHTEN_ONLY)
    return frames[wanted]


def focus_stack(image, config):
    """Keep each area from the photo where it is sharpest, with masks that can be corrected by hand."""
    layers = chosen_layers(image)
    side = max(image.get_width(), image.get_height())
    area = max(4.0, side * config.get_property("area") / 2000.0)
    # A mask this smooth needs no more pixels, and in a large photo the finest detail is only noise.
    k = min(1.0, 3000.0 / side)
    area *= k
    rest = max(1.0, min(4.0, area / 12.0))   # once the detail is measured, its average needs far fewer pixels
    area /= rest
    copy = empty_copy(image)
    masks = []
    try:
        best = None
        for layer in layers:
            detail = Gimp.Layer.new_from_drawable(layer, copy)
            copy.insert_layer(detail, None, 0)
            detail.set_mode(Gimp.LayerMode.NORMAL)
            detail.set_opacity(100)
            detail.set_offsets(*layer.get_offsets()[1:])
            detail.resize_to_image_size()
            stretch(detail, max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k)))
            sharpness(detail, area, rest)
            if best is None:
                best = detail
                masks.append(None)
                continue
            win, previous = detail.copy(), best.copy()
            copy.insert_layer(win, None, 0)
            copy.insert_layer(previous, None, 0)
            win = stack(copy, win, previous, Gimp.LayerMode.SUBTRACT)
            add_filter(win, "gimp:curves", "Winner", bake=True, curve=make_free_curve(smooth_band(0.0, 0.02, 2, 3)))
            add_filter(win, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=area / 6, std_dev_y=area / 6)
            add_filter(win, "gimp:curves", "To mask", bake=True, curve=make_free_curve(mask_value))
            masks.append(win)
            best = stack(copy, best, detail, Gimp.LayerMode.LIGHTEN_ONLY)
        group = Gimp.GroupLayer.new(image, _("Focus stack"))
        image.insert_layer(group, None, 0)
        for layer, win in zip(layers, masks):
            photo = Gimp.Layer.new_from_drawable(layer, image)
            image.insert_layer(photo, group, 0)
            photo.set_name(layer.get_name())
            photo.set_offsets(*layer.get_offsets()[1:])
            photo.set_visible(True)
            photo.resize_to_image_size()
            if win:
                matte = Gimp.Layer.new_from_drawable(win, image)
                image.insert_layer(matte, None, 0)
                stretch(matte, image.get_width(), image.get_height())
                photo.add_mask(matte.create_mask(Gimp.AddMaskType.COPY))
                image.remove_layer(matte)
    finally:
        copy.delete()
    image.set_selected_layers([group])


STACK_TOOLS = {
    "image-stack": ("Combine photos", "Image stack...", image_stack, "Mean, median, lightest or darkest of several photos"),
    "focus-stack": ("Combine photos", "Focus stack...", focus_stack, "Join the sharpest parts of several photos"),
}
STACK_ARGUMENTS = {
    "image-stack": [("choice", "mode", "Result", {"median": "Median", "mean": "Mean", "lightest": "Lightest",
                                                  "darkest": "Darkest"}, "median")],
    "focus-stack": [("scale", "area", "Detail size", 5, 100, 30)],
}
