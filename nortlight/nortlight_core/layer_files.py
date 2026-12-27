# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export layers: each one in its own file, as it is seen."""
import os
import re

from gi.repository import Gimp

from .artboards import free_path
from .engine import every_layer, picked_color, selected_in_order, visible_copy
from .i18n import _
from .library import chosen_folder, save_as, unused

SCALES = (("half", 0.5), ("one", 1), ("two", 2), ("three", 3))
# Windows does not admit them as names, whatever the extension is.
RESERVED = {"con", "prn", "aux", "nul", *(name + str(i) for name in ("com", "lpt") for i in range(1, 10))}


def file_name(text):
    """The name of the layer, without what some systems do not admit. "Logo.png" is only the logo."""
    text = re.sub(r"\.(png|jpe?g|webp|gif|tiff?|psd|xcf|svg)( copy| #\d+)?$", r"\2", text.strip(), flags=re.IGNORECASE)
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")[:100].strip(" .")
    return "_" + text if text.split(".")[0].lower() in RESERVED else text


def chosen(image, which):
    """The layers and groups to save, from top to bottom. A group is a single file."""
    if which == "selected":
        picked = selected_in_order(image)
        ids = {item.get_id() for item in picked}

        def inside(item):
            parent = item.get_parent()
            return parent is not None and (parent.get_id() in ids or inside(parent))
        return [item for item in picked if not inside(item)]
    return [item for item in image.get_layers() if which == "all" or item.get_visible()]


def propose_folder(image, config):
    """The first time, the folder of the image."""
    source = image.get_file() or image.get_imported_file()
    if config.get_property("folder") is None and source and source.get_parent():
        config.set_property("folder", source.get_parent())


def wanted_sizes(config):
    return [(name, k) for name, k in SCALES if config.get_property(name)]


def describe(image, config):
    """What is going to be done, for the window."""
    count = len(chosen(image, config.get_property("which"))) * len(wanted_sizes(config))
    return _("Files that will be saved: %d") % count + "\n" + _("A group is saved as a single picture. The names are those of the layers, and no file is overwritten.")


def export_layers(image, config):
    folder, extension, sizes = chosen_folder(config), config.get_property("format"), wanted_sizes(config)
    if not sizes:
        raise ValueError(_("Choose at least one size."))
    trim, order = config.get_property("trim"), [item.get_id() for item in chosen(image, config.get_property("which"))]
    if not order:
        raise ValueError(_("There are no layers to save."))
    copy = image.duplicate()
    used, saved, empty = set(), 0, []
    try:
        copy.undo_disable()
        Gimp.Selection.none(copy)
        if trim:                             # also what is out of the canvas
            copy.resize_to_layers()
        twins = {original.get_id(): twin for original, twin in zip(every_layer(image.get_layers()), every_layer(copy.get_layers()))}
        items = [twins[i] for i in order]
        kept = {twin.get_id() for item in items if item.is_group() for twin in every_layer(item.get_children())}
        for twin in twins.values():
            if twin.get_id() not in kept:
                twin.set_visible(False)
        for i, item in enumerate(items):
            Gimp.progress_update(i / len(items))
            path = [item]
            while path[-1].get_parent():
                path.append(path[-1].get_parent())
            for one in path:
                one.set_visible(True)
            if save_one(copy, item, folder, unused(file_name(item.get_name()) or _("Layer"), used), extension, sizes, trim):
                saved += 1
            else:
                empty.append(item.get_name())
            for one in path:
                one.set_visible(False)
    finally:
        copy.delete()
    if not saved:
        raise ValueError(_("There are no layers to save."))
    text = _("Layers saved: %d") % saved + "\n" + folder
    if empty:
        text += "\n" + _("These have nothing to see by themselves: %s") % ", ".join(empty[:8])
    Gimp.message(text)


def save_one(copy, item, folder, name, extension, sizes, trim):
    """What is seen now, at each size. Returns whether there was something."""
    page, layer = visible_copy(copy, flat=False)
    try:
        page.select_item(Gimp.ChannelOps.REPLACE, layer)
        _ok, some, left, top, right, bottom = Gimp.Selection.bounds(page)
        Gimp.Selection.none(page)
        if not some:
            return False
        if trim:
            page.crop(right - left, bottom - top, left, top)
        for size, k in sizes:
            one = page.duplicate()
            try:
                one.undo_disable()
                Gimp.context_push()
                if k != 1:
                    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
                    one.scale(max(1, round(one.get_width() * k)), max(1, round(one.get_height() * k)))
                Gimp.context_set_background(picked_color(None, "white"))
                save_as(one, free_path(folder, name if k == 1 else "%s@%gx" % (name, k), extension), extension)
                Gimp.context_pop()
            finally:
                one.delete()
        return True
    finally:
        page.delete()


LAYER_FILE_TOOLS = {
    "export-layers": ("Workflow", "Export layers...", export_layers, "Saves each layer in its own file, with its name"),
}
LAYER_FILE_ARGUMENTS = {
    "export-layers": [("folder", "folder", "Folder"), ("choice", "which", "Layers", {"selected": "The selected ones", "visible": "The visible ones", "all": "All of them"}, "visible"),
                      ("choice", "format", "Format", {"png": "PNG", "jpg": "JPG", "webp": "WebP"}, "png"), ("switch", "trim", "Crop to what each layer has", True),
                      ("switch", "half", "Half (0.5x)", False), ("switch", "one", "Normal (1x)", True), ("switch", "two", "Double (2x)", False),
                      ("switch", "three", "Triple (3x)", False)],
}
