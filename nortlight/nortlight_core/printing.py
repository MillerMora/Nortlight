# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print colors: the four inks of an image as layers, and files in CMYK. GIMP works in RGB, so both are a last step."""
import glob
import os
import re
import struct
import tempfile

from gi.repository import Gegl, Gimp, Gio, GLib

from .engine import new_layer, visible_copy, without_selection
from .i18n import _

INKS = (("Cyan", (0, 174, 239)), ("Magenta", (236, 0, 140)), ("Yellow", (255, 242, 0)), ("Black", (35, 31, 32)))
FOLDERS = ("~/.local/share/icc", "~/.color/icc", "/usr/share/color/icc", "/usr/local/share/color/icc", "/app/share/color/icc",
           "/run/host/usr/share/color/icc", "/var/lib/color/icc",
           "~/Library/ColorSync/Profiles", "/Library/ColorSync/Profiles", "/System/Library/ColorSync/Profiles",
           os.path.join(os.environ.get("SystemRoot", "C:/Windows"), "System32", "spool", "drivers", "color"))
# Common profiles for coated paper, best first.
KNOWN = ("psocoated_v3", "fogra51", "isocoated_v2", "fogra39", "gracol", "swop", "cmyk")


def preferred():
    """The print profile in GIMP's preferences. Gimp.get_color_configuration() shows warnings to the user in GIMP 3.2."""
    try:
        with open(os.path.join(Gimp.directory(), "gimprc"), encoding="utf-8") as f:
            found = re.search(r'^[^#\n]*\(cmyk-profile "([^"]+)"\)', f.read(), re.M)
    except (OSError, UnicodeDecodeError):
        return []
    return [found[1].replace("${gimp_dir}", Gimp.directory())] if found else []


def print_profile(image, config):
    """The profile that the user chose, the one of the image, the one in GIMP's preferences, or one of the system."""
    file = config.get_property("profile")
    if file:
        try:
            profile = Gimp.ColorProfile.new_from_file(file)
        except GLib.Error:
            profile = None
        if not profile or not profile.is_cmyk():
            raise ValueError(_("This is not a print profile (CMYK)."))
        return profile
    profile = image.get_simulation_profile()
    if profile and profile.is_cmyk():
        return profile
    found = [path for folder in FOLDERS for path in glob.glob(os.path.expanduser(folder) + "/**/*.ic[cm]", recursive=True)]
    for word in ("",) + KNOWN:                # "" is for the one in the preferences
        for path in preferred() if not word else sorted(found):
            if word in os.path.basename(path).lower():
                try:
                    profile = Gimp.ColorProfile.new_from_file(Gio.File.new_for_path(path))
                except GLib.Error:
                    continue
                if profile and profile.is_cmyk():
                    return profile
    raise ValueError(_("Choose the print profile (.icc). Your print shop can tell you which one to use."))


def write_cmyk(image, profile, path, packed=True):
    """Save what is seen as a TIFF or JPEG file in CMYK. The image does not change."""
    copy, _layer = visible_copy(image)
    try:
        copy.set_simulation_profile(profile)
        copy.set_simulation_intent(Gimp.ColorRenderingIntent.RELATIVE_COLORIMETRIC)
        copy.set_simulation_bpc(True)
        if copy.get_precision() != Gimp.Precision.U8_NON_LINEAR and not packed:
            copy.convert_precision(Gimp.Precision.U8_NON_LINEAR)
        jpeg = path.lower().endswith(".jpg")
        save = Gimp.get_pdb().lookup_procedure("file-jpeg-export" if jpeg else "file-tiff-export")
        config = save.create_config()
        for name, value in (("run-mode", Gimp.RunMode.NONINTERACTIVE), ("image", copy), ("file", Gio.File.new_for_path(path)),
                            ("cmyk", True), ("include-color-profile", True)):
            config.set_property(name, value)
        if jpeg:
            config.set_property("quality", 0.95)
        else:
            config.set_property("compression", "lzw" if packed else "none")
        if save.run(config).index(0) != Gimp.PDBStatusType.SUCCESS:
            raise ValueError(_("could not export"))
    finally:
        copy.delete()


def read_tiff(path):
    """An uncompressed TIFF with four bytes per pixel, as (width, height, bytes)."""
    with open(path, "rb") as f:
        data = f.read()
    order = "<" if data[:2] == b"II" else ">"
    start, = struct.unpack_from(order + "I", data, 4)
    count, = struct.unpack_from(order + "H", data, start)
    tags = {}
    for i in range(count):
        at = start + 2 + 12 * i
        tag, kind, number = struct.unpack_from(order + "HHI", data, at)
        letter = {3: "H", 4: "I"}.get(kind)
        if letter:
            size = struct.calcsize(letter) * number
            at = at + 8 if size <= 4 else struct.unpack_from(order + "I", data, at + 8)[0]
            tags[tag] = struct.unpack_from("%s%d%s" % (order, number, letter), data, at)
    if tags[259][0] != 1 or tags[277][0] < 4 or tags[258][0] != 8 or tags.get(284, (1,))[0] != 1:
        raise ValueError("unexpected TIFF")
    pixels = b"".join(data[a:a + n] for a, n in zip(tags[273], tags[279]))
    return tags[256][0], tags[257][0], tags[277][0], pixels


def separate(image, profile):
    """How much of each ink there is: (width, height, [cyan, magenta, yellow, black]), one byte per pixel each."""
    handle, path = tempfile.mkstemp(".tif", "nortlight-")
    os.close(handle)
    try:
        write_cmyk(image, profile, path, False)
        width, height, step, pixels = read_tiff(path)
    finally:
        os.remove(path)
    return width, height, [pixels[i::step] for i in range(4)]


def heaviest(inks):
    """The highest total of ink, in percent, leaving out single odd pixels."""
    every = max(1, len(inks[0]) // 200000)
    totals = sorted(map(sum, zip(*(ink[::every] for ink in inks))))
    return round(totals[int(len(totals) * 0.999)] / 2.55)


def show_inks(image, config):
    """One layer per ink over white paper: hide some of them to see how they add up."""
    profile, plain = print_profile(image, config), config.get_property("look") == "gray"
    width, height, inks = separate(image, profile)
    area = Gegl.Rectangle.new(0, 0, width, height)
    group = Gimp.GroupLayer.new(image, _("Inks (at most %d %%)") % heaviest(inks))
    image.insert_layer(group, None, 0)
    with without_selection(image):
        paper = new_layer(image, _("Paper"), group)
        paper.fill(Gimp.FillType.WHITE)
        for (name, shade), ink in zip(INKS, inks):
            layer = Gimp.Layer.new(image, _(name), width, height, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.MULTIPLY)
            layer.set_composite_space(Gimp.LayerColorSpace.RGB_NON_LINEAR)
            layer.set_blend_space(Gimp.LayerColorSpace.RGB_NON_LINEAR)
            data = bytearray(3 * width * height)
            for c in range(3):
                full = 0 if plain else shade[c]
                data[c::3] = ink.translate(bytes(round(255 - (255 - full) * i / 255) for i in range(256)))
            buffer = layer.get_buffer()
            buffer.set(area, "R'G'B' u8", bytes(data))
            buffer.flush()
            layer.update(0, 0, width, height)
            image.insert_layer(layer, group, 0)
    image.set_selected_layers([group])


def save_for_print(image, config):
    folder = config.get_property("folder")
    folder = folder.get_path() if folder else None
    if not folder or not os.path.isdir(folder):
        raise ValueError(_("Choose a folder"))
    profile = print_profile(image, config)
    source, extension = image.get_file() or image.get_imported_file(), config.get_property("format")
    base = os.path.splitext(source.get_basename())[0] if source else _("image")
    path, number = os.path.join(folder, "%s CMYK.%s" % (base, extension)), 2
    while os.path.exists(path):              # never overwrite
        path, number = os.path.join(folder, "%s CMYK %d.%s" % (base, number, extension)), number + 1
    write_cmyk(image, profile, path)
    Gimp.message(_("Saved: %s") % path + "\n" + _("Print profile: %s") % profile.get_label())


PRINT_TOOLS = {
    "inks":       ("Workflow", "Separate inks (CMYK)...", show_inks, "One layer for each print ink, with a print profile"),
    "print-file": ("Workflow", "Save for print (CMYK)...", save_for_print, "A TIFF or JPEG file in CMYK for a print shop"),
}
PRINT_ARGUMENTS = {
    "inks": [("file", "profile", "Print profile (.icc)"), ("choice", "look", "Show each ink", {"color": "In its color", "gray": "In gray"}, "color")],
    "print-file": [("folder", "folder", "Folder"), ("choice", "format", "Format", {"tif": "TIFF", "jpg": "JPG"}, "tif"),
                   ("file", "profile", "Print profile (.icc)")],
}
