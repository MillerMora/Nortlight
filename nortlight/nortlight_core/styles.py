# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Layer styles: ready-made stacks of GIMP's own effects, editable from the fx icon."""
from gi.repository import Gimp

from . import engine
from .engine import add_filter, color, picked_color
from .i18n import _

STYLES = {"shadow": "Drop shadow", "stroke": "Stroke", "glow": "Outer glow", "inner-glow": "Inner glow",
          "inner-shadow": "Inner shadow", "bevel": "Bevel", "long-shadow": "Long shadow", "overlay": "Color overlay",
          "sticker": "Sticker", "neon": "Neon", "retro": "Retro title", "gold": "Gold"}
OWN_OPACITY = {"gegl:dropshadow": 1.0, "gegl:inner-glow": 1.2}
MARK = "Nortlight: "                         # how our effects are told apart from the user's


def whole(distance):
    """A shadow that is moved part of a pixel can close GIMP: GEGL damages its own copy of the picture (seen in 3.2.2 and 3.2.8)."""
    return float(max(1, round(distance))) if distance else 0.0


def layer_style(image, config):
    selected = image.get_selected_layers()
    if not selected:
        raise ValueError(_("Select one layer."))
    style, opacity = config.get_property("style"), config.get_property("opacity") / 100.0
    size = config.get_property("size") * engine.preview_scale
    chosen = picked_color(config.get_property("color"), "#000000")

    def effect(layer, operation, name, opacity=1.0, **props):
        props.update({axis: whole(props[axis]) for axis in ("x", "y") if axis in props})
        own = OWN_OPACITY.get(operation)     # these also have an opacity of their own, half by default
        f = add_filter(layer, operation, MARK + _(name), opacity=opacity, own_opacity=own, **props)
        if operation == "gegl:inner-glow":   # it returns only the glow, without the layer
            f.set_blend_mode(Gimp.LayerMode.NORMAL)
            f.update()

    def outline(layer, width, paint, strength=1.0):
        # Shadows grow at most 100 px, so a thick stroke is made of several.
        while width > 0:
            effect(layer, "gegl:dropshadow", "Stroke", x=0.0, y=0.0, radius=0.0, grow_radius=min(100.0, width),
                   color=paint, opacity=strength)
            width -= 100.0

    for layer in selected:
        if config.get_property("replace"):
            clear_layer(layer)
        if style == "shadow":                # GIMP mixes light linearly: without growing, it would look faint
            effect(layer, "gegl:dropshadow", "Drop shadow", x=size * 0.55, y=size * 0.55, radius=size * 0.35,
                   grow_radius=size * 0.12, color=chosen, opacity=opacity)
        elif style == "stroke":
            outline(layer, size, chosen, opacity)
        elif style == "glow":
            effect(layer, "gegl:dropshadow", "Outer glow", x=0.0, y=0.0, radius=size, grow_radius=min(100.0, size / 4),
                   color=chosen, opacity=opacity)
        elif style in ("inner-glow", "inner-shadow"):
            offset = size * 0.5 if style == "inner-shadow" else 0.0
            effect(layer, "gegl:inner-glow", STYLES[style], x=offset, y=offset, radius=min(40.0, size * 0.4),
                   grow_radius=min(30.0, max(1.0, size * 0.12)), opacity=opacity, value=chosen)
        elif style == "bevel":
            effect(layer, "gegl:bevel", "Bevel", type="bump", radius=min(8.0, max(1.0, size / 3)), depth=40, elevation=35.0,
                   azimuth=135.0, opacity=opacity)
        elif style == "long-shadow":
            effect(layer, "gegl:long-shadow", "Long shadow", style="fading", length=size * 8, angle=45.0, color=chosen,
                   opacity=opacity)
        elif style == "overlay":
            effect(layer, "gegl:color-overlay", "Color overlay", value=chosen, opacity=opacity)
        elif style == "sticker":
            outline(layer, size, color("white"))
            effect(layer, "gegl:dropshadow", "Drop shadow", x=size * 0.3, y=size * 0.4, radius=size * 0.5,
                   color=color("black"), opacity=0.45 * opacity)
        elif style == "neon":
            effect(layer, "gegl:color-overlay", "Color overlay", value=color("white"))
            for reach, strength in ((0.35, 1.0), (1.0, 0.8), (2.4, 0.5)):
                effect(layer, "gegl:dropshadow", "Outer glow", x=0.0, y=0.0, radius=size * reach,
                       grow_radius=min(100.0, size * reach / 3), color=chosen, opacity=min(1.0, strength * opacity))
        elif style == "retro":
            outline(layer, size * 0.35, color("#fff4dc"))
            effect(layer, "gegl:long-shadow", "Long shadow", style="finite", length=size * 1.6, angle=45.0, color=chosen,
                   opacity=opacity)
        elif style == "gold":
            effect(layer, "gegl:color-overlay", "Color overlay", value=color("#e0a92e"))
            effect(layer, "gegl:bevel", "Bevel", type="bump", radius=min(8.0, max(1.0, size / 3)), depth=60, elevation=30.0,
                   azimuth=120.0)
            effect(layer, "gegl:dropshadow", "Drop shadow", x=size * 0.25, y=size * 0.35, radius=size * 0.35,
                   color=color("#3a2300"), opacity=0.7 * opacity)


def clear_layer(layer):
    for f in layer.get_filters():
        if f.get_name().startswith(MARK):
            f.delete()


def clear_style(image, config):
    for layer in image.get_selected_layers():
        clear_layer(layer)


STYLE_TOOLS = {
    "layer-style": ("Layers", "Layer style...", layer_style, "Shadow, stroke, glow, bevel, neon, sticker and more"),
    "clear-style": ("Layers", "Clear layer style", clear_style, "Remove the styles that Nortlight added"),
}
STYLE_ARGUMENTS = {
    "layer-style": [("choice", "style", "Style", STYLES, "shadow"), ("color", "color", "Color", "#000000"),
                    ("scale", "size", "Size (px)", 1, 400, 20), ("scale", "opacity", "Opacity", 0, 100, 85),
                    ("switch", "replace", "Replace the current style", True)],
}
