# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Remove the background, select the subject or an object, and blur behind the subject. See subject.py."""
import json
import os

from gi.repository import Gegl, Gimp

from . import networks, subject
from .edges import Edge, guide_of
from .engine import add_filter, apply_look, color, empty_copy, mask_value, picked_color, save_selection, shrink, stretch, visible_copy, without_selection
from .focus import ALL, resample
from .i18n import _
from .pauses import needed
from .regions import Regions, painted
from .selections import Study, color_values, cut_out, grid_of, layer_of, photo_bytes, put_mask

REACH = 0.012                                # how wide a border can be, as a part of the photo
GROWTH = 0.2                                 # how far a stroke goes on by itself


def files_folder():
    # Snap does not let GIMP run a library that is in its settings folder, but it does in the folder that Snap gives it.
    own = os.environ.get("SNAP_USER_COMMON") if os.environ.get("SNAP_NAME") == "gimp" else None
    return os.path.join(own or Gimp.directory(), "nortlight-subject")


def need(name):
    if not networks.is_ready(files_folder(), name):
        raise ValueError(_("This tool needs a small neural network. Open the tool from the menu to download it."))


def explain(problem):
    kind = getattr(problem, "kind", "")
    text = {"system": _("The neural network is not available for this computer."),
            "download": _("The download did not finish. Check the internet connection and try again."),
            "damaged": _("What was downloaded is not what was expected, so it was not used. Try again later."),
            "library": _("The neural network does not start on this computer. On Windows, install this free package of Microsoft and try again: %s")
            % "https://aka.ms/vs/17/release/vc_redist.x64.exe"}.get(kind, _("The neural network could not work."))
    return "%s\n(%s)" % (text, problem) if str(problem) else text


def photo_of(image, whole, check=False):
    """A flat image with what is studied: all that is seen, or only the selected layer. Returns (image, its area)."""
    width, height = image.get_width(), image.get_height()
    if whole:
        return None if check else (visible_copy(image)[0], (0, 0, width, height))
    layers = image.get_selected_layers()
    if len(layers) != 1 or layers[0].is_group():
        raise ValueError(_("Select one layer."))
    x, y = layers[0].get_offsets()[1:]
    area = max(0, x), max(0, y), min(width, x + layers[0].get_width()), min(height, y + layers[0].get_height())
    if area[2] - area[0] < 8 or area[3] - area[1] < 8:
        raise ValueError(_("Select one layer."))
    if check:
        return None
    bench = empty_copy(image)
    layer = Gimp.Layer.new_from_drawable(layers[0], bench)
    bench.insert_layer(layer, None, 0)
    if layer.get_mask():
        layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
    if hasattr(layer, "merge_filters"):
        layer.merge_filters()
    layer.set_visible(True)
    layer.set_mode(Gimp.LayerMode.NORMAL)
    layer.set_opacity(100)
    if area != (0, 0, width, height):
        bench.crop(area[2] - area[0], area[3] - area[1], area[0], area[1])
    Gimp.context_push()
    Gimp.context_set_background(color("white"))
    bench.flatten()
    Gimp.context_pop()
    return bench, area


class Subject:
    """What is found out about a photo once, however many strokes are painted afterwards."""
    ready = None                             # the one of the open dialog, so that applying gives what was shown
    MEMO = "strokes"                         # the property that keeps the marks
    NOTHING = "No subject was found. Draw a box around what should stay."
    exact = False                            # a stroke covers only what it paints, instead of the whole thing under it
    instead = True                           # the first box says who is wanted, instead of the one that was found

    def __init__(self, image):
        """image: flat, and at most about 1000 pixels long."""
        photo = image.get_layers()[0]
        self.photo = bytes(photo_bytes(photo)), image.get_width(), image.get_height()
        self.grid, self.small = grid_of(image, 420.0), grid_of(image, 300.0)
        self.colors, self.small_colors = color_values(photo, *self.grid), color_values(photo, *self.small)
        self.regions, self.seen, self.guide, self.simple = None, None, None, False
        self.steps, self.values, self.edge = {}, (None, None), (None, None)      # the last ones, each with its marks
        self.found = self.first(image)

    def first(self, image):
        """What is found without help. Without the networks, from color, place and sharpness."""
        if not networks.is_ready(files_folder(), "subject"):
            self.regions, self.simple = Study(image).patches(), True
            return self.guessed([])
        width, height = image.get_width(), image.get_height()
        first, large = self.ask(image)
        found, self.large = (subject.spread(v, subject.SIDE, subject.SIDE, *self.grid) for v in (first, large))
        area = subject.closer(first, width, height)
        if area:                             # a small subject has few cells: look again from closer
            across, down = self.grid[0] / width, self.grid[1] / height
            left, top, right, bottom = round(area[0] * across), round(area[1] * down), round(area[2] * across), round(area[3] * down)
            for values, part in zip((found, self.large), self.ask(image, area)):
                again = subject.spread(part, subject.SIDE, subject.SIDE, right - left, bottom - top)
                for y in range(top, bottom):
                    values[y * self.grid[0] + left:y * self.grid[0] + right] = again[(y - top) * (right - left):(y - top + 1) * (right - left)]
        return self.whole(subject.tidy(found, *self.grid))

    def guessed(self, strokes):
        """The subject without networks. The strokes are part of the guess, so a short one brings or takes a whole figure."""
        cells = self.regions.cells(self.regions.select(*self.regions.marked(strokes)))
        return [float(c) for c in resample(cells, *self.small, *self.grid)]

    def whole(self, found):
        """The same subject, complete, if the network that finds objects is here."""
        if not networks.is_ready(files_folder(), "object"):
            return found
        try:
            self.seen = self.seen or subject.look(files_folder(), *self.photo)
            return subject.complete(files_folder(), self.seen, found, self.large, *self.grid)
        except networks.Problem as e:
            raise ValueError(explain(e)) from None

    @staticmethod
    def ask(image, area=None):
        copy = image.duplicate()
        try:
            copy.undo_disable()
            if area:
                copy.crop(area[2] - area[0], area[3] - area[1], area[0], area[1])
            copy.scale(subject.SIDE, subject.SIDE)
            return subject.find(files_folder(), bytes(photo_bytes(copy.get_layers()[0])))
        except networks.Problem as e:
            raise ValueError(explain(e)) from None
        finally:
            copy.delete()

    def improve(self):
        """The network that finds objects has just arrived."""
        self.found, self.steps, self.values, self.edge = self.whole(self.found), {}, (None, None), (None, None)

    def options(self, config):
        return config.get_property(self.MEMO) or ""

    def corrected(self, config):
        options = self.options(config)
        if self.values[0] != options:
            self.values = options, self.after(read_marks(options))
        return self.values[1]

    def after(self, marks):
        """The selection after some marks, one after another. Each step is kept: adding or undoing one costs only that one."""
        if not marks:
            return self.found
        key = json.dumps(marks)
        if key not in self.steps:
            last = len(marks) - 1
            if "points" in marks[last]:      # strokes that go together are understood together
                while last and "points" in marks[last - 1]:
                    last -= 1
                values = self.covered(self.after(marks[:last]), marks[last:]) if self.exact else self.guessed(marks) if self.simple and not last else self.brushed(self.after(marks[:last]), marks[last:])
            else:
                now = None if self.instead and not last and "box" in marks[0] and marks[0]["keep"] else self.after(marks[:last])
                values = self.marked(now, marks[last])
            self.steps[key] = values
        return self.steps[key]

    def covered(self, values, strokes):
        for stroke in strokes:
            paint = painted([{**stroke, "keep": True}], *self.grid)
            values = [max(v, p / 255) if stroke["keep"] else min(v, 1 - p / 255) for v, p in zip(values, paint)]
        return values

    def brushed(self, values, strokes):
        with needed():
            regions = self.regions = self.regions or Regions(self.small_colors, *self.small)
        keep, leave = regions.marked(strokes)
        for mine, other, wanted in ((keep, leave, True), (leave, keep, False)):
            if mine:
                painted, grown = ([bool(c) for c in resample(regions.cells(chosen), *self.small, *self.grid)]
                                  for chosen in ([k in mine for k in range(regions.count)], regions.quick(mine, other, GROWTH)))
                values = subject.correct(values, painted, grown, wanted)
        return values

    def marked(self, now, mark):
        """A box or a click, with the network that finds objects. It looks at the photo only once."""
        need("object")
        try:
            self.seen = self.seen or subject.look(files_folder(), *self.photo)
            return subject.follow(files_folder(), self.seen, [(mark["keep"], tuple(mark.get("box") or (mark["x"], mark["y"])))], *self.grid, now)
        except networks.Problem as e:
            raise ValueError(explain(e)) from None

    def choose(self, config):
        return [v > 0.5 for v in self.corrected(config)], *self.grid, True

    def alpha(self, config, pixels, columns, rows, part=ALL):
        """The selection for a photo of any size, or for a part of it: one byte per pixel. pixels: three bytes per pixel."""
        values = self.corrected(config)
        if max(values) < 0.5:
            return bytes(columns * rows)
        if self.edge[0] != self.values[0]:
            self.guide = self.guide or guide_of(self.colors, *self.grid)
            self.edge = self.values[0], Edge(self.colors, values, *self.grid, max(1, round(REACH * max(self.grid))), self.guide)
        return self.edge[1].alpha(pixels, columns, rows, part)


class Objects(Subject):
    """The same, but nothing is chosen until something is marked."""
    MEMO, ready = "marks", None
    NOTHING = "Draw a box around an object, or click on it."

    def first(self, _image):
        return [0.0] * (self.grid[0] * self.grid[1])


def read_marks(text):
    """The marks of a dialog, without the ones that are damaged: strokes with points, boxes, and clicks."""
    result = []
    try:
        for mark in json.loads(text or "[]"):
            keep = bool(mark.get("keep", True))
            if "points" in mark:
                if mark["points"]:
                    result.append({"keep": keep, "size": float(mark["size"]), "points": [[float(x), float(y)] for x, y in mark["points"]]})
            elif "box" in mark:
                left, top, right, bottom = (float(v) for v in mark["box"])
                result.append({"keep": keep, "box": [left, top, right, bottom]})
            else:
                result.append({"keep": keep, "x": float(mark["x"]), "y": float(mark["y"])})
    except (ValueError, KeyError, TypeError, AttributeError):
        return []
    return result


def select(image, config, whole, kind=Subject):
    """Make the subject the selection. Returns (what was found out, the area that was studied)."""
    if kind is Objects:
        need("object")
    bench, area = photo_of(image, whole)
    try:
        study = kind.ready
        if not study:
            small = bench.duplicate()
            try:
                small.undo_disable()
                shrink(small, 1000.0)
                study = kind(small)
            finally:
                small.delete()
        shrink(bench, 2000.0)
        columns, rows = bench.get_width(), bench.get_height()
        alpha = study.alpha(config, photo_bytes(bench.get_layers()[0]), columns, rows)
        if not any(alpha):
            raise ValueError(_(kind.NOTHING))
        gray = layer_of(bench, [alpha] * 3, columns, rows)
        soft = config.get_property("feather") / 100.0 * max(columns, rows) / 50.0
        if soft > 0.3:
            add_filter(gray, "gegl:gaussian-blur", "Soften", bake=True, std_dev_x=soft, std_dev_y=soft)
        stretch(gray, area[2] - area[0], area[3] - area[1])
        Gimp.context_push()
        Gimp.context_set_background(color("black"))
        gray.resize(image.get_width(), image.get_height(), area[0], area[1])
        Gimp.context_pop()
        depth = "u8" if image.get_precision() < Gimp.Precision.U16_LINEAR else "u16"
        everything = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
        values = gray.get_buffer().get(everything, 1.0, "Y' " + depth, Gegl.AbyssPolicy.NONE)
    finally:
        bench.delete()
    form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y " + depth
    put_mask(image, values, form, everything, None, "selection", "")
    return study, area


def select_subject(image, config, kind=Subject):
    before = save_selection(image) if config.get_property("add") and not Gimp.Selection.is_empty(image) else None
    select(image, config, True, kind)
    if before:
        image.select_item(Gimp.ChannelOps.ADD, before)
        image.remove_channel(before)


def select_zone(image, zone):
    """Make a part of the photo the selection. zone: one of ZONES. The first one is the selection that there is."""
    if zone == "selection":
        return
    Gimp.Selection.none(image)
    if zone != "all":
        select(image, Gimp.get_pdb().lookup_procedure("nortlight-select-subject").create_config(), True)
        if zone == "background":
            Gimp.Selection.invert(image)


def look_on(image, recipe, name, intensity, zone="selection"):
    """Apply a look to a part of the photo. The selection of the user stays as it was."""
    if zone == "selection":
        apply_look(image, recipe, name, intensity)
        return
    layers = image.get_selected_layers()
    with without_selection(image):
        select_zone(image, zone)
        image.set_selected_layers(layers)
        apply_look(image, recipe, name, intensity)
        Gimp.Selection.none(image)


def remove_background(image, config):
    """The subject of the selected layer in a layer of its own, with a mask. The original stays below, hidden."""
    study, area = select(image, config, False)
    source = image.get_selected_layers()
    if source[0].get_mask():                 # what was already hidden stays hidden
        image.select_item(Gimp.ChannelOps.INTERSECT, source[0].get_mask())
    cut_out(image, source, study.edge[1], area)
    if config.get_property("background") != "color":
        return
    layer = image.get_selected_layers()[0]
    back = Gimp.Layer.new(image, _("Background color"), image.get_width(), image.get_height(), Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(back, layer.get_parent(), image.get_item_position(layer) + 1)
    back.fill(Gimp.FillType.WHITE)
    add_filter(back, "gegl:color-overlay", _("Color"), value=picked_color(config.get_property("color"), "#ffffff"))
    image.set_selected_layers([layer])


def select_object(image, config):
    select_subject(image, config, Objects)


def blurred_behind(bench, photo, away, radius, lights, name="Blur"):
    """A copy of a layer, blurred like a lens does. away: a gray layer, which is used up, white in what is blurred.

    What is dark in it does not count at all, so the colors of the subject do not leak into the background around it.
    A strong blur hides every detail: it is worked out in small, which is much faster.
    """
    width, height = photo.get_width(), photo.get_height()
    layer = photo.copy()
    bench.insert_layer(layer, None, 0)
    if not layer.has_alpha():
        layer.add_alpha()
    k = min(1.0, max(6.0 / max(0.1, radius), 64.0 / max(width, height)))
    small = max(1, round(width * k)), max(1, round(height * k))
    stretch(layer, *small)
    stretch(away, *small)
    layer.add_mask(away.create_mask(Gimp.AddMaskType.COPY))
    layer.remove_mask(Gimp.MaskApplyMode.APPLY)
    bench.remove_layer(away)
    # Far inside the subject there would be nothing: a wide and soft layer below fills it.
    wide = layer.copy()
    bench.insert_layer(wide, None, bench.get_item_position(layer) + 1)
    spread = max(small) / 12.0
    add_filter(wide, "gegl:gaussian-blur", "Wide", bake=True, std_dev_x=spread, std_dev_y=spread, clip_extent=True)
    add_filter(layer, "gegl:lens-blur", "Lens", bake=True, radius=max(0.3, radius * k), highlight_factor=lights * 0.5, clip=True)
    for one in (wide, layer):
        add_filter(one, "gimp:levels", "Solid", bake=True, channel=Gimp.HistogramChannel.ALPHA, high_input=0.02, clamp_output=True)
    layer = bench.merge_down(layer, Gimp.MergeType.CLIP_TO_BOTTOM_LAYER)
    stretch(layer, width, height)
    layer.set_name(name)
    return layer


def reach_of(image, amount):
    """The radius of a blur for an amount from 0 to 100, in pixels."""
    return amount / 100.0 * max(image.get_width(), image.get_height()) * 0.03


def subject_blur(image, config):
    """The background out of focus, in a layer with a mask. The photo stays as it is below."""
    study, _area = select(image, config, True)
    width, height = image.get_width(), image.get_height()
    everything = Gegl.Rectangle.new(0, 0, width, height)
    form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8"
    inside = bytes(image.get_selection().get_buffer().get(everything, 1.0, form, Gegl.AbyssPolicy.NONE))
    Gimp.Selection.none(image)
    bench, photo = visible_copy(image)
    try:
        away = layer_of(bench, [inside.translate(BEYOND)] * 3, width, height)
        layer = Gimp.Layer.new_from_drawable(
            blurred_behind(bench, photo, away, reach_of(image, config.get_property("amount")), config.get_property("lights") / 100.0), image)
    finally:
        bench.delete()
    image.insert_layer(layer, None, 0)
    layer.set_name(_("Blurred background"))
    layer.set_composite_mode(Gimp.LayerCompositeMode.CLIP_TO_BACKDROP)       # nothing appears where the photo is transparent
    put_mask(image, inside.translate(bytes(range(255, -1, -1))), form, everything, layer, "mask", "")
    image.set_selected_layers([layer])


# The border itself has a bit of both colors: it is left out of what is blurred.
BEYOND = bytes(round(255 * mask_value(max(0.0, 1 - v / 42.0))) for v in range(256))


CUTOUT_TOOLS = {
    "remove-background": ("Selection", "Remove background...", remove_background, "Leaves only the subject, over transparency or a color"),
    "select-subject": ("Selection", "Select subject...", select_subject, "Selects the subject of the photo"),
    "select-object": ("Selection", "Select object...", select_object, "Selects what is inside a box that you draw"),
    "subject-blur": ("Effects", "Blur behind the subject...", subject_blur, "Leaves the subject sharp and the background out of focus"),
}
CUTOUT_ARGUMENTS = {
    "remove-background": [("choice", "background", "Background", {"transparent": "Transparent", "color": "Of one color"}, "transparent"),
                          ("color", "color", "Background color", "#ffffff"), ("scale", "feather", "Soft edges", 0, 100, 0),
                          ("memo", "strokes", "Brush strokes")],
    "select-subject": [("scale", "feather", "Soft edges", 0, 100, 0), ("switch", "add", "Add to the current selection", False),
                       ("memo", "strokes", "Brush strokes")],
    "select-object": [("scale", "feather", "Soft edges", 0, 100, 0), ("switch", "add", "Add to the current selection", False),
                      ("memo", "marks", "Boxes and clicks")],
    "subject-blur": [("scale", "amount", "Amount of blur", 1, 100, 35), ("scale", "lights", "Bright lights", 0, 100, 20),
                     ("scale", "feather", "Soft edges", 0, 100, 0), ("memo", "strokes", "Brush strokes")],
}
