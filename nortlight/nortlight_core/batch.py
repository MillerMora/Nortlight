# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply a look to every photo of a folder. Originals are never touched."""
import os

from gi.repository import Gimp, Gio

from .engine import all_looks, apply_look, color
from .i18n import _

EXTENSIONS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
NONINTERACTIVE = Gimp.RunMode.NONINTERACTIVE


def process_folder(folder, look, intensity=100, long_side=0, progress=None):
    """Export JPGs to a subfolder. Returns (exported, failures, destination)."""
    looks = all_looks()
    if look not in looks:
        raise ValueError(_("There is no look called \"%s\"") % look)
    recipe = looks[look][1]
    safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in look)
    destination = os.path.join(folder, "Nortlight - " + safe)
    photos = sorted(f for f in os.listdir(folder) if f.lower().endswith(EXTENSIONS))
    if photos:
        os.makedirs(destination, exist_ok=True)
    exported, failures, used = 0, [], set()
    for i, name in enumerate(photos):
        if progress:
            progress(i, len(photos), name)
        image = None
        try:
            image = Gimp.file_load(NONINTERACTIVE, Gio.File.new_for_path(os.path.join(folder, name)))
            if image is None:
                raise RuntimeError(_("not a valid image, or damaged"))
            image.undo_disable()
            if image.get_base_type() != Gimp.ImageBaseType.RGB:
                image.convert_rgb()
            k = long_side / max(image.get_width(), image.get_height()) if long_side else 1
            if k < 1:
                image.scale(max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k)))
            apply_look(image, recipe, look, intensity, Gimp.AddMaskType.WHITE)
            Gimp.context_push()
            Gimp.context_set_background(color("white"))
            image.flatten()
            Gimp.context_pop()
            base, ext = os.path.splitext(name)
            if base.lower() in used:             # photo.png and photo.jpg must not overwrite each other
                base += "_" + ext[1:].lower()
            used.add(base.lower())
            target = Gio.File.new_for_path(os.path.join(destination, base + ".jpg"))
            if not Gimp.file_save(NONINTERACTIVE, image, target, None):
                raise RuntimeError(_("could not export"))
            exported += 1
        except Exception as e:
            failures.append("%s: %s" % (name, e))
        finally:
            if image:
                image.delete()
    return exported, failures, destination
