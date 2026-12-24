# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Less noise, and larger photos, with small neural networks that go over the whole photo piece by piece.

Noise: FFDNet (Zhang et al., 2018; MIT). Size: the general and light version of Real-ESRGAN (Wang et al., 2021;
BSD-3-Clause), corrected so that the result, made small again, is the original photo. See networks.py.
"""
import time
from array import array

from gi.repository import Gegl, Gimp

from . import networks
from .cutout import explain, files_folder, need
from .engine import add_mask, empty_copy, stamp_visible, visible_copy, without_selection
from .i18n import _

FORM, NUMBER = "R'G'B' float", 12            # bytes per pixel
LARGEST = 16e6                               # pixels of a photo that can still be made larger


def pieces(width, height, size):
    for top in range(0, height, size):
        for left in range(0, width, size):
            yield left, top, min(size, width - left), min(size, height - top)


def even(n):
    return n + n % 2


# The last run of go_over: seconds, the work it did and how it cut the photo. A preview uses it to say how long the
# whole photo will take: only the network's own work is measured, not getting the piece ready or showing it.
last_run = {}


def work(width, height, size, edge):
    """How many pixels the network reads for a photo of this size, joints included."""
    return sum((even(w) + 2 * edge) * (even(h) + 2 * edge) for _left, _top, w, h in pieces(width, height, size))


def estimate(width, height):
    """Seconds for the whole photo, from the last run, or None."""
    if not last_run.get("work"):
        return None
    return last_run["seconds"] * work(width, height, last_run["size"], last_run["edge"]) / last_run["work"]


def go_over(name, source, target, options, size, edge, times=1, progress=None, number=0):
    """Run a network over a layer, and leave the result in another one, that many times larger.

    Each piece is read with some pixels around it, so that the joints do not show. number: which file of that tool.
    """
    net = networks.network(files_folder(), name, number)
    read, write = source.get_buffer(), target.get_buffer()
    todo = list(pieces(source.get_width(), source.get_height(), size))
    start = time.time()
    try:
        for i, (left, top, wide, high) in enumerate(todo):
            across, down = even(wide) + 2 * edge, even(high) + 2 * edge
            photo = array("f")
            photo.frombytes(bytes(read.get(Gegl.Rectangle.new(left - edge, top - edge, across, down), 1.0, FORM, Gegl.AbyssPolicy.CLAMP)))
            given = {"photo": ((1, down, across, 3), photo), **{key: ((1,), array("f", [value])) for key, value in options.items()}}
            result = memoryview(net.run(given, {"result": across * down * 3 * times * times})[0])
            line, first = across * times * NUMBER, edge * times * NUMBER
            data = b"".join(result[y * line + first:y * line + first + wide * times * NUMBER] for y in range(edge * times, (edge + high) * times))
            write.set(Gegl.Rectangle.new(left * times, top * times, wide * times, high * times), FORM, data)
            if progress:
                progress((i + 1) / len(todo))
    except networks.Problem as e:
        raise ValueError(explain(e)) from None
    last_run.update(seconds=time.time() - start, work=work(source.get_width(), source.get_height(), size, edge), size=size, edge=edge)
    write.flush()
    target.update(0, 0, target.get_width(), target.get_height())


def blank_like(layer, image, name, times=1):
    return Gimp.Layer.new(image, name, layer.get_width() * times, layer.get_height() * times, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)


def join(image, layer):
    """Merge a result with what it was made from, below it: what was transparent stays so."""
    layer.set_composite_mode(Gimp.LayerCompositeMode.CLIP_TO_BACKDROP)
    return image.merge_down(layer, Gimp.MergeType.CLIP_TO_BOTTOM_LAYER)


def measure_noise(layer):
    """How strong the noise is, from 0 to 100 as in the dialog. In the plainest parts, small changes are only noise.

    JPEG files hide the finest noise, but not the one that remains at half the size.
    """
    return min(100, round(1.7 * max(plain_changes(layer, 1), 2 * plain_changes(layer, 2)) * 255 / 50 * 100))


def plain_changes(layer, k):
    """k: how many times smaller the photo is looked at."""
    width, height, side = layer.get_width(), layer.get_height(), 32
    buffer, found, wide = layer.get_buffer(), [], side * k
    if min(width, height) < wide:
        return 0.0
    for j in range(12):
        for i in range(12):
            area = Gegl.Rectangle.new((width - wide) * i // 11, (height - wide) * j // 11, wide, wide)
            v = networks.floats(bytes(buffer.get(area, 1.0, "Y' float", Gegl.AbyssPolicy.CLAMP)))
            if k == 2:
                v = [(v[y + x] + v[y + x + 1] + v[y + wide + x] + v[y + wide + x + 1]) / 4
                     for y in range(0, wide * wide, 2 * wide) for x in range(0, wide, 2)]
            if not 0.04 < sum(v) / len(v) < 0.96:            # burnt or black: the noise does not show there
                continue
            total = 0.0
            for y in range(1, side - 1):
                a, b, c = v[(y - 1) * side:y * side], v[y * side:(y + 1) * side], v[(y + 1) * side:(y + 2) * side]
                total += sum(abs(a[x - 1] + a[x + 1] + c[x - 1] + c[x + 1] - 2 * (a[x] + b[x - 1] + b[x + 1] + c[x]) + 4 * b[x]) for x in range(1, side - 1))
            found.append(total * 0.2089 / (side - 2) ** 2)   # Immerkaer, 1996
    return sorted(found)[len(found) // 5] if found else 0.0


def load_noise(image, config):
    copy, photo = visible_copy(image)
    try:
        config.set_property("strength", float(max(5, measure_noise(photo))))
    finally:
        copy.delete()


def reduce_noise(image, config):
    need("noise")
    with without_selection(image):
        layer = stamp_visible(image, _("Less noise"))
        clean = blank_like(layer, image, _("Less noise"))
        image.insert_layer(clean, layer.get_parent(), image.get_item_position(layer))
        go_over("noise", layer, clean, {"strength": config.get_property("strength") / 100.0 * 50 / 255}, 512, 16, progress=Gimp.progress_update)
        layer = join(image, clean)
        layer.set_name(_("Less noise"))
        if config.get_property("only") == "color":
            layer.set_mode(Gimp.LayerMode.LCH_COLOR)
    add_mask(image, layer)
    image.set_selected_layers([layer])


def enlarged(image, times, detail, progress=None):
    """A new image, that many times larger, with all that is seen in one layer."""
    copy, photo = visible_copy(image, flat=False)
    result = empty_copy(image)
    try:
        width, height = photo.get_width(), photo.get_height()
        # 2 times has its own network; 3 times is made 4 times larger, then smaller.
        k, number = (2, 1) if times == 2 else (4, 0)
        layer = blank_like(photo, result, _("Larger photo"), k)
        result.insert_layer(layer, None, 0)
        go_over("enlarge", photo, layer, {"detail": detail}, 256, 12, k, progress, number)
        if photo.has_alpha() and bytes(photo.get_buffer().get(Gegl.Rectangle.new(0, 0, width, height), 1.0, "A u8", Gegl.AbyssPolicy.NONE)).count(255) < width * height:
            below = Gimp.Layer.new_from_drawable(photo, result)
            result.insert_layer(below, None, 1)
            below.scale(k * width, k * height, False)
            layer = join(result, layer)
        if times != k:
            layer.scale(times * width, times * height, False)
        result.resize(times * width, times * height, 0, 0)
        layer.set_offsets(0, 0)
        layer.set_name(_("Larger photo"))
        _ok, across, down = image.get_resolution()
        result.set_resolution(across * times, down * times)      # on paper it keeps its size
    except BaseException:
        result.delete()
        raise
    finally:
        copy.delete()
    result.undo_enable()
    return result


def enlarge(image, config):
    need("enlarge")
    if image.get_width() * image.get_height() > LARGEST:
        raise ValueError(_("This photo is already large. This tool is for photos of up to %d megapixels.") % (LARGEST / 1e6))
    result = enlarged(image, int(config.get_property("times")), config.get_property("detail") / 100.0, Gimp.progress_update)
    Gimp.Display.new(result)


REBUILD_TOOLS = {
    "reduce-noise": ("Retouch", "Reduce noise...", reduce_noise, "Cleans the grain of photos taken with little light"),
    "enlarge": ("Workflow", "Enlarge photo...", enlarge, "Opens a larger and sharper copy of the photo"),
}
REBUILD_ARGUMENTS = {
    "reduce-noise": [("scale", "strength", "Strength", 1, 100, 25),
                     ("choice", "only", "Clean", {"all": "Grain and color", "color": "Only the spots of color"}, "all")],
    "enlarge": [("choice", "times", "New size", {"2": "2 times", "3": "3 times", "4": "4 times"}, "2"), ("scale", "detail", "Detail", 0, 100, 60)],
}
