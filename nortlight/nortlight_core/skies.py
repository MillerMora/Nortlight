# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Select the sky, and put another one in its place.

A small network says where the sky is (U2-Net trained with skies by xiongzhu666; MIT), and the colors say how much of each
pixel it takes, at the real size of the photo. Close to a leaf there is one color for the sky and another for the tree: a pixel
that is half way is half sky. Both change slowly, so they are worked out in small, and only the last step is done with
every pixel: a sum of its red, green and blue with weights that change little by little.
"""
import math
from array import array

from gi.repository import Gegl, Gimp

from . import networks
from .cutout import Subject, explain, files_folder
from .engine import add_filter, map_layer, save_selection, shrink, stack, visible_copy, without_selection, write_pixels
from .focus import ALL, box, components
from .i18n import _
from .pauses import breathe
from .selections import layer_of, photo_bytes, put_mask
from .subject import spread

SIDE = 384                                   # the size of picture that the network was trained with
RAW = "RGB float"                            # in an image of light, these are plain numbers: GIMP adds and multiplies them as they are
BAND = 6_000_000                             # pixels that are worked out at once
MODES = Gimp.LayerMode


def smooth(x, a, b):
    t = min(1.0, max(0.0, (x - a) / (b - a)))
    return t * t * (3 - 2 * t)


def guess(colors, width, height):
    """The sky without the network: blue, or white without much color, and above everything else."""
    red, green, blue = colors
    like = []
    for r, g, b in zip(red, green, blue):
        most, least = max(r, g, b), min(r, g, b)
        blues = smooth(b - r, 0.02, 0.14) * smooth(b - g, -0.02, 0.06) * smooth(most, 0.22, 0.42)
        pale = smooth(most, 0.55, 0.8) * (1 - smooth((most - least) / (most + 1e-6), 0.16, 0.34)) * smooth(b - g, -0.09, -0.02)
        like.append(max(blues, pale))
    groups = [g for g in components([v > 0.5 for v in like], width, height) if len(g) > 3]
    top = [g for g in groups if min(g) < width * max(2, height // 25) and len(g) > 0.002 * width * height]
    if sum(map(len, top)) < 0.1 * width * height:        # seen from below, between leaves: there is no top
        top += [g for g in groups if len(g) > 0.003 * width * height and g not in top]
    result = [0.0] * (width * height)
    if top:
        low = max(max(g) for g in top) // width
        for group in groups:
            if group in top or sum(i // width for i in group) / len(group) < low:
                for i in group:
                    result[i] = 1.0
        for group in components([not v for v in result], width, height):         # what is left in the middle of it: clouds
            if max(group) // width < low and sum(max(red[i], green[i], blue[i]) for i in group) > 0.5 * len(group):
                for i in group:
                    result[i] = 1.0
    return result


def also_blue(colors, found, above, light, dark, width, height):
    """What has the blue of the sky but is something else, and a little darker: jeans, or a car.

    A railing with the sky behind has the same blue once it is made small, but there light and dark take turns in a very short
    space, and here they do not. light, dark: the share of points of each kind right around each cell.
    """
    bluish, solid = [], []
    for i, (r, g, b, share) in enumerate(zip(*colors, found)):
        if not i & 4095:
            breathe()
        j = 3 * i
        one, other = r + g + b + 1e-3, above[j] + above[j + 1] + above[j + 2] + 1e-3
        same = share < 0.15 and b > r + 0.05 and max(abs(r / one - above[j] / other), abs(g / one - above[j + 1] / other),
                                                     abs(b / one - above[j + 2] / other)) < 0.1
        turns = light[i] > (0.2 if dark[i] > 0.05 else 0.36)
        bluish.append(same and one / other > 0.25 and not turns)
        solid.append(bluish[i] and one / other < 0.98)
    # Only what makes a whole: between the hairs there are also a few cells like these, and that is the sky.
    result = [False] * len(found)
    least = (max(width, height) * 0.03) ** 2
    for group in components(bluish, width, height):
        if len(group) > least and sum(solid[i] for i in group) > 0.5 * len(group):
            for i in group:
                result[i] = True
    return result


def behind(photo, columns, rows, found, above, colors, width, height):
    """Where the sky is seen through something thin, such as a railing, which the network takes for one thing.

    There, many points have the very color of the sky at the horizon, or a paler one, with something much darker between them.
    A pair of jeans is also blue, but almost none of it is so light, and a wall is all of the same color.
    photo: bytes, three per pixel. found, above: the share and the color of the sky, in a grid. colors: the photo in that grid.
    Returns, for each cell of the grid: whether it is one of those places, whether it is something else as blue as the sky, and
    the average color of the sky and of what is in front of it there.
    """
    count, side = width * height, max(width, height)
    lights, darks = [[0.0] * count for _c in range(4)], [[0.0] * count for _c in range(4)]
    seen = [0.0] * count
    near = [min(width - 1, x * width // columns) for x in range(columns)]
    for y in range(rows):
        line, base = y * columns * 3, min(height - 1, y * height // rows) * width
        if max(found[base:base + width]) > 0.98 and min(found[base:base + width]) > 0.5:
            continue
        breathe()
        for x, n in enumerate(near):
            cell = base + n
            if found[cell] > 0.5:
                continue
            seen[cell] += 1
            at, j = line + 3 * x, 3 * cell
            r, g, b = photo[at] / 255, photo[at + 1] / 255, photo[at + 2] / 255
            sr, sg, sb = above[j], above[j + 1], above[j + 2]
            level = (0.2 * r + 0.3 * g + 0.5 * b) / (0.2 * sr + 0.3 * sg + 0.5 * sb + 1e-3)
            if level < 0.62:
                group = darks
            elif level > 0.985 and b >= r - 0.01:
                wr, wg, wb = 1 - sr, 1 - sg, 1 - sb          # the way from the sky to white
                t = ((r - sr) * wr + (g - sg) * wg + (b - sb) * wb) / (wr * wr + wg * wg + wb * wb + 1e-4)
                if t > 0.62 or (r - sr - t * wr) ** 2 + (g - sg - t * wg) ** 2 + (b - sb - t * wb) ** 2 > 0.0081:
                    continue
                group = lights
            else:
                continue
            group[0][cell] += 1
            group[1][cell] += r
            group[2][cell] += g
            group[3][cell] += b
    reach = max(2, round(side * 0.012))
    around = box(seen, width, height, reach)
    light, dark = box(lights[0], width, height, reach), box(darks[0], width, height, reach)
    full = columns * rows / count
    total = [max(1e-6, v) for v in box(seen, width, height, 2)]
    small = [v / n for v, n in zip(box(lights[0], width, height, 2), total)]
    blue = also_blue(colors, found, above, small, [v / n for v, n in zip(box(darks[0], width, height, 2), total)], width, height)
    places = [f <= 0.5 and not o and a > 0.15 * full and p > 0.13 * a and d > 0.13 * a
              for f, a, p, d, o in zip(found, around, light, dark, blue)]
    close = box([float(f > 0.5) for f in found], width, height, max(3, round(side * 0.05)))
    kept, chosen = [False] * count, set()
    for group in components(places, width, height):
        if len(group) > 3 * reach * reach and any(close[i] > 0 for i in group):
            chosen.update(group)
    # And what goes on from there with the same color, where the bars are thinner or farther from each other.
    pale = [f <= 0.5 and not o and a > 0.15 * full and p > 0.13 * a for f, a, p, o in zip(found, around, light, blue)]
    for group in components(pale, width, height) if chosen else ():
        inside = sum(i in chosen for i in group)
        # What has a good piece without anything in front is a thing of its own: a white shirt, a car, a wall.
        if inside > 0.2 * len(group) and sum(small[i] > 0.9 for i in group) < 0.05 * len(group):
            for i in group:
                kept[i] = lights[0][i] > 0
    result = [k or v > 0 and not o for k, v, o in zip(kept, box([float(k) for k in kept], width, height, 2), blue)]
    if not any(result):
        return result, blue, None, None
    colors = [[box(plane, width, height, reach) for plane in group[1:]] for group in (lights, darks)]
    return result, blue, *([[c / max(1e-6, n) for c, n in zip(plane, total)] for plane in planes] for planes, total in zip(colors, (light, dark)))


def mixed(values):
    """Three equal numbers for each one, as bytes."""
    result = array("f", bytes(12 * len(values)))
    result[0::3] = result[1::3] = result[2::3] = array("f", values)
    return result.tobytes()


class SkyStudy(Subject):
    """Where the sky is, how much of each pixel it takes, and its color at each place."""
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def first(self, image):
        self.maps = None, None
        if not networks.is_ready(files_folder(), "sky"):
            return guess(self.colors, *self.grid)
        copy = image.duplicate()
        try:
            copy.undo_disable()
            copy.scale(SIDE, SIDE)
            pixels, planes = bytes(photo_bytes(copy.get_layers()[0])), array("f")
        finally:
            copy.delete()
        for channel, (middle, wide) in enumerate(((0.485, 0.229), (0.456, 0.224), (0.406, 0.225))):
            table = [(v / 255.0 - middle) / wide for v in range(256)]
            planes.extend([table[v] for v in pixels[channel::3]])
        try:
            answer = networks.network(files_folder(), "sky").run({"input.1": ((1, 3, SIDE, SIDE), planes)}, {"1959": SIDE * SIDE})[0]
        except networks.Problem as e:
            raise ValueError(explain(e)) from None
        return [min(1.0, max(0.0, v)) for v in spread(networks.floats(answer).tolist(), SIDE, SIDE, *self.grid)]

    def average(self, bench, photo, chosen, radii):
        """The color of the cells that were chosen, close to each place. Where there are none, from farther."""
        width, height = self.grid
        cut = photo.copy()
        bench.insert_layer(cut, None, 0)
        cut.add_alpha()
        put_mask(bench, bytes(255 if c else 0 for c in chosen), "Y u8", Gegl.Rectangle.new(0, 0, width, height), None, "selection", "")
        cut.add_mask(cut.create_mask(Gimp.AddMaskType.SELECTION))
        cut.remove_mask(Gimp.MaskApplyMode.APPLY)
        Gimp.Selection.none(bench)
        result = None
        for radius, cover in zip(radii, [0.0005] + [0.06] * len(radii)):
            layer = cut.copy()
            bench.insert_layer(layer, None, 0)
            add_filter(layer, "gegl:gaussian-blur", "Average", bake=True, std_dev_x=radius, std_dev_y=radius)
            add_filter(layer, "gimp:levels", "Cover", bake=True, channel=Gimp.HistogramChannel.ALPHA, high_input=cover, clamp_output=True)
            result = stack(bench, result, layer, MODES.NORMAL) if result else layer
        values = array("f", bytes(result.get_buffer().get(Gegl.Rectangle.new(0, 0, width, height), 1.0, "R'G'B' float", Gegl.AbyssPolicy.NONE)))
        for layer in (cut, result):
            bench.remove_layer(layer)
        return values

    def prepare(self, config):
        """The maps for the options now: the weights of the colors, what is added to them, their limits, and both colors."""
        options = self.options(config)
        if self.maps[0] == options:
            return self.maps[1]
        found, (width, height) = self.corrected(config), self.grid
        sky, ground = [v > 0.9 for v in found], [v < 0.05 for v in found]
        count, side = width * height, max(width, height)
        if sum(sky) < 0.002 * count:
            self.maps = options, None
            return None
        bench = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_NON_LINEAR)
        try:
            bench.undo_disable()
            photo = layer_of(bench, [bytes(min(255, max(0, round(255 * v))) for v in c) for c in self.colors], width, height)
            above = self.average(bench, photo, sky, (side / 3, side / 25, side / 80, side / 250))
            below = self.average(bench, photo, ground, (side / 3, side / 25, side / 100, side / 330)) if any(ground) else array("f", [0.0]) * (3 * count)
        finally:
            bench.delete()
        found = list(found)
        places, blue, front, back = behind(*self.photo, found, above, self.colors, width, height)
        for i, place in enumerate(places):
            if place:
                for c in range(3):
                    above[3 * i + c], below[3 * i + c] = front[c][i], back[c][i]
        reach = max(3, round(side * 0.03))   # small gaps between leaves, that the network does not see
        near = box([1.0 if n > 0 else 0.0 for n in box([float(v > 0.5) for v in found], width, height, reach)], width, height, 1)
        close = box([1.0 if n > 0 else 0.0 for n in box([float(v < 0.5) for v in found], width, height, max(2, round(side * 0.02)))], width, height, 2)
        weights, light, more = array("f", bytes(12 * count)), array("f", bytes(12 * count)), []
        for i, share in enumerate(found):
            if not i & 4095:
                breathe()
            j = 3 * i
            f = below[j], below[j + 1], below[j + 2]
            d = above[j] - f[0], above[j + 1] - f[1], above[j + 2] - f[2]
            bright = 5.0 / max(0.05, 0.2 * above[j] + 0.3 * above[j + 1] + 0.5 * above[j + 2])       # mostly blue: a deep sky has it, a branch does not
            light[j], light[j + 1], light[j + 2] = 0.2 * bright, 0.3 * bright, 0.5 * bright
            size = d[0] * d[0] + d[1] * d[1] + d[2] * d[2]
            trust = size / (size + 0.01)     # with the same color on both sides, only the network knows
            if not places[i]:                # also with the same blue, a little darker: jeans against the sky
                one, other = f[0] + f[1] + f[2] + 1e-3, above[j] + above[j + 1] + above[j + 2] + 1e-3
                apart = max(abs(f[c] / one - above[j + c] / other) for c in range(3))
                trust *= max(smooth(apart, 0.02, 0.07), 1 - smooth(one / other, 0.35, 0.6))
            k = 1.6 * trust / (size + 1e-4)
            if places[i]:                    # as light and as blue as the sky there: the wall around it can be light, but not blue
                level = 1 / 0.35 / max(0.05, 0.2 * above[j] + 0.3 * above[j + 1] + 0.5 * above[j + 2])
                weights[j], weights[j + 1], weights[j + 2] = 0.2 * level - 2.5, 0.3 * level, 0.5 * level + 2.5
                more.append(-0.55 / 0.35 - 2.5 * (above[j + 2] - above[j]))
                continue
            weights[j], weights[j + 1], weights[j + 2] = d[0] * k, d[1] * k, d[2] * k
            more.append(-0.25 * trust - k * (f[0] * d[0] + f[1] * d[1] + f[2] * d[2]) + (1 - trust) * min(1.0, max(0.0, (share - 0.3) / 0.4)))
        # Far from everything else it is sky, whatever its clouds are like, except what is much darker: branches and wires that the
        # network does not see. Far from the sky there is none.
        low = [1.0 - c if v > 0.5 else 0.0 for c, v in zip(close, found)]
        near = [1.0 if place else 0.0 if b else n for n, place, b in zip(near, places, blue)]
        low = [0.0 if place else v for v, place in zip(low, places)]
        lowest = max([i for i, s in enumerate(sky) if s] + [i for i, place in enumerate(places) if place]) // width
        self.maps = options, (weights.tobytes(), mixed(more), mixed(low), mixed(near), above.tobytes(), below.tobytes(), light.tobytes(),
                              max(i for i, s in enumerate(sky) if s) // width, lowest)
        return self.maps[1]

    def share(self, config, bench, photo, k, left, top, shift=0.0, fade=0.0):
        """A layer with how much of each pixel is sky, from 0 to 1. photo: a layer of plain numbers, in an image of light."""
        weights, more, low, high, _above, _below, light, _last, _lowest = self.prepare(config)

        def layer(data):
            return map_layer(bench, data, self.grid, k, left, top, RAW)

        def join(below, above, mode):
            return stack(bench, below, above, mode, Gimp.LayerColorSpace.RGB_LINEAR)
        def same(value):
            one = Gimp.Layer.new(bench, "Same", 1, 1, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
            bench.insert_layer(one, None, 0)
            write_pixels(one, RAW, array("f", [value] * 3).tobytes())
            one.scale(bench.get_width(), bench.get_height(), False)
            one.set_offsets(0, 0)
            return one

        def total(data):
            """The red, green and blue of each pixel, each with its weight, together."""
            copy = photo.copy()
            bench.insert_layer(copy, None, 0)
            result = join(copy, layer(data), MODES.MULTIPLY)
            add_filter(result, "gegl:channel-mixer", "Sum", bake=True, preserve_luminosity=False, **{a + b + "_gain": 1.0 for a in "rgb" for b in "rgb"})
            return result
        result = join(total(weights), layer(more), MODES.ADDITION)
        if shift:
            result = join(result, same(shift), MODES.ADDITION)
        # From 0 with 30 % of the light of the sky to 1 with 50 %.
        clear = join(join(join(total(light), same(-1.5), MODES.ADDITION), same(0.0), MODES.LIGHTEN_ONLY), same(1.0), MODES.DARKEN_ONLY)
        result = join(result, join(clear, layer(low), MODES.MULTIPLY), MODES.LIGHTEN_ONLY)
        result = join(result, layer(high), MODES.DARKEN_ONLY)
        if fade > 0.3:
            add_filter(result, "gegl:gaussian-blur", "Fade", bake=True, std_dev_x=fade, std_dev_y=fade)
        return result

    def alpha(self, config, pixels, columns, rows, part=ALL):
        """How much of each pixel is sky (0-255). pixels: three bytes per pixel, of the photo or of a part of it."""
        if self.prepare(config) is None:
            return bytes(columns * rows)
        table, wide, high = [v / 255.0 for v in range(256)], columns / (part[2] - part[0]), rows / (part[3] - part[1])
        return self.measure(config, array("f", [table[v] for v in pixels]).tobytes(), columns, rows, wide, round(part[0] * wide), round(part[1] * high))[0]

    def measure(self, config, data, columns, rows, wide, left, top, shift=0.0, fade=0.0, edge=False, inner=None):
        """How much of each pixel is sky, one byte each, and the colors without the old sky if edge.

        data: 12 bytes per pixel. wide: how wide the whole photo is at that scale. inner: only these rows, first and last.
        """
        first, last = inner or (0, rows)
        area, bench, k = Gegl.Rectangle.new(0, first, columns, last - first), light_image(columns, rows), self.grid[0] / wide
        try:
            photo = number_layer(bench, data)
            share = self.share(config, bench, photo, k, left, top, shift, fade)
            cover = bytes(share.get_buffer().get(area, 1.0, "Y u8", Gegl.AbyssPolicy.NONE))
            return cover, clean_colors(self, bench, photo, share, k, left, top, area) if edge else b""
        finally:
            bench.delete()

    def look(self, config, layer, wide, left=0, top=0, shift=0.0, fade=0.0, edge=False):
        """The same for a layer: the photo, or a piece of it that starts there. Also returns the last row that can have sky."""
        maps, width, height, margin = self.prepare(config), layer.get_width(), layer.get_height(), math.ceil(3 * fade) + 2
        if maps is None:
            raise ValueError(_("No sky was found. Paint over it."))
        last = min(height, max(1, math.ceil((maps[8] + 1 + 0.03 * max(self.grid)) * wide / self.grid[0]) - top + margin))
        step, buffer, covers, colors = max(64, BAND // width), layer.get_buffer(), [], []
        for start in range(0, last, step):   # a large photo goes in parts: these numbers take twelve bytes per pixel
            end = min(last, start + step)
            above, below = max(0, start - margin), min(height, end + margin)
            data = bytes(buffer.get(Gegl.Rectangle.new(0, above, width, below - above), 1.0, "R'G'B' float", Gegl.AbyssPolicy.CLAMP))
            cover, clean = self.measure(config, data, width, below - above, wide, left, top + above, shift, fade, edge, (start - above, end - above))
            covers.append(cover)
            colors.append(clean)
        return b"".join(covers), last, b"".join(colors)


def light_image(width, height):
    image = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.RGB, Gimp.Precision.FLOAT_LINEAR)
    image.undo_disable()
    return image


def number_layer(image, data):
    layer = Gimp.Layer.new(image, "Numbers", image.get_width(), image.get_height(), Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
    image.insert_layer(layer, None, 0)
    write_pixels(layer, RAW, data)
    return layer


def clean_colors(study, bench, photo, share, k, left, top, area):
    """The photo without the old sky that was mixed in its borders: (pixel - share * sky) / (1 - share)."""
    def join(below, above, mode):
        return stack(bench, below, above, mode, Gimp.LayerColorSpace.RGB_LINEAR)

    def again(layer):
        copy = layer.copy()
        bench.insert_layer(copy, None, 0)
        return copy
    above, below = study.maps[1][4:6]
    size = bench.get_width() * bench.get_height()
    taken = join(again(share), map_layer(bench, above, study.grid, k, left, top, RAW), MODES.MULTIPLY)
    rest = join(number_layer(bench, array("f", [1.0]).tobytes() * (3 * size)), again(share), MODES.SUBTRACT)
    rest = join(rest, number_layer(bench, array("f", [0.12]).tobytes() * (3 * size)), MODES.LIGHTEN_ONLY)
    result = join(join(again(photo), taken, MODES.SUBTRACT), rest, MODES.DIVIDE)
    # Where almost everything was sky, that would only be noise: the color of what is next to it.
    ground = map_layer(bench, below, study.grid, k, left, top, RAW)
    cover = bytes(share.get_buffer().get(Gegl.Rectangle.new(0, 0, bench.get_width(), bench.get_height()), 1.0, "Y u8", Gegl.AbyssPolicy.NONE))
    ground.add_alpha()
    put_mask(bench, cover.translate(MOSTLY), "Y u8", Gegl.Rectangle.new(0, 0, bench.get_width(), bench.get_height()), None, "selection", "")
    ground.add_mask(ground.create_mask(Gimp.AddMaskType.SELECTION))
    ground.remove_mask(Gimp.MaskApplyMode.APPLY)
    Gimp.Selection.none(bench)
    result = join(result, ground, MODES.NORMAL)
    return bytes(result.get_buffer().get(area, 1.0, RAW, Gegl.AbyssPolicy.NONE))


MOSTLY = bytes(round(255 * smooth(v / 255.0, 0.55, 0.9)) for v in range(256))
SOME = bytes(0 if v < 5 else 255 for v in range(256))
OPPOSITE = bytes(range(255, -1, -1))


class Picture:
    """The photo with the new sky. If it is a landscape, only its sky counts."""
    known = {}                               # by address and date: the dialog and the tool use the same one

    def __init__(self, file):
        opened = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, file)
        if opened is None:
            raise ValueError(_("Could not open that image."))
        try:
            self.image, self.layer = visible_copy(opened)
        finally:
            opened.delete()
        self.size = self.image.get_width(), self.image.get_height()
        if networks.is_ready(files_folder(), "sky"):
            small = self.image.duplicate()
            try:
                small.undo_disable()
                shrink(small, 420.0)
                study = SkyStudy(small)
            finally:
                small.delete()
            width, height = study.grid
            full = [sum(v > 0.5 for v in study.found[y * width:(y + 1) * width]) > 0.75 * width for y in range(height)]
            rows = full.index(False) if False in full else height
            if rows > 0.25 * height:
                self.size = self.size[0], max(8, round(self.size[1] * rows / height))

    @classmethod
    def of(cls, config):
        file = config.get_property("photo")
        if file is None:
            raise ValueError(_("Choose the photo with the new sky."))
        try:
            date = file.query_info("time::modified", 0, None).get_attribute_uint64("time::modified")
        except Exception:
            raise ValueError(_("Could not open that image.")) from None
        key = file.get_uri(), date
        if key not in cls.known:
            cls.forget()
            cls.known[key] = cls(file)
        return cls.known[key]

    @classmethod
    def forget(cls):
        for picture in cls.known.values():
            picture.image.delete()
        cls.known.clear()

    def window(self, config, wide, high):
        """How much larger it is made to fill a box, and where the box starts in it."""
        width, height = self.size
        s = max(wide / width, high / height) * config.get_property("scale") / 100.0
        return s, *((side - box_side / s) * (0.5 + config.get_property(name) / 200.0)
                    for side, box_side, name in ((width, wide, "horizontal"), (height, high, "vertical")))

    def place(self, image, config, wide, high, left, top, rows):
        """A layer for an image that starts at that point of the box."""
        s, x, y = self.window(config, wide, high)
        width = image.get_width()
        x, y, across, down = x + left / s, y + top / s, width / s, rows / s
        flip = config.get_property("flip")
        if flip:
            x = self.size[0] - x - across
        k = min(1.0, s)                      # smaller, GIMP reads it already small; larger, it is made larger afterwards
        x0, y0 = math.floor(x * k), math.floor(y * k)
        columns, lines = (width, rows) if s <= 1 else (math.ceil(across) + 2, math.ceil(down) + 2)
        data = self.layer.get_buffer().get(Gegl.Rectangle.new(x0, y0, columns, lines), k, "R'G'B' float", Gegl.AbyssPolicy.CLAMP)
        layer = Gimp.Layer.new(image, _("New sky"), columns, lines, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
        image.insert_layer(layer, None, 0)
        write_pixels(layer, "R'G'B' float", bytes(data))
        if s > 1:
            layer.scale(max(1, round(columns * s)), max(1, round(lines * s)), False)
            layer.resize(width, rows, -round((x - x0) * s), -round((y - y0) * s))
        layer.set_offsets(0, 0)
        if flip:
            layer = layer.transform_flip_simple(Gimp.OrientationType.HORIZONTAL, True, 0) or layer
            layer.set_offsets(0, 0)
        return layer

    def color(self, config, wide, high):
        """The average color of the part that is seen."""
        s, x, y = self.window(config, wide, high)
        k = 16.0 / max(self.size)
        area = Gegl.Rectangle.new(int(x * k), int(y * k), max(1, round(wide / s * k)), max(1, round(high / s * k)))
        values = array("f", bytes(self.layer.get_buffer().get(area, k, "R'G'B' float", Gegl.AbyssPolicy.CLAMP)))
        warm = 2 ** (config.get_property("temperature") / 340.0)
        return [sum(values[c::3]) / (len(values) // 3) * (warm, 1.0, 1 / warm)[c] for c in range(3)]


def put_sky(image, study, config, photo, wide, left=0, top=0):
    """Three layers in a group: the new sky, its light on the ground, and the borders without the color of the old sky.

    photo: a flat layer as large as the image, which is the whole photo or a piece of it that starts there. wide: how wide the whole one is.
    """
    picture = Picture.of(config)
    cover, last, colors = study.look(config, photo, wide, left, top, config.get_property("shift") / 200.0, config.get_property("fade") / 100.0 * 0.01 * wide, True)
    width, height = image.get_width(), image.get_height()
    high = (study.maps[1][7] + 1) * wide / study.grid[0]
    everything = Gegl.Rectangle.new(0, 0, width, height)
    form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8"
    group = Gimp.GroupLayer.new(image, _("Replaced sky"))
    image.insert_layer(group, None, 0)

    def keep(layer, mask, name):
        """A layer goes in the group, below the ones that are there."""
        layer.resize(width, height, 0, 0)
        layer.set_name(name)
        put_mask(image, mask, form, everything, layer, "mask", "")
        layer.set_composite_space(Gimp.LayerColorSpace.RGB_PERCEPTUAL)
        image.reorder_item(layer, group, len(group.get_children()))
        return layer
    rest = width * (height - last)
    sky = keep(picture.place(image, config, wide, high, left, top, last), cover + bytes(rest), _("New sky"))
    if config.get_property("brightness"):
        add_filter(sky, "gegl:exposure", _("Brightness"), exposure=config.get_property("brightness") / 50.0)
    if config.get_property("temperature"):
        add_filter(sky, "gegl:color-temperature", _("Temperature"), intended_temperature=6500.0 * 2 ** (config.get_property("temperature") / 170.0))
    if config.get_property("light"):
        color = picture.color(config, wide, high)
        gray = max(0.02, 0.3 * color[0] + 0.59 * color[1] + 0.11 * color[2])
        gains = [min(1.25, max(0.7, 1 + 0.7 * (c / gray - 1))) for c in color]
        ground = Gimp.Layer.new(image, "Light", width, height, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
        image.insert_layer(ground, None, 0)
        write_pixels(ground, "R'G'B' float", array("f", [g / max(gains) for g in gains]).tobytes() * (width * height))
        keep(ground, cover.translate(OPPOSITE) + b"\xff" * rest, _("Light of the sky on the ground"))
        ground.set_mode(MODES.MULTIPLY)
        ground.set_opacity(config.get_property("light"))
    edge = Gimp.Layer.new(image, "Edge", width, last, Gimp.ImageType.RGB_IMAGE, 100, MODES.NORMAL)
    image.insert_layer(edge, None, 0)
    write_pixels(edge, "R'G'B' float", colors)
    keep(edge, cover.translate(SOME) + bytes(rest), _("Borders without the old sky"))
    for layer in group.get_children():
        layer.set_edit_mask(False)
    return group


def study_of(image):
    if SkyStudy.ready:
        return SkyStudy.ready
    copy = visible_copy(image)[0]
    try:
        shrink(copy, 1000.0)
        return SkyStudy(copy)
    finally:
        copy.delete()


def select_sky(image, config):
    study = study_of(image)
    before = save_selection(image) if config.get_property("add") and not Gimp.Selection.is_empty(image) else None
    copy, photo = visible_copy(image)
    width, height = image.get_width(), image.get_height()
    try:
        cover, last, _colors = study.look(config, photo, width, fade=config.get_property("feather") / 100.0 * width / 50.0)
    finally:
        copy.delete()
    form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8"
    put_mask(image, cover + bytes(width * (height - last)), form, Gegl.Rectangle.new(0, 0, width, height), None, "selection", "")
    if before:
        image.select_item(Gimp.ChannelOps.ADD, before)
        image.remove_channel(before)


def replace_sky(image, config):
    try:
        Picture.of(config)                   # what is missing is said before anything else
        study = study_of(image)
        copy, photo = visible_copy(image)
        try:
            with without_selection(image):
                group = put_sky(image, study, config, photo, image.get_width())
        finally:
            copy.delete()
        image.set_selected_layers([group])
    finally:
        Picture.forget()


STROKES = ("memo", "strokes", "Brush strokes")
SKY_TOOLS = {
    "select-sky": ("Selection", "Select sky...", select_sky, "Finds the sky by itself, also between leaves"),
    "replace-sky": ("Effects", "Replace sky...", replace_sky, "Puts the sky of another photo of yours, with its light on the ground"),
}
SKY_ARGUMENTS = {
    "select-sky": [("scale", "feather", "Soft edges", 0, 100, 0), ("switch", "add", "Add to the current selection", False), STROKES],
    "replace-sky": [("file", "photo", "Photo with the new sky"), ("scale", "scale", "Size (%)", 100, 400, 100),
                    ("scale", "horizontal", "Horizontal position (%)", -100, 100, 0), ("scale", "vertical", "Vertical position (%)", -100, 100, 50),
                    ("switch", "flip", "Mirror it", False), ("scale", "brightness", "Brightness", -100, 100, 0), ("scale", "temperature", "Temperature", -100, 100, 0),
                    ("scale", "light", "Light on the ground", 0, 100, 60), ("scale", "shift", "Move the border", -100, 100, 0),
                    ("scale", "fade", "Soft border", 0, 100, 0), STROKES],
}
