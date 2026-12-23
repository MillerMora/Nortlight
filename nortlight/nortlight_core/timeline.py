# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Animation by frames, as in Photoshop: each frame remembers which layers show, how opaque they are and where they are."""
import json
import os
import zlib

from gi.repository import Gegl, Gimp, Gio

from .engine import MARK_FLAGS, empty_copy, every_layer, give_id, layer_id, save_image
from .frames import joined, seen, usable, use_copy
from .i18n import _
from .library import properties

TIMELINE = "nortlight-timeline"
KEEPER = "nortlight-keeper"                  # parasite on a hidden image: the number of the image it belongs to
FAMILY = "nortlight-version-of"              # parasite on a layer: which one it was a version of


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


def looks_like(image, state):
    """Whether the layers are as in this state."""
    now = capture_state(image)
    for key in {**now, **state}:
        a, b = now.get(key), state.get(key, [False])
        if a is None or a[0] != b[0] or (a[0] and (abs(a[1] - b[1]) > 0.1 or a[2:] != b[2:])):
            if a is not None or b[0]:
                return False
    return True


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


# What the layers had inside
#
# A frame says which layers show and where, not what they contain. So that a frame stays as it was when a text or a
# drawing changes later, a hidden copy of the image keeps the contents of the last time. When something has changed,
# the old version comes back as one more layer, for the frames that were using it.

def find_keeper(image):
    """The copy that belongs to this image. The ones of images that were closed are deleted."""
    found = None
    for other in Gimp.get_images():
        mark = other.get_parasite(KEEPER)
        if mark:
            owner = Gimp.Image.get_by_id(int(bytes(mark.get_data()).decode()))
            if owner is None or not owner.is_valid():
                other.delete()
            elif owner.get_id() == image.get_id():
                found = other
    return found


def new_keeper(image, old=None):
    """GIMP shares the pixels of both images until one of them changes, so it takes almost no memory."""
    if old:
        old.delete()
    keeper = image.duplicate()
    keeper.undo_disable()
    keeper.attach_parasite(Gimp.Parasite.new(KEEPER, 0, str(image.get_id()).encode()))
    keeper.clean_all()
    return keeper


def checksum(drawable, form):
    buffer, width, height, total = drawable.get_buffer(), drawable.get_width(), drawable.get_height(), 0
    for y in range(0, height, 512):
        total = zlib.crc32(buffer.get(Gegl.Rectangle.new(0, y, width, min(512, height - y)), 1.0, form, Gegl.AbyssPolicy.NONE), total)
    return total


def contents(layer):
    """A short summary of a layer without its place, visibility or opacity: it changes if anything else does."""
    mask = layer.get_mask()
    filters = [(f.get_operation_name(), f.get_visible(), f.get_opacity(), int(f.get_blend_mode()), json.dumps(properties(f.get_config()), sort_keys=True, default=str))
               for f in layer.get_filters()]
    pixels = None if layer.is_group() else (layer.get_width(), layer.get_height(), checksum(layer, "R'G'B'A u8"))
    return pixels, int(layer.get_mode()), checksum(mask, "Y u8") if mask else None, layer.get_apply_mask() if mask else None, filters


def by_name(image):
    return {layer_id(layer): layer for layer in every_layer(image.get_layers())}


def summaries(image):
    return {key: contents(layer) for key, layer in by_name(image).items()}


def changes(image, before):
    """Layers that are not as they were, and layers that are gone. before: the summaries of last time."""
    now = by_name(image)
    return {key for key, summary in before.items() if key in now and contents(now[key]) != summary}, {key for key in before if key not in now}


def outermost(keeper, keys):
    """Leave out the layers inside a group that is there too: they come with it."""
    layers = by_name(keeper)

    def inside(key):
        parent = layers[key].get_parent()
        while parent:
            if layer_id(parent) in keys:
                return True
            parent = parent.get_parent()
        return False
    return [key for key in layers if key in keys and not inside(key)]


def bring_back(image, keeper, key, rename):
    """Copy a layer of the keeper into the image, where it was. Returns {old name: new name} for it and what it contains."""
    old, here = by_name(keeper)[key], by_name(image)
    parent = here.get(layer_id(old.get_parent())) if old.get_parent() else None
    copy = Gimp.Layer.new_from_drawable(old, image)
    if key in here:                          # just below the new version
        parent, place = here[key].get_parent(), image.get_item_position(here[key]) + 1
    else:
        place = min(keeper.get_item_position(old), len(parent.get_children() if parent else image.get_layers()))
    image.insert_layer(copy, parent, place)
    names = {}
    for one, twin in zip(every_layer([old]), every_layer([copy])):
        name = layer_id(one)
        if rename:
            family = one.get_parasite(FAMILY)
            twin.attach_parasite(family or Gimp.Parasite.new(FAMILY, MARK_FLAGS, name.encode()))
            names[name] = give_id(twin)
        else:
            names[name] = name
    if rename:
        copy.set_name("%s (%s)" % (old.get_name(), _("earlier frames")))
        copy.set_visible(False)
    return names


def keep_versions(image, keeper, before, others):
    """The other frames go on showing the layers as they were. Returns (those frames, whether the image has changed)."""
    changed, gone = changes(image, before)
    needed = {key for key in changed | gone if seen(others, key)}
    chosen = image.get_selected_layers()
    for key in outermost(keeper, needed):
        others = use_copy(others, bring_back(image, keeper, key, True))
    if needed:
        image.set_selected_layers([layer for layer in chosen if layer.is_valid()])
    return others, bool(changed or gone) or list(by_name(image)) != list(by_name(keeper))


def discard_changes(image, keeper, before):
    """Put back the contents of the last time."""
    changed, gone = changes(image, before)
    for key in outermost(keeper, changed | gone):
        now = by_name(image).get(key)
        bring_back(image, keeper, key, False)
        if now:
            image.remove_layer(now)
            by_name(image)[key].set_name(by_name(keeper)[key].get_name())


def family_of(image, layer):
    """Every version of a layer, itself included."""
    def root(one):
        mark = one.get_parasite(FAMILY)
        return bytes(mark.get_data()).decode() if mark else layer_id(one)
    return {layer_id(one) for one in every_layer(image.get_layers()) if root(one) == root(layer)}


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
