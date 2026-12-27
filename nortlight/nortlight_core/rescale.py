# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Content-aware scale: another shape for the photo, taken from the areas that matter less. The maths are in stretching.py."""
from array import array

from gi.repository import Gegl, Gimp

from .cutout import Subject, read_marks
from .engine import shrink, visible_copy
from .i18n import _
from .masks import STEP
from .regions import painted
from .stretching import COLUMNS, ROWS, bent, detail, places, reduced, sizes

RATIOS = {"1x1": 1.0, "4x5": 4 / 5, "2x3": 2 / 3, "3x4": 3 / 4, "9x16": 9 / 16, "5x4": 5 / 4, "3x2": 3 / 2, "4x3": 4 / 3, "16x9": 16 / 9, "21x9": 21 / 9}
MUCH = 0.3                                   # from here on, it shows that the subject changed


def goal(width, height, config):
    """How much the photo changes across and down. A format only makes one side smaller, so nothing is invented."""
    ratio = RATIOS.get(config.get_property("format"))
    if ratio:
        return min(1.0, ratio * height / width), min(1.0, width / ratio / height)
    return config.get_property("width") / 100.0, config.get_property("height") / 100.0


class Plan:
    """What matters in a photo, and the size of each column and each row for a new shape."""

    def __init__(self, study):
        self.study, self.known = study, (None, None)
        study.instead, study.exact = False, True     # here a box is one more thing that keeps its shape, and the brush covers only what it paints
        width, height = study.grid
        lights = [0.3 * r + 0.59 * g + 0.11 * b for r, g, b in zip(*study.colors)]
        self.detail = reduced(detail(lights, width, height), width, height)

    def matters(self, config):
        """How much each cell matters, and how much of it is the subject."""
        options = self.study.options(config)
        if self.known[0] != options:
            subject = reduced(self.study.corrected(config), *self.study.grid, share=0.5)
            away = [{**mark, "keep": True} for mark in read_marks(options) if not mark["keep"] and "points" in mark]
            free = painted(away, COLUMNS, ROWS) if away else bytes(COLUMNS * ROWS)
            self.known = options, ([max(s, 0.35 * d * (1 - f / 255)) for s, d, f in zip(subject, self.detail, free)], subject)
        return self.known[1]

    def changes(self, config, across, down):
        """(columns, rows, whether it shows that the subject changed)."""
        weights, subject = self.matters(config)
        columns, rows = sizes(weights, across, down)
        k = config.get_property("protect") / 100.0
        columns, rows = [across + k * (v - across) for v in columns], [down + k * (v - down) for v in rows]
        return columns, rows, max(subject) > 0.3 and bent(subject, columns, rows) > MUCH


def stretched(layer, columns, rows, width, height, image):
    """A new layer for the image, that many pixels wide and high, with each column and each row at its size."""
    # What is made larger than the average keeps all its pixels until the end.
    average = [sum(v) / len(v) for v in (columns, rows)]
    first = [max(size, round(side * max(mean, min(1.0, max(v))))) for size, side, mean, v in
             zip((width, height), (layer.get_width(), layer.get_height()), average, (columns, rows))]
    bench = Gimp.Image.new_with_precision(*first, Gimp.ImageBaseType.RGB, image.get_precision())
    guide = Gimp.Image.new_with_precision(*first, Gimp.ImageBaseType.GRAY, Gimp.Precision.FLOAT_NON_LINEAR)
    try:
        bench.undo_disable()
        guide.undo_disable()
        profile = image.get_color_profile()
        if profile:
            bench.set_color_profile(profile)
        work = Gimp.Layer.new_from_drawable(layer, bench)
        bench.insert_layer(work, None, 0)
        if (work.get_width(), work.get_height()) != tuple(first):
            Gimp.context_push()
            Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
            work.scale(*first, False)
            Gimp.context_pop()
        work.set_offsets(0, 0)
        maps = []
        for size, side, changes, upright in ((width, first[0], columns, False), (height, first[1], rows, True)):
            edges = places(changes, size)
            shifts = [(edges[i] + edges[i + 1]) / 2 * side - 0.5 - i for i in range(size)]
            shifts += [shifts[-1]] * (side - size)
            maps.append(shift_map(guide, shifts, upright))
        move = Gimp.DrawableFilter.new(work, "gegl:displace", "Move")
        options = move.get_config()
        for name, value in (("amount-x", STEP), ("amount-y", STEP), ("abyss-policy", "clamp")):
            options.set_property(name, value)
        move.set_aux_input("aux", maps[0])
        move.set_aux_input("aux2", maps[1])
        move.update()
        work.merge_filter(move)
        bench.crop(width, height, 0, 0)
        return Gimp.Layer.new_from_drawable(bench.get_layers()[0], image)
    finally:
        bench.delete()
        guide.delete()


def shift_map(image, shifts, upright):
    """A gray layer that says how far away each pixel has to look, the same for its whole column, or for its whole row if upright.

    In plain gray: as a color, GIMP converts the numbers, and with the far ones of a large photo it misses by some pixels."""
    width, height, step = image.get_width(), image.get_height(), 256
    layer = Gimp.Layer.new(image, "map", width, height, Gimp.ImageType.GRAY_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    values, buffer = array("f", [0.5 + v / (2 * STEP) for v in shifts]), layer.get_buffer()
    line = values.tobytes()
    for top in range(0, height, step):
        rows = min(step, height - top)
        data = b"".join(line[4 * y:4 * y + 4] * width for y in range(top, top + rows)) if upright else line * rows
        buffer.set(Gegl.Rectangle.new(0, top, width, rows), "Y' float", data)
    buffer.flush()
    layer.update(0, 0, width, height)
    return layer


def content_scale(image, config):
    width, height = image.get_width(), image.get_height()
    across, down = goal(width, height, config)
    size = max(1, round(width * across)), max(1, round(height * down))
    if size == (width, height):
        raise ValueError(_("Choose a format, or another width or height."))
    if min(size) < 8:
        raise ValueError(_("That is too small."))
    copy, layer = visible_copy(image, flat=False)
    try:
        if Subject.ready is None:
            small = visible_copy(image)[0]
            try:
                shrink(small, 1000.0)
                Subject.ready = Subject(small)
            finally:
                small.delete()
        study, Subject.ready = Subject.ready, None
        columns, rows, _much = Plan(study).changes(config, across, down)
        result = stretched(layer, columns, rows, *size, image)
    finally:
        copy.delete()
    below = image.get_layers()
    image.resize(*size, (size[0] - width) // 2, (size[1] - height) // 2)
    image.insert_layer(result, None, 0)
    result.set_offsets(0, 0)
    result.set_name(_("Content-aware scale"))
    for one in below:                        # they have the old shape
        one.set_visible(False)
    image.set_selected_layers([result])


RESCALE_TOOLS = {
    "content-scale": ("Workflow", "Content-aware scale...", content_scale, "Changes the shape of the photo and keeps the one of the subject"),
}
RESCALE_ARGUMENTS = {
    "content-scale": [("choice", "format", "Format", {"free": "Free", "1x1": "1:1", "4x5": "4:5", "2x3": "2:3", "3x4": "3:4", "9x16": "9:16", "5x4": "5:4",
                                                      "3x2": "3:2", "4x3": "4:3", "16x9": "16:9", "21x9": "21:9"}, "free"),
                      ("scale", "width", "Width (%)", 20, 300, 100), ("scale", "height", "Height (%)", 20, 300, 100),
                      ("scale", "protect", "Protect the subject", 0, 100, 100), ("memo", "strokes", "Brush strokes")],
}
