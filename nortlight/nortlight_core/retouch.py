# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Retouching: patch, move, align, sharpen, automatic levels, calculations and perspective crop."""
import contextlib
import json
import math
from array import array

from gi.repository import GdkPixbuf, Gegl, Gimp

from . import engine, pauses
from .engine import (add_by_channel, add_filter, add_mask, adjustment_group, color, empty_copy, make_free_curve, mask_value, picked_color,
                     save_selection, scale_of, stack, stamp_visible, stretch, visible_copy, without_selection, write_pixels)
from .i18n import _
from .looks import smooth_band
from .matching import (Gray, align, apply_similarity, best_source, convex, even_tones, homography, levels_between, mismatch, refine_fit, smooth_fill)
from .focus import resample
from .pauses import breathe
from .regions import enclosed, painted
from .selections import Strokes, Study, layer_of, output_gray, put_mask, read_strokes, sharpness
from .stacks import chosen_layers

MODES = Gimp.LayerMode


def pixels_of(item, side):
    """A small version (up to 1024 px, GIMP's limit) of an image or layer as (width, height, [(r, g, b)...])."""
    k = min(1.0, side / max(item.get_width(), item.get_height()))
    pixbuf = item.get_thumbnail(max(1, round(item.get_width() * k)), max(1, round(item.get_height() * k)),
                                Gimp.PixbufTransparency.KEEP_ALPHA)
    return numbers_of(pixbuf)


def pixels_at(item, sides):
    """The same for several sizes, one by one from small to large. GIMP makes only the largest: each one takes it a while."""
    k = min(1.0, sides[-1] / max(item.get_width(), item.get_height()))
    breathe()
    large = item.get_thumbnail(max(1, round(item.get_width() * k)), max(1, round(item.get_height() * k)),
                               Gimp.PixbufTransparency.KEEP_ALPHA)
    breathe()
    for side in sides:
        k = min(1.0, side / max(item.get_width(), item.get_height()))
        size = max(1, round(item.get_width() * k)), max(1, round(item.get_height() * k))
        yield numbers_of(large if size == (large.get_width(), large.get_height()) else large.scale_simple(*size, GdkPixbuf.InterpType.BILINEAR))


def numbers_of(pixbuf):
    data, step, row = pixbuf.get_pixels(), pixbuf.get_n_channels(), pixbuf.get_rowstride()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    result = []
    for y in range(height):
        line = data[y * row:y * row + width * step]
        result += zip(line[0::step], line[1::step], line[2::step])
    breathe()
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
    sides = 110, 440, 1000
    for (width, height, pixels), (_w, _h, marks) in zip(pixels_at(flat, sides), pixels_at(marker, sides)):
        hole = {i for i, p in enumerate(marks) if p[0] > 8}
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


def spread(copy, layer, k):
    """A layer whose colors go on inside the selection as smoothly as possible. k: size of what is worked out, 1 or less."""
    columns, rows = max(3, round(layer.get_width() * k)), max(3, round(layer.get_height() * k))
    area = Gegl.Rectangle.new(0, 0, columns, rows)
    colors = array("f", layer.get_buffer().get(area, columns / layer.get_width(), COLORS, Gegl.AbyssPolicy.CLAMP))
    hole = copy.get_selection().get_buffer().get(area, columns / copy.get_width(), "Y u8", Gegl.AbyssPolicy.NONE)
    for channel in range(3):
        colors[channel::3] = array("f", smooth_fill(list(colors[channel::3]), [v > 4 for v in hole], columns, rows))
    with without_selection(copy):
        result = Gimp.Layer.new(copy, "Spread", columns, rows, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
        copy.insert_layer(result, None, 0)
        write_pixels(result, COLORS, colors.tobytes())
        result.add_alpha()
        stretch(result, layer.get_width(), layer.get_height())
    return result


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
    k = min(1.0, 28.0 / size)
    membrane = spread(copy, difference, k)
    difference.edit_clear()
    with without_selection(copy):
        radius = 1.0 / k                     # that is exact but coarse: along the edge, the detail that is missing
        while radius >= 1.0:
            level = difference.copy()
            copy.insert_layer(level, None, 0)
            add_filter(level, "gegl:gaussian-blur", "Spread", bake=True, std_dev_x=radius, std_dev_y=radius)
            # Blurring also fades the edge; a full edge keeps the exact color there.
            add_filter(level, "gimp:levels", "Cover", bake=True, channel=Gimp.HistogramChannel.ALPHA,
                       high_input=0.5, clamp_output=True)
            membrane = stack(copy, membrane, level, MODES.NORMAL)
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


class Healing:
    """A photo where everything that was painted is covered, each thing with its own source.

    It works on the photo at its real size, but only around each thing. What was done before stays done: one more spot costs
    only that one, and the picture of the dialog is the result.
    """
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def __init__(self, image):
        self.copy, self.flat = visible_copy(image)
        self.size, self.steps = (self.copy.get_width(), self.copy.get_height()), []

    def follow(self, areas, blend=1.0, most=None):
        """Cover these areas, and bring back what is no longer among them. most: how many now. Returns how many are left."""
        keys, same = [(area.key, blend) for area in areas], 0
        while same < min(len(self.steps), len(keys)) and self.steps[same][0] == keys[same]:
            same += 1
        while len(self.steps) > same:
            _key, box, before, _alpha = self.steps.pop()
            self.write(box, before)
        for n in range(same, len(areas) if most is None else min(len(areas), same + most)):
            box, cover = areas[n].box, areas[n].cover
            if not any(cover(box, *cells(box, 120))):
                self.steps.append((keys[n], (0, 0, 0, 0), b"", b""))      # everything was erased
                continue
            self.steps.append((keys[n], *self.heal(areas[n], self.source(areas[n], areas[n + 1:]), blend)))
        return len(areas) - len(self.steps)

    def write(self, box, data):
        if data:
            write_pixels(self.flat, COLORS, data, box)

    def source(self, area, others):
        """The nearby area that continues best what surrounds this one, as a shift in pixels."""
        x0, y0, x1, y1 = area.box
        size, (width, height) = max(x1 - x0, y1 - y0), self.size
        small = size < 0.08 * max(self.size)     # a spot looks close to itself, and something large in the whole photo
        around = 2.5 * size if small else max(self.size)
        window = max(0, x0 - around), max(0, y0 - around), min(width, x1 + around), min(height, y1 + around)
        others = [other for other in others if touch(other.box, window)]
        found, previous = [None], 0.0        # some places that look good in small, and then the best of them
        for side in (64 if small else 110, 440, 1000):
            k = min(1.0, side / max(window[2] - window[0], window[3] - window[1]))
            left, top = int(window[0] * k), int(window[1] * k)
            columns, rows = max(1, round(window[2] * k) - left), max(1, round(window[3] * k) - top)
            data = self.flat.get_buffer().get(Gegl.Rectangle.new(left, top, columns, rows), k, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP)
            pixels = list(zip(data[0::3], data[1::3], data[2::3]))
            hole, *rest = ({i for i, v in enumerate(one.on_grid(k, left, top, columns, rows)) if v > 8} for one in (area, *others))
            avoid = set().union(*rest) - hole
            reach = math.ceil(k / previous) + 1 if previous else None
            good = []
            for shift in found:
                start = shift and (round(shift[0] * k / previous), round(shift[1] * k / previous))
                good += best_source(pixels, columns, rows, hole, start, reach, avoid, round(size * k / 8) if small else 0, 1 if start else 5) or []
            if not good:
                raise ValueError(_("The selected area is too large to find a source for it."))
            found, previous = [shift for _score, shift in sorted(good)[:5 if k < 0.4 else 2]], k
            if k == 1.0:
                break
        return round(found[0][0] / previous), round(found[0][1] / previous)

    def heal(self, area, shift, blend):
        """Cover one area. Returns (the box that changed, what was there, where it changed)."""
        x0, y0, x1, y1 = area.box
        margin = max(x1 - x0, y1 - y0) // 2 + 8
        box = max(0, x0 - margin), max(0, y0 - margin), min(self.size[0], x1 + margin), min(self.size[1], y1 + margin)
        width, height = box[2] - box[0], box[3] - box[1]
        here, buffer = Gegl.Rectangle.new(0, 0, width, height), self.flat.get_buffer()
        bench = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_NON_LINEAR)
        try:
            bench.undo_disable()
            layers, before = [], None
            for dx, dy in ((0, 0), shift):
                data = buffer.get(Gegl.Rectangle.new(box[0] + dx, box[1] + dy, width, height), 1.0, COLORS, Gegl.AbyssPolicy.CLAMP)
                before = before or data
                layer = Gimp.Layer.new(bench, "Part", width, height, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
                bench.insert_layer(layer, None, 0)
                write_pixels(layer, COLORS, data)
                layers.append(layer)
            columns, rows = cells(box, 600)
            gray = layer_of(bench, [area.on_grid(columns / width, box[0] * columns / width, box[1] * columns / width, columns, rows)] * 3, columns, rows)
            stretch(gray, width, height)
            values = gray.get_buffer().get(here, 1.0, "Y' u8", Gegl.AbyssPolicy.NONE)
            bench.remove_layer(gray)
            put_mask(bench, values, "Y' u8", here, None, "selection", "")
            healed = seamless(bench, *layers, blend)
            changed = healed.get_buffer().get(here, 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE)[3::4].translate(SOME)
            Gimp.Selection.none(bench)
            for layer in bench.get_layers():
                layer.set_visible(layer.get_id() in (healed.get_id(), layers[0].get_id()))
            after = bench.flatten().get_buffer().get(here, 1.0, COLORS, Gegl.AbyssPolicy.NONE)
        finally:
            bench.delete()
        self.write(box, after)
        return box, before, changed

    def result(self, image, name):
        """A new layer with only what changed."""
        steps, (width, height) = [step for step in self.steps if step[2]], self.size
        if not steps:
            raise ValueError(_("Paint over the area first, or select it."))
        changed = bytearray(width * height)
        for _key, (x0, y0, x1, y1), _before, cover in steps:
            for y in range(y0, y1):
                line, row = y * width + x0, cover[(y - y0) * (x1 - x0):(y - y0 + 1) * (x1 - x0)]
                old = changed[line:line + x1 - x0]
                changed[line:line + x1 - x0] = bytes(map(max, old, row)) if any(old) else row
        with without_selection(image):
            layer = Gimp.Layer.new_from_drawable(self.flat, image)
            image.insert_layer(layer, None, 0)
            layer.set_name(name)
            layer.set_mode(MODES.NORMAL)
            layer.set_opacity(100)
            layer.add_alpha()
            put_mask(image, bytes(changed), "Y' u8", Gegl.Rectangle.new(0, 0, width, height), None, "selection", "")
            layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
            layer.remove_mask(Gimp.MaskApplyMode.APPLY)
            Gimp.Selection.none(image)
        image.set_selected_layers([layer])
        image.autocrop_selected_layers(layer)

    def close(self):
        if self.copy:
            self.copy.delete()
        self.copy = Healing.ready = None


COLORS = "R'G'B' float"
SOME = bytes([0] + [255] * 255)


def cells(box, side):
    """How many columns and rows for a box, with at most so many on its long side."""
    width, height = max(1, round(box[2] - box[0])), max(1, round(box[3] - box[1]))
    k = min(1.0, side / max(width, height))
    return max(1, round(width * k)), max(1, round(height * k))


def touch(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Painted:
    """Strokes that touch each other: one thing to cover."""
    def __init__(self, strokes, width, height):
        self.strokes, self.size, self.key = strokes, (width, height), json.dumps(strokes)
        side, kept = max(width, height), [s for s in strokes if s["keep"]]
        xs = [(x * width + way * s["size"] * side) for s in kept for x, _y in s["points"] for way in (-1, 1)]
        ys = [(y * height + way * s["size"] * side) for s in kept for _x, y in s["points"] for way in (-1, 1)]
        self.box = (max(0, math.floor(min(xs)) - 2), max(0, math.floor(min(ys)) - 2),
                    min(width, math.ceil(max(xs)) + 2), min(height, math.ceil(max(ys)) + 2))

    def on_grid(self, k, left, top, columns, rows):
        """How much of each cell is covered, from 0 to 255, where 1 / k pixels are a cell. Only the ones around it are worked out."""
        x0, y0 = max(0, int(self.box[0] * k - left) - 1), max(0, int(self.box[1] * k - top) - 1)
        x1, y1 = min(columns, math.ceil(self.box[2] * k - left) + 1), min(rows, math.ceil(self.box[3] * k - top) + 1)
        result = bytearray(columns * rows)
        if x0 < x1 and y0 < y1:
            found = self.cover(((left + x0) / k, (top + y0) / k, (left + x1) / k, (top + y1) / k), x1 - x0, y1 - y0)
            for y in range(y0, y1):
                result[y * columns + x0:y * columns + x1] = found[(y - y0) * (x1 - x0):(y - y0 + 1) * (x1 - x0)]
        return bytes(result)

    def cover(self, box, columns, rows):
        """How much of each cell of a box is covered, from 0 to 255."""
        width, height, k = box[2] - box[0], box[3] - box[1], max(self.size) / max(box[2] - box[0], box[3] - box[1])
        moved = [{"keep": s["keep"], "size": s["size"] * k,
                  "points": [((x * self.size[0] - box[0]) / width, (y * self.size[1] - box[1]) / height) for x, y in s["points"]]} for s in self.strokes]
        found = painted(moved, columns, rows)
        return bytes(max(v, 255 * i) for v, i in zip(found, enclosed([v > 127 for v in found], columns, rows)))


def separate(strokes, width, height):
    """The strokes in groups that touch each other, in the order in which they were painted."""
    side = max(width, height)

    def near(a, b):
        limit = (a["size"] + b["size"]) * side
        first, second = ([(x * width, y * height) for x, y in s["points"]] for s in (a, b))
        return any(to_line(p, q, r) <= limit for one, other in ((first, second), (second, first))
                   for p in one for q, r in zip(other, other[1:] or other))
    groups = []
    for stroke in strokes:
        close = [group for group in groups if any(near(stroke, s) for s in group)]
        if not stroke["keep"]:
            for group in close:
                group.append(stroke)
            continue
        joined = [s for group in close for s in group] + [stroke]
        place = min([groups.index(group) for group in close], default=len(groups))
        groups = [group for group in groups if group not in close]
        groups.insert(place, joined)
    return [Painted(group, width, height) for group in groups]


def to_line(point, a, b):
    """How far a point is from the line between two others."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = min(1.0, max(0.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def patch(image, config):
    strokes = read_strokes(config)
    if config.get_property("source") != "auto" or not any(s["keep"] for s in strokes):
        with painted_area(image, config, False):
            cover(image, config)
        return
    healing = Healing.ready or Healing(image)
    try:
        healing.follow(separate(strokes, *healing.size), config.get_property("blend") / 100.0)
        healing.result(image, _("Patch"))
    finally:
        healing.close()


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
    for width, height, pixels in pixels_at(layer, LEVELS):
        if result and result[-1].width >= layer.get_width():
            break
        result.append(Gray(width, height, bytes([(2 * r + 5 * g + b) // 8 for r, g, b in pixels])))
    return result


def full_gray(layer):
    data = layer.get_buffer().get(Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height()), 1.0, "Y' u8",
                                  Gegl.AbyssPolicy.CLAMP)
    return Gray(layer.get_width(), layer.get_height(), data)


def fit_of(levels, full, other_levels, other_full):
    """How to move, turn and scale a photo to match another one, in pixels of the full size, or None.

    They can have more or less light than each other. full: the photos at their size, for the last step."""
    *levels, full = even_tones(levels, full)
    *other_levels, other_full = even_tones(other_levels, other_full)
    fit = align(levels, other_levels)
    if fit is None and len(levels) > 1:      # e.g. almost everything is black when it is small: it can still be close to its place
        fit = refine_fit((1.0, 0.0, 0.0, 0.0), levels[1], other_levels[1], 13, 9)
        if fit and len(levels) > 2:
            k = levels[2].width / levels[1].width
            fit = refine_fit((fit[0], fit[1], fit[2] * k, fit[3] * k), levels[2], other_levels[2], 13, max(4, math.ceil(k * 1.5)))
    if fit is None:
        return None
    fit = refine_fit(fit, levels[-1], other_levels[-1], 13, 4, 12) or fit
    # Where there is almost nothing to compare, it can find a place that is worse than not moving it.
    k = levels[-1].width / levels[len(levels) > 1].width
    if mismatch((fit[0], fit[1], fit[2] / k, fit[3] / k), levels[len(levels) > 1], other_levels[len(levels) > 1]) \
            > mismatch((1.0, 0.0, 0.0, 0.0), levels[len(levels) > 1], other_levels[len(levels) > 1]) + 0.5:
        return None
    k = full.width / levels[-1].width
    fit = fit[0], fit[1], fit[2] * k, fit[3] * k
    if k > 1:                                # last step at full size, only around some points
        fit = refine_fit(fit, full, other_full, 15, max(3, math.ceil(k)), 10) or fit
    # Photos taken in a row turn or grow very little; anything else is a wrong match.
    return fit if 0.7 < math.hypot(fit[0], fit[1]) < 1.4 else None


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
            fit = fit_of(gray_levels(frame), full_gray(frame), goal, goal_full)
            if not fit:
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

COUNTS = {}                                  # of the small copies of a window, which stay the same while it is open


def counts_of(image):
    """How many pixels have each level, for red, green and blue: in the whole photo, and only in the midtones."""
    key = image.get_id(), image.get_width(), image.get_height()
    if key in COUNTS:
        return COUNTS[key]
    pixels = pixels_of(image, 500)[2]
    middle = [p for p in pixels if 120 < sum(p) < 645]
    result = []
    for chosen in (pixels, middle):
        breathe()
        result.append([[one.count(level) for level in range(256)] for one in (bytes([p[c] for p in chosen]) for c in range(3))])
    if pauses.turn:
        COUNTS[key] = result
    return result


def auto_levels(image, config):
    how, clip = config.get_property("mode"), config.get_property("clip") / 1000.0
    everything, midtones = counts_of(image)
    limits = [levels_between(counts, clip, clip) for counts in everything]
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
            total = sum(midtones[c])
            means.append(sum(n * min(1.0, max(0.0, (level - low) / (high - low))) for level, n in enumerate(midtones[c])) / total
                         if total else 0.5)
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
    "patch":            ("Retouch", "Patch and spot healing...", patch, "Click on a blemish, or paint over something, and it is covered with another part of the photo"),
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
