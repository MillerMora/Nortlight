# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Select the parts of a person: hair, skin, clothes, and what is small in a face. What finds them is in faces.py."""
import json

from gi.repository import Gimp

from . import faces, networks
from .cutout import Subject, explain, files_folder, need, read_marks, select_subject
from .focus import ALL, resample
from .i18n import _
from .regions import painted
from .selections import photo_bytes

LARGE = {"face-skin": "face", "body-skin": "body", "hair": "hair", "clothes": "clothes", "things": "things"}
SMALL = "eyes", "iris", "brows", "lips", "teeth"


def picture_of(image):
    """A photo, at most about 1000 pixels long, as faces.py looks at it."""
    sizes, copy = [(bytes(photo_bytes(image.get_layers()[0])), image.get_width(), image.get_height())], image.duplicate()
    try:
        copy.undo_disable()
        long = max(copy.get_width(), copy.get_height())
        for side in (512, 256, 128):
            k = side / long
            Gimp.context_push()
            Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
            copy.scale(max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k)))
            Gimp.context_pop()
            sizes.append((bytes(photo_bytes(copy.get_layers()[0])), copy.get_width(), copy.get_height()))
    finally:
        copy.delete()
    return faces.Picture(sizes)


def ask(work, *values):
    """Uses the networks, and says what went wrong as the windows do."""
    try:
        return work(files_folder(), *values)
    except networks.Problem as e:
        raise ValueError(explain(e)) from None


class People(Subject):
    """The parts of the people of a photo."""
    NOTHING = "None of these parts was found. Paint over them."
    ready = None                             # the one of the open dialog, so that applying gives what was shown

    def first(self, image):
        need(("parts", "face"))
        self.picture = picture_of(image)
        self.faces = ask(faces.find, self.picture)
        self.parts = dict(zip(faces.KINDS, ask(faces.parts, self.picture, self.faces, *self.grid)))
        self.shapes, self.base, self.taken = {}, None, (None, None)
        return [0.0] * (self.grid[0] * self.grid[1])

    @staticmethod
    def wanted(config):
        return [name for name in (*LARGE, *SMALL) if config.get_property(name)]

    def options(self, config):
        return json.dumps([config.get_property(self.MEMO) or "", self.wanted(config)])

    def corrected(self, config):
        """What is large, with the strokes. The small parts are drawn over it, each time at the size that is needed."""
        memo, chosen = json.loads(self.options(config))
        chosen = [name for name in chosen if name in LARGE]
        if self.base != chosen:
            self.base, self.steps = chosen, {}
            self.found = [min(1.0, sum(v)) for v in zip(*(self.parts[LARGE[name]] for name in chosen))] if chosen else [0.0] * len(self.parts["hair"])
        key = json.dumps([memo, chosen])
        if self.values[0] != key:
            self.values = key, self.after(read_marks(memo))
        return self.values[1]

    def outlines(self, name):
        if name not in self.shapes:
            self.shapes[name] = [one for face in self.faces for one in faces.shapes(self.picture, face, name)]
        return self.shapes[name]

    def draw(self, config, mask, columns, rows, part):
        """The small parts, over a mask of what is large. In the skin of the face there are no eyes, brows or lips."""
        chosen, size = self.wanted(config), (self.picture.width, self.picture.height)
        if "face-skin" in chosen:
            for name in ("eyes", "brows", "lips", "teeth"):
                if name not in chosen:
                    for one in self.outlines(name):
                        one.lay(mask, columns, rows, part, size, -1)
        small = [name for name in SMALL if name in chosen and not (name == "iris" and "eyes" in chosen)]
        if small:
            layer = bytearray(columns * rows)
            for name in small:
                for one in self.outlines(name):
                    one.lay(layer, columns, rows, part, size)
            memo = config.get_property(self.MEMO) or ""
            if self.taken[0] != memo:        # what was painted to go, goes also here
                strokes = [{**one, "keep": True} for one in read_marks(memo) if "points" in one and not one["keep"]]
                self.taken = memo, painted(strokes, *self.grid) if strokes else None
            if self.taken[1]:
                away = resample(self.taken[1], *self.grid, columns, rows, part)
                layer = bytes(v * (255 - int(a)) // 255 for v, a in zip(layer, away))
            mask[:] = bytes(max(a, b) for a, b in zip(mask, layer))
        return mask

    def rough(self, config, columns, rows, part=ALL):
        """The same without its exact borders, at once."""
        found = resample(self.corrected(config), *self.grid, columns, rows, part)
        return bytes(self.draw(config, bytearray(int(255 * min(1.0, max(0.0, v))) for v in found), columns, rows, part))

    def alpha(self, config, pixels, columns, rows, part=ALL):
        return bytes(self.draw(config, bytearray(super().alpha(config, pixels, columns, rows, part)), columns, rows, part))


def skin_of(image):
    """The skin of the people in a small photo, without eyes, brows or lips: one byte per pixel. None without the networks, or without people."""
    if not networks.is_ready(files_folder(), ("parts", "face")):
        return None
    try:
        picture, size = picture_of(image), (image.get_width(), image.get_height())
        found = faces.find(files_folder(), picture)
        grid = [max(4, round(v * min(1.0, 420.0 / max(size)))) for v in size]
        parts = dict(zip(faces.KINDS, faces.parts(files_folder(), picture, found, *grid)))
    except networks.Problem:                 # it is only a help: the color of the skin is still there
        return None
    skin = [a + b for a, b in zip(parts["face"], parts["body"])]
    if sum(v > 0.5 for v in skin) < 0.002 * len(skin):       # also when a cheek takes the whole photo: there is no person to recognize
        return None
    mask = bytearray(int(255 * min(1.0, max(0.0, 1.6 * v - 0.3))) for v in resample(skin, *grid, *size))
    for face in found:
        for name in ("eyes", "brows", "lips", "teeth"):
            for one in faces.shapes(picture, face, name):
                one.lay(mask, *size, ALL, (picture.width, picture.height), -1)
    return bytes(mask)


def select_parts(image, config):
    if not People.wanted(config):
        raise ValueError(_("Choose at least one part."))
    select_subject(image, config, People)


PEOPLE_TOOLS = {
    "select-parts": ("Selection", "Select parts of a person...", select_parts, "Finds the hair, the skin, the clothes, the eyes, the lips or the teeth by itself"),
}
PEOPLE_ARGUMENTS = {
    "select-parts": [("switch", "face-skin", "Skin of the face", True), ("switch", "body-skin", "Skin of the body", False), ("switch", "hair", "Hair", False),
                     ("switch", "clothes", "Clothes", False), ("switch", "things", "Hats, glasses and other things", False),
                     ("switch", "eyes", "Eyes", False), ("switch", "iris", "Iris", False), ("switch", "brows", "Eyebrows", False), ("switch", "lips", "Lips", False),
                     ("switch", "teeth", "Teeth", False), ("scale", "feather", "Soft edges", 0, 100, 0),
                     ("switch", "add", "Add to the current selection", False), ("memo", "strokes", "Brush strokes")],
}
