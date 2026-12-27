# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Straighten: horizons that are not level, and buildings that lean. The maths are in straight.py."""
import json
from array import array

from gi.repository import Gegl, Gimp

from .engine import add_filter, shrink, stamp_visible, visible_copy
from .i18n import _
from .pauses import needed
from .straight import SIDE, Study, correction, from_lines, limited


def lens_of(image):
    """The lens that took the photo, over its long side, if the camera wrote it down."""
    try:
        value = float(image.get_metadata().get_tag_string("Exif.Photo.FocalLengthIn35mmFilm"))
    except Exception:                        # most images do not have it
        return None
    return min(4.0, max(0.4, value / 36.0)) if value >= 8 else None


def study_of(image):
    """The lines of what is seen of the image."""
    copy, layer = visible_copy(image)
    bench = None
    try:
        shrink(copy, SIDE)
        layer = copy.get_layers()[0]
        width, height = layer.get_width(), layer.get_height()
        area = Gegl.Rectangle.new(0, 0, width, height)
        seen = array("f", layer.get_buffer().get(area, 1.0, "Y' float", Gegl.AbyssPolicy.CLAMP))
        # The steps of the pixels would turn a little the lines that are almost straight, so they are smoothed: the values as they
        # are seen, and not as light, which would move the edges.
        bench = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.GRAY, Gimp.Precision.FLOAT_LINEAR)
        smooth = Gimp.Layer.new(bench, "Gray", width, height, Gimp.ImageType.GRAY_IMAGE, 100, Gimp.LayerMode.NORMAL)
        bench.insert_layer(smooth, None, 0)
        buffer = smooth.get_buffer()
        buffer.set(area, "Y float", array("f", [255.0 * v for v in seen]).tobytes())
        buffer.flush()
        add_filter(smooth, "gegl:gaussian-blur", "Smooth", bake=True, std_dev_x=1.0, std_dev_y=1.0)
        gray = array("f", smooth.get_buffer().get(area, 1.0, "Y float", Gegl.AbyssPolicy.CLAMP))
    finally:
        copy.delete()
        if bench:
            bench.delete()
    with needed():
        return Study(gray, width, height, lens_of(image))


def lines_of(config):
    """What was drawn by hand: [[x0, y0, x1, y1]...], from 0 to 1."""
    try:
        return [one for one in json.loads(config.get_property("lines") or "[]") if len(one) == 4]
    except (TypeError, ValueError):
        return []


class Plan:
    """What the options ask for: the angles in degrees, the lens, the lines that were used, and what stops it."""

    def __init__(self, study, config):
        mode, found, self.used, self.problem = config.get_property("mode"), None, [], None
        width, height = study.width, study.height
        if mode == "hand":
            drawn = [(a * width, b * height, c * width, d * height) for a, b, c, d in lines_of(config)]
            if drawn:
                found = (*from_lines(drawn, width, height, study.lens), study.lens)
        else:
            found = study.angles(mode)
            if found:
                self.used = [one.ends for one in found[4]]
        self.found = found is not None
        roll, pitch, yaw, self.lens = found[:4] if found else (0.0, 0.0, 0.0, study.lens)
        k = config.get_property("strength") / 100.0
        self.angles = limited(width, height, k * roll + config.get_property("turn"), k * pitch - config.get_property("vertical"),
                              k * yaw + config.get_property("horizontal"), self.lens)
        if max(map(abs, self.angles)) < 0.05:
            self.problem = (_("Draw a line over something that should be upright or level.") if mode == "hand" and not found else
                            _("It is already straight.") if found else
                            _("There are no clear lines to straighten this photo by itself. Choose another way, or draw the lines by hand."))

    def matrix(self, width, height, fill):
        return correction(width, height, *self.angles, self.lens, fill)


def transform(layer, matrix, fill):
    """Gives a layer its corrected shape. Without fill nothing is lost: it can be larger than the image."""
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
    Gimp.context_set_transform_direction(Gimp.TransformDirection.FORWARD)
    Gimp.context_set_transform_resize(Gimp.TransformResize.CLIP if fill else Gimp.TransformResize.ADJUST)
    result = layer.transform_matrix(*matrix)
    Gimp.context_pop()
    return result


ready = []                                   # what the window already found, so that it is not looked for again


def straighten(image, config):
    study = ready.pop() if ready else study_of(image)
    plan = Plan(study, config)
    if plan.problem:
        raise ValueError(plan.problem)
    fill = config.get_property("fill")
    below = image.get_layers()
    Gimp.Selection.none(image)               # what was selected is no longer in the same place
    layer = stamp_visible(image, _("Straighten"))
    layer = transform(layer, plan.matrix(image.get_width(), image.get_height(), fill), fill)
    for one in below:                        # they would show at the corners
        one.set_visible(False)
    image.set_selected_layers([layer])


def said(plan):
    """The angles, to read them."""
    roll, pitch, yaw = plan.angles
    parts = [(_("Turn"), roll), (_("Vertical"), -pitch), (_("Horizontal"), yaw)]
    return "    ".join("%s %.1f°" % (name, value + 0.0) for name, value in parts if abs(value) >= 0.05)


LEANING_TOOLS = {
    "straighten": ("Workflow", "Straighten...", straighten, "Levels horizons, and corrects buildings that lean"),
}
LEANING_ARGUMENTS = {
    "straighten": [("choice", "mode", "Correct", {"auto": "Automatic", "level": "Level", "vertical": "Upright buildings", "full": "Buildings from the front",
                                              "hand": "Lines by hand"}, "auto"),
                   ("scale", "strength", "Strength", 0, 100, 100), ("scale", "turn", "Turn", -20, 20, 0), ("scale", "vertical", "Vertical", -30, 30, 0),
                   ("scale", "horizontal", "Horizontal", -30, 30, 0), ("switch", "fill", "Fill the frame", True), ("memo", "lines", "Lines")],
}
