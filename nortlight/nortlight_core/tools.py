# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""One-click tools. To add one, write a function (image, config) and list it in TOOLS."""
import random

from gi.repository import Gimp

from .adjustments import ADJUSTMENTS, ARGUMENTS
from .artboards import ARTBOARD_ARGUMENTS, ARTBOARD_TOOLS, load_board
from .cutout import CUTOUT_ARGUMENTS, CUTOUT_TOOLS
from .depths import DEPTH_ARGUMENTS, DEPTH_TOOLS
from .engine import (BW_MIX, add_curves, add_filter, add_mask, adjustment_group, color, make_curve,
                     new_layer, save_selection, scale_of, stamp_visible, to_srgb, without_selection)
from .exposures import EXPOSURE_ARGUMENTS, EXPOSURE_TOOLS, forget_photos
from .i18n import _
from .leaning import LEANING_ARGUMENTS, LEANING_TOOLS
from .layer_files import LAYER_FILE_ARGUMENTS, LAYER_FILE_TOOLS, propose_folder
from .layers import LAYER_ARGUMENTS, LAYER_TOOLS
from .library import LIBRARY_ARGUMENTS, LIBRARY_TOOLS, load_action_choice
from .masks import MASK_ARGUMENTS, MASK_TOOLS, load_mask_options
from .printing import PRINT_ARGUMENTS, PRINT_TOOLS
from .psdlayers import PSD_LAYER_TOOLS
from .psdtext import PSD_ARGUMENTS, PSD_TOOLS
from .rebuild import REBUILD_ARGUMENTS, REBUILD_TOOLS, load_noise
from .liquify import LIQUIFY_ARGUMENTS, LIQUIFY_TOOLS
from .people import PEOPLE_ARGUMENTS, PEOPLE_TOOLS
from .rescale import RESCALE_ARGUMENTS, RESCALE_TOOLS
from .retouch import RETOUCH_ARGUMENTS, RETOUCH_TOOLS
from .selections import SELECTION_ARGUMENTS, SELECTION_TOOLS, load_focus
from .shapes import SHAPE_ARGUMENTS, SHAPE_TOOLS, load_shape
from .skies import SKY_ARGUMENTS, SKY_TOOLS
from .skin import SKIN_ARGUMENTS, SKIN_TOOLS
from .stacks import STACK_ARGUMENTS, STACK_TOOLS
from .styles import STYLE_ARGUMENTS, STYLE_TOOLS
from .timeline import TIMELINE_TOOLS
from .vectors import VECTOR_ARGUMENTS, VECTOR_TOOLS, load_features
from .workflow import WORKFLOW_ARGUMENTS, WORKFLOW_TOOLS

NONINTERACTIVE = Gimp.RunMode.NONINTERACTIVE
DUOTONE = ("#1b1464", "#ffb35c")
FORMATS = {"239": ("2.39:1 (anamorphic)", 2.39), "185": ("1.85:1 (cinema)", 1.85),
           "169": ("16:9 (video)", 16 / 9), "200": ("2:1 (series)", 2.0), "thin": ("Thin bars (vertical photos)", None)}
THIN = (1 - 16 / 9 / 2.39) / 2               # each bar, of the height: those of a 2.39:1 film on a television


def adjustment(name, operation, **props):
    """A tool that adds one editable filter as an adjustment layer."""
    def run(image, config):
        group = adjustment_group(image, _(name))
        add_filter(group, operation, _(name), **{k: v() if callable(v) else v for k, v in props.items()})
        image.set_selected_layers([group])
    return run


def identity_curve():
    return make_curve(lambda x: x, 3)


def duotone(image, config):
    dark = to_srgb(config.get_property("shadows"), DUOTONE[0])
    light = to_srgb(config.get_property("highlights"), DUOTONE[1])
    group = adjustment_group(image, _("Duotone"))
    add_filter(group, "gegl:mono-mixer", _("Black and white"), **BW_MIX)
    ch = Gimp.HistogramChannel
    add_curves(group, _("Curves"), {channel: lambda x, a=a, b=b: a + (b - a) * x
                                    for channel, a, b in zip((ch.RED, ch.GREEN, ch.BLUE), dark, light)}, 2)
    image.set_selected_layers([group])


def frequency_separation(image, config):
    radius = config.get_property("radius")
    Gimp.Selection.none(image)           # with a selection only that area would be blurred
    low = stamp_visible(image, _("Tone and color (low frequency)"))
    stamp_visible(image, _("Texture (high frequency)"))
    add_filter(low, "gegl:gaussian-blur", "Blur", bake=True, std_dev_x=radius, std_dev_y=radius)
    # texture = photo - blur: Grain Extract computes it, Grain Merge adds it back.
    difference = low.copy()
    image.insert_layer(difference, None, 0)
    difference.set_mode(Gimp.LayerMode.GRAIN_EXTRACT)
    high = image.merge_down(difference, Gimp.MergeType.EXPAND_AS_NECESSARY)
    high.set_name(_("Texture (high frequency)"))
    high.set_mode(Gimp.LayerMode.GRAIN_MERGE)
    group = Gimp.GroupLayer.new(image, _("Frequency separation"))
    image.insert_layer(group, None, 0)
    image.reorder_item(low, group, 0)
    image.reorder_item(high, group, 0)
    image.set_selected_layers([low])


def dodge_and_burn(image, config):
    black = Gimp.AddMaskType.BLACK
    burn = adjustment_group(image, _("Burn (paint white on the mask)"), black)
    add_filter(burn, "gimp:curves", _("Burn"), curve=make_curve(lambda x: x - 0.45 * x * (1 - x), 5))
    dodge = adjustment_group(image, _("Dodge (paint white on the mask)"), black)
    add_filter(dodge, "gimp:curves", _("Dodge"), curve=make_curve(lambda x: x + 0.55 * x * (1 - x), 5))
    image.set_selected_layers([dodge])


def high_pass_sharpen(image, config):
    layer = stamp_visible(image, _("High pass sharpening"))
    add_filter(layer, "gegl:high-pass", _("High pass"), std_dev=max(1.0, 2.2 * scale_of(image)), contrast=1.0)
    layer.set_mode(Gimp.LayerMode.OVERLAY)
    layer.set_opacity(60)


def stamp(image, config):
    stamp_visible(image, _("Visible copy"))


def halation(image, config):
    radius = max(1.0, 22 * scale_of(image))
    layer = stamp_visible(image, _("Halation"))
    add_filter(layer, "gegl:mono-mixer", _("Luminosity"), red=0.33, green=0.5, blue=0.17)
    add_filter(layer, "gimp:curves", _("Highlights only"),
               curve=make_curve(lambda x: max(0, (x - 0.72) / 0.28) ** 1.5, 15))
    add_filter(layer, "gegl:gaussian-blur", _("Spread"), std_dev_x=radius, std_dev_y=radius)
    ch = Gimp.HistogramChannel
    add_curves(layer, _("Curves"), {ch.GREEN: lambda x: 0.28 * x, ch.BLUE: lambda x: 0.08 * x}, 2)
    layer.set_mode(Gimp.LayerMode.SCREEN)
    layer.set_opacity(70)


def orton(image, config):
    radius = max(1.0, 24 * scale_of(image))
    layer = stamp_visible(image, _("Orton effect"))
    add_filter(layer, "gegl:gaussian-blur", _("Blur"), std_dev_x=radius, std_dev_y=radius)
    layer.set_mode(Gimp.LayerMode.SOFTLIGHT)
    layer.set_opacity(35)                    # soft by default: the opacity of the layer takes it further


def background_blur(image, config):
    """Sharp in the middle. With a selection, what is selected stays sharp and the blur grows from its center."""
    x = y = 0.5
    if not Gimp.Selection.is_empty(image):
        x1, y1, x2, y2 = Gimp.Selection.bounds(image)[2:]
        x, y = (x1 + x2) / 2 / image.get_width(), (y1 + y2) / 2 / image.get_height()
    with without_selection(image):           # the whole photo is blurred, only its center moves
        layer = stamp_visible(image, _("Background blur"))
        add_filter(layer, "gegl:focus-blur", _("Focus blur"), blur_radius=max(1.0, 14 * scale_of(image)),
                   radius=0.8, focus=0.35, x=x, y=y)
    if not Gimp.Selection.is_empty(image):
        # What was selected stays sharp all of it, with a soft edge: a mask on the blur, black inside the selection.
        saved = save_selection(image)
        try:
            Gimp.Selection.feather(image, max(4.0, 0.03 * max(image.get_width(), image.get_height())))
            Gimp.Selection.invert(image)
            layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
            layer.set_edit_mask(False)
        finally:
            image.select_item(Gimp.ChannelOps.REPLACE, saved)
            image.remove_channel(saved)


def light_leak(image, config):
    w, h = image.get_width(), image.get_height()
    layer = new_layer(image, _("Light leak"))
    side = random.choice([0, w])
    Gimp.context_push()
    try:
        Gimp.context_set_defaults()
        Gimp.context_set_gradient_fg_transparent()
        for css, size in (("#ff3b10", .62), ("#ff8a1e", .42), ("#ffd27a", .22)):
            Gimp.context_set_foreground(color(css))
            x = side + random.uniform(-.06, .06) * w
            y = random.uniform(.15, .85) * h
            layer.edit_gradient_fill(Gimp.GradientType.RADIAL, 0, False, 1, 0, True,
                                     x, y, x + size * max(w, h), y)
    finally:
        Gimp.context_pop()
    layer.set_mode(Gimp.LayerMode.SCREEN)
    layer.set_opacity(45)                    # at 75 it washed out faces near the edge


def load_bars(image, config):
    """In a vertical photo a cinema ratio hides more than half, and often the head: it starts with thin bars."""
    if image.get_height() > image.get_width():
        config.set_property("format", "thin")
    elif config.get_property("format") == "thin":
        config.set_property("format", "239")
    config.set_property("position", 0.0)     # the one of the last photo says nothing about this one


def cinema_bars(image, config):
    ratio = FORMATS[config.get_property("format")][1]
    w, h = image.get_width(), image.get_height()
    layer = new_layer(image, _("Cinema bars"))
    saved = None if Gimp.Selection.is_empty(image) else save_selection(image)
    replace, add = Gimp.ChannelOps.REPLACE, Gimp.ChannelOps.ADD
    Gimp.Selection.none(image)
    Gimp.context_push()
    Gimp.context_set_foreground(color("black"))
    Gimp.context_set_antialias(False)
    Gimp.context_set_feather(False)
    move = config.get_property("position") / 100.0           # up, or to the right if the bars are at the sides
    if ratio is None or w / h < ratio:
        bar = h * THIN if ratio is None else (h - w / ratio) / 2
        for y, size in ((0, round(bar * (1 - move))), (h, -round(bar * (1 + move)))):
            if size:
                image.select_rectangle(add, 0, min(y, y + size), w, abs(size))
    else:
        bar = (w - h * ratio) / 2
        for x, size in ((0, round(bar * (1 + move))), (w, -round(bar * (1 - move)))):
            if size:
                image.select_rectangle(add, min(x, x + size), 0, abs(size), h)
    if not Gimp.Selection.is_empty(image):
        layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    if saved:
        image.select_item(replace, saved)
        image.remove_channel(saved)
    else:
        Gimp.Selection.none(image)


def double_exposure(image, config):
    file = config.get_property("photo")
    if file is None:
        raise ValueError(_("Choose the second photo."))
    layer = Gimp.file_load_layer(NONINTERACTIVE, image, file)
    if layer is None:
        raise ValueError(_("Could not open that image."))
    image.insert_layer(layer, None, 0)
    layer.set_name(_("Double exposure"))
    w, h = image.get_width(), image.get_height()
    k = max(w / layer.get_width(), h / layer.get_height())
    layer.scale(max(1, round(layer.get_width() * k)), max(1, round(layer.get_height() * k)), False)
    layer.set_offsets((w - layer.get_width()) // 2, (h - layer.get_height()) // 2)
    layer.set_mode(Gimp.LayerMode.SCREEN)
    add_mask(image, layer, Gimp.AddMaskType.WHITE)


# procedure suffix: (submenu, menu label, function, description)
TOOLS = {
    "curves":          ("Adjustment layer", "Curves", adjustment("Curves", "gimp:curves", curve=identity_curve), "Editable curves for everything below"),
    "levels":          ("Adjustment layer", "Levels", adjustment("Levels", "gimp:levels"), "Editable levels for everything below"),
    "exposure":        ("Adjustment layer", "Exposure", adjustment("Exposure", "gegl:exposure"), "Editable exposure for everything below"),
    "shadows":         ("Adjustment layer", "Shadows and highlights", adjustment("Shadows and highlights", "gegl:shadows-highlights", shadows=25.0, highlights=-25.0), "Recover detail in shadows and highlights"),
    "vibrance":        ("Adjustment layer", "Vibrance", adjustment("Vibrance", "gegl:vibrance"), "Editable vibrance and saturation"),
    "hue":             ("Adjustment layer", "Hue and saturation", adjustment("Hue and saturation", "gimp:hue-saturation"), "Editable hue and saturation"),
    "balance":         ("Adjustment layer", "Color balance", adjustment("Color balance", "gimp:color-balance"), "Editable color balance"),
    "temperature":     ("Adjustment layer", "Temperature", adjustment("Temperature", "gegl:color-temperature"), "Editable white balance"),
    "mixer":           ("Adjustment layer", "Channel mixer", adjustment("Channel mixer", "gegl:channel-mixer"), "Editable channel mixer"),
    "bw":              ("Adjustment layer", "Black and white", adjustment("Black and white", "gegl:mono-mixer", **BW_MIX), "Black and white with a channel mix"),
    "duotone":         ("Adjustment layer", "Duotone...", duotone, "Map shadows and highlights to two colors"),
    "frequencies":     ("Retouch", "Frequency separation...", frequency_separation, "Split texture and color to retouch skin"),
    "dodge-burn":      ("Retouch", "Dodge and burn", dodge_and_burn, "Two curves with black masks to paint light"),
    "sharpen":         ("Retouch", "High pass sharpening", high_pass_sharpen, "Editable sharpening"),
    "stamp":           ("Retouch", "Stamp visible", stamp, "Copy everything visible to a new layer"),
    "halation":        ("Effects", "Halation", halation, "Reddish film halo around highlights"),
    "orton":           ("Effects", "Orton effect", orton, "Dreamy glow"),
    "background-blur": ("Effects", "Background blur", background_blur, "Sharp center and blurred edges"),
    "light-leak":      ("Effects", "Light leak", light_leak, "Random warm light on one edge"),
    "cinema-bars":     ("Effects", "Cinema bars...", cinema_bars, "Black bars with a cinema ratio"),
    "double-exposure": ("Effects", "Double exposure...", double_exposure, "Blend another photo on top"),
}
for more in (ADJUSTMENTS, LAYER_TOOLS, STYLE_TOOLS, VECTOR_TOOLS, PSD_TOOLS, PSD_LAYER_TOOLS, SHAPE_TOOLS, SELECTION_TOOLS, CUTOUT_TOOLS, PEOPLE_TOOLS, LIQUIFY_TOOLS, DEPTH_TOOLS, REBUILD_TOOLS, RETOUCH_TOOLS, SKIN_TOOLS, SKY_TOOLS, MASK_TOOLS, STACK_TOOLS, EXPOSURE_TOOLS, WORKFLOW_TOOLS, RESCALE_TOOLS, LEANING_TOOLS, LAYER_FILE_TOOLS, PRINT_TOOLS, ARTBOARD_TOOLS, TIMELINE_TOOLS,
             LIBRARY_TOOLS):
    TOOLS.update(more)
for more in (LAYER_ARGUMENTS, STYLE_ARGUMENTS, VECTOR_ARGUMENTS, PSD_ARGUMENTS, SHAPE_ARGUMENTS, SELECTION_ARGUMENTS, CUTOUT_ARGUMENTS, PEOPLE_ARGUMENTS, LIQUIFY_ARGUMENTS, DEPTH_ARGUMENTS, REBUILD_ARGUMENTS, RETOUCH_ARGUMENTS, SKIN_ARGUMENTS, SKY_ARGUMENTS, MASK_ARGUMENTS, STACK_ARGUMENTS, EXPOSURE_ARGUMENTS,
             WORKFLOW_ARGUMENTS, RESCALE_ARGUMENTS, LEANING_ARGUMENTS, LAYER_FILE_ARGUMENTS, PRINT_ARGUMENTS, ARTBOARD_ARGUMENTS, LIBRARY_ARGUMENTS):
    ARGUMENTS.update(more)
# These do not change the image in a way worth repeating, or are part of recording itself.
NOT_RECORDED = {"actions", "action-folder", "variables", "snapshots", "comps", "compare", "contact-sheet", "export-sizes", "export-layers", "print-file", "psd-text",
                "psd-adjustments", "artboard-export", "timeline", "enlarge", "merge-exposures"}

ARGUMENTS.update({
    "duotone": [("color", "shadows", "Shadow color", DUOTONE[0]), ("color", "highlights", "Highlight color", DUOTONE[1])],
    "frequencies": [("scale", "radius", "Blur radius (px)", 1, 200, 10)],
    "cinema-bars": [("choice", "format", "Format", {k: v[0] for k, v in FORMATS.items()}, "239"),
                    ("scale", "position", "Position (%)", -100, 100, 0)],
    "double-exposure": [("file", "photo", "Second photo")],
})
# Tools whose dialog opens with the options of what is selected.
PREPARE = {"edit-shape": load_shape, "mask-options": load_mask_options, "opentype": load_features, "artboard-size": load_board, "reduce-noise": load_noise,
           "cinema-bars": load_bars, "focus-area": load_focus, "actions": load_action_choice, "merge-exposures": forget_photos,
           "export-layers": propose_folder, "export-sizes": propose_folder}
