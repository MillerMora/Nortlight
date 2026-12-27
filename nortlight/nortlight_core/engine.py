# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Building blocks: adjustment groups, filters and the code that turns a recipe into layers.

An "adjustment layer" here is a layer group in Pass Through mode with filters on it.
The filters affect everything below, the photo is never modified, and the group has
its own opacity and mask.
"""
import contextlib
import math
import os
import random
import uuid

from gi.repository import Gegl, Gimp, Gio, GLib

from .i18n import _
from .looks import COLORS, LOOKS, MIX, is_identity, load_user_looks, normalize, tone_curves
from .pauses import breathe

# gegl:vibrance boosts near-gray tones very strongly; more than this dirties neutrals.
VIBRANCE_MAX = 9.0
BW_MIX = {"red": 0.38, "green": 0.50, "blue": 0.12}


# How much smaller than the real photo the image being processed is (previews change it).
preview_scale = 1.0


def scale_of(image):
    """1.0 for a photo 2000 px on its long side, so a look is the same at any size."""
    return max(image.get_width(), image.get_height()) / 2000.0


def color(css):
    return Gegl.Color.new(css)


def picked_color(value, default):
    """The color of a dialog, or the default: GIMP hands over transparent if nobody has picked one yet."""
    return color(default) if value is None or value.get_rgba()[3] == 0 else value


def to_srgb(value, default):
    """GEGL color (linear) to sRGB values 0-1, the space curves work in."""
    rgba = picked_color(value, default).get_rgba()
    return [12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055 for x in list(rgba)[:3]]


def add_filter(layer, operation, name, opacity=1.0, bake=False, own_opacity=None, blend=None, **props):
    """Add a non-destructive filter on top of the layer's stack (bake=True applies it to the pixels)."""
    breathe()
    f = Gimp.DrawableFilter.new(layer, operation, name)
    config = f.get_config()
    if own_opacity is not None:              # of the operation, apart from the one of the filter
        config.set_property("opacity", own_opacity)
    for key, value in props.items():
        config.set_property(key.replace("_", "-"), value)
        # GIMP silently keeps the old value when a choice does not exist.
        if isinstance(value, str) and config.get_property(key.replace("_", "-")) != value:
            raise ValueError("%s: %s has no option %s" % (operation, key, value))
    f.set_opacity(opacity)
    if blend is not None:
        f.set_blend_mode(blend)
    f.update()
    if bake:
        layer.merge_filter(f)
    else:
        layer.append_filter(f)
    return f


def add_clarity(layer, amount, scale):
    """Contrast between areas, from 0 to 100. As a soft light, it changes the midtones most and never reaches black.

    An unsharp mask this wide works in linear light: next to a bright edge it turned a gray of 90 into black.
    """
    f = Gimp.DrawableFilter.new(layer, "gegl:high-pass", _("Clarity"))
    config = f.get_config()
    config.set_property("std-dev", max(2.0, 40.0 * scale))
    config.set_property("contrast", amount / 50.0)
    f.set_blend_mode(Gimp.LayerMode.SOFTLIGHT)
    f.update()
    layer.append_filter(f)
    return f


def mix_colors(group, p):
    """Hue, saturation and luminance of eight colors, with GIMP's own filter. It knows six: for the others the wheel is turned."""
    HR, Mode = Gimp.HueRange, Gimp.LayerMode
    known = ((0, HR.RED), (60, HR.YELLOW), (120, HR.GREEN), (180, HR.CYAN), (240, HR.BLUE), (300, HR.MAGENTA))
    turned = 0

    def turn(to):
        nonlocal turned
        if to != turned:
            add_filter(group, "gimp:hue-saturation", _("Mixer"), range=HR.ALL, hue=(turned - to) / 180.0)
            turned = to

    for name, (degrees, _sample) in COLORS.items():
        hue, saturation, light = (p["%s_%s" % (name, part)] / 100.0 for part in MIX)
        if not (hue or saturation or light):
            continue
        near, area = min(known, key=lambda k: abs((degrees - k[0] + 180) % 360 - 180))
        turn((degrees - near + 180) % 360 - 180)
        # GIMP's own lightness looks only at the hue, and an almost gray wall would get stains. What a change of saturation does
        # to the value of a color is in proportion to how much color there is. A vivid one cannot go higher: it turns paler too.
        steps = ((min(1.0, light * 1.5), Mode.HSV_VALUE), (-0.6 * light, Mode.HSV_SATURATION)) if light > 0 else (
            (max(-1.0, light * 2), Mode.HSV_VALUE), (min(0.0, light * 2 + 1), Mode.HSV_VALUE))
        for amount, blend in steps:
            if amount:
                add_filter(group, "gimp:hue-saturation", "%s - %s" % (_(name.capitalize()), _("Luminance")), blend=blend,
                           range=area, saturation=amount, overlap=0.5)
        if hue or saturation:
            add_filter(group, "gimp:hue-saturation", _(name.capitalize()), range=area, hue=hue / 6.0, saturation=saturation, overlap=0.5)
    turn(0)


def add_by_channel(layer, operation, name, channels, bake=False):
    """One Curves or Levels filter with other options for each channel. channels: {channel: {option: value}}.

    A filter per channel gives the same picture, but GIMP goes through the whole photo for every filter, each time that
    anything changes. The options hold one channel at a time, so they are handed over one by one.
    """
    f = Gimp.DrawableFilter.new(layer, operation, name)
    config = f.get_config()
    for channel, options in channels.items():
        config.set_property("channel", channel)
        for key, value in options.items():
            config.set_property(key.replace("_", "-"), value)
        f.update()
    if bake:
        layer.merge_filter(f)
    else:
        layer.append_filter(f)
    return f


def add_curves(layer, name, curves, points=9):
    """One Curves filter with a function for each channel."""
    return add_by_channel(layer, "gimp:curves", name, {c: {"curve": make_curve(fn, points)} for c, fn in curves.items()})


def make_curve(fn, points=9):
    curve = Gimp.Curve.new()
    curve.set_curve_type(Gimp.CurveType.SMOOTH)
    curve.clear_points()
    for i in range(points):
        x = i / (points - 1)
        curve.add_point(x, min(1.0, max(0.0, fn(x))))
    return curve


def make_free_curve(fn):
    """A curve with 256 exact values, for shapes that a smooth curve would round off."""
    curve = Gimp.Curve.new()
    curve.set_curve_type(Gimp.CurveType.FREE)
    for i in range(curve.get_n_samples()):
        x = i / (curve.get_n_samples() - 1)
        curve.set_sample(x, min(1.0, max(0.0, fn(x))))
    return curve


def select_layers(image, layers):
    """Select these layers again. With none of them GIMP would show an error."""
    if layers:
        image.set_selected_layers(layers)


def save_selection(image):
    """The selection as a channel. GIMP selects the new channel, and with that no layer: bring the layers back."""
    layers = image.get_selected_layers()
    channel = Gimp.Selection.save(image)
    select_layers(image, layers)
    return channel


@contextlib.contextmanager
def without_selection(image):
    """Set the selection aside: filling and filtering would only touch the selected area."""
    saved = None if Gimp.Selection.is_empty(image) else save_selection(image)
    Gimp.Selection.none(image)
    try:
        yield
    finally:
        if saved:
            image.select_item(Gimp.ChannelOps.REPLACE, saved)
            image.remove_channel(saved)


def restrict_to_selection(image, mask):
    """Paint a mask black outside the active selection."""
    if Gimp.Selection.is_empty(image):
        return
    saved = save_selection(image)
    Gimp.Selection.invert(image)
    if not Gimp.Selection.is_empty(image):
        Gimp.context_push()
        Gimp.context_set_foreground(color("black"))
        mask.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.context_pop()
    image.select_item(Gimp.ChannelOps.REPLACE, saved)
    image.remove_channel(saved)


def stack(image, lower, upper, mode, space=Gimp.LayerColorSpace.RGB_PERCEPTUAL):
    """Merge two top-level layers with a blend mode. Returns the result."""
    breathe()
    image.reorder_item(lower, None, 0)
    image.reorder_item(upper, None, 0)
    upper.set_mode(mode)
    upper.set_blend_space(space)
    return image.merge_down(upper, Gimp.MergeType.EXPAND_AS_NECESSARY)


def empty_copy(image):
    """A new image like this one, without layers: a place to work with copies of a few of them.

    Duplicating the image would also copy every layer, mask and live filter, only to throw them away.
    """
    copy = Gimp.Image.new_with_precision(image.get_width(), image.get_height(), Gimp.ImageBaseType.RGB, image.get_precision())
    copy.undo_disable()
    profile = image.get_color_profile()
    if profile and image.get_base_type() == Gimp.ImageBaseType.RGB:
        copy.set_color_profile(profile)
    _ok, across, down = image.get_resolution()
    copy.set_resolution(across, down)
    return copy


def visible_copy(image, selection=False, flat=True):
    """A new image with one layer: what is seen of this one. Returns (image, layer).

    selection: bring the selection too. flat: without transparency.
    """
    copy = empty_copy(image)
    layer = Gimp.Layer.new_from_visible(image, copy, "Visible")
    copy.insert_layer(layer, None, 0)
    if flat:
        layer = copy.flatten()
    if selection and not Gimp.Selection.is_empty(image):
        area = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
        form = "Y' u8" if image.get_precision() == Gimp.Precision.U8_NON_LINEAR else "Y u8"
        channel = Gimp.Channel.new(copy, "Selection", area.width, area.height, 50, color("black"))
        buffer = channel.get_buffer()
        buffer.set(area, form, image.get_selection().get_buffer().get(area, 1.0, form, Gegl.AbyssPolicy.NONE))
        buffer.flush()
        channel.update(0, 0, area.width, area.height)
        copy.insert_channel(channel, None, 0)
        copy.select_item(Gimp.ChannelOps.REPLACE, channel)
        copy.remove_channel(channel)
        copy.set_selected_layers([layer])
    return copy, layer


def shrink(image, side, sample=False):
    """Scale an image down until its long side is this one. Smaller ones stay as they are.

    sample: keep some of the pixels as they are instead of averaging, for statistics that averages would change."""
    k = min(1.0, side / max(image.get_width(), image.get_height()))
    if k < 1.0:
        Gimp.context_push()
        if sample:
            Gimp.context_set_interpolation(Gimp.InterpolationType.NONE)
        elif k < 0.5:                        # averages the pixels: as good as cubic for this, and four times faster
            Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
        image.scale(max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k)))
        Gimp.context_pop()
    return k


def save_image(image, path):
    """Save a finished picture. Returns whether it worked.

    GIMP compresses PNG files as much as it can: seven times slower, for files 6 % smaller and exactly the same picture.
    """
    file, png = Gio.File.new_for_path(path), None
    if path.lower().endswith(".png"):
        png = Gimp.get_pdb().lookup_procedure("file-png-export")
    if not png:
        return Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, file, None)
    config = png.create_config()
    for name, value in (("run-mode", Gimp.RunMode.NONINTERACTIVE), ("image", image), ("file", file), ("compression", 6)):
        config.set_property(name, value)
    return png.run(config).index(0) == Gimp.PDBStatusType.SUCCESS


def write_pixels(layer, form, data, box=None):
    """Put these pixels in a layer, or in a box of it (left, top, right, bottom).

    Without the flush, GIMP can read the layer before they arrive. It happens only sometimes.
    """
    x0, y0, x1, y1 = box or (0, 0, layer.get_width(), layer.get_height())
    buffer = layer.get_buffer()
    buffer.set(Gegl.Rectangle.new(x0, y0, x1 - x0, y1 - y0), form, data)
    buffer.flush()
    layer.update(x0, y0, x1 - x0, y1 - y0)


def map_layer(image, data, size, k, left=0, top=0, form="R'G'B' float"):
    """A layer from a small map of the photo, for an image that is the whole photo or a piece of it that starts there.

    data: 12 bytes per cell (red, green and blue). size: its columns and rows. k: how many cells are a pixel of the image.
    """
    width, height, across = image.get_width(), image.get_height(), size[0]
    x0, y0 = min(size[0] - 1, max(0, int(left * k) - 1)), min(size[1] - 1, max(0, int(top * k) - 1))
    x1, y1 = min(size[0], int((left + width) * k) + 2), min(size[1], int((top + height) * k) + 2)
    layer = Gimp.Layer.new(image, "Map", x1 - x0, y1 - y0, Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    write_pixels(layer, form, b"".join(data[12 * (y * across + x0):12 * (y * across + x1)] for y in range(y0, y1)))
    stretch(layer, max(1, round((x1 - x0) / k)), max(1, round((y1 - y0) / k)))
    layer.resize(width, height, round(x0 / k) - left, round(y0 / k) - top)
    layer.set_offsets(0, 0)
    return layer


def stretch(layer, width, height):
    """Scale a map or a mask that is smooth anyway: linear is several times faster than cubic."""
    breathe()
    if (layer.get_width(), layer.get_height()) != (width, height):
        Gimp.context_push()
        Gimp.context_set_interpolation(Gimp.InterpolationType.LINEAR)
        layer.scale(width, height, False)
        Gimp.context_pop()


def mask_value(x):
    """Masks hold linear light: the gray to paint so that a mask lets x (0-1) of the layer through."""
    return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055


def new_layer(image, name, parent=None):
    layer = Gimp.Layer.new(image, name, image.get_width(), image.get_height(),
                           Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, parent, 0)
    return layer


def add_mask(image, layer, mask_type=None):
    """With an active selection the mask comes from it; otherwise it is white (affects everything)."""
    if mask_type is None:
        empty = Gimp.Selection.is_empty(image)
        mask_type = Gimp.AddMaskType.WHITE if empty else Gimp.AddMaskType.SELECTION
    layer.add_mask(layer.create_mask(mask_type))


def every_layer(layers):
    """All the layers, from top to bottom, also inside groups."""
    for layer in layers:
        yield layer
        if layer.is_group():
            yield from every_layer(layer.get_children())


def selected_in_order(image):
    """The selected layers from top to bottom: GIMP returns them in the order they were clicked."""
    ids = {layer.get_id() for layer in image.get_selected_layers()}
    return [layer for layer in every_layer(image.get_layers()) if layer.get_id() in ids]


LAYER_ID = "nortlight-id"
# Without the second one, GIMP shows a warning for each mark when the user undoes a tool.
MARK_FLAGS = Gimp.PARASITE_PERSISTENT | Gimp.PARASITE_UNDOABLE


def layer_id(layer):
    """The name we gave to this layer, or None. GIMP's own numbers change when an image is duplicated."""
    mark = layer.get_parasite(LAYER_ID)
    return bytes(mark.get_data()).decode() if mark else None


def give_id(layer):
    name = uuid.uuid4().hex[:12]
    layer.attach_parasite(Gimp.Parasite.new(LAYER_ID, MARK_FLAGS, name.encode()))
    return name


def adjustment_group(image, name, mask_type=None, with_mask=True):
    group = Gimp.GroupLayer.new(image, name)
    image.insert_layer(group, None, 0)
    # An empty group is 1x1 px and cannot hold a mask: this transparent layer gives it a size.
    new_layer(image, _("base (do not delete)"), group)
    group.set_mode(Gimp.LayerMode.PASS_THROUGH)
    if with_mask:
        add_mask(image, group, mask_type)
        edit_layer_not_mask(group)
    return group


def stamp_visible(image, name):
    layer = Gimp.Layer.new_from_visible(image, image, name)
    image.insert_layer(layer, None, 0)
    if not layer.has_alpha():
        layer.add_alpha()
    return layer


def grain_layer(image, amount, size, seed=None):
    """Film grain: noise over 50 % gray in Overlay mode (50 % gray changes nothing).

    It is generated small and scaled up, so each grain covers several pixels, as on film.
    """
    w, h = image.get_width(), image.get_height()
    # Grain size on the real photo (never under one pixel there); a preview copy, smaller by
    # preview_scale, gets the same grain smaller, made at a larger size and scaled down.
    real = max(1.0, (0.7 + size / 100.0 * 2.6) * scale_of(image) / preview_scale)
    k = max(0.5, real * preview_scale)      # at most twice the size: the live preview stays quick
    layer = Gimp.Layer.new(image, _("Grain"), max(1, math.ceil(w / k)), max(1, math.ceil(h / k)),
                           Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.OVERLAY)
    layer.set_visible(False)
    image.insert_layer(layer, None, 0)
    # Filling and filtering respect the selection: set it aside and restore it afterwards.
    saved = None if Gimp.Selection.is_empty(image) else save_selection(image)
    Gimp.Selection.none(image)
    Gimp.context_push()
    Gimp.context_set_foreground(color("#808080"))
    layer.fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    add_filter(layer, "gegl:noise-hsv", "Noise", bake=True, holdness=1, hue_distance=0.0,
               saturation_distance=0.0, value_distance=min(1.0, amount / 100.0 * 0.42),
               seed=random.randrange(1 << 30) if seed is None else seed)
    if k != 1.0:
        Gimp.context_push()
        Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
        layer.scale(w, h, False)
        Gimp.context_pop()
    if saved:
        image.select_item(Gimp.ChannelOps.REPLACE, saved)
        image.remove_channel(saved)
    return layer


def apply_look(image, recipe, name="Look", intensity=100, mask_type=None, seed=None):
    """Apply a recipe and return the layers it added. A fixed seed keeps the same grain."""
    p = normalize(recipe)
    s = scale_of(image)
    # Grain goes first: once the filters exist, GIMP would recompute them tile by tile
    # while the grain is made, and a 24 MP photo would take minutes.
    grain = grain_layer(image, p["grain"], p["grain_size"], seed) if p["grain"] else None
    group = adjustment_group(image, name, with_mask=False)

    # Order matters: light, color, texture, vignette.
    if p["exposure"]:
        add_filter(group, "gegl:exposure", _("Exposure"), exposure=p["exposure"] / 60.0)
    if p["temperature"]:
        add_filter(group, "gegl:color-temperature", _("Temperature"),
                   intended_temperature=6500.0 * 2 ** (p["temperature"] / 170.0))
    if p["clarity"]:
        add_clarity(group, p["clarity"], s)
    mix_colors(group, p)                     # before the black and white, which then can be mixed by color
    if p["bw"]:
        add_filter(group, "gegl:mono-mixer", _("Black and white"), opacity=p["bw"] / 100.0, **BW_MIX)
    if p["vibrance"] or p["saturation"]:
        add_filter(group, "gegl:vibrance", _("Vibrance"), vibrance=VIBRANCE_MAX * p["vibrance"] / 100.0,
                   saturation=1.0 + p["saturation"] / 100.0)
    curves = tone_curves(p)
    if not all(is_identity(fn) for fn in curves):
        ch = Gimp.HistogramChannel
        add_curves(group, _("Curves"), dict(zip((ch.RED, ch.GREEN, ch.BLUE), curves)))
    if p["glow"]:
        add_filter(group, "gegl:bloom", _("Glow"), threshold=45.0, softness=40.0,
                   radius=max(1.0, 45.0 * s), strength=p["glow"] * 0.6)
    if p["vignette"]:
        add_filter(group, "gegl:vignette", _("Vignette"), opacity=min(1.0, p["vignette"] / 100.0 * 1.1),
                   color=color("black"), radius=1.45, softness=0.95, gamma=1.6)

    add_mask(image, group, mask_type)
    group.set_opacity(intensity)
    layers = [group]
    if grain:
        # A sibling, not a child: inside the group it would cancel the color, and with
        # nested groups GIMP takes minutes to draw a large photo.
        image.reorder_item(grain, None, 0)
        grain.set_name("%s - %s" % (name, _("Grain")))
        add_mask(image, grain, mask_type)
        grain.set_opacity(intensity)
        grain.set_visible(True)
        layers.append(grain)
    image.set_selected_layers([group])
    edit_layer_not_mask(group)
    return layers


def edit_layer_not_mask(layer):
    """GIMP leaves a new mask in edit mode, and then its color tools are grayed out: hand back the layer itself."""
    try:
        if layer.get_mask():
            layer.set_edit_mask(False)
    except (AttributeError, GLib.Error):
        pass


def user_looks_path():
    return os.path.join(Gimp.directory(), "nortlight-looks.json")


def user_looks():
    """The user's saved looks, or the ones of the Spanish prototype if there are none yet."""
    for path in (user_looks_path(), os.path.join(Gimp.directory(), "estudio-foto-looks.json")):
        try:
            if os.path.exists(path):
                return load_user_looks(path)
        except (OSError, ValueError) as e:
            Gimp.message(_("Could not read your saved looks (%s): %s") % (path, e))
            return {}
    return {}


def all_looks():
    """name: (category, recipe), built-in looks first."""
    looks = {name: (r["category"], normalize(r)) for name, r in LOOKS.items()}
    looks.update({name: ("Mine", r) for name, r in user_looks().items()})
    return looks
