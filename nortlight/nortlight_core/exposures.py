# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Join photos of the same scene with more and less light: each part comes from where it is well exposed.

The photos are joined by scales, as in Exposure Fusion (Mertens, Kautz and Van Reeth, 2007): the small details with borders
that follow the scene, and the large areas with very wide ones. So neither the seams nor halos are seen.
"""
import math
from array import array
from operator import add

from gi.repository import Gegl, Gimp, Gio

from .engine import (MARK_FLAGS, add_by_channel, add_filter, make_free_curve, map_layer, mask_value, selected_in_order, shrink, stack, visible_copy,
                     write_pixels)
from .focus import box
from .i18n import _
from .matching import apply_similarity, joined
from .pauses import needed
from .retouch import fit_of, full_gray, gray_levels
from .skies import RAW, light_image, number_layer

MODES = Gimp.LayerMode
MOST = 9
RESULT = "nortlight-merged"
GRID = 420                                   # the long side of the small copies where things are measured
SHOWN = 640                                  # and of those for the preview, which can be smaller but not larger
BROAD = 220                                  # from this size down, the scales have areas and not details
WHOLE = 2200                                 # larger photos do their finest scale by strips, to need less memory
STRIP = 5_000_000
LIGHT = (0.299, 0.587, 0.114)
SAME = 0.3                                   # moved less than these pixels, a photo stays as it is


def join(bench, below, above, mode):
    return stack(bench, below, above, mode, Gimp.LayerColorSpace.RGB_LINEAR)


def again(bench, layer):
    copy = layer.copy()
    bench.insert_layer(copy, None, 0)
    return copy


def resized(bench, layer, size):
    """A copy with another size."""
    copy = again(bench, layer)
    if (copy.get_width(), copy.get_height()) != size:
        Gimp.context_push()
        Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
        copy.scale(*size, False)
        Gimp.context_pop()
    copy.set_offsets(0, 0)
    return copy


def line(layer, times, plus):
    """Each number times one and plus another."""
    while abs(times) > 5:                    # what the filter admits
        line(layer, 5.0, 0.0)
        times /= 5.0
    add_filter(layer, "gegl:brightness-contrast", "Line", bake=True, contrast=times, brightness=0.5 * times + plus - 0.5)
    return layer


def gray(layer):
    add_filter(layer, "gegl:channel-mixer", "Average", bake=True, preserve_luminosity=False, **{a + b + "_gain": 1 / 3 for a in "rgb" for b in "rgb"})
    return layer


def numbers(layer):
    area = Gegl.Rectangle.new(0, 0, layer.get_width(), layer.get_height())
    return array("f", layer.get_buffer().get(area, 1.0, RAW, Gegl.AbyssPolicy.NONE))


def lights(values):
    r, g, b = LIGHT
    return [r * x + g * y + b * z for x, y, z in zip(values[0::3], values[1::3], values[2::3])]


def ends(values, share):
    ordered = sorted(values)
    n = len(ordered)
    return ordered[int(share * (n - 1))], ordered[int((1 - share) * (n - 1))]


def weights_of(bench, photo, favor):
    """How well exposed each pixel is: 1 at the middle grays, and almost nothing where a color is black or burned."""
    apart = line(again(bench, photo), 2.0, -1.0)
    apart = gray(join(bench, apart, again(bench, apart), MODES.MULTIPLY))
    good = line(apart, -1.0, 1.0)            # to the sixth power, it is almost the bell curve of the paper
    square = join(bench, again(bench, good), good, MODES.MULTIPLY)
    power = join(bench, again(bench, square), again(bench, square), MODES.MULTIPLY)
    return line(join(bench, power, square, MODES.MULTIPLY), favor, 0.002 * favor)


def shared(bench, weights):
    """The weights, so that at each pixel they add up to one."""
    total = again(bench, weights[0])
    for one in weights[1:]:
        total = join(bench, total, again(bench, one), MODES.ADDITION)
    result = [join(bench, one, again(bench, total), MODES.DIVIDE) for one in weights]
    bench.remove_layer(total)
    return result


def favors(count, highlights, shadows):
    """How much each photo counts, from the darkest to the lightest one. The dark ones keep the highlights, and the light ones the shadows."""
    result = []
    for i in range(count):
        place = 1 - 2 * i / (count - 1)
        result.append(2.0 ** ((highlights if place > 0 else shadows) / 50.0 * abs(place)))
    return result


def fuse(bench, photos, weights, natural):
    """Join layers with plain numbers. Returns the layer, and the numbers that go to black and to white."""
    size = photos[0].get_width(), photos[0].get_height()
    photos, weights = [again(bench, one) for one in photos], list(weights)
    sums, average = [], None
    while True:
        last = min(size) <= 6
        smaller = tuple((side + 1) // 2 for side in size)
        if average is None and max(size) <= BROAD:
            average = [v / len(photos) for v in map(sum, zip(*(lights(numbers(one)) for one in photos)))]
            broad = len(sums)
        total, following = None, []
        for photo, weight in zip(photos, weights):
            detail = photo
            if not last:
                small = resized(bench, photo, smaller)
                detail = join(bench, photo, resized(bench, small, size), MODES.SUBTRACT)
                following.append((small, resized(bench, weight, smaller)))
            detail = join(bench, detail, weight, MODES.MULTIPLY)
            total = join(bench, total, detail, MODES.ADDITION) if total else detail
        sums.append(total)
        if last:
            break
        photos, weights, size = [one for one, _w in following], [w for _one, w in following], smaller
    result, limits = sums[-1], None
    for level in range(len(sums) - 1, -1, -1):
        if level < len(sums) - 1:
            detail = sums[level]
            bigger = resized(bench, result, (detail.get_width(), detail.get_height()))
            bench.remove_layer(result)
            result = join(bench, bigger, detail, MODES.ADDITION)
        if level == broad:
            naturally(result, average, natural)
        if limits is None and (level == 0 or max(sums[level - 1].get_width(), sums[level - 1].get_height()) > GRID):
            low, high = ends(lights(numbers(result)), 0.004)
            limits = min(low, 0.12), max(high, 0.8)
    return result, limits


def naturally(layer, average, amount):
    """Bring back a part of the difference of light between the areas of the scene. Only at this small size: the details stay."""
    if not amount:
        return
    values = numbers(layer)
    now = lights(values)
    (low, high), (first, last) = ends(now, 0.01), ends(average, 0.01)
    k = (high - low) / max(1e-3, last - first)
    change = [amount * ((a - first) * k + low - n) for a, n in zip(average, now)]
    for c in range(3):
        values[c::3] = array("f", map(add, values[c::3], change))
    write_pixels(layer, RAW, values.tobytes())


def strips(height, width):
    """First and last row of each one. They start at even rows, so that each half size one starts at a whole row."""
    step = max(64, STRIP // width // 2 * 2)
    return [(y, min(height, y + step)) for y in range(0, height, step)]


def merged(photos, favor, natural, image, name):
    """A new layer for the image from layers with the same size."""
    width, height = photos[0].get_width(), photos[0].get_height()
    result = Gimp.Layer.new(image, name, width, height, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)

    def write(layer, limits, first, last, skip=0):
        line(layer, 1 / (limits[1] - limits[0]), -limits[0] / (limits[1] - limits[0]))
        area = Gegl.Rectangle.new(0, skip, width, last - first)
        result.get_buffer().set(Gegl.Rectangle.new(0, first, width, last - first), "R'G'B' float",
                                layer.get_buffer().get(area, 1.0, RAW, Gegl.AbyssPolicy.NONE))

    def read(layer, x, y, wide, high):
        return layer.get_buffer().get(Gegl.Rectangle.new(x, y, wide, high), 1.0, "R'G'B' float", Gegl.AbyssPolicy.CLAMP)
    if max(width, height) <= WHOLE:
        bench = light_image(width, height)
        try:
            frames = [number_layer(bench, read(one, 0, 0, width, height)) for one in photos]
            write(*fuse(bench, frames, shared(bench, [weights_of(bench, one, f) for one, f in zip(frames, favor)]), natural), 0, height)
        finally:
            bench.delete()
    else:
        # The finest scale has one part in four of the photo: the rest is joined at half size.
        half, rows, margin = (width + 1) // 2, (height + 1) // 2, 8
        bench = light_image(half, rows)
        try:
            smalls = []
            for one in photos:
                small = Gimp.Layer.new(bench, "Half", half, rows, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
                bench.insert_layer(small, None, 0)
                for first, last in strips(rows, 4 * half):
                    strip = light_image(2 * half, 2 * (last - first))
                    layer = resized(strip, number_layer(strip, read(one, 0, 2 * first, 2 * half, 2 * (last - first))), (half, last - first))
                    small.get_buffer().set(Gegl.Rectangle.new(0, first, half, last - first), RAW,
                                           layer.get_buffer().get(Gegl.Rectangle.new(0, 0, half, last - first), 1.0, RAW, Gegl.AbyssPolicy.NONE))
                    strip.delete()
                small.get_buffer().flush()
                smalls.append(small)
            weights = shared(bench, [weights_of(bench, one, f) for one, f in zip(smalls, favor)])
            joined_half, limits = fuse(bench, smalls, [again(bench, one) for one in weights], natural)
            for first, last in strips(height, width):
                Gimp.progress_update(0.5 + 0.5 * first / height)
                top, bottom = max(0, first - margin), min(2 * rows, last + last % 2 + margin)
                strip = light_image(2 * half, bottom - top)

                def large(layer):
                    area = Gegl.Rectangle.new(0, top // 2, half, (bottom - top) // 2)
                    piece = Gimp.Layer.new(strip, "Piece", area.width, area.height, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
                    strip.insert_layer(piece, None, 0)
                    write_pixels(piece, RAW, layer.get_buffer().get(area, 1.0, RAW, Gegl.AbyssPolicy.NONE))
                    Gimp.context_push()
                    Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
                    piece.scale(2 * half, bottom - top, False)
                    Gimp.context_pop()
                    piece.set_offsets(0, 0)
                    return piece
                total = large(joined_half)
                for one, small, weight in zip(photos, smalls, weights):
                    detail = join(strip, number_layer(strip, read(one, 0, top, 2 * half, bottom - top)), large(small), MODES.SUBTRACT)
                    total = join(strip, total, join(strip, detail, large(weight), MODES.MULTIPLY), MODES.ADDITION)
                write(total, limits, first, last, first - top)
                strip.delete()
        finally:
            bench.delete()
    result.get_buffer().flush()
    result.update(0, 0, width, height)
    return result


# What moved between the photos

def spans(values):
    """For each tone, the shares of the picture that are darker, and darker or the same."""
    counts = [0] * 256
    for v in values:
        counts[v] += 1
    result, seen = [], 0
    for n in counts:
        result.append((seen / len(values), (seen + n) / len(values)))
        seen += n
    return result


def expected(first, second):
    """For each tone of the second picture, the tones of the first one that it can be, with no camera data:
    what is darker in one is also darker in the other. A burned area can be many tones."""
    result, low, high = [], 0, 0
    for start, end in second:
        while low < 255 and first[low][1] < start + 0.002:
            low += 1
        while high < 255 and first[high + 1][0] <= end - 0.002:
            high += 1
        result.append((low, max(low, high)))
    # One tone more or less in a dark photo is noise, and many tones in a light one.
    return [(result[max(0, i - 1)][0], result[min(255, i + 1)][1]) for i in range(256)]


def distances(first, second):
    """A table with how far each pair of tones is from what is expected, from 0 to 1, in the picture where it is seen most."""
    there, back = expected(first, second), expected(second, first)
    return [[max(0, there[b][0] - a, a - there[b][1], back[a][0] - b, b - back[a][1]) / 255.0 for b in range(256)] for a in range(256)]


def tone_curve(first, second):
    """The tone of the first picture for each one of the second."""
    known = [((start + end) / 2, tone) for tone, (start, end) in enumerate(first) if end > start]
    result, i = [], 0
    for start, end in second:
        middle = (start + end) / 2
        while i < len(known) - 2 and known[i + 1][0] < middle:
            i += 1
        (x0, y0), (x1, y1) = known[i], known[min(i + 1, len(known) - 1)]
        k = min(1.0, max(0.0, (middle - x0) / (x1 - x0))) if x1 > x0 else 0.0
        result.append((y0 + k * (y1 - y0)) / 255.0)
    return result


def grown(cells, width, height, reach):
    return [v > 1e-9 for v in box([float(c) for c in cells], width, height, reach)]


def shrunk(cells, width, height, reach):
    return [not v for v in grown([not c for c in cells], width, height, reach)]


class Exposures:
    """The photos, from the darkest to the lightest one, and what is known of them."""
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def __init__(self, image, layers, files):
        self.key, self.failed, self.reduced, self.small = self.key_of(image, layers, files), [], [], {}
        photos = []                          # images with a single layer
        try:
            for layer in layers:
                copy = Gimp.Image.new_with_precision(image.get_width(), image.get_height(), Gimp.ImageBaseType.RGB, image.get_precision())
                copy.undo_disable()
                if image.get_color_profile() and image.get_base_type() == Gimp.ImageBaseType.RGB:
                    copy.set_color_profile(image.get_color_profile())
                one = Gimp.Layer.new_from_drawable(layer, copy)
                copy.insert_layer(one, None, 0)
                one.set_visible(True)
                one.set_opacity(100)
                one.set_mode(MODES.NORMAL)
                one.set_offsets(*layer.get_offsets()[1:])
                copy.flatten()
                photos.append(copy)
            for file in files:
                opened = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_uri(file))
                if opened is None:
                    raise ValueError(_("Could not open that image."))
                try:
                    photos.append(visible_copy(opened)[0])
                finally:
                    opened.delete()
            if len(photos) < 2:
                raise ValueError(_("Choose two or more photos of the same scene, with more and less light."))
            if len(photos) > MOST:
                raise ValueError(_("It works with up to %d photos.") % MOST)
            sizes = {(one.get_width(), one.get_height()) for one in photos}
            if len(sizes) > 1:
                raise ValueError(_("All the photos must have the same size."))
            with needed():
                self.study(photos)
        except BaseException:
            for one in photos:
                one.delete()
            raise
        self.photos = photos

    @staticmethod
    def key_of(image, layers, files):
        return image.get_id(), tuple(layer.get_id() for layer in layers), tuple(files)

    @classmethod
    def of(cls, image, config):
        layers, files = sources(image, config)
        if cls.ready is None or cls.ready.key != cls.key_of(image, layers, files):
            cls.forget()
            cls.ready = cls(image, layers, files)
        return cls.ready

    @classmethod
    def forget(cls):
        if cls.ready:
            cls.ready.close()
            cls.ready = None

    def study(self, photos):
        def light(one):
            pixels = small_pixels(one.get_layers()[0], 200)[2]
            return sum(pixels) / len(pixels)
        photos.sort(key=light)
        self.size = photos[0].get_width(), photos[0].get_height()
        self.wide = max(self.size)
        shown = [small_pixels(one.get_layers()[0], 200)[2] for one in photos]
        good = [math.exp(-2 * (v / 127.5 - 1) ** 2) if 6 < v < 249 else -0.5 for v in range(256)]
        # The best exposed one says where everything was. With several alike, the one in the middle.
        middle = (len(photos) - 1) / 2
        self.main = max(range(len(photos)), key=lambda i: sum(good[v] for v in shown[i]) / len(shown[i]) - 0.06 * abs(i - middle))
        # Each photo is compared with the next one towards the main one: they have more in common.
        levels = [gray_levels(one.get_layers()[0]) for one in photos]
        full = [full_gray(one.get_layers()[0]) for one in photos]
        self.fits, steps = [(1.0, 0.0, 0.0, 0.0)] * len(photos), sorted(range(len(photos)), key=lambda i: abs(i - self.main))
        for i in steps[1:]:
            near = i + 1 if i < self.main else i - 1
            fit = fit_of(levels[i], full[i], levels[near], full[near])
            if fit is None:
                self.failed.append(i)
                fit = 1.0, 0.0, 0.0, 0.0
            self.fits[i] = joined(self.fits[near], fit)
        # What moved is found once for all, and only its limit depends on the options.
        side = min(GRID, self.wide)
        self.measured, self.colors = False, []
        frames = self.frames(photos, side)
        try:
            for one in frames.get_layers()[::-1]:
                self.colors.append(small_pixels(one, side))
        finally:
            frames.delete()
        columns, rows, pixels = self.colors[self.main]
        self.grid = columns, rows
        tables = [spans(pixels[c::3]) for c in range(3)]
        most = [max(v) for v in zip(pixels[0::3], pixels[1::3], pixels[2::3])]
        sure = [min(1.0, max(0.0, (0.985 - v / 255) / 0.1)) * min(1.0, max(0.0, (v / 255 - 0.03) / 0.07)) for v in range(256)]
        sure = [sure[v] for v in most]
        self.apart = []
        for i, (_c, _r, other) in enumerate(self.colors):
            if i == self.main:
                self.apart.append(None)
                continue
            parts = []
            for c in range(3):
                table = distances(spans(other[c::3]), tables[c])
                parts.append([table[a][b] for a, b in zip(other[c::3], pixels[c::3])])
            self.apart.append([max(one) * k for one, k in zip(zip(*parts), sure)])
        self.measured, self.known = True, None

    def ghosts(self, amount):
        """For each photo, where something moved (from 0 to 1 in the grid) or None, and the curves that take the main one to its tones."""
        if self.known and self.known[0] == amount:
            return self.known[1:]
        (width, height), masks, curves = self.grid, [], []
        limit, side = 0.155 - 0.00125 * amount, max(self.grid)
        for i, apart in enumerate(self.apart):
            mask = None
            if apart and amount:
                cells = [v > 0.6 for v in box([float(v > limit) for v in apart], width, height, 2)]
                cells = [c or n and v > 0.7 * limit for c, n, v in zip(cells, grown(cells, width, height, 2), apart)]
                fill = max(2, round(0.03 * side))
                if any(cells):
                    cells = shrunk(grown(cells, width, height, fill), width, height, fill)
                    cells = grown(shrunk(cells, width, height, 2), width, height, 4)
                # When it is almost everything, their tones cannot be compared: that is not a thing that moved.
                if 0 < sum(cells) < 0.7 * len(cells):
                    mask = box(box([float(c) for c in cells], width, height, 2), width, height, 1)
            masks.append(mask)
            curves.append(None if apart is None else self.tones(i, mask))
        self.known = amount, masks, curves
        return masks, curves

    def tones(self, i, mask):
        still = [v < 0.05 for v in mask] if mask else None
        if still and sum(still) < 0.2 * len(still):
            still = None
        result = []
        for c in range(3):
            pair = [self.colors[j][2][c::3] for j in (i, self.main)]
            if still:
                pair = [[v for v, s in zip(one, still) if s] for one in pair]
            result.append(tone_curve(spans(pair[0]), spans(pair[1])))
        return result

    def frames(self, photos, side, amount=0):
        """An image with the photos in place, the darkest one at the bottom. What moved, and the corners that a photo does not
        reach, come from the main one with its tones."""
        k = min(1.0, side / self.wide)
        width, height = (max(1, round(s * k)) for s in self.size)
        first = photos[self.main]
        image = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.RGB, first.get_precision())
        image.undo_disable()
        if first.get_color_profile():
            image.set_color_profile(first.get_color_profile())
        try:
            self.put(photos, image, k, amount)
        except BaseException:                # also when it is no longer wanted
            image.delete()
            raise
        return image

    def put(self, photos, image, k, amount):
        width, height = image.get_width(), image.get_height()

        def place(i):
            layer = Gimp.Layer.new_from_drawable(photos[i].get_layers()[0], image)
            image.insert_layer(layer, None, 0)
            if (layer.get_width(), layer.get_height()) != (width, height):
                Gimp.context_push()
                Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR if k < 0.5 else Gimp.InterpolationType.CUBIC)
                layer.scale(width, height, False)
                Gimp.context_pop()
            layer.set_offsets(0, 0)
            return layer
        masks, curves = self.ghosts(amount) if self.measured else ([None] * len(photos), [None] * len(photos))
        for i in range(len(photos)):
            layer = place(i)
            a, b, tx, ty = self.fits[i]
            corners = [(0, 0), (self.size[0], 0), (0, self.size[1]), self.size]
            still = max(math.dist(apply_similarity(self.fits[i], *p), p) for p in corners) < SAME
            if i == self.main or still and not masks[i]:
                continue
            below = place(self.main)
            if curves[i]:
                add_by_channel(below, "gimp:curves", "Tones", {name: {"curve": make_free_curve(lambda x, t=t: at(t, x))}
                                                               for name, t in zip(("red", "green", "blue"), curves[i])}, bake=True)
            image.reorder_item(layer, None, 0)
            if not still:
                Gimp.context_push()
                Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
                Gimp.context_set_transform_direction(Gimp.TransformDirection.FORWARD)
                Gimp.context_set_transform_resize(Gimp.TransformResize.ADJUST)
                layer.add_alpha()
                layer.transform_matrix(a, -b, tx * k, b, a, ty * k, 0, 0, 1)
                Gimp.context_pop()
                layer.resize_to_image_size()
            if masks[i]:
                data = array("f")
                for v in masks[i]:
                    shown = mask_value(1.0 - v)
                    data.extend((shown, shown, shown))
                hole = map_layer(image, data.tobytes(), self.grid, self.grid[0] / width)
                layer.add_mask(hole.create_mask(Gimp.AddMaskType.COPY))
                image.remove_layer(hole)
            image.merge_down(layer, Gimp.MergeType.EXPAND_AS_NECESSARY)
        for layer in image.get_layers():
            if layer.has_alpha():
                layer.flatten()

    def join(self, config, image, side=None):
        """The result, as a new layer of the image."""
        frames = self.small_frames(side, config.get_property("ghosts")) if side else self.frames(self.photos, self.wide, config.get_property("ghosts"))
        try:
            return merged(frames.get_layers()[::-1], favors(len(self.photos), config.get_property("highlights"), config.get_property("shadows")),
                          config.get_property("natural") / 100.0, image, _("Merged exposures"))
        finally:
            if not side:
                frames.delete()

    def small_frames(self, side, amount):
        """For the preview: they are kept while the options do not change them."""
        if self.small.get(side, (None,))[0] != amount:
            if side in self.small:
                self.small.pop(side)[1].delete()
            if not self.reduced:
                self.reduced = [one.duplicate() for one in self.photos]
                for one in self.reduced:
                    one.undo_disable()
                    shrink(one, SHOWN)
            self.small[side] = amount, self.frames(self.reduced, side, amount)
        return self.small[side][1]

    def close(self):
        for one in [*self.photos, *self.reduced, *(image for _amount, image in self.small.values())]:
            one.delete()
        self.photos, self.reduced, self.small = [], [], {}


def at(table, x):
    """A value between two of the 256 of a table."""
    x = min(255.0, max(0.0, 255.0 * x))
    i = min(254, int(x))
    return table[i] + (x - i) * (table[i + 1] - table[i])


def small_pixels(layer, side):
    """(columns, rows, three bytes per pixel) of a copy made small."""
    k = min(1.0, side / max(layer.get_width(), layer.get_height()))
    width, height = max(1, round(layer.get_width() * k)), max(1, round(layer.get_height() * k))
    bench = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    try:
        copy = Gimp.Layer.new_from_drawable(layer, bench)
        bench.insert_layer(copy, None, 0)
        copy = resized(bench, copy, (width, height))
        return width, height, bytes(copy.get_buffer().get(Gegl.Rectangle.new(0, 0, width, height), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))
    finally:
        bench.delete()


def sources(image, config):
    """The layers and the files to join.

    The selected layers or, with less than two, all the visible ones that fill the image: File > Open as layers selects only one.
    What this tool made before is not one more photo. The files join the photo that is open.
    """
    files = [one for one in (config.get_property("photos") or "").split("\n") if one]
    layers = [layer for layer in selected_in_order(image) if not layer.is_group()]
    if len(layers) < 2:
        size = image.get_width(), image.get_height()
        found = [layer for layer in image.get_layers() if not layer.is_group() and layer.get_visible()
                 and (layer.get_width(), layer.get_height()) == size and not layer.get_parasite(RESULT)]
        if len(found) > 1 or not layers:
            layers = found
    opened = image.get_file() or image.get_imported_file()
    if opened and len(layers) == 1 and opened.get_uri() in files:        # chosen together with the others
        files.remove(opened.get_uri())
    return layers, files


def forget_photos(_image, config):
    """The photos of the last time have nothing to do with this one."""
    config.set_property("photos", "")


def merge_exposures(image, config):
    study = Exposures.of(image, config)
    try:
        layer = study.join(config, image)
        failed = len(study.failed)
    finally:
        Exposures.forget()
    image.insert_layer(layer, None, 0)
    layer.attach_parasite(Gimp.Parasite.new(RESULT, MARK_FLAGS, b"1"))
    image.set_selected_layers([layer])
    if failed:
        Gimp.message(_("Some photos could not be aligned. If the result looks double, take the photos with the camera still."))


EXPOSURE_TOOLS = {
    "merge-exposures": ("Combine photos", "Merge exposures...", merge_exposures, "Joins photos with more and less light, to see both the highlights and the shadows"),
}
EXPOSURE_ARGUMENTS = {
    "merge-exposures": [("scale", "natural", "Natural look", 0, 100, 40), ("scale", "highlights", "Detail in the highlights", -100, 100, 0),
                        ("scale", "shadows", "Detail in the shadows", -100, 100, 0), ("scale", "ghosts", "Remove what moved", 0, 100, 60),
                        ("memo", "photos", "Photos")],
}
