# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Everyday helpers: guides, contact sheets, exports, frames and painting back the original."""
import math
import os

from gi.repository import Gimp, Gio

from .batch import EXTENSIONS
from .engine import color, new_layer, save_image, shrink, visible_copy
from .i18n import _
from .layers import clipping_mask

NONINTERACTIVE = Gimp.RunMode.NONINTERACTIVE


def guide_layout(image, config):
    if config.get_property("clear"):
        guide = image.find_next_guide(0)
        while guide:
            following = image.find_next_guide(guide)
            image.delete_guide(guide)
            guide = following
    margin, gutter = config.get_property("margin"), config.get_property("gutter")
    for count, length, add in ((int(config.get_property("columns")), image.get_width(), image.add_vguide),
                               (int(config.get_property("rows")), image.get_height(), image.add_hguide)):
        if count < 1:
            continue
        cell = (length - 2 * margin - (count - 1) * gutter) / count
        if cell <= 0:
            raise ValueError(_("The margins and gutters do not fit in the image."))
        places = set()
        for i in range(count):
            start = margin + i * (cell + gutter)
            places |= {round(start), round(start + cell)}
        for place in sorted(places):
            add(min(length, max(0, place)))


def contact_sheet(image, config):
    folder = config.get_property("folder")
    folder = folder.get_path() if folder else None
    if not folder or not os.path.isdir(folder):
        raise ValueError(_("Choose a folder"))
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith(EXTENSIONS))
    if not names:
        raise ValueError(_("There are no photos in that folder"))
    columns, cell = int(config.get_property("columns")), int(config.get_property("cell"))
    gap, captions = max(4, cell // 12), config.get_property("captions")
    text_height = max(12, cell // 12) if captions else 0
    rows = math.ceil(len(names) / columns)
    sheet = Gimp.Image.new(gap + columns * (cell + gap), gap + rows * (cell + text_height * 2 + gap),
                           Gimp.ImageBaseType.RGB)
    sheet.undo_disable()
    paper = new_layer(sheet, _("Background"))
    paper.fill(Gimp.FillType.WHITE)
    font, skipped = Gimp.context_get_font(), 0
    for i, name in enumerate(names):
        Gimp.progress_update(i / len(names))
        x, y = gap + i % columns * (cell + gap), gap + i // columns * (cell + text_height * 2 + gap)
        photo = Gimp.file_load(NONINTERACTIVE, Gio.File.new_for_path(os.path.join(folder, name)))
        if photo is None:
            skipped += 1
            continue
        if photo.get_base_type() != Gimp.ImageBaseType.RGB:
            photo.convert_rgb()
        if max(photo.get_width(), photo.get_height()) > cell:
            shrink(photo, cell)
        else:
            k = cell / max(photo.get_width(), photo.get_height())
            photo.scale(max(1, round(photo.get_width() * k)), max(1, round(photo.get_height() * k)))
        layer = Gimp.Layer.new_from_drawable(photo.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE), sheet)
        photo.delete()
        sheet.insert_layer(layer, None, 0)
        layer.set_name(name)
        layer.set_offsets(x + (cell - layer.get_width()) // 2, y + (cell - layer.get_height()) // 2)
        if captions:
            text = Gimp.TextLayer.new(sheet, name, font, text_height, Gimp.Unit.pixel())
            sheet.insert_layer(text, None, 0)
            text.set_color(color("#333333"))
            if text.get_width() > cell:
                text.set_font_size(text_height * cell / text.get_width(), Gimp.Unit.pixel())
            text.set_offsets(x + (cell - text.get_width()) // 2, y + cell + text_height // 3)
    sheet.undo_enable()
    if Gimp.default_display() or config.get_property("show"):
        Gimp.Display.new(sheet)
    if skipped:
        Gimp.message(_("Photos that could not be opened: %d") % skipped)
    return sheet


def export_sizes(image, config):
    folder = config.get_property("folder")
    folder = folder.get_path() if folder else None
    if not folder or not os.path.isdir(folder):
        raise ValueError(_("Choose a folder"))
    extension = config.get_property("format")
    sizes = [k for name, k in (("half", 0.5), ("one", 1), ("two", 2), ("three", 3)) if config.get_property(name)]
    source = image.get_file()
    base = os.path.splitext(os.path.basename(source.get_path()))[0] if source and source.get_path() else _("image")
    whole, _layer = visible_copy(image, False, extension == "jpg")        # the layers are joined once, not for each size
    try:
        if image.get_metadata():
            whole.set_metadata(image.get_metadata())
        for k in sizes:
            copy = whole.duplicate()
            try:
                copy.undo_disable()
                if k != 1:
                    Gimp.context_push()
                    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
                    copy.scale(max(1, round(copy.get_width() * k)), max(1, round(copy.get_height() * k)))
                    Gimp.context_pop()
                name = "%s%s.%s" % (base, "" if k == 1 else "@%gx" % k, extension)
                target = os.path.join(folder, name)
                n = 1
                while os.path.exists(target):    # never overwrite, above all not the photo itself
                    n += 1
                    label = _("copy") if n == 2 else "%s %d" % (_("copy"), n - 1)
                    target = os.path.join(folder, "%s (%s).%s" % (os.path.splitext(name)[0], label, extension))
                if not save_image(copy, target):
                    raise ValueError(_("could not export"))
            finally:
                copy.delete()
    finally:
        whole.delete()


def photo_frame(image, config):
    """A photo inside the selected shape. It can be moved and scaled without leaving its frame."""
    file = config.get_property("photo")
    if file is None:
        raise ValueError(_("Choose a photo."))
    if Gimp.Selection.is_empty(image):
        raise ValueError(_("Select the area of the frame first."))
    x0, y0, x1, y1 = Gimp.Selection.bounds(image)[2:]
    frame = new_layer(image, _("Frame"))
    Gimp.context_push()
    Gimp.context_set_foreground(color("#cccccc"))
    frame.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    Gimp.Selection.none(image)
    photo = Gimp.file_load_layer(NONINTERACTIVE, image, file)
    if photo is None:
        raise ValueError(_("Could not open that image."))
    image.insert_layer(photo, None, 0)
    k = max((x1 - x0) / photo.get_width(), (y1 - y0) / photo.get_height())
    photo.scale(max(1, math.ceil(photo.get_width() * k)), max(1, math.ceil(photo.get_height() * k)), False)
    photo.set_offsets(round((x0 + x1 - photo.get_width()) / 2), round((y0 + y1 - photo.get_height()) / 2))
    image.set_selected_layers([photo])
    clipping_mask(image, config)


def original_brush(image, config):
    """The saved file as a layer with a black mask: paint white to bring the original back."""
    file = image.get_file()
    if file is None:
        raise ValueError(_("This image has not been opened from a file."))
    original = Gimp.file_load(NONINTERACTIVE, file)
    if original is None:
        raise ValueError(_("Could not open that image."))
    try:
        if original.get_base_type() != Gimp.ImageBaseType.RGB:
            original.convert_rgb()
        layer = Gimp.Layer.new_from_drawable(original.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE), image)
    finally:
        original.delete()
    image.insert_layer(layer, None, 0)
    layer.set_name(_("Original (paint white on the mask)"))
    layer.add_mask(layer.create_mask(Gimp.AddMaskType.BLACK))
    image.set_selected_layers([layer])


def compare(image, config):
    """Only a window: see ui.CompareWindow."""


WORKFLOW_TOOLS = {
    "compare":        ("Workflow", "Compare with the original...", compare, "Drag a line between before and after"),
    "guides":         ("Workflow", "Guide layout...", guide_layout, "Columns, rows, margins and gutters"),
    "contact-sheet":  ("Workflow", "Contact sheet...", contact_sheet, "Thumbnails of a folder on one page"),
    "export-sizes":   ("Workflow", "Export at several sizes...", export_sizes, "Half, normal, double and triple size at once"),
    "frame":          ("Layers", "Photo in a frame...", photo_frame, "Place a photo inside the selected area"),
    "original-brush": ("Retouch", "Paint back the original", original_brush, "Like a history brush, from the file on disk"),
}
WORKFLOW_ARGUMENTS = {
    "guides": [("scale", "columns", "Columns", 0, 24, 3), ("scale", "rows", "Rows", 0, 24, 3),
               ("scale", "margin", "Margin (px)", 0, 1000, 0), ("scale", "gutter", "Gutter (px)", 0, 500, 0),
               ("switch", "clear", "Remove the current guides", True)],
    "contact-sheet": [("folder", "folder", "Folder with photos"), ("scale", "columns", "Columns", 1, 12, 4),
                      ("scale", "cell", "Thumbnail size (px)", 80, 1200, 400), ("switch", "captions", "File names", True),
                      ("switch", "show", "Open the sheet", True)],
    "export-sizes": [("folder", "folder", "Folder"), ("choice", "format", "Format", {"png": "PNG", "jpg": "JPG", "webp": "WebP"}, "png"),
                     ("switch", "half", "Half (0.5x)", False), ("switch", "one", "Normal (1x)", True),
                     ("switch", "two", "Double (2x)", True), ("switch", "three", "Triple (3x)", False)],
    "frame": [("file", "photo", "Photo")],
}
