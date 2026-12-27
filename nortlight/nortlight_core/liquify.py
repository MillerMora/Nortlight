# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Liquify face: the size of the eyes, the smile, the jaw... with sliders. How each one moves the face is in shaping.py."""
import json
import math
from array import array

from gi.repository import Gegl, Gimp

from . import faces
from .cutout import need
from .engine import shrink, visible_copy
from .i18n import _
from .masks import STEP
from .people import ask, picture_of
from .shaping import CELLS, CONTROLS, Form


class Faces:
    """The faces of a photo, the largest first."""
    ready = None                             # the ones of the open dialog, so that applying gives what was shown

    def __init__(self, image):
        need("face")
        copy = visible_copy(image)[0]
        try:
            self.long = max(image.get_width(), image.get_height())
            shrink(copy, 1000.0)
            self.forms = [Form(face) for face in ask(faces.find, picture_of(copy))]
        finally:
            copy.delete()


def read_values(config):
    """What each face has: {number of the face: {control: from -1 to 1}}. The sliders are of one face, and the memo keeps the others."""
    try:
        memo = json.loads(config.get_property("faces") or "{}")
        now, others = int(memo.get("face", 0)), {int(n): {k: float(v) for k, v in one.items() if k in CONTROLS} for n, one in memo.get("others", {}).items()}
    except (ValueError, TypeError, AttributeError):
        now, others = 0, {}
    others[now] = {name: config.get_property(name) / 100.0 for name in CONTROLS}
    return {n: {k: max(-1.0, min(1.0, v)) for k, v in one.items() if abs(v) > 1e-4} for n, one in others.items()}


def bend(bench, layer, form, values, k, left, top, quick=False):
    """Moves a face in a layer as large as its image, which is a piece of the photo. k: pixels in one length of the photo.
    left, top: where the piece starts, in pixels of that size. The piece cannot be larger than the grid of the face.
    quick: a little less smooth, while a slider moves."""
    width, height, maps = bench.get_width(), bench.get_height(), []
    guide = Gimp.Image.new_with_precision(width, height, Gimp.ImageBaseType.GRAY, Gimp.Precision.FLOAT_NON_LINEAR)
    try:
        guide.undo_disable()
        # Only the part of the grid under the piece, and a little more: the rest would be enlarged for nothing.
        wide, spans = form.cell * k, []
        for corner, start, size in ((form.box[0], left, width), (form.box[1], top, height)):
            first = (start - corner * k) / wide
            spans.append((max(0, math.floor(first) - 3), min(CELLS + 1, math.ceil(first + size / wide) + 4)))
        (x0, x1), (y0, y1) = spans
        for shifts in form.field(values):
            one = Gimp.Layer.new(guide, "map", x1 - x0, y1 - y0, Gimp.ImageType.GRAY_IMAGE, 100, Gimp.LayerMode.NORMAL)
            guide.insert_layer(one, None, 0)
            buffer = one.get_buffer()
            points = array("f", [0.5 + v * k / (2 * STEP) for row in range(y0, y1) for v in shifts[row * (CELLS + 1) + x0:row * (CELLS + 1) + x1]])
            buffer.set(Gegl.Rectangle.new(0, 0, x1 - x0, y1 - y0), "Y' float", points.tobytes())
            buffer.flush()
            one.update(0, 0, x1 - x0, y1 - y0)
            Gimp.context_push()
            Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR if quick else Gimp.InterpolationType.CUBIC)
            one.scale(max(1, round((x1 - x0) * wide)), max(1, round((y1 - y0) * wide)), False)
            Gimp.context_pop()
            one.resize(width, height, round((form.box[0] + x0 * form.cell) * k - wide / 2) - left, round((form.box[1] + y0 * form.cell) * k - wide / 2) - top)
            one.set_offsets(0, 0)
            maps.append(one)
        move = Gimp.DrawableFilter.new(layer, "gegl:displace", "Move")
        options = move.get_config()
        for name, value in (("amount-x", STEP), ("amount-y", STEP), ("abyss-policy", "clamp"), ("sampler-type", "linear" if quick else "cubic")):
            options.set_property(name, value)
        move.set_aux_input("aux", maps[0])
        move.set_aux_input("aux2", maps[1])
        move.update()
        layer.merge_filter(move)
    finally:
        guide.delete()


def around(form, width, height):
    """The piece of the photo where a face can move: (left, top, right, bottom), in pixels."""
    k = max(width, height)
    left, top, size = form.box[0] * k, form.box[1] * k, CELLS * form.cell * k
    return max(0, math.ceil(left) + 1), max(0, math.ceil(top) + 1), min(width, math.floor(left + size) - 1), min(height, math.floor(top + size) - 1)


def liquify_face(image, config):
    study = Faces.ready or Faces(image)
    if not study.forms:
        raise ValueError(_("No face was found in this photo."))
    values = {n: one for n, one in read_values(config).items() if one and n < len(study.forms)}
    if not values:
        raise ValueError(_("Move some of the sliders."))
    width, height = image.get_width(), image.get_height()
    copy = visible_copy(image, flat=False)[0]
    areas = []
    try:
        copy.undo_disable()
        for n, one in values.items():
            left, top, right, bottom = area = around(study.forms[n], width, height)
            areas.append(area)
            piece = copy.duplicate()
            try:
                piece.undo_disable()
                piece.crop(right - left, bottom - top, left, top)
                part = piece.get_layers()[0]
                bend(piece, part, study.forms[n], one, max(width, height), left, top)
                done = Gimp.Layer.new_from_drawable(part, copy)
            finally:
                piece.delete()
            copy.insert_layer(done, None, 0)
            done.set_offsets(left, top)
            done.set_mode(Gimp.LayerMode.REPLACE)    # also where it is transparent
            copy.merge_down(done, Gimp.MergeType.CLIP_TO_BOTTOM_LAYER)
        left, top, right, bottom = (pick(area[i] for area in areas) for i, pick in enumerate((min, min, max, max)))
        copy.crop(right - left, bottom - top, left, top)
        result = Gimp.Layer.new_from_drawable(copy.get_layers()[0], image)
    finally:
        copy.delete()
        Faces.ready = None
    image.insert_layer(result, None, 0)
    result.set_offsets(left, top)
    result.set_name(_("Liquify face"))
    image.set_selected_layers([result])


LIQUIFY_TOOLS = {
    "liquify-face": ("Retouch", "Liquify face...", liquify_face, "Changes the eyes, the nose, the mouth and the shape of a face with sliders"),
}
LIQUIFY_ARGUMENTS = {
    "liquify-face": [
        ("scale", "eye-size", "Size of the eyes", -100, 100, 0),
        ("scale", "eye-height", "Height of the eyes", -100, 100, 0),
        ("scale", "eye-width", "Width of the eyes", -100, 100, 0),
        ("scale", "eye-tilt", "Tilt of the eyes", -100, 100, 0),
        ("scale", "eye-distance", "Distance between the eyes", -100, 100, 0),
        ("scale", "nose-width", "Width of the nose", -100, 100, 0),
        ("scale", "nose-height", "Raise the nose", -100, 100, 0),
        ("scale", "smile", "Smile", -100, 100, 0),
        ("scale", "mouth-width", "Width of the mouth", -100, 100, 0),
        ("scale", "upper-lip", "Upper lip", -100, 100, 0),
        ("scale", "lower-lip", "Lower lip", -100, 100, 0),
        ("scale", "face-width", "Width of the face", -100, 100, 0),
        ("scale", "jaw", "Jaw", -100, 100, 0),
        ("scale", "chin", "Length of the chin", -100, 100, 0),
        ("scale", "forehead", "Forehead", -100, 100, 0),
        ("memo", "faces", "Other faces"),
    ],
}
