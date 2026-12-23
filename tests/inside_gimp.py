# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Uses the installed plug-in inside a real GIMP, to see that it works on each system. Run it with in_gimp.py."""
import json
import os
import sys
import tempfile
import time

import gi
for library, version in (("Gdk", "3.0"), ("Gtk", "3.0"), ("GimpUi", "3.0"), ("GdkPixbuf", "2.0"), ("Gegl", "0.4")):
    gi.require_version(library, version)
from gi.repository import Gegl, Gimp, Gio  # noqa: E402

REPORT = os.environ["NORTLIGHT_REPORT"]
QUIET = Gimp.RunMode.NONINTERACTIVE
pdb = Gimp.get_pdb()
results, folder = [], tempfile.mkdtemp()


def note(name, ok, text=""):
    results.append([name, bool(ok), str(text)[:300]])
    with open(REPORT, "w", encoding="utf-8") as f:       # each time, in case GIMP closes in the middle
        json.dump(results, f)


def check(name, action):
    start = time.time()
    try:
        answer = action()
        note(name, True, "%s %.1f s" % (answer if answer is not None else "", time.time() - start))
    except Exception as e:
        note(name, False, repr(e))


def run(tool, image, **values):
    procedure = pdb.lookup_procedure("nortlight-" + tool)
    config = procedure.create_config()
    config.set_property("run-mode", QUIET)
    config.set_property("image", image)
    config.set_core_object_array("drawables", image.get_selected_layers())
    for name, value in values.items():
        config.set_property(name.replace("_", "-"), value)
    answer = procedure.run(config)
    if answer.index(0) != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError(pdb.get_last_error())


def photo():
    """A sky, some ground and a red ball."""
    image = Gimp.Image.new(600, 400, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "photo", 600, 400, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    for shade, area in (("#5b8fd0", (0, 0, 600, 260)), ("#6f7f3c", (0, 260, 600, 140)), ("#c03020", (220, 120, 160, 160))):
        (image.select_ellipse if area[2] == 160 else image.select_rectangle)(Gimp.ChannelOps.REPLACE, *area)
        Gimp.context_set_foreground(Gegl.Color.new(shade))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)
    image.set_selected_layers([layer])
    return image


def text(image, words="Office 1/2"):
    layer = Gimp.TextLayer.new(image, words, Gimp.context_get_font(), 60, Gimp.Unit.pixel())
    image.insert_layer(layer, None, 0)
    image.set_selected_layers([layer])
    return layer


def files(tool, **values):
    where = os.path.join(folder, tool)
    os.makedirs(where)
    image = photo()
    if tool == "artboard-export":
        run("artboard", image)
    run(tool, image, folder=Gio.File.new_for_path(where), **values)
    sizes = [os.path.getsize(os.path.join(where, name)) for name in os.listdir(where)]
    if not sizes or min(sizes) < 500:
        raise RuntimeError("files: %s" % sizes)
    return "%d files" % len(sizes)


def main():
    found = pdb.query_procedures("^nortlight-.*", "", "", "", "", "", "", "")
    note("GIMP %d.%d.%d, %s" % (Gimp.MAJOR_VERSION, Gimp.MINOR_VERSION, Gimp.MICRO_VERSION, sys.platform), True, sys.version.split()[0])
    note("procedures", len(found) > 90, len(found))
    if not found:
        return
    where = [os.path.join(Gimp.directory(), "plug-ins", "nortlight")]
    sys.path.insert(0, where[0])
    from nortlight_core import i18n, printing, tools
    from nortlight_core.engine import every_layer
    note("language", True, i18n.languages())

    def tool(name):
        image = photo()
        try:
            if tools.TOOLS[name][0] == "Text":
                text(image)
            if name in ("blend-if", "clip"):
                run("fill-color", image)
            if name in ("patch", "content-move", "refine-edge", "frame"):
                image.select_ellipse(Gimp.ChannelOps.REPLACE, 220, 120, 160, 160)
            if name == "edit-shape":
                run("shape", image)
            if name == "mask-options":
                layer = image.get_layers()[0]
                image.select_ellipse(Gimp.ChannelOps.REPLACE, 220, 120, 160, 160)
                layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
                Gimp.Selection.none(image)
            before = len(Gimp.get_images())
            run(name, image, **{"puppet-warp": {"pins": json.dumps([[[.2, .5], [.2, .5]], [[.8, .5], [.8, .3]]])},
                                "mask-options": {"feather": 10.0}, "artboard": {"size": "story"}}.get(name, {}))
            if len(Gimp.get_images()) != before:
                raise RuntimeError("an image was left open")
            return "%d layers" % len(list(every_layer(image.get_layers())))
        finally:
            image.delete()
    for name in ("light", "clarity", "dehaze", "photo-filter", "bw-color", "gradient-map", "selective", "auto-levels", "curves", "levels",
                 "duotone", "fill-color", "fill-gradient", "fill-pattern", "blend-if", "clip", "layer-style", "mask-options", "apply-image",
                 "warp-text", "fit-text", "placeholder", "opentype", "shape", "edit-shape", "color-range", "focus-area", "calculations",
                 "refine-edge", "patch", "content-move", "sponge", "smart-sharpen", "frequencies", "dodge-burn", "puppet-warp",
                 "background-blur", "halation", "light-leak", "guides", "artboard"):
        check(name, lambda: tool(name))
    check("looks", lambda: run("looks", photo()))
    check("export-sizes", lambda: files("export-sizes"))
    check("artboard-export png", lambda: files("artboard-export"))

    class Nothing:
        def get_property(self, _name):
            return None
    try:
        profile = printing.print_profile(photo(), Nothing())
        note("print profile", True, profile.get_label())
        check("inks", lambda: run("inks", photo()))
        check("print-file", lambda: files("print-file"))
    except ValueError as e:
        note("print profile", True, "none on this computer: %s" % e)

    if os.environ.get("NORTLIGHT_WINDOWS"):
        windows(tools)


def windows(tools):
    """Opens the windows, but without waiting for anybody."""
    from gi.repository import GimpUi, Gtk
    from nortlight_core import timeline_ui, ui
    GimpUi.init("nortlight")
    note("screen", True, ui.screen_size())

    def preview(name):
        image = photo()
        if tools.TOOLS[name][0] == "Text":
            text(image)
        config = pdb.lookup_procedure("nortlight-" + name).create_config()
        if name in tools.PREPARE:
            tools.PREPARE[name](image, config)
        shown = ui.PREVIEWS.get(name, ui.ToolPreview)(image, tools.TOOLS[name][2], config)
        shown.live.stop()
        shown.live.draw_final()
        said = shown.note.get_text() if hasattr(shown, "note") else ""
        shown.close()
        image.delete()
        return said
    for name in ("light", "warp-text", "opentype", "shape", "layer-style", "puppet-warp", "blend-if"):
        check("window " + name, lambda: preview(name))

    def timeline():
        image = photo()
        words = text(image, "hola")
        window = timeline_ui.Timeline(image)
        window.show_all()
        window.add_frame()
        words.set_text("hola mundo")
        window.add_frame()
        window.strip.select_path(Gtk.TreePath.new_from_indices([0]))
        window.add_between()
        while Gtk.events_pending() or window.painter:
            Gtk.main_iteration_do(False)
        count = len(window.frames)
        made = []
        for extension in ("gif", "webp"):
            path = os.path.join(folder, "film." + extension)
            stage = ui.small_copy(window.keeper, 300, False, whole=True)
            timeline_ui.export_animation(stage, stage.get_width() / 600, window.frames, 0, path)
            stage.delete()
            made.append(os.path.getsize(path))
        window.destroy()
        if count != 10 or min(made) < 1000:
            raise RuntimeError("%d frames, %s bytes" % (count, made))
        return "%d frames, %s bytes" % (count, made)
    check("timeline", timeline)


try:
    main()
    note("end", True)
except Exception as e:
    note("end", False, repr(e))
