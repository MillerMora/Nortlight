# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Things saved by name: actions, text styles, layer comps and snapshots; and templates from a table."""
import csv
import json
import os
import re
import uuid

from gi.repository import Gimp, Gio, GObject

from .batch import EXTENSIONS
from . import markup
from .cutout import look_on
from .engine import (MARK_FLAGS, add_filter, adjustment_group, color, every_layer, give_id, layer_id, make_curve,
                     save_image, selected_in_order, to_srgb)
from .i18n import _
from .vectors import selected_text, shown_color

NONINTERACTIVE = Gimp.RunMode.NONINTERACTIVE
SAVE_APPLY_DELETE = {"apply": "Apply", "save": "Save", "delete": "Delete"}


class Shelf:
    """A .json file in GIMP's folder with named entries."""

    def __init__(self, file_name):
        self.file_name = file_name

    @property
    def path(self):
        return os.path.join(Gimp.directory(), self.file_name)

    def read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ValueError(_("Could not read %s: %s") % (self.path, e)) from None

    def write(self, data):
        temporary = self.path + ".tmp"       # a crash halfway must not lose what was saved
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(temporary, self.path)

    def names(self, _image=None):
        try:
            return list(self.read())
        except ValueError:
            return []


ACTIONS, TEXT_STYLES = Shelf("nortlight-actions.json"), Shelf("nortlight-text-styles.json")


def wanted_name(config, entries=None):
    name = (config.get_property("name") or "").strip()
    if not name:
        raise ValueError(_("Type or choose a name."))
    if entries is not None and name not in entries:
        raise ValueError(_("There is nothing saved as \"%s\"") % name)
    return name


# Values that survive in a file

def css(value):
    return "#%02x%02x%02x" % tuple(round(min(1.0, max(0.0, c)) * 255) for c in to_srgb(value, "#000000"))


def pack(value):
    """A property as plain data, or None if it cannot be saved."""
    if isinstance(value, GObject.GEnum):
        return {"enum": int(value)}
    if isinstance(value, (bool, int, float, str)):
        return value
    kind = type(value).__name__
    if kind == "Curve":
        return {"curve": [value.get_sample(i / 255.0) for i in range(256)]} if value.get_curve_type() == Gimp.CurveType.FREE \
            else {"points": [list(value.get_point(i)) for i in range(value.get_n_points())]}
    if kind == "Color":
        return {"rgba": [float(c) for c in value.get_rgba()]}
    if isinstance(value, Gio.File):
        return {"file": value.get_path()}
    if isinstance(value, Gimp.Resource):
        return {"resource": value.get_name(), "kind": kind}
    return None


def unpack(value, current):
    if not isinstance(value, dict):
        return value
    if "enum" in value:
        return type(current)(value["enum"])
    if "rgba" in value:
        result = color("black")
        result.set_rgba(*value["rgba"])
        return result
    if "file" in value:
        return Gio.File.new_for_path(value["file"])
    if "resource" in value:
        return getattr(Gimp, value["kind"]).get_by_name(value["resource"])
    curve = Gimp.Curve.new()
    if "curve" in value:
        curve.set_curve_type(Gimp.CurveType.FREE)
        for i, y in enumerate(value["curve"]):
            curve.set_sample(i / 255.0, y)
        return curve
    curve = make_curve(lambda x: x, 2)
    curve.clear_points()
    for x, y in value["points"]:
        curve.add_point(x, y)
    return curve


def properties(config):
    result = {}
    for spec in config.list_properties():
        if spec.name in ("gegl-operation", "run-mode", "image", "drawables"):
            continue
        value = pack(config.get_property(spec.name))
        if value is not None:
            result[spec.name] = value
    return result


# Actions

def recording_path():
    return os.path.join(Gimp.directory(), "nortlight-recording.json")


def record(step):
    """Called after every tool: add it to the action being recorded, if there is one."""
    path = recording_path()
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            steps = json.load(f)
        steps.append(step)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(steps, f)
    except (OSError, ValueError) as e:
        Gimp.message(_("Could not record this step: %s") % e)


def capture(layer):
    """The adjustments of a layer, as a step of an action."""
    filters = [{"operation": f.get_operation_name(), "name": f.get_name(), "opacity": f.get_opacity(),
                "visible": f.get_visible(), "blend": int(f.get_blend_mode()), "values": properties(f.get_config())}
               for f in layer.get_filters()]
    if not filters:
        raise ValueError(_("The layer \"%s\" has no filters to save.") % layer.get_name())
    return {"filters": filters, "name": layer.get_name(), "opacity": layer.get_opacity(), "mode": int(layer.get_mode())}


def play(image, steps):
    from .tools import TOOLS
    for step in steps:
        if "filters" in step:
            group = adjustment_group(image, step["name"])
            for f in step["filters"]:
                added = add_filter(group, f["operation"], f["name"], opacity=f["opacity"])
                config = added.get_config()
                for name, value in f["values"].items():
                    if config.find_property(name):
                        config.set_property(name, unpack(value, config.get_property(name)))
                added.set_blend_mode(Gimp.LayerMode(f.get("blend", int(Gimp.LayerMode.REPLACE))))
                added.set_visible(f["visible"])
                added.update()
            group.set_opacity(step["opacity"])
            image.set_selected_layers([group])
        elif "look" in step:
            look_on(image, step["look"], step["name"], step["intensity"], step.get("zone", "selection"))
        elif step.get("tool") in TOOLS:
            config = Gimp.get_pdb().lookup_procedure("nortlight-" + step["tool"]).create_config()
            for name, value in step["values"].items():
                if config.find_property(name):
                    config.set_property(name, unpack(value, config.get_property(name)))
            TOOLS[step["tool"]][2](image, config)
        else:
            raise ValueError(_("This action needs a newer version of Nortlight."))


def actions(image, config):
    what, saved = config.get_property("do"), ACTIONS.read()
    if what == "record":
        with open(recording_path(), "w", encoding="utf-8") as f:
            f.write("[]")
        Gimp.message(_("Recording. Use the Nortlight tools you want, then open Actions and choose \"Stop and save\"."))
    elif what == "stop":
        if not os.path.exists(recording_path()):
            raise ValueError(_("Nothing is being recorded."))
        name = wanted_name(config)
        with open(recording_path(), encoding="utf-8") as f:
            steps = json.load(f)
        if not steps:
            os.remove(recording_path())
            raise ValueError(_("Nothing was recorded."))
        saved[name] = steps
        ACTIONS.write(saved)
        os.remove(recording_path())
    elif what == "capture":
        layers = selected_in_order(image)
        if not layers:
            raise ValueError(_("Select one layer."))
        saved[wanted_name(config)] = [capture(layer) for layer in reversed(layers)]
        ACTIONS.write(saved)
    elif what == "delete":
        del saved[wanted_name(config, saved)]
        ACTIONS.write(saved)
    else:
        play(image, saved[wanted_name(config, saved)])


def load_action_choice(_image, config):
    """Propose what makes sense now: stop while recording, and once it was saved, apply it instead of stopping again."""
    if os.path.exists(recording_path()):
        config.set_property("do", "stop")
    elif config.get_property("do") in ("stop", "record") and ACTIONS.read():
        config.set_property("do", "apply")


def chosen_folder(config, name="folder"):
    folder = config.get_property(name)
    folder = folder.get_path() if folder else None
    if not folder or not os.path.isdir(folder):
        raise ValueError(_("Choose a folder"))
    return folder


def save_as(image, target, extension):
    if extension == "jpg":
        image.flatten()
    if not save_image(image, target):
        raise ValueError(_("could not export"))


def action_on_folder(image, config):
    saved = ACTIONS.read()
    name = wanted_name(config, saved)
    folder, extension = chosen_folder(config), config.get_property("format")
    photos = sorted(f for f in os.listdir(folder) if f.lower().endswith(EXTENSIONS))
    if not photos:
        raise ValueError(_("There are no photos in that folder"))
    destination = os.path.join(folder, "Nortlight - " + safe_name(name))
    os.makedirs(destination, exist_ok=True)
    failures, used = [], set()
    for i, photo in enumerate(photos):
        Gimp.progress_update(i / len(photos))
        opened = None
        try:
            opened = Gimp.file_load(NONINTERACTIVE, Gio.File.new_for_path(os.path.join(folder, photo)))
            if opened is None:
                raise ValueError(_("not a valid image, or damaged"))
            opened.undo_disable()
            if opened.get_base_type() != Gimp.ImageBaseType.RGB:
                opened.convert_rgb()
            opened.set_selected_layers(opened.get_layers()[:1])
            play(opened, saved[name])
            save_as(opened, os.path.join(destination, unused(os.path.splitext(photo)[0], used) + "." + extension), extension)
        except Exception as e:
            failures.append("%s: %s" % (photo, e))
        finally:
            if opened:
                opened.delete()
    if failures:
        Gimp.message(_("Could not process:") + "\n" + "\n".join(failures[:15]))
    if len(failures) == len(photos):
        raise ValueError(_("could not export"))
    # Say when it is done and where: a folder of photos takes a while and leaves no new window open.
    Gimp.message(_("Photos exported: %d") % (len(photos) - len(failures)) + "\n" + destination)


def safe_name(text):
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in text).strip()[:80] or "_"


def unused(base, used):
    name, n = base, 2
    while name.lower() in used:
        name, n = "%s_%d" % (base, n), n + 1
    used.add(name.lower())
    return name


# Text styles

def text_style(image, config):
    what, saved = config.get_property("do"), TEXT_STYLES.read()
    if what == "delete":
        del saved[wanted_name(config, saved)]
        TEXT_STYLES.write(saved)
        return
    layers = [layer for layer in image.get_selected_layers() if layer.is_text_layer()] or [selected_text(image)[0]]
    if what == "save":
        layer = layers[0]
        size, unit = layer.get_font_size()
        font = layer.get_font()
        text = layer.get_markup()
        if text:                             # what the floating bar changed is what is seen
            values = markup.main_values(text)
            font = (Gimp.Font.get_by_name(values["font"]) if values["font"] else None) or font
            if values["size"] and values["size"].isdigit():
                size = int(values["size"]) / markup.PANGO_SCALE * image.get_resolution()[2] / 72.0
                unit = Gimp.Unit.pixel()
        saved[wanted_name(config)] = {
            "font": font.get_name(), "size": size, "unit": unit.get_id(), "color": css(shown_color(layer)),
            "letters": layer.get_letter_spacing(), "lines": layer.get_line_spacing(), "indent": layer.get_indent(),
            "justify": int(layer.get_justification())}
        TEXT_STYLES.write(saved)
        return
    style = saved[wanted_name(config, saved)]
    font = Gimp.Font.get_by_name(style["font"])
    if font is None:
        Gimp.message(_("This computer does not have the font %s.") % style["font"])
    for layer in layers:
        if config.get_property("character"):
            if font:
                layer.set_font(font)
            layer.set_font_size(style["size"], Gimp.Unit.get_by_id(style["unit"]) or Gimp.Unit.pixel())
            layer.set_color(color(style["color"]))
            layer.set_letter_spacing(style["letters"])
            text = layer.get_markup()
            if text:                         # or the format of the letters would hide the style
                layer.set_markup(markup.strip(text, markup.COLOR + markup.SIZE + markup.SPACING + (markup.FONT if font else ())))
        if config.get_property("paragraph"):
            layer.set_line_spacing(style["lines"])
            layer.set_indent(style["indent"])
            layer.set_justification(Gimp.TextJustification(style["justify"]))


# Layer comps

COMPS = "nortlight-comps"


def read_comps(image):
    mark = image.get_parasite(COMPS)
    try:
        return json.loads(bytes(mark.get_data()).decode()) if mark else {}
    except ValueError:
        return {}


def comp_names(image):
    return list(read_comps(image))


def layer_comps(image, config):
    """Versions of a design in one file: which layers show, how opaque they are and where they sit."""
    what, comps = config.get_property("do"), read_comps(image)
    if what == "apply":
        state, missing = comps[wanted_name(config, comps)], 0
        for layer in every_layer(image.get_layers()):
            values = state.get(layer_id(layer))
            if values is None:
                missing += 1
                continue
            visible, opacity, mode, x, y = values
            layer.set_visible(visible)
            layer.set_opacity(opacity)
            layer.set_mode(Gimp.LayerMode(mode))
            if not layer.is_group() and tuple(layer.get_offsets()[1:]) != (x, y):
                layer.set_offsets(x, y)
        if missing:
            Gimp.message(_("Layers added after saving the comp, left as they were: %d") % missing)
        return
    if what == "save":
        name, state = wanted_name(config), {}
        for layer in every_layer(image.get_layers()):
            key = layer_id(layer)
            if key is None or key in state:  # a copied layer carries the name of its original
                key = give_id(layer)
            state[key] = [layer.get_visible(), layer.get_opacity(), int(layer.get_mode()), *layer.get_offsets()[1:]]
        comps[name] = state
    else:
        del comps[wanted_name(config, comps)]
    image.attach_parasite(Gimp.Parasite.new(COMPS, MARK_FLAGS, json.dumps(comps).encode()))


# Snapshots

SNAPSHOT = "nortlight-snapshots"


def snapshot_folder(image, create=False):
    mark = image.get_parasite(SNAPSHOT)
    if mark:
        key = re.sub(r"[^0-9a-f]", "", bytes(mark.get_data()).decode())
    elif create:
        key = uuid.uuid4().hex
        image.undo_freeze()                  # undoing must never lose the way to the snapshots
        image.attach_parasite(Gimp.Parasite.new(SNAPSHOT, Gimp.PARASITE_PERSISTENT, key.encode()))
        image.undo_thaw()
    else:
        return None
    return os.path.join(Gimp.directory(), "nortlight-snapshots", key)


def snapshot_names(image):
    folder = snapshot_folder(image)
    if not folder or not os.path.isdir(folder):
        return []
    files = [f for f in os.listdir(folder) if f.endswith(".xcf")]
    return [f[:-4] for f in sorted(files, key=lambda f: os.path.getmtime(os.path.join(folder, f)))]


def snapshots(image, config):
    """Full copies of the image, with its layers. They open as a new image, so nothing is lost."""
    what = config.get_property("do")
    name = safe_name(wanted_name(config))
    folder = snapshot_folder(image, what == "save")
    path = os.path.join(folder or "", name + ".xcf")
    if what == "save":
        os.makedirs(folder, exist_ok=True)
        copy = image.duplicate()
        try:
            if not Gimp.file_save(NONINTERACTIVE, copy, Gio.File.new_for_path(path), None):
                raise ValueError(_("could not export"))
        finally:
            copy.delete()
        return
    if not folder or not os.path.exists(path):
        raise ValueError(_("There is nothing saved as \"%s\"") % name)
    if what == "delete":
        os.remove(path)
        return
    opened = Gimp.file_load(NONINTERACTIVE, Gio.File.new_for_path(path))
    if opened is None:
        raise ValueError(_("Could not open that image."))
    opened.set_file(Gio.File.new_for_path(os.path.join(folder, name + " (" + _("copy") + ").xcf")))
    if Gimp.default_display():
        Gimp.Display.new(opened)


# Templates

def read_table(path):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        text = f.read()
    header = text.split("\n", 1)[0]
    separator = max(",;\t", key=header.count)
    rows = [row for row in csv.DictReader(text.splitlines(), delimiter=separator) if any(v for v in row.values() if isinstance(v, str))]
    if not rows:
        raise ValueError(_("The table has no rows."))
    return [{(k or "").strip(): (v if isinstance(v, str) else "") for k, v in row.items() if k} for row in rows]


def fill_template(text, row):
    lowered = {k.lower(): v for k, v in row.items()}
    return re.sub(r"\{([^{}<>]+)\}", lambda m: lowered.get(m[1].strip().lower(), m[0]), text)


def variables(image, config):
    """One file per row: {column} in a text is replaced, and a layer named {column} becomes that photo."""
    table = config.get_property("table")
    path = table.get_path() if table else None
    if not path or not os.path.isfile(path):
        raise ValueError(_("Choose a table (.csv)."))
    folder, extension = chosen_folder(config), config.get_property("format")
    used, problems = set(), []
    rows = read_table(path)
    for i, row in enumerate(rows):
        Gimp.progress_update(i / len(rows))
        copy = image.duplicate()
        try:
            copy.undo_disable()
            Gimp.Selection.none(copy)
            changed = 0
            for layer in list(every_layer(copy.get_layers())):
                if layer.is_text_layer():
                    markup, text = layer.get_markup(), layer.get_text() or ""
                    if markup:
                        safe = {k: v.replace("&", "&amp;").replace("<", "&lt;") for k, v in row.items()}
                        new = fill_template(markup, safe)
                        if new != markup:
                            layer.set_markup(new)
                            changed += 1
                    elif fill_template(text, row) != text:
                        layer.set_text(fill_template(text, row))
                        changed += 1
                    continue
                name = re.sub(r" #\d+$", "", layer.get_name()).strip()
                file = fill_template(name, row)
                if name.startswith("{") and file != name:
                    changed += 1
                    full = os.path.join(os.path.dirname(path), file)
                    if not file or not os.path.isfile(full):
                        problems.append(_("Row %d: there is no file %s") % (i + 1, file))
                        continue
                    replace_photo(copy, layer, full)
            if not changed:
                raise ValueError(_("No text or layer name uses {column} with a column of the table."))
            base = safe_name(next(iter(row.values())) or "%03d" % (i + 1))
            copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE) if extension != "jpg" else None
            save_as(copy, os.path.join(folder, unused(base, used) + "." + extension), extension)
        finally:
            copy.delete()
    if problems:
        Gimp.message("\n".join(problems[:15]))


def replace_photo(image, layer, path):
    """Put a photo where the layer was, filling its size."""
    photo = Gimp.file_load_layer(NONINTERACTIVE, image, Gio.File.new_for_path(path))
    if photo is None:
        raise ValueError(_("Could not open that image."))
    parent, position = layer.get_parent(), image.get_item_position(layer)
    x, y = layer.get_offsets()[1:]
    w, h = layer.get_width(), layer.get_height()
    image.insert_layer(photo, parent, position)
    k = max(w / photo.get_width(), h / photo.get_height())
    photo.scale(max(1, round(photo.get_width() * k)), max(1, round(photo.get_height() * k)), False)
    left, top = (photo.get_width() - w) // 2, (photo.get_height() - h) // 2
    photo.resize(w, h, -left, -top)
    photo.set_offsets(x, y)
    photo.set_opacity(layer.get_opacity())
    photo.set_mode(layer.get_mode())
    photo.set_composite_mode(layer.get_composite_mode())
    photo.set_visible(layer.get_visible())
    image.remove_layer(layer)


FORMAT = ("choice", "format", "Format", {"jpg": "JPG", "png": "PNG", "webp": "WebP"}, "jpg")
LIBRARY_TOOLS = {
    "actions":       ("Workflow", "Actions...", actions, "Record steps, or save the adjustments of a layer, and repeat them"),
    "action-folder": ("Workflow", "Apply an action to a folder...", action_on_folder, "Run an action on every photo of a folder"),
    "variables":     ("Workflow", "Templates from a table...", variables, "One image per row of a .csv table"),
    "snapshots":     ("Workflow", "Snapshots...", snapshots, "Keep full copies of the image while you work"),
    "comps":         ("Layers", "Layer comps...", layer_comps, "Save which layers show, and switch between versions"),
    "text-style":    ("Text", "Text styles...", text_style, "Save the format of a text and give it to others"),
}
LIBRARY_ARGUMENTS = {
    "actions": [("choice", "do", "Do", {"apply": "Apply", "record": "Start recording", "stop": "Stop and save",
                                        "capture": "Save the filters of the layer", "delete": "Delete"}, "apply"),
                ("pick", "name", "Name", ACTIONS.names)],
    "action-folder": [("pick", "name", "Action", ACTIONS.names), ("folder", "folder", "Folder with photos"), FORMAT],
    "variables": [("file", "table", "Table (.csv)"), ("folder", "folder", "Save in"), FORMAT],
    "snapshots": [("choice", "do", "Do", {"save": "Save", "open": "Open", "delete": "Delete"}, "save"), ("pick", "name", "Name", snapshot_names)],
    "comps": [("choice", "do", "Do", SAVE_APPLY_DELETE, "save"), ("pick", "name", "Name", comp_names)],
    "text-style": [("choice", "do", "Do", SAVE_APPLY_DELETE, "save"), ("pick", "name", "Name", TEXT_STYLES.names),
                   ("switch", "character", "Character: font, size, color, spacing", True),
                   ("switch", "paragraph", "Paragraph: lines, indent, alignment", True)],
}
