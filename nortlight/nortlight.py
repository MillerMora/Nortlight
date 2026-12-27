#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Nortlight for GIMP 3.2+: registers the menus and runs the tools in the nortlight_core package."""
import gc
import os
import sys

import gi

# Pin every library before the first import. Systems often have GTK 3 and GTK 4 side by side,
# and an unpinned import takes the newest, which GIMP 3 cannot use.
LIBRARIES = {"GLib": "2.0", "GObject": "2.0", "Gio": "2.0", "Gdk": "3.0", "GdkPixbuf": "2.0", "Gtk": "3.0",
             "Pango": "1.0", "Gegl": "0.4", "Gimp": "3.0", "GimpUi": "3.0"}
for library, version in LIBRARIES.items():
    gi.require_version(library, version)
from gi.repository import Gimp, GLib, GObject  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nortlight_core import autosave  # noqa: E402
from nortlight_core.batch import process_folder  # noqa: E402
from nortlight_core.cutout import look_on  # noqa: E402
from nortlight_core.engine import all_looks, color  # noqa: E402
from nortlight_core.i18n import _  # noqa: E402
from nortlight_core.library import properties, record  # noqa: E402
from nortlight_core.looks import ZONES  # noqa: E402
from nortlight_core.tools import ARGUMENTS, NOT_RECORDED, PREPARE, TOOLS  # noqa: E402

PREFIX = "nortlight-"
SERVICE = PREFIX + "autosave-service"        # GIMP starts it by itself, because it is persistent and has no options
FLAGS = GObject.ParamFlags.READWRITE
INTERACTIVE = Gimp.RunMode.INTERACTIVE
STATUS = Gimp.PDBStatusType


def menu(submenu=None):
    path = "<Image>/_Nortlight"
    return path + "/" + _(submenu) if submenu else path



# Tools, or choices of a tool, that never change the image they are opened on: they save a file or a setting.
SAVE_ONLY = {"export-sizes", "export-layers", "print-file", "artboard-export"}
SAVE_ONLY_CHOICES = {"actions": {"record", "stop", "capture", "delete"}, "snapshots": {"save", "open", "delete"},
                     "text-style": {"save", "delete"}}


def touches_image(key, config):
    if key in SAVE_ONLY:
        return False
    if key in SAVE_ONLY_CHOICES and config.find_property("do"):
        return config.get_property("do") not in SAVE_ONLY_CHOICES[key]
    return True


class Nortlight(Gimp.PlugIn):
    def do_set_i18n(self, name):
        return False                    # translations live in nortlight_core/i18n.py

    def do_query_procedures(self):
        return [PREFIX + "looks", PREFIX + "folder", PREFIX + "autosave", PREFIX + "files", SERVICE] + [PREFIX + key for key in TOOLS]

    def do_create_procedure(self, name):
        key = name[len(PREFIX):]
        if name == SERVICE:
            proc = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PERSISTENT, self.run_service, None)
            proc.set_documentation("Saves copies of the open images, if the user turned it on", "", name)
        elif key == "autosave":
            proc = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_autosave, None)
            proc.set_menu_label(_("_Auto-save and recover..."))
            proc.add_menu_path(menu())
            proc.set_documentation(_("Keep copies of your work, in case GIMP closes unexpectedly"), "", name)
            proc.add_enum_argument("run-mode", "Run mode", "", Gimp.RunMode, INTERACTIVE, FLAGS)
        elif key == "files":
            proc = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_files, None)
            proc.set_menu_label(_("Downloaded files..."))
            proc.add_menu_path(menu())
            proc.set_documentation(_("See how much space the downloaded files take, and delete them"), "", name)
            proc.add_enum_argument("run-mode", "Run mode", "", Gimp.RunMode, INTERACTIVE, FLAGS)
        elif key == "folder":
            proc = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_folder, None)
            proc.set_menu_label(_("Apply look to a _folder..."))
            proc.add_menu_path(menu())
            proc.set_documentation(_("Apply a look to every photo of a folder"), "", name)
            proc.add_enum_argument("run-mode", "Run mode", "", Gimp.RunMode, INTERACTIVE, FLAGS)
            proc.add_string_argument("folder", _("Folder"), "", "", FLAGS)
            self.add_look_arguments(proc)
            proc.add_int_argument("long-side", _("Long side in px (0 = original size)"), "", 0, 20000, 0, FLAGS)
        else:
            proc = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_image, key)
            proc.set_image_types("RGB*, GRAY*")        # GRAY: with the mask of a layer active, GIMP looks at the mask
            mask = Gimp.ProcedureSensitivityMask
            proc.set_sensitivity_mask(mask.DRAWABLE | mask.DRAWABLES | mask.NO_DRAWABLES)
            if key == "looks":
                proc.set_menu_label(_("_Looks lab..."))
                proc.add_menu_path(menu())
                proc.set_documentation(_("Social, cinema and film looks with a live preview"), "", name)
                self.add_look_arguments(proc)
                choice = Gimp.Choice.new()
                for i, (zone, text) in enumerate(ZONES.items()):
                    choice.add(zone, i, _(text), "")
                proc.add_choice_argument("apply-to", _("Apply to"), "", choice, "selection", FLAGS)
            else:
                submenu, label, _function, description = TOOLS[key]
                proc.set_menu_label(_(label))
                proc.add_menu_path(menu(submenu))
                proc.set_documentation(_(description), "", name)
                self.add_tool_arguments(proc, key)
        proc.set_attribution("Surnight", "Surnight", "2026")
        return proc

    @staticmethod
    def add_look_arguments(proc):
        proc.add_string_argument("look", _("Look"), "", "Teal and Orange", FLAGS)
        proc.add_double_argument("intensity", _("Intensity"), "", 0, 100, 100, FLAGS)

    @staticmethod
    def add_tool_arguments(proc, key):
        for kind, name, label, *rest in ARGUMENTS.get(key, ()):
            text = _(label)
            if kind in ("scale", "hidden"):
                proc.add_double_argument(name, text, "", *rest, FLAGS)
            elif kind == "switch":
                proc.add_boolean_argument(name, text, "", *rest, FLAGS)
            elif kind == "color":
                proc.add_color_argument(name, text, "", False, color(rest[0]), FLAGS)
            elif kind == "gradient":
                proc.add_gradient_argument(name, text, "", True, None, True, FLAGS)
            elif kind == "pattern":
                proc.add_pattern_argument(name, text, "", True, None, True, FLAGS)
            elif kind == "file":
                proc.add_file_argument(name, text, "", Gimp.FileChooserAction.OPEN, False, None, FLAGS)
            elif kind == "folder":
                proc.add_file_argument(name, text, "", Gimp.FileChooserAction.SELECT_FOLDER, False, None, FLAGS)
            elif kind in {"text", "pick", "memo"}:
                proc.add_string_argument(name, text, "", "", FLAGS)
            elif kind == "choice":
                choice = Gimp.Choice.new()
                for i, (nick, option) in enumerate(rest[0].items()):
                    choice.add(nick, i, _(option), "")
                proc.add_choice_argument(name, text, "", choice, rest[1], FLAGS)

    @staticmethod
    def ask_tool_options(ui, proc, config, image, key):
        if key in PREPARE:
            PREPARE[key](image, config)
        for kind, name, _label, *rest in ARGUMENTS[key]:
            if kind == "choice" and name == "do" and config.get_property(name) == "delete":
                config.set_property(name, rest[1])     # GIMP remembers "Delete": one Enter too many would lose something
            if kind == "color":              # GIMP hands over transparent if nobody has picked one yet
                value = config.get_property(name)
                if value is None or value.get_rgba()[3] == 0:
                    config.set_property(name, color(rest[0]))
        return ui.tool_dialog(proc, config, image, key, _(TOOLS[key][1]).rstrip("."), TOOLS[key][2], ARGUMENTS[key])

    def run_image(self, proc, mode, image, drawables, config, key):
        # This process ends with the tool, and some of them handle millions of numbers: looking for garbage among them would
        # stop the window for up to two seconds.
        gc.set_threshold(200000, 50, 100)
        if key in ARGUMENTS:
            gc.disable()
        try:
            if image.get_base_type() != Gimp.ImageBaseType.RGB:
                raise ValueError(_("Nortlight needs an RGB image. Use Image > Mode > RGB."))
            if mode == INTERACTIVE and (key in ("looks", "compare", "timeline") or key in ARGUMENTS):
                from nortlight_core import ui
                ui.GimpUi.init("nortlight")
            if key == "looks":
                if mode == INTERACTIVE:
                    answer = ui.ask_look(image)
                    if answer is None:
                        return proc.new_return_values(STATUS.CANCEL, None)
                    recipe, name, intensity, zone = answer
                else:
                    name, intensity, zone = (config.get_property(p) for p in ("look", "intensity", "apply-to"))
                    looks = all_looks()
                    if name not in looks:
                        raise ValueError(_("There is no look called \"%s\"") % name)
                    recipe = looks[name][1]
            elif mode == INTERACTIVE and key == "timeline":
                from nortlight_core.timeline_ui import timeline_window
                timeline_window(image)
                return proc.new_return_values(STATUS.SUCCESS, None)
            elif mode == INTERACTIVE and key == "compare":
                ui.compare_window(image)
                return proc.new_return_values(STATUS.SUCCESS, None)
            elif mode == INTERACTIVE and key in ARGUMENTS:
                if not self.ask_tool_options(ui, proc, config, image, key):
                    return proc.new_return_values(STATUS.CANCEL, None)
            # Tools that only save something elsewhere leave no empty step in the undo history.
            undoable = touches_image(key, config)
            if undoable:
                image.undo_group_start()
            # A named bar from the start: long tools show what they are doing, and it always ends with the tool.
            Gimp.progress_init(name if key == "looks" else _(TOOLS[key][1]).rstrip(".…"))
            try:
                if key == "looks":
                    look_on(image, recipe, name, intensity, zone)
                else:
                    TOOLS[key][2](image, config)
                if key == "looks":
                    record({"look": recipe, "name": name, "intensity": intensity, "zone": zone})
                elif key not in NOT_RECORDED:
                    record({"tool": key, "values": properties(config)})
            finally:
                Gimp.progress_end()
                if undoable:
                    image.undo_group_end()
            Gimp.displays_flush()
            return proc.new_return_values(STATUS.SUCCESS, None)
        except Exception as e:
            return proc.new_return_values(STATUS.EXECUTION_ERROR, GLib.Error("Nortlight: %s" % e))

    def run_files(self, proc, config, data):
        try:
            from nortlight_core import ui
            ui.GimpUi.init("nortlight")
            ui.files_dialog()
            return proc.new_return_values(STATUS.SUCCESS, None)
        except Exception as e:
            return proc.new_return_values(STATUS.EXECUTION_ERROR, GLib.Error("Nortlight: %s" % e))

    def run_autosave(self, proc, config, data):
        try:
            from nortlight_core import ui
            ui.GimpUi.init("nortlight")
            ui.autosave_dialog()
            # GIMP starts the service only when it opens. Until then this process does its work. It cannot start the
            # other one: whoever runs a persistent procedure waits until it ends.
            if autosave.read_settings()["on"]:
                autosave.Service().run()
            return proc.new_return_values(STATUS.SUCCESS, None)
        except Exception as e:
            return proc.new_return_values(STATUS.EXECUTION_ERROR, GLib.Error("Nortlight: %s" % e))

    @staticmethod
    def run_service(proc, config, data):
        if autosave.read_settings()["on"]:
            proc.persistent_ready()
            autosave.Service().run()
        return proc.new_return_values(STATUS.SUCCESS, None)

    def run_folder(self, proc, config, data):
        try:
            if config.get_property("run-mode") == INTERACTIVE:
                from nortlight_core import ui
                ui.GimpUi.init("nortlight")
                ui.folder_dialog()
            else:
                failures = process_folder(config.get_property("folder"), config.get_property("look"),
                                          config.get_property("intensity"), config.get_property("long-side"))[1]
                if failures:
                    raise RuntimeError("; ".join(failures))
            return proc.new_return_values(STATUS.SUCCESS, None)
        except Exception as e:
            return proc.new_return_values(STATUS.EXECUTION_ERROR, GLib.Error("Nortlight: %s" % e))


if __name__ == "__main__":
    Gimp.main(Nortlight.__gtype__, sys.argv)
