# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Uses the installed plug-in inside a real GIMP, to see that it works on each system. Run it with in_gimp.py."""
import json
import math
import os
import random
import struct
import sys
import tempfile
import time

import gi
for library, version in (("Gdk", "3.0"), ("Gtk", "3.0"), ("GimpUi", "3.0"), ("GdkPixbuf", "2.0"), ("Gegl", "0.4")):
    gi.require_version(library, version)
from gi.repository import Gegl, Gimp, Gio, GLib  # noqa: E402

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


def psd_file(with_mask):
    """A small Photoshop file: a color and, over it, an adjustment layer that inverts it."""
    side = 32
    def layer(name, box, flat, blocks, mask=b""):
        top, left, bottom, right = box
        size = (bottom - top) * (right - left)
        channels = [0, 1, 2] + ([-2] if mask else [])
        extra = struct.pack(">I", len(mask)) + mask + struct.pack(">I", 0) + bytes([len(name)]) + name
        extra += bytes(-(len(name) + 1) % 4) + b"".join(b"8BIM" + key + struct.pack(">I", len(data)) + data for key, data in blocks)
        record = struct.pack(">4iH", *box, len(channels))
        record += b"".join(struct.pack(">hI", c, 2 + (side * side if c == -2 else size)) for c in channels)
        record += b"8BIMnorm" + bytes([255, 0, 0, 0]) + struct.pack(">I", len(extra)) + extra
        pixels = b"".join(bytes(2) + (b"\xff" * side * side if c == -2 else bytes([flat[c]]) * size) for c in channels)
        return record, pixels
    m = struct.pack(">4iBBH", 0, 0, side, side, 255, 0, 0) if with_mask else b""
    parts = [layer(b"photo", (0, 0, side, side), (200, 100, 50), []), layer(b"Invert 1", (0, 0, 0, 0), (0, 0, 0), [(b"nvrt", b"")], m)]
    section = struct.pack(">h", 2) + b"".join(p[0] for p in parts) + b"".join(p[1] for p in parts)
    section += bytes(len(section) % 2)
    section = struct.pack(">I", len(section)) + section + struct.pack(">I", 0)
    return (b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, side, side, 8, 3) + bytes(8) + struct.pack(">I", len(section)) + section + bytes(2)
            + b"".join(bytes([v]) * side * side for v in (55, 155, 205)))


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


def photoshop(with_mask):
    path = os.path.join(folder, "mask.psd" if with_mask else "plain.psd")
    with open(path, "wb") as f:
        f.write(psd_file(with_mask))
    image = Gimp.file_load(QUIET, Gio.File.new_for_path(path))
    run("psd-adjustments", image)
    shown = Gimp.Layer.new_from_visible(image, image, "seen")
    color = tuple(shown.get_buffer().get(Gegl.Rectangle.new(5, 5, 1, 1), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))
    image.delete()
    if color != (55, 155, 205):
        raise RuntimeError("color: %s" % (color,))


def bring(name):
    """Downloads a neural network, as a user would."""
    from nortlight_core import cutout, networks
    where, steps = cutout.files_folder(), []
    size = networks.megabytes(where, name)
    networks.download(where, name, steps.append)
    if not networks.is_ready(where, name) or not steps or steps[-1] < 1:
        raise RuntimeError("download: %s" % steps[-3:])
    return "%.1f MB" % size


def at(buffer, *places):
    return [buffer.get(Gegl.Rectangle.new(x, y, 1, 1), 1.0, "Y u8", Gegl.AbyssPolicy.NONE)[0] for x, y in places]


def finds(tool, **values):
    """The red circle of the picture has to be found, and not the rest."""
    image = photo()
    run(tool, image, **values)
    layer = image.get_selected_layers()[0]
    seen = at((layer.get_mask() or image.get_selection()).get_buffer(), (300, 200), (20, 20), (580, 380))
    image.delete()
    if tool == "subject-blur":
        seen = [255 - v for v in seen]
    if seen[0] < 200 or max(seen[1:]) > 50:
        raise RuntimeError("found: %s" % seen)


def changes(tool, **values):
    """Something has to change, and the picture has to be still the same one."""
    image = photo()
    noise = Gimp.DrawableFilter.new(image.get_layers()[0], "gegl:noise-rgb", "noise")
    image.get_layers()[0].merge_filter(noise)
    copy = image.duplicate()
    run(tool, image, **values)
    first, second = (bytes(Gimp.Layer.new_from_visible(one, one, "seen").get_buffer().get(
        Gegl.Rectangle.new(0, 0, 600, 400), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE)) for one in (image, copy))
    off = sum(abs(x - y) for x, y in zip(first, second)) / len(first)
    image.delete()
    copy.delete()
    if not 0.5 < off < 40:
        raise RuntimeError("change: %.2f" % off)
    return "change %.1f" % off


def painted(tool):
    """A white stone on the ground, with a line around it and no selection: only the stone has to go or move."""
    image = photo()
    image.select_ellipse(Gimp.ChannelOps.REPLACE, 100, 300, 50, 50)
    Gimp.context_set_foreground(Gegl.Color.new("#ffffff"))
    image.get_layers()[0].edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)
    line = [[(125 + 36 * math.cos(a / 4)) / 600, (325 + 36 * math.sin(a / 4)) / 400] for a in range(27)]
    run(tool, image, strokes=json.dumps([{"points": line, "size": 0.008, "keep": True}]), **({"horizontal": 60.0, "vertical": 0.0} if tool == "content-move" else {}))
    seen = at(Gimp.Layer.new_from_visible(image, image, "seen").get_buffer(), (125, 325), (485, 325), (300, 200))
    empty = Gimp.Selection.is_empty(image)
    image.delete()
    if seen[0] > 150 or (seen[1] > 200) != (tool == "content-move") or seen[2] > 120 or not empty:
        raise RuntimeError("painted: %s" % seen)
    return str(seen)


def enlarged():
    from nortlight_core import rebuild
    image = photo()
    image.scale(150, 100)
    result = rebuild.enlarged(image, 2, 0.6)
    size, seen = (result.get_width(), result.get_height()), at(result.get_layers()[0].get_buffer(), (150, 100), (10, 10))
    image.delete()
    result.delete()
    if size != (300, 200) or not seen[0] < seen[1]:
        raise RuntimeError("%s %s" % (size, seen))


def main():
    found = pdb.query_procedures("^nortlight-.*", "", "", "", "", "", "", "")
    note("GIMP %d.%d.%d, %s" % (Gimp.MAJOR_VERSION, Gimp.MINOR_VERSION, Gimp.MICRO_VERSION, sys.platform), True, sys.version.split()[0])
    note("procedures", len(found) > 90, len(found))
    if not found:
        return
    where = [os.path.join(Gimp.directory(), "plug-ins", "nortlight")]
    sys.path.insert(0, where[0])
    from nortlight_core import i18n, networks, printing, tools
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
    check("color mixer", mixer)
    check("looks by zone", zones)
    check("a source for each spot", spots)
    check("skin of every tone", tones)
    check("smooth skin", skin)
    check("whole shadows", whole_shadows)
    check("selective, two ranges", two_ranges)
    check("cinema bars", bars)
    check("clarity without black", soft_edges)
    check("focus area, both sides", both_sides)
    check("subject without networks", without_networks)
    check("sky behind a railing", railing)
    check("merge exposures", exposures)
    check("export-layers", layer_files)
    check("sky without its network", lambda: heaven(True))
    for name in networks.FILES:
        check("download " + name, lambda: bring(name))
    for name in ("remove-background", "select-subject", "subject-blur"):
        check(name, lambda: finds(name))
    check("sky", lambda: heaven(False))
    check("content-scale", reshaped)
    check("straighten", leaning)
    check("select-parts", person)
    check("liquify-face", liquid)
    check("liquify-face, two faces", two_faces)
    check("select-object", lambda: finds("select-object", marks=json.dumps([{"box": [0.35, 0.28, 0.65, 0.72]}])))
    box = json.dumps([{"box": [0.3, 0.2, 0.7, 0.8], "keep": True}])
    for name in ("remove-background", "subject-blur"):
        check(name + " with a box", lambda: finds(name, strokes=box))
    for name in ("patch", "content-move"):
        check(name + " painted", lambda: painted(name))
    for name in ("depth-blur", "reduce-noise"):
        check(name, lambda: changes(name))
    check("enlarge", enlarged)
    check("psd-adjustments", lambda: photoshop(False))
    check("psd-adjustments with a mask", lambda: photoshop(True))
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


def colors_of(image, *places):
    """The colors that are seen, from 0 to 255."""
    layer = Gimp.Layer.new_from_visible(image, image, "seen")
    image.insert_layer(layer, None, 0)
    values = [[round(v * 255) for v in layer.get_pixel(x, y).get_rgba()[:3]] for x, y in places]
    image.remove_layer(layer)
    return values


def mixer():
    """Each color goes up and down without stopping, the others and the grays stay."""
    from nortlight_core import engine
    from nortlight_core.looks import COLORS, MIX
    image = Gimp.Image.new(100, 10, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "colors", 100, 10, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    names = list(COLORS)
    for i, shade in enumerate([COLORS[name][1] for name in names] + ["#808080", "#84807e"]):
        image.select_rectangle(Gimp.ChannelOps.REPLACE, i * 10, 0, 10, 10)
        Gimp.context_set_foreground(Gegl.Color.new(shade))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)

    def mixed(**recipe):
        for added in engine.apply_look(image, recipe, "x"):
            values = colors_of(image, *((i * 10 + 5, 5) for i in range(10)))
            image.remove_layer(added)
        return values
    start = mixed()
    for i, name in enumerate(names):
        far = [k for k in range(8) if min(abs(k - i), 8 - abs(k - i)) > 2]
        light = [sum(mixed(**{name + "_lum": v})[i]) for v in (-100, -50, -10, 0, 10, 50, 100)]
        if any(b - a < 5 for a, b in zip(light, light[1:])):
            raise RuntimeError("%s: luminance %s" % (name, light))
        for part in MIX:
            for value in (-100, 100):
                now = mixed(**{"%s_%s" % (name, part): value})
                moved = [max(abs(a - b) for a, b in zip(*pair)) for pair in zip(start, now)]
                if moved[i] < 15 or max([moved[8]] + [moved[k] for k in far]) > 2 or moved[9] > 12:
                    raise RuntimeError("%s %s %s: %s" % (name, part, value, moved))
    image.delete()
    return "8 colors"


def spots():
    """A mark in the sky, another on the ground and another on the ball. Each one takes what is around it."""
    places = [(100, 80), (450, 330), (300, 200)]
    clean = colors_of(photo(), *places)
    for more in ({}, {"feather": True}):
        image = photo()
        layer = image.get_layers()[0]
        for x, y in places:
            image.select_ellipse(Gimp.ChannelOps.REPLACE, x - 6, y - 6, 12, 12)
            Gimp.context_set_foreground(Gegl.Color.new("#101010"))
            layer.edit_fill(Gimp.FillType.FOREGROUND)
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 5, 5, 20, 20)
        dark = colors_of(image, places[2])
        size, open_before = 9 / 600, len(Gimp.get_images())
        clicks = [{"keep": True, "size": size, "points": [[x / 600, y / 400]]} for x, y in places]
        if more:                             # the last one is erased again, and so it stays
            clicks.append({"keep": False, "size": 3 * size, "points": [[places[2][0] / 600, places[2][1] / 400]]})
        run("patch", image, strokes=json.dumps(clicks))
        seen, wanted = colors_of(image, *places), clean[:2] + (dark if more else clean[2:])
        if any(abs(a - b) > 4 for one, other in zip(seen, wanted) for a, b in zip(one, other)):
            raise RuntimeError("%s instead of %s" % (seen, wanted))
        if len(image.get_layers()) != 2 or Gimp.Selection.bounds(image)[2:] != (5, 5, 25, 25) or len(Gimp.get_images()) != open_before:
            raise RuntimeError("%s %s" % (image.get_layers(), Gimp.Selection.bounds(image)[2:]))
        image.delete()
    return "%d spots" % len(places)


TONES = "f3e7db f7ead0 eadaba d7bd96 a07e56 825c43 604134 3a312a".split()


def tones():
    """Color range knows the skin of everybody, and a gray wall is not skin."""
    image = Gimp.Image.new(1000, 100, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "tones", 1000, 100, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    for i, shade in enumerate(TONES + ["b0aeac", "3060c0"]):
        image.select_rectangle(Gimp.ChannelOps.REPLACE, i * 100, 0, 100, 100)
        Gimp.context_set_foreground(Gegl.Color.new("#" + shade))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)
    run("color-range", image, range="skin", fuzziness=60.0)
    found = [round(100 * image.get_selection().get_pixel(i * 100 + 50, 50).get_rgba()[0]) for i in range(10)]
    image.delete()
    if min(found[:8]) < 25 or min(found[1:8]) < 80 or max(found[8:]) > 2:
        raise RuntimeError(found)
    return found


def skin():
    """The uneven tone goes, and the pores and an eyebrow stay."""
    import math
    import random
    width, height, chance = 480, 320, random.Random(3)
    pores = [chance.gauss(0, 5) for _i in range(width * height)]
    data, brow = bytearray(), {}
    for i in range(width * height):
        x, y = i % width, i // width
        patch = 9 * math.sin(x / 9.0) * math.sin(y / 9.0)
        brow[i] = ((x - 240) / 60) ** 2 + ((y - 100) / 9) ** 2 < 1
        base = (60, 42, 36) if brow[i] else (214 + 0.6 * patch, 164 + patch, 138 + patch)
        data += bytes(min(255, max(0, round(c + pores[i]))) for c in base)
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "skin", width, height, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    everything = Gegl.Rectangle.new(0, 0, width, height)
    buffer = layer.get_buffer()
    buffer.set(everything, "R'G'B' u8", bytes(data))
    buffer.flush()
    layer.update(0, 0, width, height)
    run("smooth-skin", image, amount=100.0, size=50.0)
    after = Gimp.Layer.new_from_visible(image, image, "seen").get_buffer().get(everything, 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE)
    left = [[], []]
    for y in range(160, 300, 4):
        for x in range(20, 460, 4):
            for n, values in enumerate((data, after)):
                block = [values[3 * ((y + j) * width + x + i) + 1] for i in range(4) for j in range(4)]
                left[n].append((sum(block) / 16, block[0] - block[1]))
    uneven, texture = ([(sum((one[k] - sum(o[k] for o in side) / len(side)) ** 2 for one in side) / len(side)) ** 0.5 for side in left] for k in (0, 1))
    changed = max(abs(after[3 * i + 1] - data[3 * i + 1]) for i in range(width * 95, width * 105) if brow[i] and brow.get(i - 6) and brow.get(i + 6))
    added = image.get_layers()[0]
    if uneven[1] > 0.6 * uneven[0] or not 0.95 < texture[1] / texture[0] < 1.05 or changed > 6 or not added.get_mask():
        raise RuntimeError("uneven %s, texture %s, eyebrow %s" % (uneven, texture, changed))
    image.delete()
    return "uneven %.1f to %.1f, texture %.0f %%" % (*uneven, 100 * texture[1] / texture[0])


def reshaped():
    """With another shape for the photo, the ball in the middle stays round, and everything stays where it was."""
    told = []
    for form, size in (("1x1", (400, 400)), ("21x9", (600, 257)), ("free", (900, 400))):
        image = photo()
        images = len(Gimp.get_images())
        run("content-scale", image, format=form, width=150.0, height=100.0, protect=100.0,
            strokes=json.dumps([{"keep": True, "size": 0.05, "points": [[0.42, 0.5], [0.58, 0.5]]}]))
        layer = image.get_layers()[0]
        if (image.get_width(), image.get_height()) != size or (layer.get_width(), layer.get_height()) != size or len(image.get_layers()) != 2 \
                or image.get_layers()[1].get_visible() or len(Gimp.get_images()) != images:
            raise RuntimeError("%s: %d x %d, %s" % (form, image.get_width(), image.get_height(), [one.get_name() for one in image.get_layers()]))
        copy = image.duplicate()
        flat = copy.flatten()
        data = bytes(flat.get_buffer().get(Gegl.Rectangle.new(0, 0, *size), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))
        copy.delete()
        red = [(i % size[0], i // size[0]) for i in range(size[0] * size[1]) if data[3 * i] > 150 and data[3 * i + 1] < 90 and data[3 * i + 2] < 90]
        wide, high = (max(p[k] for p in red) - min(p[k] for p in red) + 1 for k in (0, 1))
        if not 0.85 < wide / high < 1.18:
            raise RuntimeError("%s: the ball is %d x %d" % (form, wide, high))
        told.append("%d x %d" % (wide, high))
        image.delete()
    return ", ".join(told)


def portrait(real=False):
    """A drawn face, 600 x 400. It belongs to nobody, and the networks take it for one. real: with some light and grain, as a photo has."""
    width, height = 600, 400
    data = bytearray(bytes((70, 110, 150)) * (width * height))

    def oval(x, y, a, b, shade, soft=0.1):
        for row in range(max(0, int(y - 1.3 * b)), min(height, int(y + 1.3 * b) + 2)):
            for column in range(max(0, int(x - 1.3 * a)), min(width, int(x + 1.3 * a) + 2)):
                far = math.hypot((column + 0.5 - x) / a, (row + 0.5 - y) / b)
                share = min(1.0, max(0.0, (1 + soft - far) / (2 * soft)))
                if share:
                    i = 3 * (row * width + column)
                    data[i:i + 3] = bytes(round(old + (new - old) * share) for old, new in zip(data[i:i + 3], shade))
    oval(300, 180, 95, 115, (60, 40, 30), 0.03)
    oval(300, 400, 170, 90, (150, 40, 40), 0.03)
    oval(300, 300, 34, 50, (200, 150, 125), 0.06)
    oval(300, 200, 75, 100, (222, 172, 146), 0.03)
    oval(300, 200, 5, 20, (240, 196, 172), 0.6)
    oval(300, 216, 13, 8, (235, 185, 160), 0.4)
    for side in (-1, 1):
        oval(300 + side * 45, 235, 16, 22, (205, 150, 125), 0.6)
        oval(300 + side * 31, 178, 17, 11, (190, 138, 115), 0.4)
        oval(300 + side * 31, 180, 13, 6.5, (245, 245, 245), 0.15)
        oval(300 + side * 31, 180, 6, 6, (70, 45, 30), 0.15)
        oval(300 + side * 31, 180, 2.5, 2.5, (10, 10, 10), 0.2)
        oval(300 + side * 31, 159, 19, 3.5, (70, 45, 35), 0.3)
        oval(300 + side * 8, 219, 5, 3, (120, 70, 60), 0.4)
    oval(300, 248, 26, 8, (180, 70, 75), 0.2)
    oval(300, 248, 22, 1.5, (100, 30, 35), 0.5)
    if real:
        chance = random.Random(1)
        for i in range(width * height):
            x, y, grain = i % width, i // width, chance.gauss(0, 3)
            if data[3 * i + 2] > data[3 * i] + 60:
                data[3 * i:3 * i + 3] = bytes((200, 200, 196))
                light = 1 - 0.0004 * x
            else:
                light = 1.15 - 0.5 * min(1.2, math.hypot((x - 285) / 95, (y - 180) / 120)) ** 2 if math.hypot((x - 300) / 95, (y - 190) / 125) < 1 else 1.0
            data[3 * i:3 * i + 3] = bytes(min(255, max(0, round(v * light + grain))) for v in data[3 * i:3 * i + 3])
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "portrait", width, height, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    buffer = layer.get_buffer()
    buffer.set(Gegl.Rectangle.new(0, 0, width, height), "R'G'B' u8", bytes(data))
    buffer.flush()
    layer.update(0, 0, width, height)
    return image


def person():
    """Each part of a person, and only that one. The network is not deceived by the skin or the hair of a drawing."""
    clothes, places = {"clothes": (200, 385)}, {"eyes": (260, 180), "iris": (331, 176), "brows": (269, 159), "lips": (300, 244)}
    for name in [*clothes, *places]:
        image = portrait(True)
        run("select-parts", image, **{"face-skin": False, name: True})
        rest = {"lips": places["lips"], "wall": (40, 60)} if name in clothes else {**places, "forehead": (300, 130), "wall": (40, 60)}
        where = {**rest, name: (clothes.get(name) or places[name])}
        seen = dict(zip(where, at(image.get_selection().get_buffer(), *where.values())))
        image.delete()
        if seen[name] < 180 or max(v for other, v in seen.items() if other != name and (name, other) != ("eyes", "iris")) > 70:
            raise RuntimeError("%s: %s" % (name, seen))
    return "%d parts" % (len(places) + 1)


def liquid():
    """The controls do what they say, nothing folds, and what is far from the face does not move."""
    from nortlight_core import liquify, shaping
    image = portrait()
    everything = Gegl.Rectangle.new(0, 0, 600, 400)

    def seen(one):
        copy = one.duplicate()
        data = bytes(copy.flatten().get_buffer().get(everything, 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))
        copy.delete()
        return data

    def size(data, test):
        found = [(i % 600, i // 600) for i in range(600 * 120, 600 * 270) if test(*data[3 * i:3 * i + 3])]
        return len(found), max(p[0] for p in found) - min(p[0] for p in found) + 1
    before, told = seen(image), []

    def white(r, g, b):
        return b > 215

    def lips(r, g, b):
        return r > 160 and 55 < g < 100

    def skin(r, g, b):
        return r > 200 and 150 < g < 215
    for options, test, k, wanted in (({"eye-size": 100.0}, white, 0, 1.12), ({"mouth-width": -100.0}, lips, 1, 0.9), ({"face-width": -100.0}, skin, 1, 0.96)):
        one = image.duplicate()
        run("liquify-face", one, **options)
        layer = one.get_layers()[0]
        after = seen(one)
        change = size(after, test)[k] / size(before, test)[k]
        if len(one.get_layers()) != 2 or layer.get_width() >= 600 or (change < wanted if wanted > 1 else change > wanted):
            raise RuntimeError("%s: %.2f, %d wide" % (options, change, layer.get_width()))
        if max(abs(after[i] - before[i]) for i in range(len(before)) if not 100 < i // 3 % 600 < 500) > 1:
            raise RuntimeError("%s: the background moved" % options)
        told.append("%.2f" % change)
        one.delete()
    form, cells = liquify.Faces(image).forms[0], shaping.CELLS + 1
    for name in shaping.CONTROLS:
        for value in (-1.0, 1.0):
            across, down = form.field({name: value})
            edge = [v for n in range(cells) for line in (across, down) for v in (line[n], line[-n - 1], line[n * cells], line[n * cells + cells - 1])]
            least = min(1 + (across[i + 1] - across[i]) / form.cell for i in range(cells * cells - 1) if (i + 1) % cells), \
                min(1 + (down[i + cells] - down[i]) / form.cell for i in range(cells * (cells - 1)))
            if max(map(abs, edge)) > 1e-4 or min(least) < 0.3 or not any(across) and not any(down):
                raise RuntimeError("%s %d: edge %.5f, least %s" % (name, value, max(map(abs, edge)), least))
    image.delete()
    plain = photo()
    config = pdb.lookup_procedure("nortlight-liquify-face").create_config()
    config.set_property("smile", 50.0)
    try:
        liquify.liquify_face(plain, config)
        raise RuntimeError("it found a face in a ball")
    except ValueError:
        pass
    plain.delete()
    return ", ".join(told)


def two_faces():
    """The window keeps what each face has, and forgets it with the start values."""
    from nortlight_core import liquify, ui
    half, image = portrait(), portrait()
    image.resize(1200, 400, 600, 0)
    other = Gimp.Layer.new_from_drawable(half.get_layers()[0], image)
    half.delete()
    image.insert_layer(other, None, 0)
    config = pdb.lookup_procedure("nortlight-liquify-face").create_config()
    shown = ui.LiquifyPreview(image, None, config)

    class Event:
        x, y = 0, 0

    def choose(number):
        x, y, wide, high = list(shown.boxes())[number]
        Event.x, Event.y = x + wide / 2, y + high / 2
        shown.on_choose(None, Event)
        shown.live.stop()
        shown.update()
    config.set_property("smile", 80.0)
    shown.update()
    changed = shown.result is not shown.picture
    choose(1)
    clean = config.get_property("smile") == 0 and shown.result is shown.picture and shown.problem is None
    config.set_property("jaw", -60.0)
    shown.update()
    kept = liquify.read_values(config)
    choose(0)
    back = config.get_property("smile"), config.get_property("jaw")
    liquify.liquify_face(image, config)
    wide = image.get_layers()[0].get_width()
    choose(1)
    config.set_property("faces", "")         # what the button for the start values does
    config.set_property("jaw", 0.0)
    shown.update()
    after = liquify.read_values(config)
    shown.close()
    image.delete()
    if not (changed and clean and kept == {0: {"smile": 0.8}, 1: {"jaw": -0.6}} and back == (80.0, 0.0) and wide > 700
            and not any(after.values()) and shown.problem):
        raise RuntimeError("%s %s %s %s %d %s" % (changed, clean, kept, back, wide, after))


def leaning():
    """A wall with windows, seen by a camera that is turned, comes out straight and without empty corners."""
    from nortlight_core import leaning as tool, straight
    width, height = 900, 600
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "Wall", width, height, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    row = b"".join(bytes([70, 80, 90] if x % 90 < 40 else [210, 200, 190]) for x in range(width))
    buffer = layer.get_buffer()
    buffer.set(Gegl.Rectangle.new(0, 0, width, height), "R'G'B' u8", row * height)
    buffer.flush()
    layer.update(0, 0, width, height)
    held = (3.0, -6.0)
    tool.transform(layer, straight.inverse(straight.correction(width, height, *held, 0.0)), True)
    image.flatten()
    image.crop(700, 460, 100, 70)
    run("straighten", image)
    top = image.get_layers()[0]
    if len(image.get_layers()) != 2 or image.get_layers()[1].get_visible() or (image.get_width(), image.get_height()) != (700, 460):
        raise RuntimeError("layers: %s" % [one.get_name() for one in image.get_layers()])
    copy, seen = image.duplicate(), None
    copy.flatten()
    left = tool.study_of(copy)
    seen = left.angles("vertical")
    alpha = top.get_buffer().get(Gegl.Rectangle.new(0, 0, 700, 460), 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE)[3::4]
    copy.delete()
    image.delete()
    if not seen or abs(seen[0]) > 0.3 or abs(seen[1]) > 1.5 or min(alpha) < 255:
        raise RuntimeError("left: %s, least alpha %d" % (seen and seen[:3], min(alpha)))
    plain = photo()                          # without lines, it says so and changes nothing
    config = pdb.lookup_procedure("nortlight-straighten").create_config()
    try:
        tool.straighten(plain, config)
        raise RuntimeError("it straightened a cloud")
    except ValueError:
        pass
    config.set_property("mode", "hand")
    config.set_property("lines", json.dumps([[0.1, 0.5, 0.9, 0.55]]))
    tool.straighten(plain, config)
    count = len(plain.get_layers())
    plain.delete()
    return "left %.2f and %.2f degrees, %d layers" % (*seen[:2], count)


def layer_files():
    """Each layer in its file, as it is seen, with names that every system admits, and without covering any other file."""
    from nortlight_core import layer_files as tool
    place = os.path.join(folder, "layers")
    os.makedirs(place, exist_ok=True)
    image = Gimp.Image.new(200, 100, Gimp.ImageBaseType.RGB)

    def fill(name, shade, x, y, width, height, parent=None):
        layer = Gimp.Layer.new(image, name, width, height, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, parent, 0)
        layer.set_offsets(x, y)
        Gimp.context_set_foreground(Gegl.Color.new(shade))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
        return layer
    fill("Background", "#ffffff", 0, 0, 200, 100)
    fill("a/b: logo.png", "#ff0000", 20, 10, 40, 30)
    fill("con", "#00ff00", 180, 80, 50, 40)              # partly out of the canvas
    group = Gimp.GroupLayer.new(image, "Button")
    image.insert_layer(group, None, 0)
    fill("below", "#0000ff", 50, 50, 60, 20, group)
    fill("hidden", "#000000", 0, 0, 200, 100, group).set_visible(False)
    fill("not seen", "#000000", 0, 0, 10, 10).set_visible(False)
    images = len(Gimp.get_images())
    image.clean_all()
    for _turn in range(2):
        run("export-layers", image, folder=Gio.File.new_for_path(place), which="visible")
    if image.is_dirty():
        raise RuntimeError("the image counts as changed")
    sizes = {}
    for name in os.listdir(place):
        one = Gimp.file_load(QUIET, Gio.File.new_for_path(os.path.join(place, name)))
        sizes[name] = one.get_width(), one.get_height()
        one.delete()
    wanted = {"Background": (200, 100), "a_b_ logo": (40, 30), "_con": (50, 40), "Button": (60, 20)}
    if sizes != {name + end: size for name, size in wanted.items() for end in (".png", " (2).png")}:
        raise RuntimeError(sizes)
    if len(Gimp.get_images()) != images or tool.file_name("Logo.PNG copy") != "Logo copy" or [one.get_visible() for one in image.get_layers()][0]:
        raise RuntimeError("%d images" % (len(Gimp.get_images()) - images))
    image.delete()
    return "%d files" % len(sizes)


def bracket():
    """An image with three layers: a scene with a dark side and a light one, with less, normal and more light.

    The last one is moved, and it has something that is not in the others."""
    import random
    chance, width, height = random.Random(4), 480, 320
    blocks = [[chance.uniform(0.35, 1.0) for _x in range(62)] for _y in range(42)]
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    for name, light, dx, dy in (("less", 0.12, 0, 0), ("normal", 1.0, 0, 0), ("more", 8.0, 6, -4)):
        data = bytearray()
        for y in range(height):
            for x in range(width):
                u, v = x + dx, y + dy
                value = blocks[(v + 8) // 8][(u + 8) // 8] * (0.04 if u < 240 else 3.0) * light
                shade = round(255 * min(1.0, value) ** (1 / 2.2))
                data += bytes((255, 40, 40) if name == "more" and 60 <= u < 110 and 200 <= v < 260 else (shade, shade, shade))
        layer = Gimp.Layer.new(image, name, width, height, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        buffer = layer.get_buffer()
        buffer.set(Gegl.Rectangle.new(0, 0, width, height), "R'G'B' u8", bytes(data))
        buffer.flush()
        layer.update(0, 0, width, height)
    image.set_selected_layers([image.get_layers()[0]])       # as File > Open as layers leaves it
    return image, blocks


def exposures():
    """What is seen in only one of the photos is seen in the result, and what is only in one of them is not."""
    from nortlight_core import exposures as tool
    image, blocks = bracket()
    config = pdb.lookup_procedure("nortlight-merge-exposures").create_config()
    study = tool.Exposures.of(image, config)
    moved = [tuple(round(v, 2) for v in fit[2:]) for fit in study.fits]
    if study.failed or max(abs(a - b) for a, b in zip(moved[2] + moved[0], (6, -4, 0, 0))) > 0.7:
        raise RuntimeError("moved: %s, %s" % (moved, study.failed))
    tool.Exposures.forget()
    images = len(Gimp.get_images())
    run("merge-exposures", image)
    layer = image.get_layers()[0]
    seen = [[round(255 * v) for v in layer.get_pixel(x, y).get_rgba()[:3]] for x, y in ((85, 230), (44, 100), (444, 100))]

    def apart(first, last):
        """How much what is seen follows the real scene, from -1 to 1."""
        pairs = [(blocks[(y + 8) // 8][(x + 8) // 8], layer.get_pixel(x, y).get_rgba()[1]) for y in range(12, 180, 8) for x in range(first, last, 8)]
        means = [sum(one) / len(pairs) for one in zip(*pairs)]
        both, one, other = (sum((p[i] - means[i]) * (p[j] - means[j]) for p in pairs) for i, j in ((0, 1), (0, 0), (1, 1)))
        return both / (one * other) ** 0.5, other / len(pairs)
    dark, light = apart(20, 220), apart(260, 460)
    if min(dark[0], light[0]) < 0.8 or min(dark[1], light[1]) < 0.001 or max(seen[0]) - min(seen[0]) > 25:
        raise RuntimeError("dark %s, light %s, %s" % (dark, light, seen))
    again = tool.sources(image, config)[0]
    if len(again) != 3 or len(image.get_layers()) != 4 or len(Gimp.get_images()) != images:
        raise RuntimeError("%d photos, %d layers, %d images" % (len(again), len(image.get_layers()), len(Gimp.get_images()) - images))
    image.delete()
    image = bracket()[0]                     # the tool that only puts them in place also understands different light
    image.set_selected_layers(image.get_layers())
    run("align", image)
    places = [layer.get_offsets()[1:] for layer in image.get_layers()]
    image.delete()
    if max(abs(a - b) for a, b in zip(places[0], (6, -4))) > 1:
        raise RuntimeError("align: %s" % places)
    return "%s, %.2f, %.2f" % (moved, dark[0], light[0])


def railing():
    """The sky is seen between the bars of a railing. A white shirt and a pair of jeans under the sky are not."""
    from array import array
    from nortlight_core import skies
    columns, rows, width, height, heaven = 800, 600, 400, 300, (150, 186, 222)
    pixels = bytearray()
    for y in range(rows):
        for x in range(columns):
            color = (90, 120, 70)
            if y < 300:
                color = heaven
            elif y < 420 and 60 <= x < 260:
                color = (20, 60, 70) if x % 10 < 3 else heaven                       # the railing
            elif 310 <= y < 420 and 330 <= x < 480:
                color = (244, 246, 250) if y > 330 else (25, 28, 45)                 # the shirt
            elif y < 420 and 550 <= x < 750:
                color = (120, 154, 192) if (x * 7 + y * 13) % 11 else (150, 184, 220)   # the jeans
            pixels.extend(color)
    small = [[0.0] * (width * height) for _c in range(3)]
    for y in range(rows):
        for x in range(columns):
            for c in range(3):
                small[c][y // 2 * width + x // 2] += pixels[3 * (y * columns + x) + c] / 255 / 4
    found = [float(i // width < 150) for i in range(width * height)]
    places, blue, _front, _back = skies.behind(bytes(pixels), columns, rows, found, array("f", [v / 255 for v in heaven] * (width * height)),
                                               small, width, height)

    def share(cells, x, y, wide, high):
        return sum(bool(cells[j * width + i]) for j in range(y, y + high) for i in range(x, x + wide)) / (wide * high)
    told = [round(v, 2) for v in (share(places, 35, 155, 90, 45), share(places, 160, 150, 90, 65), share(places, 270, 150, 110, 65),
                                  share(blue, 280, 155, 90, 50), share(blue, 35, 155, 90, 45))]
    if told[0] < 0.9 or max(told[1:3]) > 0.02 or told[3] < 0.9 or told[4] > 0.05:
        raise RuntimeError("railing, shirt, jeans: %s" % told)
    return str(told)


def heaven(simple):
    """The sky is selected and replaced, not what is in front of it, and a pixel that is half sky takes half of the new one."""
    from nortlight_core import networks, skies
    from nortlight_core.cutout import files_folder
    if simple and networks.is_ready(files_folder(), "sky"):
        return "the network is already here"
    image = photo()
    layer = image.get_layers()[0]
    # Blades of grass, one pixel of each four, half green and half sky. And a wire far from everything.
    for shade, area in [("#658786", (x, 254, 1, 6)) for x in range(20, 180, 4)] + [("#202428", (440, 40, 160, 1))]:
        image.select_rectangle(Gimp.ChannelOps.REPLACE, *area)
        Gimp.context_set_foreground(Gegl.Color.new(shade))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)
    places = [(60, 60), (560, 150), (300, 200), (60, 330), (22, 256), (100, 256), (560, 40)]
    run("select-sky", image)
    chosen = image.get_selection().get_buffer()
    share = [bytes(chosen.get(Gegl.Rectangle.new(x, y, 1, 1), 1.0, "Y u8", Gegl.AbyssPolicy.NONE))[0] for x, y in places]
    if min(share[:2]) < 230 or share[4] < 190 or max(share[2:4] + share[6:]) > 40 or not 60 < share[5] < 200:
        raise RuntimeError("selected: %s" % share)
    other = Gimp.Image.new(300, 200, Gimp.ImageBaseType.RGB)
    new = Gimp.Layer.new(other, "sky", 300, 200, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    other.insert_layer(new, None, 0)
    Gimp.context_set_foreground(Gegl.Color.new("#ff9040"))
    new.edit_fill(Gimp.FillType.FOREGROUND)
    path = Gio.File.new_for_path(os.path.join(folder, "other%d.png" % simple))
    Gimp.file_save(QUIET, other, path, None)
    other.delete()
    image.select_rectangle(Gimp.ChannelOps.REPLACE, 5, 5, 20, 20)
    count = len(Gimp.get_images())
    run("replace-sky", image, photo=path)
    group = image.get_layers()[0]
    copy = image.duplicate()
    data = copy.flatten().get_buffer()
    seen = [list(bytes(data.get(Gegl.Rectangle.new(x, y, 1, 1), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))) for x, y in places]
    copy.delete()
    if any(abs(a - b) > 6 for i in (0, 1) for a, b in zip(seen[i], (255, 144, 64))) or seen[2][0] < 120 or seen[2][1] > 70 or seen[3][1] < 90:
        raise RuntimeError("replaced: %s" % seen)
    if seen[5][2] > 100 or not 120 < seen[5][0] < 235:
        raise RuntimeError("the old sky is still in the grass: %s" % seen[5])
    if len(group.get_children()) != 3 or not all(one.get_mask() for one in group.get_children()) or len(Gimp.get_images()) != count \
            or Gimp.Selection.bounds(image)[2:] != (5, 5, 25, 25):
        raise RuntimeError("%s, %d images" % ([one.get_name() for one in group.get_children()], len(Gimp.get_images()) - count))
    image.delete()
    return "%s, %s" % (share, seen[5])


def zones():
    """A look on the subject or on the background. The selection of the user stays."""
    from nortlight_core.cutout import look_on
    ball, ground = (300, 200), (60, 330)
    told = []
    for zone, selected, wanted in (("selection", False, (True, True)), ("subject", False, (True, False)), ("background", False, (False, True)),
                                   ("selection", True, (False, True)), ("all", True, (True, True)), ("subject", True, (True, False))):
        image = photo()
        if selected:
            image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 260, 150, 140)
        before, chosen = colors_of(image, ball, ground), Gimp.Selection.bounds(image)[1:]
        layers = len(image.get_layers())
        look_on(image, {"bw": 100}, "x", 100, zone)
        after = colors_of(image, ball, ground)
        gray = tuple(a != b and max(a) - min(a) < 4 for a, b in zip(after, before))
        if gray != wanted or Gimp.Selection.bounds(image)[1:] != chosen or image.get_channels() or len(image.get_layers()) != layers + 1:
            raise RuntimeError("%s %s: %s %s" % (zone, selected, before, after))
        told.append(zone)
        image.delete()
    image = photo()
    run("looks", image, look="Classic B&W", apply_to="background")
    red = colors_of(image, ball)[0]
    image.delete()
    if red[0] - red[2] < 60:
        raise RuntimeError("looks: %s" % red)
    return ", ".join(told)


def whole_shadows():
    """GIMP can close if a shadow is moved part of a pixel."""
    from nortlight_core import engine, styles
    count = 0
    for style in styles.STYLES:
        for size, scale in ((20.0, 0.867), (33.0, 1.0), (1.0, 0.3)):
            image = photo()
            config = pdb.lookup_procedure("nortlight-layer-style").create_config()
            config.set_property("style", style)
            config.set_property("size", size)
            engine.preview_scale = scale
            try:
                styles.layer_style(image, config)
            finally:
                engine.preview_scale = 1.0
            for f in image.get_layers()[0].get_filters():
                options = f.get_config()
                for axis in ("x", "y"):
                    if options.find_property(axis):
                        count += 1
                        if options.get_property(axis) % 1:
                            raise RuntimeError("%s %s: %s" % (style, axis, options.get_property(axis)))
            image.delete()
    return "%d distances" % count


def two_ranges():
    """Both ranges change, each one only its colors, and as if they had been measured in the first photo."""
    image = photo()
    ball, sky = ((290, 190), (20, 20)), ((20, 20), (20, 20))
    before = [seen(image, *place) for place in (ball, sky)]
    run("selective", image, range="reds", cyan=60.0, ranges=json.dumps({"blues": [0, 0, 60, 0]}))
    after = [seen(image, *place) for place in (ball, sky)]
    names = [layer.get_name() for layer in image.get_layers() if layer.is_group()]
    image.delete()
    if len(names) != 2 or not after[0][0] < before[0][0] - 20 or not after[1][2] < before[1][2] - 5 or abs(after[1][0] - before[1][0]) > 2:
        raise RuntimeError("%s %s %s" % (names, before, after))
    return "%s -> %s" % (before, after)


def chosen(image):
    """The selection, one byte per pixel."""
    area = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
    return bytes(image.get_selection().get_buffer().get(area, 1.0, "Y' u8", Gegl.AbyssPolicy.NONE))


def both_sides():
    """What is blurred is the opposite of what is in focus, and an action recorded before 2.2 still asks for the subject."""
    found = {}
    for name, options in (("sharp", {}), ("blurred", {"area": "blurred"}), ("subject", {"mode": "subject"})):
        image = photo()
        run("focus-area", image, **options)
        found[name] = chosen(image)
        image.delete()
    apart = sum(abs(a + b - 255) for a, b in zip(found["sharp"], found["blurred"])) / len(found["sharp"])
    parts = {name: round(sum(v) / len(v) / 255, 2) for name, v in found.items()}
    if apart > 2 or found["subject"] == found["sharp"] or not 0 < parts["subject"] < 1:
        raise RuntimeError("%s, %.1f apart" % (parts, apart))
    return str(parts)


def without_networks():
    """Whoever does not want the download, or cannot use it, gets a subject too."""
    from nortlight_core import cutout
    folder, cutout.files_folder = cutout.files_folder, lambda: os.path.join(os.path.dirname(__file__), "nothing")
    image = photo()
    try:
        run("select-subject", image)
        part = sum(chosen(image)) / 255 / (image.get_width() * image.get_height())
    finally:
        cutout.files_folder = folder
        image.delete()
    if not 0 < part < 1:
        raise RuntimeError("%.2f of the photo" % part)
    return "%.2f of the photo" % part


def soft_edges():
    """Next to a bright area, clarity darkens a gray, but does not turn it into black."""
    from nortlight_core import engine
    found = []
    for use in (lambda image: run("clarity", image, amount=100.0), lambda image: engine.apply_look(image, {"clarity": 100}, "x")):
        image = Gimp.Image.new(600, 400, Gimp.ImageBaseType.RGB)
        layer = Gimp.Layer.new(image, "edge", 600, 400, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        layer.get_buffer().set(Gegl.Rectangle.new(0, 0, 600, 400), "R'G'B' u8", (bytes([90] * 900) + bytes([190] * 900)) * 400)
        layer.update(0, 0, 600, 400)
        image.set_selected_layers([layer])
        use(image)
        whole = Gimp.Layer.new_from_visible(image, image, "seen").get_buffer()
        line = list(whole.get(Gegl.Rectangle.new(0, 200, 600, 1), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE))[1::3]
        image.delete()
        found.append((line[10], min(line[:300]), max(line[300:]), line[-10]))
        far, dark, light, end = found[-1]
        if not 45 < dark < 80 or not 195 < light < 215 or abs(far - 90) > 2 or abs(end - 190) > 2:
            raise RuntimeError(str(found))
    return str(found)


def bars():
    """What is left to see of the photo: (from, to), of the height, or of the width if the bars are at the sides."""
    from nortlight_core import tools
    found = []
    for size, asked, wanted in (((600, 400), {}, (74, 326)), ((400, 600), {}, (216, 384)), ((400, 600), {"position": 100.0}, (0, 167)),
                                ((400, 600), {"position": -100.0}, (433, 600)), ((400, 600), {"format": "thin"}, (77, 523)),
                                ((400, 600), {"format": "thin", "position": 50.0}, (38, 485)), ((900, 300), {}, (92, 808)),
                                ((900, 300), {"position": 100.0}, (183, 900))):
        image = Gimp.Image.new(*size, Gimp.ImageBaseType.RGB)
        layer = Gimp.Layer.new(image, "white", *size, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        layer.fill(Gimp.FillType.WHITE)
        image.set_selected_layers([layer])
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 5, 5, 20, 20)       # the bars ignore it, and it stays
        run("cinema-bars", image, **asked)
        kept = Gimp.Selection.bounds(image)[2:]
        whole = Gimp.Layer.new_from_visible(image, image, "seen").get_buffer()
        wide = size[0] == 900
        line = whole.get(Gegl.Rectangle.new(0, size[1] // 2, size[0], 1) if wide else Gegl.Rectangle.new(size[0] // 2, 0, 1, size[1]),
                         1.0, "Y u8", Gegl.AbyssPolicy.NONE)
        light = [i for i, v in enumerate(line) if v > 128]
        image.delete()
        found.append((light[0], light[-1] + 1))
        if len(light) != light[-1] + 1 - light[0] or max(abs(a - b) for a, b in zip(found[-1], wanted)) > 1 or tuple(kept) != (5, 5, 25, 25):
            raise RuntimeError("%s %s: %s instead of %s, selection %s" % (size, asked, found[-1], wanted, kept))
    for size, before, after in (((400, 600), "239", "thin"), ((600, 400), "thin", "239"), ((600, 400), "185", "185"), ((400, 400), "200", "200")):
        image = Gimp.Image.new(*size, Gimp.ImageBaseType.RGB)
        config = pdb.lookup_procedure("nortlight-cinema-bars").create_config()
        config.set_property("format", before)
        config.set_property("position", 30.0)
        tools.PREPARE["cinema-bars"](image, config)
        image.delete()
        if (config.get_property("format"), config.get_property("position")) != (after, 0.0):
            raise RuntimeError("%s starts with %s" % (size, config.get_property("format")))
    return str(found)


def seen(image, place, size):
    """The mean color of a rectangle, from 0 to 255."""
    layer = Gimp.Layer.new_from_visible(image, image, "seen")
    data = layer.get_buffer().get(Gegl.Rectangle.new(*place, *size), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.NONE)
    return [round(sum(data[c::3]) / (len(data) / 3)) for c in range(3)]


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
        for kept in (ui.Healing.ready, ui.Skin.ready):
            if kept:
                kept.close()
        image.delete()
        return said
    for name in ("light", "warp-text", "opentype", "shape", "layer-style", "puppet-warp", "blend-if", "remove-background", "select-subject", "select-object",
                 "subject-blur", "depth-blur", "reduce-noise", "enlarge", "patch", "content-move", "smooth-skin", "select-sky",
                 "replace-sky", "content-scale", "straighten", "select-parts", "liquify-face"):
        check("window " + name, lambda: preview(name))

    def exposed():
        image = bracket()[0]
        config = pdb.lookup_procedure("nortlight-merge-exposures").create_config()
        shown = ui.PREVIEWS["merge-exposures"](image, tools.TOOLS["merge-exposures"][2], config)
        shown.live.stop()
        shown.live.draw_final()
        said = shown.problem, len(shown.strip.get_children()), shown.result is not shown.before
        shown.close()
        ui.Exposures.forget()
        image.delete()
        if said != (None, 3, True):
            raise RuntimeError(said)
        return "3 photos"
    check("window merge-exposures", exposed)
    check("window merge-exposures alone", lambda: preview("merge-exposures"))

    def after_another():
        """The preview starts from what is seen, with the adjustments made before."""
        for first, options in (("bw-color", {}), ("selective", {"range": "neutrals", "cyan": 60.0}), ("light", {"exposure": 60.0})):
            image = photo()
            run(first, image, **options)
            wanted = ui.small_copy(image, 300)
            config = pdb.lookup_procedure("nortlight-light").create_config()
            shown = ui.ToolPreview(image, tools.TOOLS["light"][2], config)
            shown.live.stop()
            shown.live.draw_final()
            pictures = [shown.before, shown.picture.get_pixbuf(), ui.enlarge(ui.thumbnail(wanted), shown.before)]
            values = [[sum(p.get_pixels()[c::p.get_n_channels()]) / (p.get_width() * p.get_height()) for c in range(3)] for p in pictures]
            shown.close()
            wanted.delete()
            image.delete()
            if max(abs(a - b) for one in values[:2] for a, b in zip(one, values[2])) > 4:
                raise RuntimeError("%s: %s" % (first, values))
    check("preview after another", after_another)

    def interrupted(name):
        """A tool that is stopped again and again, as when somebody paints without waiting, ends up the same, and leaves nothing open."""
        from nortlight_core import pauses
        image, strokes = photo(), [{"keep": True, "size": 0.05, "points": [[0.3, 0.3], [0.4, 0.5]]}, {"keep": True, "size": 0.04, "points": [[0.7, 0.6]]}]
        before = {one.get_id() for one in Gimp.get_images()}
        config = pdb.lookup_procedure("nortlight-" + name).create_config()
        if name == "content-move":
            config.set_property("horizontal", 30.0)
        often, count = pauses.EVERY, [0, 0]
        pauses.EVERY = 0.0

        def turn():
            count[0] += 1
            if count[1] and count[0] >= count[1] and not pauses.kept:
                raise pauses.Stopped

        def draw(shown, most=0):
            count[:], pauses.turn = [0, most], turn
            try:
                shown.live.draw_final()
            except pauses.Stopped:
                shown.live.forget()
            finally:
                pauses.turn = None
                shown.live.stop()
            more = getattr(shown, "more", 0)
            if more:                         # the patch goes thing by thing
                GLib.source_remove(more)
                shown.more = 0
                if not most:
                    draw(shown)
            return count[0]

        try:
            pictures, total = [], 0
            for stops in ((), (0.1, 0.4, 0.8)):
                shown = ui.PREVIEWS[name](image, tools.TOOLS[name][2], config)
                shown.live.stop()
                shown.change([dict(one) for one in strokes])
                shown.live.stop()
                for part in stops:
                    draw(shown, max(1, int(total * part)))
                total = max(total, draw(shown))
                pictures.append(shown.shade.get_pixels() if shown.shade else shown.note.get_text())
                shown.close()
                for kept in (ui.Healing.ready, ui.Skin.ready):
                    if kept:
                        kept.close()
                ui.Healing.ready = ui.Skin.ready = None
        finally:
            pauses.EVERY, pauses.turn = often, None
        left = {one.get_id() for one in Gimp.get_images()} - before
        image.delete()
        if pictures[0] != pictures[1] or left:
            raise RuntimeError("different: %s, left open: %d" % (pictures[0] != pictures[1], len(left)))
        return "%d pauses" % total
    for name in ("quick-select", "focus-area", "select-subject", "patch", "content-move"):
        check("interrupted " + name, lambda: interrupted(name))

    def in_a_hurry():
        """Painting while the patch works: it has to get to the end."""
        image, painted, start = photo(), [], time.monotonic()
        shown = ui.PREVIEWS["patch"](image, tools.TOOLS["patch"][2], pdb.lookup_procedure("nortlight-patch").create_config())

        def paint():
            painted.append({"keep": True, "size": 0.03, "points": [[0.2 + 0.15 * len(painted), 0.4]]})
            shown.change(list(painted))
            return len(painted) < 4
        GLib.timeout_add(120, paint)
        while time.monotonic() - start < 60 and (len(painted) < 4 or shown.live.busy or shown.more):
            Gtk.main_iteration_do(False)
        done, took = len(shown.healing.steps), time.monotonic() - start
        shown.close()
        ui.Healing.ready.close()
        ui.Healing.ready = None
        image.delete()
        if done != 4:
            raise RuntimeError("%d of 4 in %.1f s" % (done, took))
        return "%.1f s" % took
    check("patch in a hurry", in_a_hurry)

    def lab():
        """Colors by hand and with a click, and a zone, as with the mouse."""
        from gi.repository import Gdk
        image = photo()
        window = ui.LooksLab(image)
        window.live.stop()
        while Gtk.events_pending():
            Gtk.main_iteration()
        width, height = window.before.get_width(), window.before.get_height()
        chosen = []
        window.mixing = True
        for x, y in ((0.5, 0.5), (0.1, 0.2), (0.1, 0.9)):
            event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
            event.button.button = 1
            event.button.x = (window.photo.get_allocated_width() - width) / 2 + x * width
            event.button.y = (window.photo.get_allocated_height() - height) / 2 + y * height
            window.on_photo(window.photo, event.button)
            chosen.append(window.color)
        window.mixer["lum"].set_value(40)
        window.samples["red"].set_active(True)
        other = window.mixer["lum"].get_value()
        window.mixer["sat"].set_value(-100)

        def shown(spot):
            window.update_preview()
            pixels, place = window.after.get_pixels(), int(spot[1] * height) * window.after.get_rowstride() + int(spot[0] * width) * window.after.get_n_channels()
            return max(pixels[place:place + 3]) - min(pixels[place:place + 3])
        gray = shown((0.5, 0.5))
        window.zones.set_active_id("background")
        red = shown((0.5, 0.5))
        recipe, zone = dict(window.recipe), window.zone
        window.on_reset()
        left = window.mixer["sat"].get_value(), any(window.recipe[c + "_lum"] for c in window.samples)
        window.close_lab()
        image.delete()
        if chosen != ["red", "blue", "yellow"] or other or (recipe["yellow_lum"], recipe["red_sat"], zone) != (40, -100, "background"):
            raise RuntimeError("%s %s %s" % (chosen, other, zone))
        if gray > 25 or red < 100 or left != (0, False):
            raise RuntimeError("%s %s %s" % (gray, red, left))
        return ", ".join(chosen)
    check("looks lab", lab)

    def closer():
        """From closer, the selection and the marks are where they were."""
        from nortlight_core.focus import resample
        told = []
        for name in ("quick-select", "focus-area", "select-subject", "remove-background", "select-sky", "smooth-skin", "patch", "content-move", "subject-blur",
                     "replace-sky"):
            image = photo()
            config = pdb.lookup_procedure("nortlight-" + name).create_config()
            shown = ui.PREVIEWS[name](image, tools.TOOLS[name][2], config)
            shown.live.stop()
            ball = [{"keep": True, "size": 0.02, "points": [[0.5, 0.5]]}]
            if name in ("quick-select", "smooth-skin"):
                shown.change(ball)
            shown.live.stop()
            whole = shown.exact() if name in ("quick-select", "focus-area", "select-subject", "remove-background", "select-sky") else None
            shown.zoom(1.5, 0.3 * shown.w, 0.3 * shown.h)
            if shown.picture is not shown.first[0] or shown.live.busy or not shown.moving:
                raise RuntimeError("%s: it does not wait until it is still" % name)
            shown.settle()
            shown.live.stop()

            class Event:
                x, y = shown.at(0.42, 0.55)
            if max(abs(a - b) for a, b in zip(shown.place(Event), (0.42, 0.55))) > 0.001 or shown.times != 1.5:
                raise RuntimeError("%s: %s" % (name, shown.place(Event)))
            if whole:
                near, wanted = shown.exact(), resample(whole, shown.w, shown.h, shown.w, shown.h, shown.part())
                apart = sum(abs(a - b) for a, b in zip(near, wanted)) / len(near)
                if apart > 6:
                    raise RuntimeError("%s: the selection moved, %.1f" % (name, apart))
                told.append("%.1f" % apart)
            shown.change(ball)
            shown.live.stop()
            shown.final()
            shown.zoom(0)
            shown.settle()
            if shown.times != 1 or shown.picture is not shown.first[0]:
                raise RuntimeError("%s: not whole again" % name)
            shown.close()
            for kept in (ui.Healing.ready, ui.Skin.ready):
                if kept:
                    kept.close()
            image.delete()
        return ", ".join(told)
    check("windows from closer", closer)

    def ranges():
        """Changing from one color range to another, as with the mouse."""
        image = photo()
        config = pdb.lookup_procedure("nortlight-selective").create_config()
        shown = ui.PREVIEWS["selective"](image, tools.TOOLS["selective"][2], config)
        shown.live.stop()

        def inks():
            return [config.get_property(ink) for ink in ("cyan", "magenta", "yellow", "black")]
        told = []
        for name, value, magenta in (("reds", [0, 0, 0, 0], 40.0), ("blues", [0, 0, 0, 0], -30.0), ("reds", [0, 40, 0, 0], 50.0),
                                     ("blues", [0, -30, 0, 0], 0.0), ("greens", [0, 0, 0, 0], 0.0), ("reds", [0, 50, 0, 0], 50.0)):
            config.set_property("range", name)
            if inks() != value:
                raise RuntimeError("%s: %s instead of %s" % (name, inks(), value))
            config.set_property("magenta", magenta)
            told.append(shown.changed.get_text())
        kept = json.loads(config.get_property("ranges"))
        for name in ("range", "cyan", "magenta", "yellow", "black", "ranges"):         # what Reset does
            config.set_property(name, config.find_property(name).default_value if name != "range" else "reds")
        left = json.loads(config.get_property("ranges")), inks()
        shown.close()
        image.delete()
        if kept != {"reds": [0, 50, 0, 0]} or left != ({}, [0, 0, 0, 0]) or told[1].count(",") != 1:
            raise RuntimeError("%s %s %s" % (kept, left, told))
        return told[1]
    check("ranges of selective", ranges)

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
