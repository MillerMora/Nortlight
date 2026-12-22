# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Animation by frames, as in Photoshop: each frame remembers which layers show, how opaque they are and where they are."""
import json
import os

from gi.repository import Gimp, Gio

from .engine import MARK_FLAGS, empty_copy, every_layer, give_id, layer_id, save_image
from .frames import joined, usable
from .i18n import _

TIMELINE = "nortlight-timeline"


def read_timeline(image):
    """(frames, how many times it plays: 0 is forever, 1 is once)"""
    mark = image.get_parasite(TIMELINE)
    try:
        data = json.loads(bytes(mark.get_data()).decode()) if mark else {}
        return usable(data), min(1, max(0, int(data.get("loop", 0))))
    except (ValueError, TypeError, AttributeError):
        return [], 0


def write_timeline(image, frames, loop):
    image.attach_parasite(Gimp.Parasite.new(TIMELINE, MARK_FLAGS, json.dumps({"frames": frames, "loop": loop}, separators=(",", ":")).encode()))


def capture_state(image):
    """How the layers are now."""
    state = {}
    image.undo_group_start()                 # the names given to new layers are one step to undo
    for layer in every_layer(image.get_layers()):
        key = layer_id(layer)
        if key is None or key in state:      # a copied layer carries the name of its original
            key = give_id(layer)
        state[key] = [layer.get_visible(), round(layer.get_opacity(), 2), *((None, None) if layer.is_group() else layer.get_offsets()[1:])]
    image.undo_group_end()
    return state


def show_state(image, state, k=1.0):
    """Put the layers as they were in a frame. k: the size of this copy compared with the original."""
    for layer in every_layer(image.get_layers()):
        values = state.get(layer_id(layer))
        if values is None:
            if layer.get_visible():
                layer.set_visible(False)
            continue
        visible, opacity, x, y = values
        if layer.get_visible() != visible:
            layer.set_visible(visible)
        if not visible:
            continue
        if abs(layer.get_opacity() - opacity) > 0.01:
            layer.set_opacity(opacity)
        if x is not None and not layer.is_group():
            place = (round(x * k), round(y * k))
            if tuple(layer.get_offsets()[1:]) != place:
                layer.set_offsets(*place)


def set_options(config, **values):
    for name, value in values.items():
        name = name.replace("_", "-")
        if config.find_property(name):
            config.set_property(name, value)


def export_animation(stage, k, frames, loop, path, progress=lambda part: None):
    """stage: a copy of the image that can be changed, k times the size of the original."""
    frames, extension = joined(frames), os.path.splitext(path)[1].lower()
    film = empty_copy(stage)
    try:
        for i, frame in enumerate(frames):
            show_state(stage, frame["state"], k)
            layer = Gimp.Layer.new_from_visible(stage, film, "%s %d (%dms) (replace)" % (_("Frame"), i + 1, frame["ms"]))
            film.insert_layer(layer, None, 0)
            if extension == ".png":
                if not save_image(film, "%s_%04d.png" % (path[:-4], i + 1)):
                    raise ValueError(_("could not export"))
                film.remove_layer(layer)
            progress((i + 1) / (len(frames) + 1))
        if extension == ".png":
            return
        save = Gimp.get_pdb().lookup_procedure("file-gif-export" if extension == ".gif" else "file-webp-export")
        if not save:
            raise ValueError(_("could not export"))
        config = save.create_config()
        set_options(config, run_mode=Gimp.RunMode.NONINTERACTIVE, image=film, file=Gio.File.new_for_path(path))
        if extension == ".gif":
            if film.get_precision() != Gimp.Precision.U8_NON_LINEAR:
                film.convert_precision(Gimp.Precision.U8_NON_LINEAR)
            film.convert_indexed(Gimp.ConvertDitherType.FS, Gimp.ConvertPaletteType.GENERATE, 255, False, False, "")
            set_options(config, as_animation=True, loop=loop == 0, number_of_repeats=0, force_delay=False,
                        force_dispose=False, default_dispose="replace", save_comment=False)
        else:
            set_options(config, animation=True, animation_loop=loop == 0, quality=90.0, default_delay=100, force_delay=False)
        if save.run(config).index(0) != Gimp.PDBStatusType.SUCCESS:
            raise ValueError(_("could not export"))
    finally:
        film.delete()


def timeline(image, config):
    """Without a window there is nothing to do: the dialog changes the image by itself."""


TIMELINE_TOOLS = {"timeline": ("Workflow", "Timeline...", timeline, "Make an animation with the layers, and save it as GIF, WebP or a series of PNG files")}
