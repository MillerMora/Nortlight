# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blur that grows with the distance, like the one of a camera.

Depth Anything V2, Small (Yang et al., 2024; Apache-2.0) says how far each part of a photo is. See networks.py.
"""
import json
from array import array

from gi.repository import Gimp

from . import engine, networks
from .cutout import blurred_behind, explain, files_folder, need, reach_of
from .engine import mask_value, visible_copy, without_selection
from .i18n import _
from .selections import layer_of, photo_bytes

SIDE, STEPS = 518, 4
known = {}                                   # the depth of the photo of an open dialog, so as not to look again


def depth_of(image):
    """How near each point of a grid of 518 x 518 is: 0 the farthest, 1 the nearest."""
    if "depth" in known:
        return known["depth"]
    copy, _photo = visible_copy(image)
    try:
        copy.scale(SIDE, SIDE)
        pixels = array("f", [v / 255.0 for v in bytes(photo_bytes(copy.get_layers()[0]))])
        far = networks.floats(networks.network(files_folder(), "depth").run({"photo": ((1, SIDE, SIDE, 3), pixels)}, {"select_36": SIDE * SIDE})[0])
    except networks.Problem as e:
        raise ValueError(explain(e)) from None
    finally:
        copy.delete()
    low, high = min(far), max(far)
    span = max(1e-6, high - low)
    return [(v - low) / span for v in far]


def spot_of(config):
    try:
        x, y = json.loads(config.get_property("spot") or "[0.5, 0.55]")
        return min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y)))
    except (ValueError, TypeError):
        return 0.5, 0.55


def blur_map(depth, spot, sharp):
    """How blurred each point is (0-1). sharp: how much depth in front of and behind the chosen point stays in focus."""
    x, y = min(SIDE - 1, int(spot[0] * SIDE)), min(SIDE - 1, int(spot[1] * SIDE))
    near = sorted(depth[j * SIDE + i] for j in range(max(0, y - 4), min(SIDE, y + 5)) for i in range(max(0, x - 4), min(SIDE, x + 5)))
    focus = near[len(near) // 2]
    margin = 0.02 + 0.3 * sharp
    rest = max(0.15, max(focus, 1.0 - focus) - margin)
    return [min(1.0, max(0.0, abs(v - focus) - margin) / rest) for v in depth]


def depth_blur(image, config):
    need("depth")
    blur = blur_map(depth_of(image), spot_of(config), config.get_property("sharp") / 100.0)
    radius, lights = reach_of(image, config.get_property("amount")), config.get_property("lights") / 100.0
    width, height = image.get_width(), image.get_height()

    def gray(bench, fn):
        layer = layer_of(bench, [bytes(round(255 * mask_value(min(1.0, max(0.0, fn(v))))) for v in blur)] * 3, SIDE, SIDE)
        engine.stretch(layer, width, height)
        return layer
    with without_selection(image):
        bench, photo = visible_copy(image)
        try:
            for step in range(1, STEPS + 1):
                # Each layer is blurred more than the one before, and shows only from its distance on.
                away = gray(bench, lambda v: (v * STEPS - step + 1.6) / 0.6)
                layer = blurred_behind(bench, photo, away, radius * step / STEPS, lights)
                show = gray(bench, lambda v: v * STEPS - step + 1)
                layer.add_mask(show.create_mask(Gimp.AddMaskType.COPY))
                bench.remove_layer(show)
                Gimp.progress_update(step / (STEPS + 1))
            layer = Gimp.Layer.new_from_visible(bench, image, _("Depth blur"))
        finally:
            bench.delete()
        image.insert_layer(layer, None, 0)
        layer.set_composite_mode(Gimp.LayerCompositeMode.CLIP_TO_BACKDROP)       # nothing appears where the photo is transparent
    image.set_selected_layers([layer])


DEPTH_TOOLS = {"depth-blur": ("Effects", "Depth blur...", depth_blur, "Blurs more what is farther from the point you choose, like a camera")}
DEPTH_ARGUMENTS = {"depth-blur": [("scale", "amount", "Amount of blur", 1, 100, 35), ("scale", "sharp", "How much stays in focus", 0, 100, 20),
                                  ("scale", "lights", "Bright lights", 0, 100, 20), ("memo", "spot", "Point in focus")]}
