# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Retouching: patch, move, align, sharpen, automatic levels, calculations and perspective crop."""
import contextlib
import math

from gi.repository import Gegl, Gimp

from . import engine
from .engine import (add_by_channel, add_filter, add_mask, adjustment_group, color, empty_copy, make_free_curve, mask_value, picked_color,
                     save_selection, scale_of, stack, stamp_visible, stretch, visible_copy, without_selection)
from .i18n import _
from .looks import smooth_band
from .matching import (Gray, align, apply_similarity, best_source, convex, homography, percentiles, refine_fit)
from .focus import resample
from .regions import enclosed, painted
from .selections import Strokes, Study, layer_of, output_gray, read_strokes, sharpness
from .stacks import chosen_layers

MODES = Gimp.LayerMode


def pixels_of(item, side):
    """A small version (up to 1024 px, GIMP's limit) of an image or layer as (width, height, [(r, g, b)...])."""
    k = min(1.0, side / max(item.get_width(), item.get_height()))
    pixbuf = item.get_thumbnail(max(1, round(item.get_width() * k)), max(1, round(item.get_height() * k)),
                                Gimp.PixbufTransparency.KEEP_ALPHA)
    data, step, row = pixbuf.get_pixels(), pixbuf.get_n_channels(), pixbuf.get_rowstride()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    result = []
    for y in range(height):
        line = data[y * row:y * row + width * step]
        result += zip(line[0::step], line[1::step], line[2::step])
    return width, height, result


# Patch and move

SOURCES = {}                                 # areas already found while a dialog is open: the options do not change them


def patch_source(copy, flat):
    """The area that best continues what surrounds the selection, as a shift in pixels."""
    key = copy.get_width(), copy.get_height(), *Gimp.Selection.bounds(copy)[2:]
    if key not in SOURCES:
        SOURCES[key] = search_source(copy, flat)
    return SOURCES[key]


def search_source(copy, flat):
    marker = Gimp.Layer.new(copy, "hole", copy.get_width(), copy.get_height(), Gimp.ImageType.RGBA_IMAGE, 100, MODES.NORMAL)
    copy.insert_layer(marker, None, 0)
    with without_selection(copy):
        Gimp.context_push()
        Gimp.context_set_foreground(color("black"))
        marker.fill(Gimp.FillType.FOREGROUND)
        Gimp.context_pop()
    marker.edit_fill(Gimp.FillType.WHITE)
    shift, reach, previous = None, None, 1
    for side in (110, 440, 1000):
        width, height, pixels = pixels_of(flat, side)
        hole = {i for i, p in enumerate(pixels_of(marker, side)[2]) if p[0] > 8}
        if shift:
            k = width / previous
            shift = round(shift[0] * k), round(shift[1] * k)
            reach = math.ceil(k) + 1
        shift = best_source(pixels, width, height, hole, shift, reach) or shift
        if shift is None:
            break
        previous = width
        if width >= copy.get_width():
            break
    copy.remove_layer(marker)
    if shift is None:
        raise ValueError(_("The selected area is too large to find a source for it."))
    k = copy.get_width() / previous
    return round(shift[0] * k), round(shift[1] * k)


def seamless(copy, target, source, blend=1.0):
    """Put source over target inside the selection, without a visible edge. Returns the layer.

    The difference at the edge is spread smoothly inwards, which is what healing does.
    """
    x0, y0, x1, y1 = Gimp.Selection.bounds(copy)[2:]
    size = max(x1 - x0, y1 - y0)
    region = Gimp.Selection.save(copy)
    difference = target.copy()
    copy.insert_layer(difference, None, 0)
    difference.add_alpha()
    minus = source.copy()
    copy.insert_layer(minus, None, 0)
    with without_selection(copy):
        # Below 0 and above 1 matter here, so the image must be in floating point.
        difference = stack(copy, difference, minus, MODES.GRAIN_EXTRACT)
        difference.add_alpha()
    difference.edit_clear()
    with without_selection(copy):
        membrane = None
        radius = max(2.0, size / 2.0)
        while radius >= 1.0:
            level = difference.copy()
            copy.insert_layer(level, None, 0)
            add_filter(level, "gegl:gaussian-blur", "Spread", bake=True, std_dev_x=radius, std_dev_y=radius)
            # Blurring also fades the edge; a full edge keeps the exact color there.
            add_filter(level, "gimp:levels", "Cover", bake=True, channel=Gimp.HistogramChannel.ALPHA,
                       high_input=0.002 if membrane is None else 0.5, clamp_output=True)
            membrane = stack(copy, membrane, level, MODES.NORMAL) if membrane else level
            radius /= 2.5
        membrane.set_opacity(100 * blend)
        result = source.copy()
        copy.insert_layer(result, None, 0)
        result = stack(copy, result, membrane, MODES.GRAIN_MERGE)
        copy.remove_layer(difference)
        result.add_alpha()
    copy.select_item(Gimp.ChannelOps.REPLACE, region)
    Gimp.Selection.feather(copy, max(0.7, min(6.0, size / 60.0)))
    Gimp.Selection.invert(copy)
    result.edit_clear()
    copy.select_item(Gimp.ChannelOps.REPLACE, region)
    copy.remove_channel(region)
    return result


def shifted(copy, layer, dx, dy):
    """A copy of the layer moved by (dx, dy), still the size of the image."""
    result = layer.copy()
    copy.insert_layer(result, None, 0)
    result.set_offsets(round(dx), round(dy))
    result.resize_to_image_size()
    return result


def working_copy(image):
    if Gimp.Selection.is_empty(image):
        raise ValueError(_("Paint over the area first, or select it."))
    return visible_copy(image, True, False)


@contextlib.contextmanager
def painted_area(image, config, whole):
    """What was painted, as the selection, for a moment. Without strokes, the one there is.

    whole: a stroke finds the whole thing, as in the quick selection. If not, only what is painted counts.
    """
    strokes = read_strokes(config)
    if not any(s["keep"] for s in strokes):
        yield
        return
    def build(copy, _flat):
        k = min(1.0, 1000.0 / max(copy.get_width(), copy.get_height()))
        columns, rows = max(1, round(copy.get_width() * k)), max(1, round(copy.get_height() * k))
        cover = painted(strokes, columns, rows)
        inside = enclosed([v > 127 for v in cover], columns, rows)
        cover = bytes(max(v, 255 * i) for v, i in zip(cover, inside))
        if whole:
            # What goes on from the strokes counts only close to them: a short stroke must not take half the photo.
            near = painted([{**s, "size": 3 * s["size"] + 0.01} for s in strokes if s["keep"]], columns, rows)
            cells, width, height, _exact = (Study.ready or Study(image, True)).choose(Strokes(config.get_property("strokes")))
            grown = resample(cells, width, height, columns, rows)
            away = painted([{**s, "keep": True} for s in strokes if not s["keep"]], columns, rows)
            cover = bytes(max(c, n) if g and not o else c for c, n, g, o in zip(cover, near, grown, away))
        layer = layer_of(copy, [cover] * 3, columns, rows)
        stretch(layer, copy.get_width(), copy.get_height())
        return layer
    output_gray(image, build)
    if whole:
        Gimp.Selection.grow(image, max(1, round(max(image.get_width(), image.get_height()) * 0.004)))
    try:
        yield
    finally:
        Gimp.Selection.none(image)


def heal(copy, target, dx, dy, blend=1.0, origin=None):
    """Cover the selection with what is at a distance of (dx, dy). Only the area around it is computed."""
    source = shifted(copy, origin or target, -dx, -dy)
    copy.reorder_item(target, None, 0)
    copy.reorder_item(source, None, 0)
    x0, y0, x1, y1 = Gimp.Selection.bounds(copy)[2:]
    margin = max(x1 - x0, y1 - y0) // 2 + 8
    x, y = max(0, x0 - margin), max(0, y0 - margin)
    area = copy.duplicate()
    try:
        area.undo_disable()
        area.crop(min(copy.get_width(), x1 + margin) - x, min(copy.get_height(), y1 + margin) - y, x, y)
        if area.get_precision() != Gimp.Precision.FLOAT_NON_LINEAR:
            area.convert_precision(Gimp.Precision.FLOAT_NON_LINEAR)
        above, below = area.get_layers()[:2]
        healed = seamless(area, below, above, blend)
        result = Gimp.Layer.new_from_drawable(healed, copy)
        left, top = healed.get_offsets()[1:]
    finally:
        area.delete()
    copy.insert_layer(result, None, 0)
    result.set_offsets(left + x, top + y)
    copy.remove_layer(source)
    return result


def add_results(image, copy, layers, name):
    with without_selection(image):
        result = None
        for part in layers:
            layer = Gimp.Layer.new_from_drawable(part, image)
            image.insert_layer(layer, None, 0)
            layer.set_offsets(*part.get_offsets()[1:])
            layer.set_mode(MODES.NORMAL)
            layer.set_opacity(100)
            result = image.merge_down(layer, Gimp.MergeType.EXPAND_AS_NECESSARY) if result else layer
        result.set_name(name)
        image.set_selected_layers([result])
        image.autocrop_selected_layers(result)


def patch(image, config):
    with painted_area(image, config, False):
        cover(image, config)


def cover(image, config):
    copy, flat = working_copy(image)
    try:
        if config.get_property("source") == "auto":
            dx, dy = patch_source(copy, flat)
        else:
            dx = config.get_property("horizontal") / 100.0 * image.get_width()
            dy = config.get_property("vertical") / 100.0 * image.get_height()
        add_results(image, copy, [heal(copy, flat, dx, dy, config.get_property("blend") / 100.0)], _("Patch"))
    finally:
        copy.delete()


def content_move(image, config):
    with painted_area(image, config, True):
        move_and_fill(image, config)


def move_and_fill(image, config):
    dx = round(config.get_property("horizontal") / 100.0 * image.get_width())
    dy = round(config.get_property("vertical") / 100.0 * image.get_height())
    copy, flat = working_copy(image)
    try:
        layers, blend = [], config.get_property("blend") / 100.0
        background, moved = flat, flat.copy()
        copy.insert_layer(moved, None, 0)
        if config.get_property("fill"):
            hole = heal(copy, flat, *patch_source(copy, flat))
            layers.append(hole.copy())
            layers[0].set_offsets(*hole.get_offsets()[1:])
            copy.insert_layer(layers[0], None, 0)
            with without_selection(copy):
                background = stack(copy, flat, hole, MODES.NORMAL)
        Gimp.Selection.translate(copy, dx, dy)
        if Gimp.Selection.is_empty(copy):
            raise ValueError(_("That would move it out of the image."))
        layers.append(heal(copy, background, -dx, -dy, blend, moved))
        add_results(image, copy, layers, _("Moved area"))
    finally:
        copy.delete()


# Align layers

LEVELS = (90, 360, 1000)


def gray_levels(layer):
    result = []
    for side in LEVELS:
        if result and result[-1].width >= layer.get_width():
            break
        width, height, pixels = pixels_of(layer, side)
        result.append(Gray(width, height, bytes([(2 * r + 5 * g + b) // 8 for r, g, b in pixels])))
    return result


def full_gray(layer):
    data = layer.get_buffer().get(Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height()), 1.0, "Y' u8",
                                  Gegl.AbyssPolicy.CLAMP)
    return Gray(layer.get_width(), layer.get_height(), data)


def auto_align(image, config):
    """Move, rotate and scale the selected layers to match the lowest one."""
    layers = chosen_layers(image)
    copy, failed = empty_copy(image), []
    try:

        def full_size(layer):
            frame = Gimp.Layer.new_from_drawable(layer, copy)
            copy.insert_layer(frame, None, 0)
            frame.set_offsets(*layer.get_offsets()[1:])
            frame.resize_to_image_size()
            return frame
        reference = full_size(layers[-1])
        goal, goal_full = gray_levels(reference), full_gray(reference)
        for layer in layers[:-1]:
            frame = full_size(layer)
            fit = align(gray_levels(frame), goal)
            if fit:
                k = frame.get_width() / min(frame.get_width(), goal[-1].width)
                fit = fit[0], fit[1], fit[2] * k, fit[3] * k
                if k > 1:                    # last step at full size, only around some points
                    fit = refine_fit(fit, full_gray(frame), goal_full, 15, max(3, math.ceil(k)), 7) or fit
            # Photos taken in a row turn or grow very little; anything else is a wrong match.
            if not fit or not 0.7 < math.hypot(fit[0], fit[1]) < 1.4:
                failed.append(layer.get_name())
                continue
            move_layer(layer, fit, image)
    finally:
        copy.delete()
    if failed:
        Gimp.message(_("Could not align: %s") % ", ".join(failed))


def move_layer(layer, fit, image):
    a, b, tx, ty = fit
    corners = [(0, 0), (image.get_width(), 0), (0, image.get_height())]
    shifts = [(apply_similarity(fit, x, y)[0] - x, apply_similarity(fit, x, y)[1] - y) for x, y in corners]
    if all(math.dist(shift, shifts[0]) < 0.4 for shift in shifts):       # a plain shift keeps every pixel sharp
        x, y = layer.get_offsets()[1:]
        layer.set_offsets(x + round(shifts[0][0]), y + round(shifts[0][1]))
        return
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
    Gimp.context_set_transform_direction(Gimp.TransformDirection.FORWARD)
    Gimp.context_set_transform_resize(Gimp.TransformResize.ADJUST)
    layer.transform_matrix(a, -b, tx, b, a, ty, 0, 0, 1)
    Gimp.context_pop()


# Perspective crop

def perspective_crop(image, config):
    w, h = image.get_width(), image.get_height()
    points = [(config.get_property("x%d" % i) / 100.0 * w, config.get_property("y%d" % i) / 100.0 * h) for i in range(1, 5)]
    if not convex(points):
        raise ValueError(_("The four corners must form a frame, in order, without crossing."))
    width = max(1, round((math.dist(points[0], points[1]) + math.dist(points[3], points[2])) / 2))
    height = max(1, round((math.dist(points[0], points[3]) + math.dist(points[1], points[2])) / 2))
    matrix = homography(points, [(0, 0), (width, 0), (width, height), (0, height)])
    with without_selection(image):
        Gimp.context_push()
        Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
        Gimp.context_set_transform_direction(Gimp.TransformDirection.FORWARD)
        Gimp.context_set_transform_resize(Gimp.TransformResize.CLIP)
        # The canvas must hold the result while it is transformed, or it would be cut.
        if width > w or height > h:
            image.resize(max(w, width), max(h, height), 0, 0)
            for layer in image.get_layers():
                if not layer.is_group():
                    layer.resize_to_image_size()
        for layer in image.get_layers():
            if not layer.is_group():
                layer.resize_to_image_size()
            layer.transform_matrix(*matrix)
        Gimp.context_pop()
        image.crop(width, height, 0, 0)
    Gimp.Selection.none(image)


# Sharpen and blur

def smart_sharpen(image, config):
    amount, radius = config.get_property("amount") / 100.0, config.get_property("radius") * engine.preview_scale
    noise, edges = config.get_property("noise") / 100.0, config.get_property("edges") / 100.0
    with without_selection(image):
        layer = stamp_visible(image, _("Smart sharpen"))
        mask_source = layer.copy() if edges else None
        if noise:
            add_filter(layer, "gegl:noise-reduction", "Noise", bake=True, opacity=noise, iterations=2)
        # Applied to the pixels: as filters, GIMP would take half a minute to redraw a 24 MP photo.
        add_filter(layer, "gegl:unsharp-mask", "Sharpen", bake=True, std_dev=max(0.3, radius), scale=amount * 1.6)
        layer.set_mode(MODES.LCH_LIGHTNESS)  # only light: no colored edges
        mask = None
        if edges:                            # leave skin, sky and out-of-focus areas alone
            image.insert_layer(mask_source, None, 0)
            k = min(1.0, 2000.0 / max(image.get_width(), image.get_height()))
            stretch(mask_source, max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k)))
            sharpness(mask_source, max(2.0, 6.0 * scale_of(image) * k))
            limit = 0.02 + 0.16 * edges
            add_filter(mask_source, "gimp:curves", "Edges", bake=True,
                       curve=make_free_curve(lambda x: mask_value(smooth_band(limit * 0.3, limit, 2, 3)(x))))
            stretch(mask_source, image.get_width(), image.get_height())
            mask = mask_source.create_mask(Gimp.AddMaskType.COPY)
            image.remove_layer(mask_source)
    if mask:
        layer.add_mask(mask)
        engine.restrict_to_selection(image, mask)
    else:
        add_mask(image, layer)
    image.set_selected_layers([layer])


def path_blur(image, config):
    """Motion blur along the shape of a path: copies of the photo, moved along it, are averaged."""
    from .vectors import path_points
    points = path_points(image)
    strength, steps = config.get_property("strength") / 100.0, int(config.get_property("quality"))
    total = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    places, position, i, start = [], 0.0, 0, 0.0
    for step in range(steps):                # points at equal distances along the path
        position = total * step / (steps - 1)
        while i < len(points) - 2 and start + math.dist(points[i], points[i + 1]) < position:
            start += math.dist(points[i], points[i + 1])
            i += 1
        size = math.dist(points[i], points[i + 1]) or 1.0
        t = min(1.0, (position - start) / size)
        places.append((points[i][0] + (points[i + 1][0] - points[i][0]) * t,
                       points[i][1] + (points[i + 1][1] - points[i][1]) * t))
    middle = places[len(places) // 2]
    copy, flat = visible_copy(image)
    try:
        if copy.get_precision() != Gimp.Precision.FLOAT_LINEAR:
            copy.convert_precision(Gimp.Precision.FLOAT_LINEAR)
        gap = total * strength / (steps - 1)
        if gap > 1.5:                        # hide the steps between copies
            add_filter(flat, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=gap / 2.5, std_dev_y=gap / 2.5)
        # The copies share their pixels, and joining all of them at once needs no pictures in between.
        moving = flat.copy()
        copy.insert_layer(moving, None, 0)
        moving.add_alpha()                   # the sides that a copy leaves empty keep what is below
        for n, (x, y) in enumerate(places, 1):
            layer = moving.copy()
            copy.insert_layer(layer, None, 0)
            layer.set_offsets(round((x - middle[0]) * strength), round((y - middle[1]) * strength))
            layer.set_composite_space(Gimp.LayerColorSpace.RGB_LINEAR)
            layer.set_opacity(100.0 / n)
        copy.remove_layer(moving)
        layer = Gimp.Layer.new_from_drawable(copy.flatten(), image)
    finally:
        copy.delete()
    image.insert_layer(layer, None, 0)
    layer.set_name(_("Path blur"))
    layer.set_mode(MODES.NORMAL)
    layer.set_opacity(100)
    add_mask(image, layer)
    image.set_selected_layers([layer])


# Color and light

def auto_levels(image, config):
    how, clip = config.get_property("mode"), config.get_property("clip") / 1000.0
    pixels = pixels_of(image, 500)[2]
    limits = [percentiles([p[c] for p in pixels], clip, clip) for c in range(3)]
    ch = Gimp.HistogramChannel
    group = adjustment_group(image, _({"tone": "Auto tone", "contrast": "Auto contrast", "color": "Auto color"}[how]))
    if how == "contrast":
        low, high = min(a for a, _b in limits), max(b for _a, b in limits)
        limits = [(low, high)] * 3
    ranges = [(low, max(low + 8, high)) for low, high in limits]
    gammas = [1.0, 1.0, 1.0]
    if how == "color":                       # and make the average of the midtones neutral
        means = []
        for c, (low, high) in enumerate(ranges):
            values = [min(1.0, max(0.0, (p[c] - low) / (high - low))) for p in pixels if 40 < sum(p) / 3 < 215]
            means.append(sum(values) / len(values) if values else 0.5)
        goal = sum(means) / 3
        gammas = [min(2.0, max(0.5, math.log(m) / math.log(goal))) if 0.02 < m < 0.98 and 0.02 < goal < 0.98 else 1.0
                  for m in means]
    add_by_channel(group, "gimp:levels", _("Levels"), {
        channel: {"trc": Gimp.TRCType.PERCEPTUAL, "low_input": low / 255.0, "high_input": high / 255.0, "gamma": gamma}
        for channel, (low, high), gamma in zip((ch.RED, ch.GREEN, ch.BLUE), ranges, gammas)})
    image.set_selected_layers([group])


def sponge(image, config):
    amount, black = config.get_property("amount") / 100.0, Gimp.AddMaskType.BLACK
    dull = adjustment_group(image, _("Desaturate (paint white on the mask)"), black)
    add_filter(dull, "gegl:saturation", _("Saturation"), scale=1.0 - amount)
    vivid = adjustment_group(image, _("Saturate (paint white on the mask)"), black)
    add_filter(vivid, "gegl:saturation", _("Saturation"), scale=1.0 + amount)
    image.set_selected_layers([vivid])


CHANNELS = {"gray": "Gray", "red": "Red", "green": "Green", "blue": "Blue", "saturation": "Saturation"}
COMPONENTS = {"red": "rgb-r", "green": "rgb-g", "blue": "rgb-b", "saturation": "hsv-s"}
BLENDS = {"multiply": "Multiply", "screen": "Screen", "overlay": "Overlay", "hardlight": "Hard light", "subtract": "Subtract",
          "difference": "Difference", "lighten_only": "Lighten only", "darken_only": "Darken only", "addition": "Addition",
          "normal": "Normal"}


def channel_of(copy, layer, name, invert):
    result = layer.copy()
    copy.insert_layer(result, None, 0)
    if name == "gray":
        add_filter(result, "gimp:desaturate", "Gray", bake=True, mode=Gimp.DesaturateMode.LUMA)
    else:
        add_filter(result, "gegl:component-extract", "Channel", bake=True, component=COMPONENTS[name], linear=False)
    if invert:
        add_filter(result, "gegl:invert-gamma", "Invert", bake=True)
    return result


def calculations(image, config):
    """Mix two channels into a selection, a mask, a channel or a layer."""
    def build(copy, flat):
        first = channel_of(copy, flat, config.get_property("first"), config.get_property("invert-first"))
        second = channel_of(copy, flat, config.get_property("second"), config.get_property("invert-second"))
        second.set_opacity(config.get_property("opacity"))
        return stack(copy, first, second, getattr(MODES, config.get_property("blend").upper()))
    output_gray(image, build, config.get_property("result"), _("Calculations"))


def apply_image(image, config):
    """Blend one channel of the visible image into the selected layer, through a new layer above."""
    def build(copy, flat):
        return channel_of(copy, flat, config.get_property("channel"), config.get_property("invert"))
    output_gray(image, build, "layer", _("Apply image"))
    layer = image.get_selected_layers()[0]
    layer.set_mode(getattr(MODES, config.get_property("blend").upper()))
    layer.set_blend_space(Gimp.LayerColorSpace.RGB_PERCEPTUAL)
    layer.set_opacity(config.get_property("opacity"))
    add_mask(image, layer)


# Erase by color and thin selections

def erase_color(image, config):
    """Hide a color of the selected layer with its mask, so that it can be brought back."""
    selected = [layer for layer in image.get_selected_layers() if not layer.is_group()]
    if len(selected) != 1:
        raise ValueError(_("Select one layer."))
    layer = selected[0]
    saved = None if Gimp.Selection.is_empty(image) else save_selection(image)
    Gimp.context_push()
    Gimp.context_set_defaults()
    Gimp.context_set_antialias(True)
    Gimp.context_set_sample_threshold(config.get_property("tolerance") / 100.0)
    Gimp.context_set_sample_transparent(False)
    Gimp.context_set_sample_merged(False)
    image.select_color(Gimp.ChannelOps.REPLACE, layer, picked_color(config.get_property("color"), "#ffffff"))
    if saved:
        image.select_item(Gimp.ChannelOps.INTERSECT, saved)
    if config.get_property("softness"):
        Gimp.Selection.feather(image, config.get_property("softness") * engine.preview_scale)
    if not layer.get_mask():
        layer.add_mask(layer.create_mask(Gimp.AddMaskType.WHITE))
    if not Gimp.Selection.is_empty(image):
        Gimp.context_set_foreground(color("black"))
        layer.get_mask().edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    Gimp.Selection.none(image)
    if saved:
        image.select_item(Gimp.ChannelOps.REPLACE, saved)
        image.remove_channel(saved)


def thin_selection(image, config):
    size = max(1, round(config.get_property("thickness")))
    w, h, k = image.get_width(), image.get_height(), config.get_property("position") / 100.0
    Gimp.context_push()
    Gimp.context_set_feather(False)
    Gimp.context_set_antialias(False)
    if config.get_property("direction") == "row":
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, min(h - size, round(k * (h - 1))), w, size)
    else:
        image.select_rectangle(Gimp.ChannelOps.REPLACE, min(w - size, round(k * (w - 1))), 0, size, h)
    Gimp.context_pop()


RETOUCH_TOOLS = {
    "patch":            ("Retouch", "Patch...", patch, "Paint over something and it is covered with another part of the photo"),
    "content-move":     ("Retouch", "Move and fill...", content_move, "Paint over something to move it, and the hole it leaves is covered"),
    "sponge":           ("Retouch", "Sponge...", sponge, "Two layers to paint more or less saturation"),
    "smart-sharpen":    ("Retouch", "Smart sharpen...", smart_sharpen, "Sharpen edges without adding noise"),
    "erase-color":      ("Retouch", "Erase a color...", erase_color, "Hide a color of the layer with its mask"),
    "path-blur":        ("Effects", "Path blur...", path_blur, "Motion blur with the shape of a path"),
    "auto-levels":      ("Adjustment layer", "Auto tone, contrast and color...", auto_levels, "Levels chosen from the photo itself"),
    "align":            ("Combine photos", "Auto-align layers", auto_align, "Line up photos of the same scene"),
    "perspective-crop": ("Workflow", "Perspective crop...", perspective_crop, "Straighten something seen at an angle"),
    "calculations":     ("Selection", "Calculations...", calculations, "Mix two channels into a selection, channel, mask or layer"),
    "thin-selection":   ("Selection", "Single row or column...", thin_selection, "A selection as thin as one pixel"),
    "apply-image":      ("Layers", "Apply image...", apply_image, "Blend one channel over the image"),
}
BLEND = ("scale", "blend", "Match the surroundings", 0, 100, 100)
STROKES = ("memo", "strokes", "Brush strokes")
RETOUCH_ARGUMENTS = {
    "patch": [("choice", "source", "Take it from", {"auto": "The most similar area", "manual": "The place I choose"}, "auto"),
              ("scale", "horizontal", "Horizontal distance (%)", -100, 100, 20), ("scale", "vertical", "Vertical distance (%)", -100, 100, 0), BLEND, STROKES],
    "content-move": [("scale", "horizontal", "Horizontal distance (%)", -100, 100, 20), ("scale", "vertical", "Vertical distance (%)", -100, 100, 0),
                     ("switch", "fill", "Cover the hole", True), BLEND, STROKES],
    "sponge": [("scale", "amount", "Amount", 0, 100, 60)],
    "smart-sharpen": [("scale", "amount", "Amount", 0, 200, 80), ("scale", "radius", "Radius (px)", 0.3, 20, 1.5),
                      ("scale", "noise", "Reduce noise", 0, 100, 0), ("scale", "edges", "Only edges", 0, 100, 40)],
    "erase-color": [("color", "color", "Color", "#ffffff"), ("scale", "tolerance", "Tolerance", 0, 100, 15),
                    ("scale", "softness", "Soft edges", 0, 50, 1)],
    "path-blur": [("scale", "strength", "Strength", 5, 200, 50), ("scale", "quality", "Quality", 6, 48, 24)],
    "auto-levels": [("choice", "mode", "Correct", {"tone": "Tone", "contrast": "Contrast", "color": "Color"}, "color"),
                    ("scale", "clip", "Clipping (per thousand)", 0, 50, 2)],
    "perspective-crop": [("hidden", axis + str(i), axis + str(i), 0, 100, value) for i, corner in enumerate(
        ((10, 10), (90, 10), (90, 90), (10, 90)), 1) for axis, value in zip("xy", corner)],
    "calculations": [("choice", "first", "First channel", CHANNELS, "gray"), ("switch", "invert-first", "Invert the first", False),
                     ("choice", "second", "Second channel", CHANNELS, "gray"), ("switch", "invert-second", "Invert the second", False),
                     ("choice", "blend", "Blend", BLENDS, "multiply"), ("scale", "opacity", "Opacity", 0, 100, 100),
                     ("choice", "result", "Result", {"selection": "Selection", "channel": "Channel", "mask": "Layer mask",
                                                     "layer": "Layer"}, "selection")],
    "apply-image": [("choice", "channel", "Channel", CHANNELS, "gray"), ("switch", "invert", "Invert", False),
                    ("choice", "blend", "Blend", BLENDS, "multiply"), ("scale", "opacity", "Opacity", 0, 100, 100)],
    "thin-selection": [("choice", "direction", "Direction", {"row": "Row", "column": "Column"}, "row"),
                       ("scale", "position", "Position (%)", 0, 100, 50), ("scale", "thickness", "Thickness (px)", 1, 20, 1)],
}
