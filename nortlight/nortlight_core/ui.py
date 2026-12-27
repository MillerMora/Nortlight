# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows: the looks lab, the dialogs of the tools with their previews, and a few of their own."""
import json
import math
import os
import threading
import time
import unicodedata

from gi.repository import Gdk, GdkPixbuf, Gegl, Gimp, GimpUi, GLib, GObject, Gtk, Pango

from . import above, autosave, depths, engine, networks, pauses, rebuild
from .adjustments import INKS, chosen_inks
from .artboards import link_sizes
from .batch import process_folder
from .cutout import BEYOND, Objects, Subject, blurred_behind, explain, files_folder, photo_of, reach_of, select_zone
from .engine import all_looks, apply_look, color, every_layer, layer_id, save_selection, shrink, user_looks, user_looks_path, visible_copy
from .exposures import Exposures, sources
from .focus import resample
from .i18n import _
from .masks import as_painted, read_mask
from . import layer_files, psdlayers, psdtext
from .people import People
from .puppet import follow_pins
from .looks import CATEGORIES, COLORS, DEFAULTS, LOOKS, MIX, PARAMS, ZONES, color_of, random_look, save_user_looks
from . import leaning, liquify
from .rescale import Plan, goal
from .stretching import Quick
from .retouch import SOURCES, Healing, separate
from .selections import Study, layer_of, mode_of, photo_bytes
from .skies import Picture, SkyStudy, put_sky
from .skin import Skin
from .vectors import SOURCE, has_fixed_box, resize_text, search_note, selected_text, useful_features

OK, CANCEL = Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL


CROWD = 8                                    # layers: with more than these, a preview shows only what matters


def keep_what_matters(image, side):
    """Leave only the selected layers, over a single small picture of what lies below them. Returns that picture.

    Scaling dozens of layers takes many seconds, and each step of a slider would draw all of them again. What is above
    the selected layers does not appear: it cannot be turned into one layer if some of it changes the colors below.
    """
    chosen = list(image.get_selected_layers())
    sources = {bytes(layer.get_parasite(SOURCE).get_data()).decode() for layer in chosen if layer.get_parasite(SOURCE)}
    wanted = {layer.get_id() for layer in chosen}
    if sources:
        wanted |= {layer.get_id() for layer in every_layer(image.get_layers()) if layer_id(layer) in sources}
    needed = set(wanted)                     # with the groups that they are in
    for layer in chosen:
        while layer.get_parent():
            layer = layer.get_parent()
            needed.add(layer.get_id())
    extra, hidden = [], []

    def visit(layers):
        """Hide what is not below, starting at the top, and note what is not needed. Returns whether the lowest one was found."""
        last = max((n for n, layer in enumerate(layers) if layer.get_id() in needed), default=-1)
        for n, layer in enumerate(layers):
            if layer.get_id() not in needed:
                extra.append(layer)
            elif layer.get_id() not in wanted:
                visit(layer.get_children())
                if n == last:
                    continue                 # what is in this group and below the selected layer is still seen
            if n <= last and layer.get_visible():
                layer.set_visible(False)
                hidden.append(layer)
    visit(image.get_layers())
    below = image.get_thumbnail(*fitting(image, side), Gimp.PixbufTransparency.KEEP_ALPHA)
    for layer in hidden:
        if layer.get_id() in needed:
            layer.set_visible(True)
    for layer in extra:
        image.remove_layer(layer)
    return below


def fitting(image, side):
    k = min(1.0, side / max(image.get_width(), image.get_height()))
    return max(1, round(image.get_width() * k)), max(1, round(image.get_height() * k))


def small_copy(image, side, flat=True, keep_selection=False, whole=False):
    """A small copy, to preview without touching the original. whole: with every layer, also if there are many."""
    if flat:
        copy, _layer = visible_copy(image, keep_selection)
        shrink(copy, side)
        return copy
    copy, below = image.duplicate(), None
    copy.undo_disable()
    if not keep_selection and not Gimp.Selection.is_empty(copy):
        Gimp.Selection.none(copy)
    twins = list(zip(every_layer(image.get_layers()), every_layer(copy.get_layers())))
    if len(twins) > CROWD and not whole and copy.get_selected_layers():
        below = keep_what_matters(copy, side)
        left = {layer.get_id() for layer in every_layer(copy.get_layers())}
        twins = [(original, layer) for original, layer in twins if layer.get_id() in left]
    # With its live filters on, GIMP computes every layer again at full size before scaling it.
    filters = [f for _original, layer in twins for f in layer.get_filters() if f.get_visible()]
    for f in filters:
        f.set_visible(False)
    k = shrink(copy, side)
    for f in filters:
        f.set_visible(True)
    if k < 1.0:
        # GIMP turns texts and shapes into pixels when it scales them: bring them back, smaller.
        for original, layer in twins:
            if isinstance(layer, Gimp.Rasterizable) and layer.is_rasterized() and not original.is_rasterized():
                layer.restore()
            if layer.is_text_layer() and not layer.is_rasterized():
                fixed = has_fixed_box(copy, layer)
                resize_text(layer, k)
                layer.set_letter_spacing(original.get_letter_spacing() * k)
                layer.set_line_spacing(original.get_line_spacing() * k)
                layer.set_indent(original.get_indent() * k)
                if fixed:
                    layer.resize(max(1, round(original.get_width() * k)), max(1, round(original.get_height() * k)))
                layer.set_offsets(*(round(v * k) for v in original.get_offsets()[1:]))
    if below:
        selected = copy.get_selected_layers()
        layer = Gimp.Layer.new_from_pixbuf(copy, "Below", below, 100, Gimp.LayerMode.NORMAL, 0, 0)
        copy.insert_layer(layer, None, len(copy.get_layers()))
        if (layer.get_width(), layer.get_height()) != (copy.get_width(), copy.get_height()):
            layer.scale(copy.get_width(), copy.get_height(), False)
        copy.set_selected_layers(selected)
    return copy


def thumbnail(item):
    """Pixels of an image or a layer, at its own size."""
    return item.get_thumbnail(item.get_width(), item.get_height(), Gimp.PixbufTransparency.KEEP_ALPHA)


def render(image, recipe, intensity=100, full=None):
    """full: long side of the real photo, so grain and blurs keep the size they will have on it."""
    if full:
        engine.preview_scale = max(image.get_width(), image.get_height()) / full
    try:
        # The grain keeps its seed: otherwise it would flicker while a slider moves.
        layers = apply_look(image, recipe, intensity=intensity, seed=1) if recipe else []
    finally:
        engine.preview_scale = 1.0
    try:
        return thumbnail(image)
    finally:
        for layer in layers:
            image.remove_layer(layer)


def enlarge(pixbuf, like):
    return pixbuf.scale_simple(like.get_width(), like.get_height(), GdkPixbuf.InterpType.BILINEAR)


class Work:
    """What takes long in a window: it stops for a moment again and again, so that the window goes on answering.

    Something new to draw, or closing the window, ends what was being worked out."""
    busy = unwanted = closing = False
    until = 0.0

    @classmethod
    def run(cls, draw, patience=0.0):
        """Returns whether it got to the end. patience: seconds in which something new to draw waits instead of ending this."""
        now = time.monotonic()
        cls.busy, cls.unwanted, cls.closing, cls.until, pauses.last, pauses.turn = True, False, False, now + patience, now, cls.moment
        try:
            draw()
            return True
        except pauses.Stopped:
            return False
        finally:
            cls.busy, pauses.turn = False, None

    @classmethod
    def over(cls):
        return cls.closing or cls.unwanted and not pauses.kept and time.monotonic() >= cls.until

    @classmethod
    def moment(cls):
        until = time.monotonic() + 0.03
        while not cls.over() and Gtk.events_pending() and time.monotonic() < until:
            Gtk.main_iteration_do(False)
        if cls.over():
            raise pauses.Stopped

    @classmethod
    def stop(cls, closing=False):
        """Returns whether there was something to stop: until it ends, nothing else can start."""
        cls.unwanted, cls.closing = cls.busy, cls.busy and (closing or cls.closing)
        return cls.busy


class Live:
    """Redraws while a slider moves: a quick draft on every step, the sharp version once it rests.

    If even the draft is slow, there is none: it would always be one step behind.
    """
    DRAFT = 300                               # long side of the draft, in pixels
    SLOW = 0.6                                # seconds

    def __init__(self, draw_draft, draw_final, forget=lambda: None):
        """forget: after something was left half done, what was noted as already drawn is not."""
        self.draw_draft, self.draw_final, self.forget = draw_draft, draw_final, forget
        self.idle = self.timer = 0
        self.took, self.warm = 0.0, False

    @property
    def busy(self):
        return bool(self.idle or self.timer or Work.busy)

    def request(self, *_args):
        Work.stop()
        # Idle, not a timer: the slider and the window are always served first.
        slow = self.took > self.SLOW
        if not self.idle and not slow:
            self.idle = GLib.idle_add(self.on_idle)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(350 if slow else 180, self.on_rest)

    def draw(self, what, patience=0.0):
        if Work.run(what, patience) and not Work.unwanted or Work.closing:
            return
        self.forget()
        if not self.idle and not self.timer:       # what ended it was not something new to draw, so this is still pending
            self.rest()

    def on_idle(self):
        if Work.stop():
            self.idle = GLib.timeout_add(30, self.on_idle)
            return False
        self.idle = 0
        start = time.monotonic()
        self.draw(self.draw_draft, self.SLOW)   # while a slider moves without rest, the drafts must get to the end to be seen
        # The first draft is slow only because nothing was loaded yet: it must not turn the others off.
        self.took, self.warm = time.monotonic() - start if self.warm else 0.0, True
        return False

    def on_rest(self):
        if Work.stop():
            return True
        self.timer = 0
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        start = time.monotonic()
        self.draw(self.draw_final)
        self.took = min(self.took, time.monotonic() - start)
        return False

    def rest(self):
        """Only the sharp version, once nothing moves."""
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(180, self.on_rest)

    def stop(self):
        Work.stop()
        for source in (self.idle, self.timer):
            if source:
                GLib.source_remove(source)
        self.idle = self.timer = 0


def on_top(window):
    """Ties a Nortlight window to GIMP's window so a click on the image doesn't bury it."""
    try:
        GimpUi.window_set_transient(window)
    except Exception:
        pass
    above.follow(window)
    return window


def screen_size():
    """Usable size of the smallest monitor, so the window fits wherever it opens."""
    display = Gdk.Display.get_default()
    areas = [display.get_monitor(i).get_workarea() for i in range(display.get_n_monitors())]
    return min(a.width for a in areas), min(a.height for a in areas)


COMPACT = b"""
.nortlight-compact spinbutton, .nortlight-compact spinbutton entry, .nortlight-compact spinbutton button {
    min-height: 20px; padding-top: 0; padding-bottom: 0; }
.nortlight-compact spinbutton button { min-width: 18px; padding-left: 2px; padding-right: 2px; }
.nortlight-compact scale { padding-top: 4px; padding-bottom: 4px; }
"""


def make_compact(widget):
    """Lower number fields, so that every control fits without scrolling."""
    provider = Gtk.CssProvider()
    provider.load_from_data(COMPACT)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    widget.get_style_context().add_class("nortlight-compact")


def number_row(label, low, high, value, on_change):
    """A slider and a field to type the exact number. Returns (widget, adjustment)."""
    adjustment = Gtk.Adjustment(value=value, lower=low, upper=high, step_increment=1, page_increment=10)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    top = Gtk.Box(spacing=6)
    text = Gtk.Label(label=label, xalign=0, wrap=True)
    field = Gtk.SpinButton(adjustment=adjustment, digits=0, numeric=True, width_chars=4)
    text.set_mnemonic_widget(field)
    top.pack_start(text, True, True, 0)
    top.pack_start(field, False, False, 0)
    slider = Gtk.Scale(adjustment=adjustment, draw_value=False)
    if low < 0:
        slider.add_mark(0, Gtk.PositionType.BOTTOM, None)
    box.pack_start(top, False, False, 0)
    box.pack_start(slider, False, False, 0)
    adjustment.connect("value-changed", on_change)
    return box, adjustment


MIXER_HELP = "Click on the photo to choose the color of that point. A dot marks the colors that you changed."
BEFORE_MIXER = "exposure", "temperature", "clarity"            # what a look does before it mixes the colors


class LooksLab(GimpUi.Dialog):
    THUMB = 120

    def __init__(self, image):
        super().__init__(title=_("Looks lab"), role="nortlight", use_header_bar=False)
        on_top(self)
        width, height = screen_size()
        preview = max(320, min(620, width - 720, height - 260))
        self.set_default_size(min(1180, width - 40), min(760, height - 60))
        self.add_button(_("_Cancel"), CANCEL)
        self.add_button(_("_Apply"), OK)
        self.set_default_response(OK)
        self.full = max(image.get_width(), image.get_height())
        self.image, self.zone, self.mixing = image, "selection", False
        self.preview, self.thumb = small_copy(image, preview, True, True), small_copy(image, self.THUMB)
        self.chosen = None if Gimp.Selection.is_empty(self.preview) else save_selection(self.preview)
        self.draft = small_copy(self.preview, Live.DRAFT, True, True)
        self.live = Live(self.update_draft, self.update_preview)
        self.before = self.after = render(self.preview, None)
        self.recipe, self.look_name = dict(DEFAULTS), _("Custom look")
        self.task = 0
        self.loading, self.queue = False, []

        box = Gtk.Box(spacing=12, border_width=12)
        self.get_content_area().pack_start(box, True, True, 0)
        box.pack_start(self.build_gallery(), False, False, 0)
        box.pack_start(self.build_preview(), True, True, 0)
        box.pack_start(self.build_controls(), False, False, 0)
        self.show_all()
        self.fill_gallery()

    def build_gallery(self):
        """Every look applied to the user's own photo."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.combo = Gtk.ComboBoxText()
        for category in ("All",) + CATEGORIES + ("Mine",):
            self.combo.append(category, _(category))
        self.combo.set_active(0)
        self.combo.connect("changed", lambda *a: self.fill_gallery())
        box.pack_start(self.combo, False, False, 0)
        self.model = Gtk.ListStore(GdkPixbuf.Pixbuf, str, str)      # thumbnail, shown name, look name
        view = Gtk.IconView(model=self.model, columns=2, margin=2, item_padding=4)
        picture = Gtk.CellRendererPixbuf()
        view.pack_start(picture, False)
        view.add_attribute(picture, "pixbuf", 0)
        name = Gtk.CellRendererText(wrap_width=self.THUMB, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                    alignment=Pango.Alignment.CENTER, xalign=0.5, yalign=0)
        view.pack_start(name, False)
        view.add_attribute(name, "text", 1)
        view.connect("selection-changed", self.on_pick)
        self.view = view
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_size_request(310, -1)
        scroll.add(view)
        box.pack_start(scroll, True, True, 0)
        return box

    def build_preview(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.picture, self.photo = Gtk.Image.new_from_pixbuf(self.before), Gtk.EventBox()
        self.photo.add(self.picture)
        self.photo.connect("button-press-event", self.on_photo)
        box.pack_start(self.photo, True, True, 0)
        row = Gtk.Box(spacing=8)
        self.show_before = Gtk.ToggleButton(label=_("Show before"))
        self.show_before.connect("toggled", lambda *a: self.draw())
        row.pack_start(self.show_before, False, False, 0)
        row.pack_start(Gtk.Label(label=_("Intensity")), False, False, 0)
        self.intensity = Gtk.Adjustment(value=100, lower=0, upper=100, step_increment=1, page_increment=10)
        self.intensity.connect("value-changed", lambda *a: self.live.request())
        row.pack_start(Gtk.Scale(adjustment=self.intensity, draw_value=False), True, True, 0)
        row.pack_start(Gtk.SpinButton(adjustment=self.intensity, digits=0, numeric=True, width_chars=4), False, False, 0)
        box.pack_start(row, False, False, 0)
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label=_("Apply to")), False, False, 0)
        self.zones = Gtk.ComboBoxText()
        for key, label in ZONES.items():
            if self.chosen or key != "all":      # without a selection, the first one is the whole photo
                self.zones.append(key, _(label if self.chosen or key != "selection" else ZONES["all"]))
        self.zones.set_active(0)
        self.zones.set_tooltip_text(_("To correct the subject, close this window and use Select subject first. A look obeys the selection."))
        self.zones.connect("changed", self.on_zone)
        self.zone_note = Gtk.Label(xalign=0)
        row.pack_start(self.zones, False, False, 0)
        row.pack_start(self.zone_note, False, False, 0)
        box.pack_start(row, False, False, 0)
        return box

    def build_controls(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tabs = Gtk.Notebook()
        make_compact(tabs)
        self.sliders = {}
        for tab in ("Light", "Color", "Texture"):
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, border_width=8)
            for key, (label, low, high, where) in PARAMS.items():
                if where != tab:
                    continue
                row, self.sliders[key] = number_row(_(label), low, high, DEFAULTS[key],
                                                    lambda adjustment, key=key: self.on_slide(adjustment, key))
                page.pack_start(row, False, False, 0)
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroll.add(page)
            tabs.append_page(scroll, Gtk.Label(label=_(tab)))
        self.mixer_page = self.build_mixer()
        tabs.insert_page(self.mixer_page, Gtk.Label(label=_("Mixer")), 2)
        tabs.connect("switch-page", self.on_tab)
        box.pack_start(tabs, True, True, 0)
        buttons = []
        for text, action in ((_("Surprise me"), self.on_random), (_("Reset"), self.on_reset),
                             (_("Save as my look..."), self.on_save), (_("Delete my look"), self.on_delete)):
            button = Gtk.Button(label=text)
            button.connect("clicked", action)
            box.pack_start(button, False, False, 0)
            buttons.append(button)
        self.delete_button = buttons[-1]
        self.delete_button.set_sensitive(False)
        box.set_size_request(270, -1)
        return box

    def build_mixer(self):
        """One color at a time: eight samples, and three sliders for the one that is pressed."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, border_width=8, spacing=8)
        grid, first = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True), None
        self.color, self.marks, self.samples = "red", {}, {}
        for i, (name, (_hue, sample)) in enumerate(COLORS.items()):
            button = Gtk.RadioButton.new_from_widget(first)
            first = first or button
            button.set_mode(False)
            button.set_tooltip_text(_(name.capitalize()))
            face = Gtk.DrawingArea()
            face.set_size_request(34, 26)
            face.connect("draw", self.on_face, name, sample)
            button.add(face)
            button.connect("toggled", self.on_color, name)
            self.marks[name], self.samples[name] = face, button
            grid.attach(button, i % 4, i // 4, 1, 1)
        page.pack_start(grid, False, False, 0)
        self.color_name = Gtk.Label(label=_("Red"), xalign=0)
        page.pack_start(self.color_name, False, False, 0)
        self.mixer = {}
        for part, label in MIX.items():
            row, self.mixer[part] = number_row(_(label), -100, 100, 0,
                                               lambda adjustment, part=part: self.on_mix(adjustment, part))
            page.pack_start(row, False, False, 0)
        self.mixer_note = Gtk.Label(label=_(MIXER_HELP), wrap=True, xalign=0, max_width_chars=30)
        page.pack_start(self.mixer_note, False, False, 0)
        return page

    def on_face(self, face, cr, name, sample):
        c = Gdk.RGBA()
        c.parse(sample)
        w, h = face.get_allocated_width(), face.get_allocated_height()
        cr.set_source_rgb(c.red, c.green, c.blue)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        if any(self.recipe["%s_%s" % (name, part)] for part in MIX):
            cr.set_source_rgb(1, 1, 1)
            cr.arc(w / 2, h / 2, 4, 0, 6.3)
            cr.fill()

    def on_color(self, button, name):
        if button.get_active():
            self.color = name
            self.color_name.set_text(_(name.capitalize()))
            self.show_mix()

    def show_mix(self):
        self.loading, was = True, self.loading
        for part, slider in self.mixer.items():
            slider.set_value(self.recipe["%s_%s" % (self.color, part)])
        self.loading = was
        for face in self.marks.values():
            face.queue_draw()

    def on_mix(self, slider, part):
        if not self.loading:
            self.recipe["%s_%s" % (self.color, part)] = slider.get_value()
            self.marks[self.color].queue_draw()
            self.live.request()

    def on_zone(self, combo):
        """The small copy gets a selection, and the look obeys it."""
        zone = combo.get_active_id()
        if zone == self.zone:
            return
        search = zone in ("subject", "background") and not Subject.ready
        if search and not networks.is_ready(files_folder(), "subject") and not bring_files(("subject", "object"), self, without=True):
            combo.set_active_id(self.zone)
            return
        if search:
            self.zone_note.set_text(_("Looking for the subject..."))
            while Gtk.events_pending():
                Gtk.main_iteration()
        try:
            if search:
                base = photo_of(self.image, True)[0]
                try:
                    shrink(base, 1000.0)
                    Subject.ready = Subject(base)
                finally:
                    base.delete()
            if zone == "selection" and self.chosen:
                self.preview.select_item(Gimp.ChannelOps.REPLACE, self.chosen)
            else:
                select_zone(self.preview, "all" if zone == "selection" else zone)
        except ValueError as e:
            self.zone_note.set_text("")
            self.warn(str(e))
            combo.set_active_id("selection")
            return
        self.zone = zone
        self.zone_note.set_text("")
        self.draft.delete()
        self.draft = small_copy(self.preview, Live.DRAFT, True, True)
        self.live.request()

    def on_tab(self, _tabs, page, _number):
        self.mixing = page is self.mixer_page
        window = self.photo.get_window()
        if window:
            window.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "crosshair") if self.mixing else None)

    def on_photo(self, _widget, event):
        """A click on the photo chooses the color of that point, as the mixer receives it: with the light and the temperature."""
        if not self.mixing or event.type != Gdk.EventType.BUTTON_PRESS or event.button != 1:
            return False
        first = {key: self.recipe[key] for key in BEFORE_MIXER}
        photo = render(self.preview, first, 100, self.full) if any(first.values()) else self.before
        width, height = photo.get_width(), photo.get_height()
        x = int(event.x - (self.photo.get_allocated_width() - width) / 2)
        y = int(event.y - (self.photo.get_allocated_height() - height) / 2)
        if not (0 <= x < width and 0 <= y < height):
            return False
        pixels, row, step = photo.get_pixels(), photo.get_rowstride(), photo.get_n_channels()
        spots = [v * row + u * step for v in range(max(0, y - 2), min(height, y + 3)) for u in range(max(0, x - 2), min(width, x + 3))]
        name = color_of([sum(pixels[spot + i] for spot in spots) / len(spots) / 255.0 for i in range(3)])
        if name:
            self.samples[name].set_active(True)
        self.mixer_note.set_text(_(MIXER_HELP) if name else _("That point is almost gray, and the mixer does not change grays."))
        return True

    # Gallery: one thumbnail per main loop turn, so the window never freezes.
    def fill_gallery(self):
        self.model.clear()
        category = self.combo.get_active_id()
        self.looks = all_looks()
        blank = self.before.scale_simple(self.thumb.get_width(), self.thumb.get_height(), GdkPixbuf.InterpType.BILINEAR)
        self.queue = [(self.model.append([blank, _(name) if where != "Mine" else name, name]), recipe)
                      for name, (where, recipe) in self.looks.items() if category in ("All", where)]
        if not self.task:
            self.task = GLib.timeout_add(10, self.next_thumbnail)

    def next_thumbnail(self):
        if not self.queue:
            self.task = 0
            return False
        if self.live.busy:                   # the photo being edited comes first
            return True
        row, recipe = self.queue.pop(0)
        self.model.set_value(row, 0, render(self.thumb, recipe))
        return True

    def on_pick(self, view):
        selected = view.get_selected_items()
        if not selected:
            return
        row = self.model[selected[0]]
        category, recipe = self.looks[row[2]]
        self.look_name, self.picked = row[1], row[2]
        self.delete_button.set_sensitive(category == "Mine")
        self.set_recipe(recipe)

    def set_recipe(self, recipe):
        self.loading = True
        for key, slider in self.sliders.items():
            slider.set_value(recipe[key])
        self.loading = False
        self.recipe = dict(recipe)
        self.show_mix()
        self.live.request()

    def on_slide(self, slider, key):
        if not self.loading:
            self.recipe[key] = slider.get_value()
            self.live.request()

    def on_random(self, *args):
        self.start_from(random_look(), _("Random look"))

    def on_reset(self, *args):
        self.start_from(DEFAULTS, _("Custom look"))

    def start_from(self, recipe, name):
        self.view.unselect_all()
        self.delete_button.set_sensitive(False)
        self.look_name = name
        self.set_recipe(recipe)

    def on_save(self, *args):
        dialog = Gtk.Dialog(title=_("Save look"), transient_for=self, modal=True)
        dialog.add_button(_("_Cancel"), CANCEL)
        dialog.add_button(_("_Save"), OK)
        dialog.set_default_response(OK)
        entry = Gtk.Entry(activates_default=True, margin=12, width_chars=32, placeholder_text=_("Look name"))
        dialog.get_content_area().add(entry)
        dialog.show_all()
        accepted, name = dialog.run() == OK, entry.get_text().strip()
        dialog.destroy()
        if not accepted or not name:
            return
        if name in LOOKS:
            self.warn(_("A built-in look already has that name. Use another one."))
            return
        if self.store({**user_looks(), name: dict(self.recipe)}):
            self.look_name = name
            self.fill_gallery()

    def on_delete(self, *args):
        mine = user_looks()
        if mine.pop(self.picked, None) is not None and self.store(mine):
            self.delete_button.set_sensitive(False)
            self.look_name = _("Custom look")
            self.fill_gallery()

    def store(self, looks):
        try:
            save_user_looks(user_looks_path(), looks)
            return True
        except OSError as e:
            self.warn(_("Could not save: %s") % e)
            return False

    def warn(self, text):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK, text=text)
        dialog.run()
        dialog.destroy()

    def update_draft(self):
        self.show(enlarge(render(self.draft, self.recipe, self.intensity.get_value(), self.full), self.before))

    def update_preview(self):
        self.show(render(self.preview, self.recipe, self.intensity.get_value(), self.full))

    def show(self, pixbuf):
        self.after = pixbuf
        self.show_before.set_active(False)
        self.draw()

    def draw(self):
        self.picture.set_from_pixbuf(self.before if self.show_before.get_active() else self.after)

    def close_lab(self):
        self.live.stop()
        if self.task:
            GLib.source_remove(self.task)
            self.task = 0
        self.preview.delete()
        self.draft.delete()
        self.thumb.delete()
        self.destroy()


def ask_look(image):
    """Run the lab. Returns (recipe, name, intensity, zone), or None if cancelled."""
    lab = LooksLab(image)
    accepted = lab.run() == OK
    result = dict(lab.recipe), lab.look_name, lab.intensity.get_value(), lab.zone
    lab.close_lab()
    return result if accepted else None


class ToolPreview:
    """The tool applied to a small copy of the photo."""
    FLAT, KEEP_SELECTION = True, True        # the preview obeys the selection, like the result
    ROWS = 0                                 # options below the picture: with many, it has to be smaller
    ASIDE = 0                                # how wide the options next to the picture are

    def __init__(self, image, run, config):
        width, height = screen_size()
        self.run, self.config = run, config
        self.full = max(image.get_width(), image.get_height())
        self.image = self.copy(image, max(240, min(520, width - 200, height - 460, height - 330 - 35 * self.ROWS)))
        self.draft = self.copy(self.image, Live.DRAFT)
        self.before = thumbnail(self.image)
        self.picture = Gtk.Image.new_from_pixbuf(self.before)
        self.note = Gtk.Label(wrap=True, max_width_chars=50)
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.widget.pack_start(self.picture, False, False, 0)
        self.widget.pack_start(self.note, False, False, 0)
        self.live = Live(lambda: self.update(self.draft), lambda: self.update(self.image))
        self.problem, self.on_change = None, lambda: None    # what stops the tool now, said in the note

    def copy(self, image, side):
        return small_copy(image, side, self.FLAT, self.KEEP_SELECTION)

    def update(self, image):
        trial = image.duplicate()
        trial.undo_disable()
        engine.preview_scale = max(image.get_width(), image.get_height()) / self.full
        try:
            self.run(trial, self.config)
            self.finish(trial)
            self.picture.set_from_pixbuf(enlarge(thumbnail(trial), self.before))
            self.note.set_text("")
            self.problem = None
        except Exception as e:               # e.g. no photo chosen yet: say what is missing
            self.picture.set_from_pixbuf(self.before)
            self.note.set_text(str(e) if isinstance(e, ValueError) else "")
            self.problem = str(e) if isinstance(e, ValueError) else None
            if os.environ.get("NORTLIGHT_DEBUG"):
                print("Nortlight preview:", repr(e), flush=True)
        finally:
            engine.preview_scale = 1.0
            trial.delete()
        self.on_change()

    def finish(self, trial):
        """Last changes before showing the result."""

    def close(self):
        self.live.stop()
        self.image.delete()
        self.draft.delete()


class LayeredPreview(ToolPreview):
    """For tools that work on the selected layer: the copy keeps its layers."""
    FLAT = False


class ExposurePreview(ToolPreview):
    """The photos that are joined, from the darkest to the lightest one, and the result."""
    STRIP = 54

    def __init__(self, image, run, config):
        super().__init__(image, run, config)
        self.photo, self.shown, self.chosen = image, None, config.get_property("photos") or ""
        self.handler = config.connect("notify::photos", self.on_photos)
        self.live = Live(lambda: self.show(Live.DRAFT), lambda: self.show(self.side))
        self.side = max(self.before.get_width(), self.before.get_height())
        self.result = self.before
        row = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        choose = Gtk.Button(label=_("Choose photos..."))
        choose.connect("clicked", self.on_choose)
        self.strip = Gtk.Box(spacing=4)
        self.compare = Gtk.ToggleButton(label=_("Show before"))
        self.compare.connect("toggled", lambda _b: self.put())
        for one in (choose, self.strip, self.compare):
            one.set_valign(Gtk.Align.CENTER)
            row.pack_start(one, False, False, 0)
        self.widget.pack_start(row, False, False, 4)

    def copy(self, image, side):
        """The options are at the side: there is more room for the picture."""
        width, height = screen_size()
        return super().copy(image, max(side, min(620, width - 560, height - 330)) if image is not getattr(self, "image", None) and self.ASIDE else side)

    def on_photos(self, config, _option):
        """Reset and the saved settings are for the sliders: the photos that were chosen stay."""
        if (config.get_property("photos") or "") != self.chosen:
            config.set_property("photos", self.chosen)

    def close(self):
        self.config.disconnect(self.handler)
        super().close()

    def on_choose(self, button):
        chooser = Gtk.FileChooserDialog(title=_("Photos of the same scene, with more and less light"), transient_for=button.get_toplevel(), modal=True,
                                        action=Gtk.FileChooserAction.OPEN, select_multiple=True)
        chooser.add_buttons(_("_Cancel"), CANCEL, _("_Open"), OK)
        chooser.set_default_response(OK)
        pictures = Gtk.FileFilter()
        pictures.set_name(_("Pictures"))
        pictures.add_pixbuf_formats()
        for ending in ("tif", "tiff", "webp", "heic", "heif", "avif", "jxl", "xcf", "psd"):
            pictures.add_pattern("*." + ending)
            pictures.add_pattern("*." + ending.upper())
        everything = Gtk.FileFilter()
        everything.set_name(_("All files"))
        everything.add_pattern("*")
        chooser.add_filter(pictures)
        chooser.add_filter(everything)
        chooser.set_extra_widget(Gtk.Label(label=_("With Ctrl or Shift, several are chosen. The one that is open also counts."), visible=True))
        source = self.photo.get_file() or self.photo.get_imported_file()
        if source and source.get_path():
            chooser.set_current_folder(os.path.dirname(source.get_path()))
        files = chooser.get_uris() if chooser.run() == OK else None
        chooser.destroy()
        if files:
            self.chosen = "\n".join(files)
            self.config.set_property("photos", self.chosen)

    def show(self, side):
        if Exposures.ready is None or Exposures.ready.key != Exposures.key_of(self.photo, *sources(self.photo, self.config)):
            # Finding how to put them together takes a few seconds: say it before they pass.
            if len([one for some in sources(self.photo, self.config) for one in some]) > 1:
                self.note.set_text(_("Looking at the photos..."))
                self.on_change()
                while Gtk.events_pending():
                    Gtk.main_iteration()
        try:
            study = Exposures.of(self.photo, self.config)
            self.show_photos(study)
            bench = Gimp.Image.new(*study.size, Gimp.ImageBaseType.RGB)
            try:
                bench.undo_disable()
                layer = study.join(self.config, bench, side)
                bench.insert_layer(layer, None, 0)
                self.result = enlarge(thumbnail(layer), self.before)
            finally:
                bench.delete()
            self.problem = None
            self.note.set_text(_("Some photos could not be aligned. If the result looks double, take the photos with the camera still.") if study.failed else "")
        except Exception as e:
            self.result = self.before
            self.problem = str(e) if isinstance(e, ValueError) else repr(e)
            self.note.set_text(self.problem)
            self.show_photos(None)
        self.put()
        self.on_change()

    def put(self):
        self.picture.set_from_pixbuf(self.before if self.compare.get_active() else self.result)

    def show_photos(self, study):
        key = study and study.key
        if key == self.shown and study:
            return
        self.shown = key
        for one in self.strip.get_children():
            one.destroy()
        if study:
            width, height = study.size
            for one in study.photos:
                k = self.STRIP / height
                self.strip.pack_start(Gtk.Image.new_from_pixbuf(one.get_thumbnail(max(1, round(width * k)), self.STRIP, Gimp.PixbufTransparency.KEEP_ALPHA)), False, False, 0)
            self.strip.show_all()


class RangePreview(ToolPreview):
    """Selective color: each color range keeps its own inks, as in Photoshop, and a line says which ones change."""

    def __init__(self, image, run, config):
        super().__init__(image, run, config)
        self.changed, self.busy = Gtk.Label(wrap=True, max_width_chars=60), False
        self.widget.pack_start(self.changed, False, False, 0)
        self.remember()
        self.handler = config.connect("notify", self.on_option)

    def sliders(self):
        return [self.config.get_property(ink) for ink in INKS]

    def remember(self):
        self.known, ranges = self.sliders(), chosen_inks(self.config)
        memo = json.dumps(ranges)
        if memo != self.config.get_property("ranges"):       # writing it again while it is being told would never end
            self.busy = True                 # these changes are ours, not the user's
            self.config.set_property("ranges", memo)
            self.busy = False
        self.changed.set_text(_("With changes: %s") % ", ".join(_(name.capitalize()) for name in ranges) if ranges else "")

    def on_option(self, config, option):
        if self.busy:
            return
        # Reset and the saved settings change the range and the sliders together: then the sliders are right.
        if option.name == "range" and self.sliders() == self.known:
            try:
                inks = json.loads(config.get_property("ranges") or "{}").get(config.get_property("range"), [0.0] * 4)
            except ValueError:
                inks = [0.0] * 4
            self.busy = True
            for ink, value in zip(INKS, inks):
                config.set_property(ink, value)
            self.busy = False
        self.remember()

    def close(self):
        self.config.disconnect(self.handler)
        super().close()


class AreaPreview(LayeredPreview):
    """For tools that also need the selection."""
    KEEP_SELECTION = True


class MaskPreview(LayeredPreview):
    """For changes on a mask: they start from the mask as it was painted, not from the last result."""
    def copy(self, image, side):
        if image is getattr(self, "image", None):
            return super().copy(image, side)
        start = as_painted(image)
        try:
            return super().copy(start or image, side)
        finally:
            if start:
                start.delete()

    def __init__(self, image, run, config):
        super().__init__(image, run, config)
        mask = self.image.get_selected_layers()[0].get_mask()
        if len(set(read_mask(mask, "Y u8"))) == 1:
            text = _("This mask is a single color, so it has no edges to change yet. Paint on it first: black hides and white shows.")
            self.widget.pack_start(Gtk.Label(label=text, wrap=True, max_width_chars=60), False, False, 0)


class FontPreview(LayeredPreview):
    """The text, and which options do something with its font."""
    def copy(self, image, side):
        """Only the text over a plain color: in the whole image, a ligature could not be seen."""
        if image is getattr(self, "image", None):
            return super().copy(image, side)
        layer, _previous = selected_text(image)
        page = Gimp.Image.new(1, 1, Gimp.ImageBaseType.RGB)
        page.undo_disable()
        _ok, across, down = image.get_resolution()
        page.set_resolution(across, down)
        text = Gimp.Layer.new_from_drawable(layer, page)
        page.insert_layer(text, None, 0)
        if text.get_mask():
            text.remove_mask(Gimp.MaskApplyMode.DISCARD)
        text.set_visible(True)
        margin = max(4, text.get_height() // 8)
        page.resize(text.get_width() + 2 * margin, text.get_height() + 2 * margin, margin, margin)
        text.set_offsets(margin, margin)
        paper = Gimp.Layer.new(page, "paper", page.get_width(), page.get_height(), Gimp.ImageType.RGB_IMAGE, 100, Gimp.LayerMode.NORMAL)
        page.insert_layer(paper, None, 1)
        red, green, blue, _alpha = text.get_color().get_rgba()
        dark = 0.3 * red + 0.59 * green + 0.11 * blue < 0.4       # these are linear values
        Gimp.context_push()
        Gimp.context_set_foreground(color("white" if dark else "black"))
        paper.fill(Gimp.FillType.FOREGROUND)
        Gimp.context_pop()
        side = max(side, min(540, side * page.get_width() // page.get_height()))      # a line of text is wide and low
        page.set_selected_layers([text])
        try:
            return super().copy(page, side)
        finally:
            page.delete()

    def __init__(self, image, run, config):
        super().__init__(image, run, config)
        found = useful_features(image)
        text = _("With this font, your text changes with: %s.") % ", ".join(found) if found else _("This font has no other forms for this text.")
        text += "\n" + _("GIMP forgets these options when you edit the text. If that happens, open this window again and accept.")
        self.widget.pack_start(Gtk.Label(label=text, wrap=True, max_width_chars=60), False, False, 0)


class PinPreview(LayeredPreview):
    """The layer as it bends, with pins to click, drag and remove."""
    NEAR = 11                                # pixels around a pin where a click takes it

    def __init__(self, image, run, config):
        config.set_property("pins", "")      # GIMP remembers the last ones, and they were for another picture
        super().__init__(image, run, config)
        layer = self.image.get_selected_layers()
        layer = layer[0] if len(layer) == 1 else None
        self.pins, self.held = [], None
        self.box = (*layer.get_offsets()[1:], layer.get_width(), layer.get_height()) if layer else (0, 0, 1, 1)
        self.widget.remove(self.picture)
        self.canvas = Gtk.DrawingArea()
        mask = Gdk.EventMask
        self.canvas.add_events(mask.BUTTON_PRESS_MASK | mask.BUTTON_RELEASE_MASK | mask.BUTTON_MOTION_MASK)
        for signal, action in (("draw", self.on_draw), ("button-press-event", self.on_press),
                               ("motion-notify-event", self.on_move), ("button-release-event", self.on_release)):
            self.canvas.connect(signal, action)
        over = Gtk.Overlay(halign=Gtk.Align.CENTER)
        over.add(self.picture)
        over.add_overlay(self.canvas)
        self.widget.pack_start(over, False, False, 0)
        self.widget.reorder_child(over, 0)
        self.widget.pack_start(Gtk.Label(label=_("Click to put pins, and drag them to bend. The ones you do not move hold their place. Right click removes one."),
                                         wrap=True, max_width_chars=70), False, False, 0)
        clear = Gtk.Button(label=_("Remove all pins"), halign=Gtk.Align.CENTER)
        clear.connect("clicked", lambda _b: self.change([]))
        self.widget.pack_start(clear, False, False, 0)

    def place(self, event):
        x, y, width, height = self.box
        return [round((event.x - x) / width, 4), round((event.y - y) / height, 4)]

    def spot(self, point):
        x, y, width, height = self.box
        return x + point[0] * width, y + point[1] * height

    def change(self, pins):
        self.pins = pins
        self.config.set_property("pins", json.dumps(pins) if pins else "")
        self.canvas.queue_draw()

    def on_draw(self, _widget, cr):
        for start, now in self.pins:
            x, y = self.spot(now)
            for radius, shade in ((6, (0, 0, 0, 0.8)), (4.5, (1, 0.85, 0.1, 1) if start != now else (1, 1, 1, 1))):
                cr.set_source_rgba(*shade)
                cr.arc(x, y, radius, 0, 6.2832)
                cr.fill()

    def on_press(self, _widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button not in (1, 3):
            return True
        far = [((self.spot(now)[0] - event.x) ** 2 + (self.spot(now)[1] - event.y) ** 2, i) for i, (_start, now) in enumerate(self.pins)]
        close = min(far)[1] if far and min(far)[0] <= self.NEAR ** 2 else None
        if event.button == 3:
            if close is not None:
                self.change(self.pins[:close] + self.pins[close + 1:])
        elif close is not None:
            self.held = close
        else:
            self.held = len(self.pins)
            self.change(self.pins + [[self.origin(event), self.place(event)]])
        return True

    def origin(self, event):
        """Where a new pin goes in the layer before it bends: the picture may be bent already where it was clicked."""
        x, y, width, height = self.box
        pins = [((c * width, d * height), (a * width, b * height)) for (a, b), (c, d) in self.pins]
        u, v = follow_pins(pins, self.config.get_property("mode"))(event.x - x, event.y - y)
        return [round(u / width, 4), round(v / height, 4)]

    def on_move(self, _widget, event):
        if self.held is not None:
            pins = [list(pin) for pin in self.pins]
            pins[self.held][1] = self.place(event)
            self.change(pins)
        return True

    def on_release(self, *_args):
        self.held = None
        return True


class PlacePreview(ToolPreview):
    """For tools that add something where the selection is, whatever the layers are."""
    KEEP_SELECTION = True


class SelectionPreview(ToolPreview):
    """For tools that select: what stays out is darkened."""
    def finish(self, trial):
        if self.config.find_property("result") and self.config.get_property("result") != "selection":
            return
        shade = engine.new_layer(trial, "shade")
        with engine.without_selection(trial):
            Gimp.context_push()
            Gimp.context_set_foreground(color("#101030"))
            shade.fill(Gimp.FillType.FOREGROUND)
            Gimp.context_pop()
        shade.set_opacity(88)
        if not Gimp.Selection.is_empty(trial):
            shade.edit_clear()


class EdgePreview(ToolPreview):
    """The cutout over a plain background, which shows what is left of the old one."""
    BACKDROPS = (("White", "#ffffff"), ("Gray", "#808080"), ("Black", "#000000"))
    KEEP_SELECTION = True

    def __init__(self, image, run, config):
        self.backdrop = self.BACKDROPS[0][1]
        super().__init__(image, run, config)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        row.pack_start(Gtk.Label(label=_("See it over")), False, False, 0)
        first = None
        for name, css in self.BACKDROPS:
            first = button = Gtk.RadioButton.new_with_label_from_widget(first, _(name))
            button.connect("toggled", self.on_backdrop, css)
            row.pack_start(button, False, False, 0)
        self.widget.pack_start(row, False, False, 0)

    def on_backdrop(self, button, css):
        if button.get_active():
            self.backdrop = css
            self.live.request()

    def copy(self, image, side):
        """Flat, with the rough selection. If it comes from a mask, that becomes the selection."""
        layers = image.get_selected_layers()
        masked = image if not Gimp.Selection.is_empty(image) or len(layers) != 1 or not layers[0].get_mask() else image.duplicate()
        try:
            if masked is not image:
                masked.undo_disable()
                layer = masked.get_selected_layers()[0]
                masked.select_item(Gimp.ChannelOps.REPLACE, layer.get_mask())
                layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
            copy = small_copy(masked, side if image is getattr(self, "image", None) else 1 << 20, True, True)
            found, x0, y0, x1, y1 = Gimp.Selection.bounds(copy)[1:]
            if found and image is not getattr(self, "image", None):       # close up: hair is lost in the whole photo
                margin = 0.2 * max(x1 - x0, y1 - y0) + 8
                x0, y0 = max(0, int(x0 - margin)), max(0, int(y0 - margin))
                copy.crop(min(copy.get_width(), int(x1 + margin)) - x0, min(copy.get_height(), int(y1 + margin)) - y0, x0, y0)
                shrink(copy, side)
            return copy
        finally:
            if masked is not image:
                masked.delete()

    def update(self, image):
        result = self.config.get_property("result")
        if result == "mask":                 # it looks the same as the selection
            run, self.run = self.run, lambda trial, config: run(trial, Plain(config, result="selection"))
            try:
                super().update(image)
            finally:
                self.run = run
        else:
            super().update(image)

    def finish(self, trial):
        back = engine.new_layer(trial, "back")
        cut = Gimp.Selection.is_empty(trial)      # already a layer of its own
        with engine.without_selection(trial):
            Gimp.context_push()
            Gimp.context_set_foreground(color(self.backdrop))
            back.fill(Gimp.FillType.FOREGROUND)
            Gimp.context_pop()
        if cut:
            trial.lower_item(back)
        else:
            back.edit_clear()


class Plain:
    """The options of a tool with some of them changed."""
    def __init__(self, config, **changes):
        self.config, self.changes = config, changes

    def get_property(self, name):
        return self.changes[name] if name in self.changes else self.config.get_property(name)

    def find_property(self, name):
        return self.config.find_property(name)


def packed(pixbuf):
    """Its bytes, three per pixel, without the empty ones that a row can have at its end."""
    width, step, row, data = pixbuf.get_width(), pixbuf.get_n_channels(), pixbuf.get_rowstride(), pixbuf.get_pixels()
    data = b"".join(data[y * row:y * row + width * step] for y in range(pixbuf.get_height()))
    return data if step == 3 else bytes(v for i, v in enumerate(data) if i % step != 3)


def scaled_gray(values, columns, rows, width, height):
    """One byte per cell, with another number of cells and soft steps."""
    if (columns, rows) == (width, height):
        return values
    data = bytearray(3 * columns * rows)
    data[0::3] = values
    picture = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, False, 8, columns, rows, columns * 3)
    return packed(picture.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR))[0::3]


class FocusPreview:
    """The photo with what stays out in the dark, and a brush to say what should stay and what should go.

    It can be seen from closer: then the window shows a part of the photo, with all its detail, and the strokes are finer.
    """
    LARGEST = 4.0                            # how many times larger than the real pixels
    ROUGH = True                             # there is a quick version of what it shows
    FINEST = 2000                            # the long side of the photo that the selection is worked out with
    BRUSHES = {True: (0.2, 0.9, 0.3), False: (1.0, 0.25, 0.2)}
    HELP, MEMO, BRUSH = "", "strokes", 2
    MARKS = False                            # also boxes and clicks
    MORE = 0                                 # how high is what it has below, besides the usual
    AREA = False                             # it marks an area, and nothing "stays" or "goes"

    def __init__(self, image, _run, config):
        self.config, self.strokes, self.drawing = config, [], False
        self.quick = not config.find_property("mode")
        config.set_property(self.MEMO, "")   # GIMP remembers the last ones, of another photo
        width, height = screen_size()
        # Scaling a large photo down is the slowest part: once is enough for the study and for the picture.
        self.full = self.whole(image)
        base = self.full.duplicate()
        base.undo_disable()
        shrink(base, 1000.0)
        # Each option row below takes room too: with many (Patch, Move and fill) the buttons would end up off the screen.
        room = height - 440 - self.MORE - 40 * max(0, ToolPreview.ROWS - 2)
        small = small_copy(base, max(260, min(680, width - 200 - ToolPreview.ASIDE, round(room * max(1.0, image.get_width() / image.get_height())))))
        self.study = self.study_of(base)
        base.delete()
        layer = small.get_layers()[0]
        self.w, self.h = layer.get_width(), layer.get_height()
        self.first = thumbnail(small), bytes(photo_bytes(layer))
        self.picture, self.pixels = self.first
        small.delete()
        # What is seen: the left and the top, from 0 to 1, and how many times larger.
        self.left, self.top, self.times, self.pointer, self.held = 0.0, 0.0, 1.0, None, None
        self.drawn, self.moving = (0.0, 0.0, 1.0), 0         # the view that the pictures are of, and the timer to renew them
        self.shade = self.last = None
        self.live = Live(lambda: self.settle() or self.draft(), lambda: self.settle() or self.final(), self.forget)

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.canvas.set_size_request(self.w, self.h)
        mask = Gdk.EventMask
        self.canvas.add_events(mask.BUTTON_PRESS_MASK | mask.BUTTON_RELEASE_MASK | mask.POINTER_MOTION_MASK | mask.LEAVE_NOTIFY_MASK
                               | mask.SCROLL_MASK | mask.SMOOTH_SCROLL_MASK)
        for signal, action in (("draw", self.on_draw), ("scroll-event", self.on_wheel), ("leave-notify-event", self.on_leave),
                               ("button-press-event", self.on_hold), ("motion-notify-event", self.on_motion), ("button-release-event", self.on_let_go),
                               ("button-press-event", self.on_press), ("motion-notify-event", self.on_move), ("button-release-event", self.on_release)):
            self.canvas.connect(signal, action)
        view = Gtk.Grid(halign=Gtk.Align.CENTER)
        view.attach(self.canvas, 0, 0, 1, 1)
        self.bars = []
        for way, across, down in ((Gtk.Orientation.HORIZONTAL, 0, 1), (Gtk.Orientation.VERTICAL, 1, 0)):
            place = Gtk.Adjustment(value=0, lower=0, upper=1, page_size=1, step_increment=0.05, page_increment=0.2)
            bar = Gtk.Scrollbar(orientation=way, adjustment=place, opacity=0, sensitive=False)
            view.attach(bar, across, down, 1, 1)
            place.connect("value-changed", self.on_bar)
            self.bars.append(bar)
        self.widget.pack_start(view, False, False, 0)
        hint = Gtk.Label(label=_(self.HELP) if self.HELP else _("Paint over what you want to select. A short stroke is enough: it finds the border by itself.") if self.quick else
                         _("If something is missing or left over, paint over it. A short stroke is enough: it finds the border by itself."),
                         wrap=True, max_width_chars=62, xalign=0)
        line = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        line.pack_start(hint, True, True, 0)
        line.pack_start(self.zoom_buttons(), False, False, 0)
        self.widget.pack_start(line, False, False, 0)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.keep = Gtk.RadioButton.new_with_label(None, _("Paint") if self.AREA else _("This stays"))
        leave = Gtk.RadioButton.new_with_label_from_widget(self.keep, _("Erase (or right click)") if self.AREA else _("This goes (or right click)"))
        self.size = Gtk.Adjustment(value=self.BRUSH, lower=1, upper=10, step_increment=1, page_increment=2)
        size = Gtk.Scale(adjustment=self.size, draw_value=False)
        size.set_size_request(90, -1)
        size.set_tooltip_text(_("Also with Ctrl and the mouse wheel"))
        self.brush = Gtk.RadioButton.new_with_label(None, _("Brush"))
        self.boxes = Gtk.RadioButton.new_with_label_from_widget(self.brush, _("Box and clicks"))
        self.back = Gtk.Button(label=_("Undo last"))
        self.back.connect("clicked", lambda _b: self.change(self.strokes[:-1]))
        self.clear = Gtk.Button(label=_("Start over"))
        self.clear.connect("clicked", lambda _b: self.change([]))
        if self.MARKS:
            above = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
            for item in (self.boxes, self.brush, size):
                above.pack_start(item, False, False, 0)
            self.widget.pack_start(above, False, False, 0)
            self.boxes.set_active(True)
            self.brush.bind_property("active", size, "sensitive", GObject.BindingFlags.SYNC_CREATE)
        for item in (self.keep, leave, *(() if self.MARKS else (Gtk.Label(label=_("Brush")), size)), self.back, self.clear):
            row.pack_start(item, False, False, 0)
        self.widget.pack_start(row, False, False, 0)
        self.change([])

    def whole(self, image):
        """A flat image with the photo, at its real size."""
        return visible_copy(image)[0]

    def study_of(self, base):
        Study.ready = Study(base, self.quick)
        return Study.ready

    # From closer

    def zoom_buttons(self):
        box = Gtk.Box(valign=Gtk.Align.CENTER)
        box.get_style_context().add_class("linked")
        self.closer = []
        for text, tip, times in (("−", _("See more of the photo"), 0.5), ("", _("See the whole photo"), 0.0), ("+", _("See it from closer"), 2.0)):
            button = Gtk.Button(label=text)
            button.set_tooltip_text("%s\n%s" % (tip, _("Also with the mouse wheel. To move around, drag with the middle button.")))
            button.connect("clicked", lambda _b, times=times: self.zoom(times))
            box.pack_start(button, False, False, 0)
            self.closer.append(button)
        self.closer[1].set_size_request(68, -1)
        self.say_zoom()
        return box

    def say_zoom(self):
        largest = max(1.0, self.LARGEST * self.full.get_width() / self.w)
        self.closer[1].set_label("%d %%" % round(100.0 * self.w * self.times / self.full.get_width()))
        for button, useful in zip(self.closer, (self.times > 1, self.times > 1, self.times < largest)):
            button.set_sensitive(useful)

    def part(self):
        return self.left, self.top, self.left + 1 / self.times, self.top + 1 / self.times

    def zoom(self, times, x=None, y=None):
        """See it from closer or from farther, without moving what is under the pointer."""
        x, y = self.w / 2 if x is None else x, self.h / 2 if y is None else y
        wanted = min(max(1.0, self.LARGEST * self.full.get_width() / self.w), max(1.0, self.times * times))
        if wanted != self.times:
            across, down = self.left + x / self.w / self.times, self.top + y / self.h / self.times
            self.times = wanted
            self.go(across - x / self.w / wanted, down - y / self.h / wanted)

    def go(self, left, top):
        """Move to another part of the photo. While it moves, what was already drawn is only stretched: the rest waits."""
        room = 1 - 1 / self.times
        self.left, self.top = min(room, max(0.0, left)), min(room, max(0.0, top))
        self.live.stop()
        if self.moving:
            GLib.source_remove(self.moving)
        self.moving = GLib.timeout_add(70 if self.ROUGH else 160, self.on_still)
        for bar, value in zip(self.bars, (self.left, self.top)):
            place = bar.get_adjustment()
            place.handler_block_by_func(self.on_bar)
            place.configure(value, 0, 1, 0.1 / self.times, 0.8 / self.times, 1 / self.times)
            place.handler_unblock_by_func(self.on_bar)
            bar.set_opacity(self.times > 1)
            bar.set_sensitive(self.times > 1)
        self.say_zoom()
        self.canvas.queue_draw()

    def forget(self):
        self.last = None

    def on_still(self):
        if Work.stop():
            return True
        self.moving = 0
        if not Work.run(self.settle):
            self.forget()
            self.live.rest()
        return False

    def settle(self):
        """Draw again what is seen now, if it is not what was drawn."""
        if self.moving:
            GLib.source_remove(self.moving)
            self.moving = 0
        now = self.left, self.top, self.times
        if now == self.drawn:
            return
        self.drawn = now
        self.picture, self.pixels = self.first
        if self.times > 1:
            self.picture = self.piece(self.full.get_layers()[0])
            self.pixels = packed(self.picture)
        self.look_again()
        self.canvas.queue_draw()

    def look_again(self):
        """Another part is seen: at once roughly, and a moment later as it is."""
        self.last = None
        if self.ROUGH:
            self.shade = None
            self.draft()
            self.live.rest()
        else:
            self.final()

    def piece(self, layer):
        """What is seen now of a layer that covers the whole photo."""
        width, height = layer.get_width(), layer.get_height()
        scale = self.w * self.times / width
        taken = min(1.0, scale)              # larger than its pixels, they are only made larger
        columns, rows = max(1, round(self.w * taken / scale)), max(1, round(self.h * taken / scale))
        area = Gegl.Rectangle.new(round(self.left * width * taken), round(self.top * height * taken), columns, rows)
        data = bytes(layer.get_buffer().get(area, taken, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP))
        picture = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, columns, rows, columns * 3)
        return picture if (columns, rows) == (self.w, self.h) else picture.scale_simple(self.w, self.h, GdkPixbuf.InterpType.BILINEAR)

    def on_bar(self, _place):
        self.go(*(bar.get_adjustment().get_value() for bar in self.bars))

    def on_wheel(self, _widget, event):
        up, _across, down = event.get_scroll_deltas()
        if not up:
            down = {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.DOWN: 1}.get(event.direction, 0)
        if down and event.state & Gdk.ModifierType.CONTROL_MASK:
            self.size.set_value(self.size.get_value() - down * 0.5)
            self.canvas.queue_draw()
        elif down:
            self.zoom(1.25 ** -max(-3, min(3, down)), event.x, event.y)
        return True

    def on_hold(self, _widget, event):
        if event.button == 2:
            self.held = event.x, event.y, self.left, self.top
        return event.button == 2

    def on_let_go(self, _widget, event):
        if event.button == 2:
            self.held = None
        return event.button == 2

    def on_motion(self, _widget, event):
        self.pointer = event.x, event.y
        self.canvas.queue_draw()
        if self.held:
            x, y, left, top = self.held
            self.go(left - (event.x - x) / self.w / self.times, top - (event.y - y) / self.h / self.times)
        return bool(self.held)

    def on_leave(self, *_args):
        self.pointer = None
        self.canvas.queue_draw()
        return False

    def at(self, x, y):
        """Where a place of the photo is in the window."""
        return (x - self.left) * self.w * self.times, (y - self.top) * self.h * self.times

    def change(self, strokes):
        self.strokes = strokes
        self.config.set_property(self.MEMO, json.dumps(strokes) if strokes else "")
        for button in (self.back, self.clear):
            button.set_sensitive(bool(strokes))
        self.live.request()

    def show(self, alpha):
        data = bytearray((24, 12, 48, 0)) * (self.w * self.h)
        data[3::4] = alpha.translate(bytes(round((255 - a) * 0.86) for a in range(256)))
        self.shade = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, True, 8, self.w, self.h, self.w * 4)
        self.canvas.queue_draw()

    def draft(self):
        if self.shown() == self.last:          # an option that does not change the picture, such as soft edges
            return
        cells, width, height, _exact = self.study.choose(self.config)
        if not self.quick and mode_of(self.config) == "blurred":
            cells = [not c for c in cells]
        self.show(bytes(255 if c else 0 for c in resample(cells, width, height, self.w, self.h, self.part())))

    def final(self):
        if self.shown() != self.last:
            self.show(self.exact())
            self.last = self.shown()

    def exact(self):
        """The selection as it will be, for what is seen. From very close it has no more detail than the real one."""
        if self.times == 1:
            return self.study.alpha(self.config, self.pixels, self.w, self.h)
        real = min(self.FINEST, max(self.full.get_width(), self.full.get_height())) / max(self.w, self.h) / self.times
        columns, rows = (max(1, round(side * min(1.0, real))) for side in (self.w, self.h))
        pixels = self.pixels if real >= 1 else packed(self.picture.scale_simple(columns, rows, GdkPixbuf.InterpType.BILINEAR))
        alpha = self.study.alpha(self.config, pixels, columns, rows, self.part())
        if alpha is not None:
            return scaled_gray(alpha, columns, rows, self.w, self.h)
        alpha = self.study.alpha(self.config, self.first[1], self.w, self.h)
        return bytes(resample(alpha, self.w, self.h, self.w, self.h, self.part()))

    def shown(self):
        return self.study.options(self.config), not self.quick and self.config.get_property("no-sky")

    def draw_photo(self, cr):
        Gdk.cairo_set_source_pixbuf(cr, self.picture, 0, 0)
        cr.paint()
        if self.shade:
            Gdk.cairo_set_source_pixbuf(cr, self.shade, 0, 0)
            cr.paint()

    def on_draw(self, _widget, cr):
        left, top, times = self.drawn
        cr.save()
        if (left, top, times) != (self.left, self.top, self.times):          # it moves: the whole photo, and over it what was drawn
            cr.save()
            cr.translate(*self.at(0, 0))
            cr.scale(self.times, self.times)
            Gdk.cairo_set_source_pixbuf(cr, self.first[0], 0, 0)
            cr.paint()
            cr.restore()
            cr.translate(*self.at(left, top))
            cr.scale(self.times / times, self.times / times)
            cr.rectangle(0, 0, self.w, self.h)
            cr.clip()
        self.draw_photo(cr)
        cr.restore()
        self.draw_strokes(cr)
        if self.pointer and not self.held and (not self.MARKS or self.brush.get_active()):       # what the brush would cover
            for width, tone in ((3, 0), (1, 1)):
                cr.set_source_rgba(tone, tone, tone, 0.8)
                cr.set_line_width(width)
                cr.arc(*self.pointer, max(1.5, self.size.get_value() / 200.0 * max(self.w, self.h)), 0, 6.3)
                cr.stroke()

    def draw_strokes(self, cr):
        cr.set_line_cap(1)
        cr.set_line_join(1)
        for stroke in self.strokes:
            if "points" not in stroke:
                continue
            cr.set_source_rgba(*self.BRUSHES[stroke["keep"]], 0.75)
            cr.set_line_width(max(3, 2 * stroke["size"] * max(self.w, self.h) * self.times))
            points = stroke["points"]
            cr.move_to(*self.at(*points[0]))
            for point in points[1:] or points:
                x, y = self.at(*point)
                cr.line_to(x + 0.01, y)
            cr.stroke()

    def place(self, event):
        return [round(min(1.0, max(0.0, self.left + event.x / self.w / self.times)), 5),
                round(min(1.0, max(0.0, self.top + event.y / self.h / self.times)), 5)]

    def on_press(self, _widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button not in (1, 3):
            return True
        self.drawing = True
        self.strokes = self.strokes + [{"keep": self.keep.get_active() and event.button == 1,
                                        "size": round(self.size.get_value() / 200.0 / self.times, 6), "points": [self.place(event)]}]
        self.canvas.queue_draw()
        return True

    def on_move(self, _widget, event):
        if self.drawing:
            self.strokes[-1]["points"].append(self.place(event))
            self.canvas.queue_draw()
        return True

    def on_release(self, *_args):
        if self.drawing:
            self.drawing = False
            self.change(self.strokes)
        return True

    def close(self):
        self.live.stop()
        if self.moving:
            GLib.source_remove(self.moving)
            self.moving = 0
        self.full.delete()


class SubjectPreview(FocusPreview):
    """What a small neural network has found. Boxes and clicks correct it, and a brush for what is very small."""
    WHOLE = MARKS = True
    STUDY = Subject
    SIMPLE = "If something is missing or left over, paint over it. A short stroke is enough: it finds the border by itself."
    HELP = "If it chose badly, drag a box around what should stay. Then click to add a part, or right click to take one away. The brush is for small details."

    def __init__(self, image, run, config):
        self.more, simple = None, self.STUDY is Subject and not networks.is_ready(files_folder(), "subject")
        if simple:
            self.HELP = self.SIMPLE
        super().__init__(image, run, config)
        if simple:
            self.brush.set_active(True)      # without the networks, the brush is what corrects it
        elif self.STUDY is Subject and not networks.is_ready(files_folder(), "object"):
            self.more = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
            button = Gtk.Button(label=_("Download"))
            button.connect("clicked", self.on_more)
            self.more.pack_start(Gtk.Label(label=_("One more download finds whole people and things better.")), False, False, 0)
            self.more.pack_start(button, False, False, 0)
            self.widget.pack_start(self.more, False, False, 0)

    def on_more(self, _button):
        if bring_files("object", self.widget.get_toplevel()):
            self.study.improve()
            self.last = None
            self.more.hide()
            self.live.request()

    def whole(self, image):
        return photo_of(image, self.WHOLE)[0]

    def study_of(self, base):
        self.STUDY.ready = self.STUDY(base)
        return self.STUDY.ready

    def shown(self):
        return self.study.options(self.config)

    def change(self, strokes):
        """The first box asks for the network that finds objects, if it is not here yet."""
        if any("points" not in mark for mark in strokes) and not networks.is_ready(files_folder(), "object"):
            if not bring_files("object", self.widget.get_toplevel()):
                strokes = [mark for mark in strokes if "points" in mark]
                self.brush.set_active(True)
        super().change(strokes)

    def stays(self, button):
        return button == 1 and self.keep.get_active()

    def on_press(self, widget, event):
        if not self.boxes.get_active():
            return super().on_press(widget, event)
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button in (1, 3):
            self.drawing, self.start, self.end = event.button, self.place(event), self.place(event)
        return True

    def on_move(self, widget, event):
        if not self.boxes.get_active():
            return super().on_move(widget, event)
        if self.drawing:
            self.end = self.place(event)
            self.canvas.queue_draw()
        return True

    def on_release(self, *args):
        if not self.boxes.get_active():
            return super().on_release(*args)
        button, self.drawing = self.drawing, False
        if button:
            (x0, y0), (x1, y1) = self.start, self.end
            box = abs(x1 - x0) * self.w * self.times > 8 and abs(y1 - y0) * self.h * self.times > 8
            self.change(self.strokes + [{**({"box": [x0, y0, x1, y1]} if box else {"x": x0, "y": y0}), "keep": self.stays(button)}])
        return True

    def draw_strokes(self, cr):
        super().draw_strokes(cr)
        marks = [mark for mark in self.strokes if "points" not in mark]
        if self.drawing and self.boxes.get_active():
            marks.append({"box": [*self.start, *self.end], "keep": self.stays(self.drawing)})
        for mark in marks:
            for width, tone in ((3, (0, 0, 0)), (1.5, self.BRUSHES[mark["keep"]])):
                cr.set_line_width(width)
                cr.set_source_rgb(*tone)
                if "box" in mark:
                    (left, top), (right, bottom) = self.at(*mark["box"][:2]), self.at(*mark["box"][2:])
                    cr.rectangle(left, top, right - left, bottom - top)
                    cr.stroke()
                else:
                    cr.arc(*self.at(mark["x"], mark["y"]), 5, 0, 6.3)
                    cr.fill() if width < 3 else cr.stroke()


class SkyPreview(FocusPreview):
    """The sky that was found, and the brush of the other windows."""
    HELP = "If something is missing or left over, paint over it. A short stroke is enough: it finds the border by itself."
    FINEST = 1 << 20

    def study_of(self, base):
        SkyStudy.ready = SkyStudy(base)
        return SkyStudy.ready

    def shown(self):
        return self.study.options(self.config)


class PartsPreview(SkyPreview):
    """The parts of the people that were chosen. While one more is worked out, its rough shape is already seen."""
    HELP = "Choose the parts at the side. If something is missing or left over, paint over it: a short stroke is enough."
    FINEST = 2000

    def __init__(self, image, run, config):
        self.problem, self.on_change = None, lambda: None
        super().__init__(image, run, config)
        self.note = Gtk.Label(wrap=True, max_width_chars=70)
        self.widget.pack_start(self.note, False, False, 0)

    def study_of(self, base):
        People.ready = People(base)
        return People.ready

    def draft(self):
        if self.shown() != self.last:
            self.show(self.study.rough(self.config, self.w, self.h, self.part()))
            self.say()

    def final(self):
        super().final()
        self.say()

    def say(self):
        self.problem = _("Choose at least one part.") if not self.study.wanted(self.config) else None
        found = any(max(part) > 0.5 for name, part in self.study.parts.items() if name != "other")
        self.note.set_text(self.problem or ("" if found else _("No person was found in this photo.")))
        self.on_change()


class NewSkyPreview(SkyPreview):
    """The photo with the new sky already in its place."""
    ROUGH, MORE = False, 30

    def __init__(self, image, run, config):
        self.done, self.problem, self.on_change = None, None, lambda: None
        super().__init__(image, run, config)
        row = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER)
        self.before = Gtk.ToggleButton(label=_("Show before"))
        self.before.connect("toggled", lambda _b: self.canvas.queue_draw())
        self.note = Gtk.Label(wrap=True, max_width_chars=60)
        row.pack_start(self.before, False, False, 0)
        row.pack_start(self.note, False, False, 0)
        self.widget.pack_start(row, False, False, 0)

    def draft(self):
        """Only the final version: a moment later it is there."""

    def shown(self):
        file = self.config.get_property("photo")
        return file and file.get_uri(), [self.config.get_property(p.name) for p in self.config.list_properties()
                                         if p.name in ("strokes", "scale", "horizontal", "vertical", "flip", "brightness", "temperature", "light", "shift", "fade")]

    def final(self):
        if self.shown() == self.last:
            return
        self.last, self.problem = self.shown(), None
        bench = Gimp.Image.new(self.w, self.h, Gimp.ImageBaseType.RGB)
        try:
            bench.undo_disable()
            photo = layer_of(bench, [self.pixels[c::3] for c in range(3)], self.w, self.h)
            put_sky(bench, self.study, self.config, photo, self.w * self.times, round(self.left * self.w * self.times), round(self.top * self.h * self.times))
            self.done = thumbnail(bench)
        except ValueError as e:
            self.problem, self.done = str(e), None
        finally:
            bench.delete()
        self.note.set_text(self.problem or "")
        self.canvas.queue_draw()
        self.on_change()

    def draw_photo(self, cr):
        Gdk.cairo_set_source_pixbuf(cr, self.picture if self.before.get_active() or not self.done else self.done, 0, 0)
        cr.paint()

    def draw_strokes(self, cr):
        if self.drawing:
            super().draw_strokes(cr)


class CutoutPreview(SubjectPreview):
    """The cutout as it will be, over squares where it is transparent. With the mouse on it, what was removed shows faintly."""
    WHOLE = False

    def __init__(self, image, run, config):
        self.over = False
        super().__init__(image, run, config)
        self.canvas.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        for signal, over in (("enter-notify-event", True), ("leave-notify-event", False)):
            self.canvas.connect(signal, self.on_cross, over)

    def on_cross(self, _widget, _event, over):
        self.over = over
        self.canvas.queue_draw()
        return False

    def show(self, alpha):
        data = bytearray(4 * self.w * self.h)
        for channel in range(3):
            data[channel::4] = self.pixels[channel::3]
        data[3::4] = alpha
        self.shade = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, True, 8, self.w, self.h, self.w * 4)
        self.canvas.queue_draw()

    def final(self):
        super().final()
        self.canvas.queue_draw()             # the background may be another one

    def draw_photo(self, cr):
        if self.config.get_property("background") == "color":
            cr.set_source_rgb(*engine.to_srgb(self.config.get_property("color"), "#ffffff"))
            cr.paint()
        else:
            cr.set_source_rgb(0.6, 0.6, 0.6)
            cr.paint()
            cr.set_source_rgb(0.4, 0.4, 0.4)
            for y in range(0, self.h, 10):
                for x in range(y // 10 % 2 * 10, self.w, 20):
                    cr.rectangle(x, y, 10, 10)
            cr.fill()
        if self.over or self.drawing:
            Gdk.cairo_set_source_pixbuf(cr, self.picture, 0, 0)
            cr.paint_with_alpha(0.35)
        if self.shade:
            Gdk.cairo_set_source_pixbuf(cr, self.shade, 0, 0)
            cr.paint()


def bring_files(name, parent=None, without=False):
    """Ask before downloading what a tool needs, and show how it goes. Returns whether it can start.

    without: the tool also has a way to work without it.
    """
    if networks.is_ready(files_folder(), name):
        return True
    dialog = Gtk.Dialog(title=_("Download") if without else _("One download is needed"), transient_for=parent, modal=parent is not None)
    dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    if without:
        dialog.add_button(_("Continue without it") if name == "sky" else _("Continue without them"), Gtk.ResponseType.ACCEPT)
    start = dialog.add_button(_("Download"), Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.OK)
    less = _("Without it, the sky is found from its colors. It is less exact, and you will use the brush more.") if name == "sky" else (
        _("Without them, the skin is found only from its color, and wood or sand can be taken for it.") if "parts" in name else _(WITHOUT))
    text, bar, state = Gtk.Label(xalign=0, wrap=True, max_width_chars=56), Gtk.ProgressBar(no_show_all=True), {"stop": False}
    try:
        text.set_text("\n\n".join([(_("This tool works best with a small neural network. It is downloaded only once (%d MB).") if name == "sky" else
                                    _("This tool works best with some small neural networks. They are downloaded only once (%d MB).") if without else
                                    _("This tool needs a small neural network. It is downloaded only once (%d MB)."))
                                   % max(1, round(networks.megabytes(files_folder(), name))),
                                   _("It works on your computer, without an account and without prompts. Your photos are not sent anywhere."),
                                   _("You can delete it whenever you want in Nortlight > Downloaded files."),
                                   *([less] if without else [])]))
    except networks.Problem as e:
        text.set_text("\n\n".join([explain(e), *([less] if without else [])]))
        start.set_sensitive(False)
    area = dialog.get_content_area()
    area.set_border_width(12)
    area.set_spacing(12)
    area.pack_start(text, False, False, 0)
    area.pack_start(bar, False, False, 0)
    dialog.show_all()

    def progress(share):                     # these three run in the other thread, and only GTK's own may touch the window
        if state["stop"]:
            raise networks.Interrupted
        GLib.idle_add(bar.set_fraction, share)

    def ended(error):
        if state["stop"]:
            return
        bar.hide()
        start.set_sensitive(True)
        if error:
            text.set_text(error)
        else:
            dialog.response(Gtk.ResponseType.ACCEPT)

    def work():
        error = ""
        try:
            networks.download(files_folder(), name, progress)
        except networks.Interrupted:
            return
        except (OSError, networks.Problem) as e:
            error = explain(e)
        GLib.idle_add(ended, error)
    while True:
        answer = dialog.run()
        if answer != Gtk.ResponseType.OK:
            break
        start.set_sensitive(False)
        bar.set_fraction(0)
        bar.show()
        threading.Thread(target=work, daemon=True).start()
    state["stop"] = True
    dialog.destroy()
    return answer == Gtk.ResponseType.ACCEPT


class SubjectBlurPreview(SubjectPreview):
    """The subject over the blurred background, with the same brush."""
    ROUGH = False
    def __init__(self, image, run, config):
        self.alpha = None
        super().__init__(image, run, config)

    def draft(self):
        """Only the sharp version: a moment later it is there."""

    def shown(self):
        return self.study.options(self.config), self.config.get_property("amount"), self.config.get_property("lights")

    def show(self, alpha):
        bench = Gimp.Image.new(self.w, self.h, Gimp.ImageBaseType.RGB)
        try:
            bench.undo_disable()
            photo = layer_of(bench, [self.pixels[c::3] for c in range(3)], self.w, self.h)
            away = layer_of(bench, [alpha.translate(BEYOND)] * 3, self.w, self.h)
            blurred_behind(bench, photo, away, self.times * reach_of(bench, self.config.get_property("amount")), self.config.get_property("lights") / 100.0)
            self.shade = thumbnail(bench)
        finally:
            bench.delete()
        data = bytearray(4 * self.w * self.h)
        for channel in range(3):
            data[channel::4] = self.pixels[channel::3]
        data[3::4] = alpha
        self.subject = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, True, 8, self.w, self.h, self.w * 4)
        self.canvas.queue_draw()

    def draw_photo(self, cr):
        super().draw_photo(cr)
        if self.shade:
            Gdk.cairo_set_source_pixbuf(cr, self.subject, 0, 0)
            cr.paint()


class ShapePreview(SubjectPreview):
    """What keeps its shape on one side, with the marks to correct it, and the photo with its new shape on the other."""
    BRUSH = 5
    SIMPLE = "What is lit keeps its shape. Paint over what is missing, or with the right button over what can change."
    HELP = "What is lit keeps its shape. If something is missing, drag a box around it. Then click to add a part, or right click to take one away."

    def __init__(self, image, run, config):
        self.problem, self.on_change, self.plan, self.seen, self.busy = None, lambda: None, None, None, False
        config.set_property("format", "free")        # each photo starts as it is
        config.set_property("width", 100.0)
        config.set_property("height", 100.0)
        self.real = image.get_width(), image.get_height()
        super().__init__(image, run, config)
        self.plan, self.quick_one = Plan(self.study), Quick(self.first[1], self.w, self.h)
        self.aside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.room = (max(200, ToolPreview.ASIDE - 40), max(160, min(330, screen_size()[1] - 500))) if ToolPreview.ASIDE else (260, 160)
        self.result, self.note = Gtk.Image(), Gtk.Label(wrap=True, max_width_chars=44, justify=Gtk.Justification.CENTER)
        self.result.set_size_request(-1, self.room[1])
        self.aside.pack_start(self.result, False, False, 0)
        self.aside.pack_start(self.note, False, False, 0)
        if not ToolPreview.ASIDE:
            self.widget.pack_start(self.aside, False, False, 0)
        self.handlers = [config.connect("notify::" + name, self.on_size) for name in ("format", "width", "height")]

    def forget(self):
        self.last = self.seen = None

    def close(self):
        for one in self.handlers:
            self.config.disconnect(one)
        super().close()

    def on_size(self, config, option):
        """The format moves the two sliders, and moving one of them leaves the format."""
        if self.busy:
            return
        self.busy = True
        if option.name != "format":
            config.set_property("format", "free")
        elif config.get_property("format") != "free":
            across, down = goal(*self.real, config)
            config.set_property("width", 100 * across)
            config.set_property("height", 100 * down)
        self.busy = False

    def draft(self):
        """What is protected, without its exact outline: here only the area matters."""
        if self.shown() != self.last:
            self.last, (width, height) = self.shown(), self.study.grid
            found = self.study.corrected(self.config)
            self.show(bytes(round(255 * v) for v in resample(found, width, height, self.w, self.h, self.part())))
        self.new_shape()

    def final(self):
        self.draft()

    def new_shape(self):
        across, down = goal(*self.real, self.config)
        now = self.study.options(self.config), across, down, self.config.get_property("protect")
        if self.plan is None or now == self.seen:
            return
        self.seen = now
        size = self.w * across, self.h * down
        k = min(1.0, *(room / side for room, side in zip(self.room, size)))
        wide, high = (max(2, round(side * k)) for side in size)
        columns, rows, much = self.plan.changes(self.config, across, down)
        # Twice as large as it is seen, so that its lines are smooth.
        data = self.quick_one.picture(columns, rows, 2 * wide, 2 * high)
        picture = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, True, 8, 2 * wide, 2 * high, 8 * wide)
        self.result.set_from_pixbuf(picture.scale_simple(wide, high, GdkPixbuf.InterpType.BILINEAR))
        real = max(1, round(self.real[0] * across)), max(1, round(self.real[1] * down))
        self.problem = _("Choose a format, or another width or height.") if real == self.real else None
        self.note.set_text(self.problem or "%d × %d px" % real + ("\n" + _("The subject takes almost the whole photo, so it changes too. Cropping can be better.") if much else ""))
        self.on_change()


class ObjectPreview(SubjectPreview):
    """Nothing is chosen until something is marked."""
    STUDY, MEMO = Objects, "marks"
    HELP = "Drag a box around the object, or click on it. With “This goes” or the right button, a box or a click takes away what is there."

    def draw_photo(self, cr):
        if self.strokes:
            super().draw_photo(cr)
        else:
            Gdk.cairo_set_source_pixbuf(cr, self.picture, 0, 0)
            cr.paint()


class RetouchPreview(FocusPreview):
    """A brush to say what is covered, and the photo as it will be. A selection made before counts until something is painted."""
    HELP, AREA = "Paint over what you want to cover.", True

    def __init__(self, image, run, config):
        self.run, self.source, self.made = run, visible_copy(image, True)[0], None
        self.fine = self.source.duplicate()  # to see it from closer, if it is needed
        self.fine.undo_disable()
        shrink(self.fine, 2000.0)
        super().__init__(image, run, config)
        self.source.scale(self.w, self.h)
        self.note = Gtk.Label(wrap=True, max_width_chars=70)
        self.widget.pack_start(self.note, False, False, 0)

    def study_of(self, _base):
        return None

    def draft(self):
        """There is none: finding the best place takes a moment."""

    def shown(self):
        return self.strokes, self.times > 1.5, [str(self.config.get_property(p.name)) for p in self.config.list_properties()]

    def look_again(self):
        self.shade = self.piece(self.made.get_layers()[0]) if self.made else None
        self.live.rest()

    def forget(self):
        if self.made:
            self.made.delete()
        self.shade = self.made = self.last = None

    def final(self):
        shown = self.shown()
        if shown == self.last:
            return
        self.forget()
        self.last, error = shown, ""
        if self.strokes or not Gimp.Selection.is_empty(self.source):
            copy = (self.fine if self.times > 1.5 else self.source).duplicate()
            try:
                copy.undo_disable()
                self.run(copy, self.config)
                copy.flatten()
                self.made = copy
                self.shade = self.piece(copy.get_layers()[0])
            except ValueError as e:
                error = str(e)
                copy.delete()
            except pauses.Stopped:
                copy.delete()
                raise
        self.note.set_text(error)
        self.canvas.queue_draw()

    def change(self, strokes):
        self.shade = None                    # the strokes show until the result is ready
        SOURCES.clear()
        super().change(strokes)

    def draw_strokes(self, cr):
        if self.drawing or not self.shade:
            super().draw_strokes(cr)

    def on_press(self, widget, event):
        self.shade = None
        return super().on_press(widget, event)

    def close(self):
        super().close()
        self.forget()
        self.source.delete()
        self.fine.delete()


class PatchPreview(RetouchPreview):
    """Each thing that is painted disappears at once, on the photo at its real size. What was covered before stays covered."""
    HELP = "Click on a blemish, or paint over what you want to cover. Each thing takes what is close to it."
    BRUSH = 3

    def __init__(self, image, run, config):
        self.healing = Healing.ready = Healing(image)
        self.waiting, self.more, self.closed = [], 0, False
        super().__init__(image, run, config)

    def by_itself(self):
        return self.config.get_property("source") == "auto" and any(s["keep"] for s in self.strokes)

    def final(self):
        if not self.by_itself():
            self.healing.follow([])
            super().final()
            return
        areas = separate(self.strokes, *self.healing.size)
        try:                                 # one at a time, and painting something else does not end the one that was started
            with pauses.needed():
                left = self.healing.follow(areas, self.config.get_property("blend") / 100.0, 1)
            self.waiting = [stroke for area in areas[len(areas) - left:] for stroke in area.strokes]
            self.note.set_text("")
            if left and not self.more:
                self.more = GLib.idle_add(self.go_on)
        except ValueError as e:
            self.note.set_text(str(e))
        self.last = None
        self.look_again()

    def go_on(self):
        self.more = 0
        if Work.stop():
            self.more = GLib.timeout_add(30, self.go_on)
        else:
            self.live.draw(lambda: self.settle() or self.final())
        return False

    def forget(self):
        if not self.by_itself():
            super().forget()
        elif not self.more and not self.closed:                          # what is left waits its turn
            self.more = GLib.idle_add(self.go_on)

    def close(self):
        self.closed = True
        if self.more:
            GLib.source_remove(self.more)
        super().close()

    def look_again(self):
        if not self.by_itself():
            super().look_again()
            return
        self.shade = self.piece(self.healing.flat)
        self.canvas.queue_draw()

    def change(self, strokes):
        self.waiting = [s for s in self.waiting if s in strokes]
        FocusPreview.change(self, strokes)
        SOURCES.clear()

    def on_press(self, widget, event):
        before = len(self.strokes)
        FocusPreview.on_press(self, widget, event)
        self.waiting = self.waiting + self.strokes[before:]
        return True

    def draw_strokes(self, cr):
        every = self.strokes
        self.strokes = self.waiting if self.drawing or self.by_itself() else [] if self.shade else every
        try:
            FocusPreview.draw_strokes(self, cr)
        finally:
            self.strokes = every


class MovePreview(RetouchPreview):
    HELP = "Paint over what you want to move. A short stroke is enough: it finds the border by itself."

    def study_of(self, base):
        Study.ready = Study(base, True)
        return Study.ready


class SkinPreview(FocusPreview):
    """The skin already smooth, and a brush to say which one. What does not count as skin is dark, if that is wanted."""
    HELP = "If something that is not skin stays light, paint over the skin, and only that counts. A short stroke is enough. See it from closer to judge the pores."
    MORE, ROUGH = 30, False

    def __init__(self, image, run, config):
        self.smooth, self.dark = None, None
        self.skin = Skin.ready = Skin(image)
        super().__init__(image, run, config)
        row = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER)
        self.before, self.where = Gtk.ToggleButton(label=_("Show before")), Gtk.CheckButton(label=_("Darken what is not skin"), active=True)
        for button in (self.before, self.where):
            button.connect("toggled", lambda _b: self.canvas.queue_draw())
            row.pack_start(button, False, False, 0)
        self.note = Gtk.Label(wrap=True, max_width_chars=70)
        self.widget.pack_start(row, False, False, 0)
        self.widget.pack_start(self.note, False, False, 0)

    def study_of(self, _base):
        return self.skin.colors

    def draft(self):
        """Only the final version: a moment later it is there."""

    def shown(self):
        return [self.config.get_property(name) for name in ("strokes", "amount", "size")]

    def final(self):
        if self.shown() == self.last:
            return
        self.last = self.shown()
        self.skin.choose(self.config.get_property("strokes"))
        self.note.set_text("" if self.skin.across else _("No skin was found. Paint over it."))
        self.smooth = self.dark = None
        if self.skin.across:
            scale = self.w * self.times / self.full.get_width()
            bench = Gimp.Image.new(self.w, self.h, Gimp.ImageBaseType.RGB)
            try:
                bench.undo_disable()
                layer_of(bench, [self.pixels[c::3] for c in range(3)], self.w, self.h)
                left, top = round(self.left * self.w * self.times), round(self.top * self.h * self.times)
                self.skin.place(bench, self.config.get_property("size"), left, top, scale).set_opacity(self.config.get_property("amount"))
                self.smooth = thumbnail(bench)
            finally:
                bench.delete()
            cells = [max(1, min(there, round(here / self.times))) for there, here in zip((self.w, self.h), self.skin.size)]
            cover = scaled_gray(bytes(resample(self.skin.mask, *self.skin.size, *cells, self.part())), *cells, self.w, self.h)
            data = bytearray((24, 12, 48, 0)) * (self.w * self.h)
            data[3::4] = cover.translate(bytes(round((255 - a) * 0.6) for a in range(256)))
            self.dark = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, True, 8, self.w, self.h, self.w * 4)
        self.canvas.queue_draw()

    def draw_photo(self, cr):
        before = self.before.get_active()
        for picture in (self.picture, None if before else self.smooth, self.dark if self.where.get_active() and not before else None):
            if picture:
                Gdk.cairo_set_source_pixbuf(cr, picture, 0, 0)
                cr.paint()

    def draw_strokes(self, cr):
        if self.drawing or self.where.get_active() and not self.before.get_active():
            super().draw_strokes(cr)


class DepthPreview(ToolPreview):
    """A click says what is in focus."""
    def __init__(self, image, run, config):
        config.set_property("spot", "")
        depths.known.clear()
        base = photo_of(image, True)[0]
        try:
            depths.known["depth"] = depths.depth_of(base)
        finally:
            base.delete()
        super().__init__(image, run, config)
        self.widget.remove(self.picture)
        touch = Gtk.EventBox(halign=Gtk.Align.CENTER)
        touch.add(self.picture)
        touch.connect("button-press-event", self.on_press)
        self.widget.pack_start(touch, False, False, 0)
        self.widget.reorder_child(touch, 0)
        self.widget.pack_start(Gtk.Label(label=_("Click on what should be in focus."), wrap=True), False, False, 0)

    def on_press(self, _widget, event):
        self.config.set_property("spot", json.dumps([round(event.x / self.before.get_width(), 4), round(event.y / self.before.get_height(), 4)]))
        return True

    def finish(self, trial):
        x, y = depths.spot_of(self.config)
        width, height = trial.get_width(), trial.get_height()
        mark = engine.new_layer(trial, "mark")
        r = max(2, round(max(width, height) / 60))
        with engine.without_selection(trial):
            for size, shade in ((r, "#ffffff"), (r * 0.6, "#2f7bff")):
                trial.select_ellipse(Gimp.ChannelOps.REPLACE, x * width - size, y * height - size, 2 * size, 2 * size)
                Gimp.context_push()
                Gimp.context_set_foreground(color(shade))
                mark.edit_fill(Gimp.FillType.FOREGROUND)
                Gimp.context_pop()


class PiecePreview:
    """A piece of the photo at 100 %, before and after, with a line between them. The small photo chooses the piece."""
    def __init__(self, image, _run, config):
        self.config, self.at, self.made = config, (0.5, 0.45), None
        self.image = small_copy(image, 1 << 20)
        self.photo = self.image.get_layers()[0]
        full = self.image.get_width(), self.image.get_height()
        width, height = screen_size()
        self.size = min(460, width - 340), max(200, min(320, height - 480))
        small = small_copy(self.image, 170)
        self.map = thumbnail(small)
        small.delete()
        self.full = full
        first = self.picture(self.photo, *self.window())
        self.split = Split(first, first)
        self.view = Gtk.DrawingArea(valign=Gtk.Align.START)
        self.view.set_size_request(self.map.get_width(), self.map.get_height())
        self.view.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_MOTION_MASK)
        self.view.connect("draw", self.on_draw)
        self.view.connect("button-press-event", self.on_choose)
        self.view.connect("motion-notify-event", self.on_choose)
        self.note = Gtk.Label(wrap=True, max_width_chars=70)
        row = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        row.pack_start(self.view, False, False, 0)
        row.pack_start(self.split.canvas, False, False, 0)
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.widget.pack_start(row, False, False, 0)
        self.widget.pack_start(Gtk.Label(label=_("Left: before. Right: after. Click on the small photo to see another part.")), False, False, 0)
        self.widget.pack_start(self.note, False, False, 0)
        self.live = Live(lambda: None, self.final)

    def times(self):
        return int(self.config.get_property("times")) if self.config.find_property("times") else 1

    def window(self):
        """The piece that is shown: left, top, width, height."""
        across, down = (max(16, min(full, size // self.times())) for full, size in zip(self.full, self.size))
        return (min(self.full[0] - across, max(0, round(self.at[0] * self.full[0] - across / 2))),
                min(self.full[1] - down, max(0, round(self.at[1] * self.full[1] - down / 2))), across, down)

    @staticmethod
    def picture(layer, left, top, across, down):
        data = bytes(layer.get_buffer().get(Gegl.Rectangle.new(left, top, across, down), 1.0, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP))
        return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, across, down, across * 3)

    def on_draw(self, _widget, cr):
        Gdk.cairo_set_source_pixbuf(cr, self.map, 0, 0)
        cr.paint()
        k = self.map.get_width() / self.full[0]
        left, top, across, down = (v * k for v in self.window())
        for width, shade in ((3, 0), (1.5, 1)):
            cr.set_source_rgb(shade, shade, shade)
            cr.set_line_width(width)
            cr.rectangle(left, top, across, down)
            cr.stroke()

    def on_choose(self, _widget, event):
        self.at = min(1.0, max(0.0, event.x / self.map.get_width())), min(1.0, max(0.0, event.y / self.map.get_height()))
        self.view.queue_draw()
        self.live.request()
        return True

    NETWORK = None                           # (tool, file): opened before the clock starts

    def network(self):
        return self.NETWORK

    def final(self):
        left, top, across, down = self.window()
        if self.network():
            try:                             # getting the network ready happens once, not once per piece:
                networks.network(files_folder(), *self.network())    # out of the estimate
            except networks.Problem:
                pass
        start = time.time()
        rebuild.last_run.clear()
        try:
            self.split.before, self.split.after = self.both(left, top, across, down)
            took = time.time() - start
            # Measured on the network's own work, tiles and joints counted as on the whole photo.
            seconds = rebuild.estimate(*self.full) or took * self.full[0] * self.full[1] / (across * down)
            self.note.set_text(_("The whole photo will take about %d seconds.") % max(1, round(seconds)) if seconds < 100 else
                               _("The whole photo will take about %d minutes.") % round(seconds / 60))
        except ValueError as e:
            self.note.set_text(str(e))
        self.split.canvas.set_size_request(self.split.after.get_width(), self.split.after.get_height())
        self.split.canvas.queue_draw()
        self.view.queue_draw()

    def piece(self, left, top, across, down):
        """An image with only that piece."""
        copy = engine.empty_copy(self.image)
        layer = Gimp.Layer.new_from_drawable(self.photo, copy)
        copy.insert_layer(layer, None, 0)
        copy.crop(across, down, left, top)
        return copy

    def close(self):
        self.live.stop()
        self.image.delete()


class NoisePreview(PiecePreview):
    NETWORK = ("noise", 0)

    def both(self, *window):
        copy = self.piece(*window)
        try:
            rebuild.reduce_noise(copy, self.config)
            return self.picture(self.photo, *window), thumbnail(copy)
        finally:
            copy.delete()


class LargerPreview(PiecePreview):
    def network(self):
        return "enlarge", 1 if self.times() == 2 else 0

    def both(self, *window):
        copy, times = self.piece(*window), self.times()
        try:
            larger = rebuild.enlarged(copy, times, self.config.get_property("detail") / 100.0)
            try:
                after = thumbnail(larger)
            finally:
                larger.delete()
        finally:
            copy.delete()
        before = self.picture(self.photo, *window)
        return before.scale_simple(after.get_width(), after.get_height(), GdkPixbuf.InterpType.BILINEAR), after


class DetailPreview(ToolPreview):
    """For sharpening: the center of the photo, or of the selection, at 100 %."""
    def copy(self, image, side):
        if image is getattr(self, "image", None):
            return image.duplicate()
        self.full = 1
        empty = Gimp.Selection.is_empty(image)
        x0, y0, x1, y1 = (0, 0, image.get_width(), image.get_height()) if empty else Gimp.Selection.bounds(image)[2:]
        copy = small_copy(image, 1 << 20)
        w, h = min(side, copy.get_width()), min(round(side * 0.7), copy.get_height())
        x = min(max(0, (x0 + x1 - w) // 2), copy.get_width() - w)
        y = min(max(0, (y0 + y1 - h) // 2), copy.get_height() - h)
        copy.crop(w, h, x, y)
        self.full = max(w, h)
        return copy


class FrequencyPreview:
    """The two layers of a frequency separation, at 100 %, for an area the user picks.

    The photo as a whole does not change, and pores are lost when it is scaled down.
    """
    SIDE, MARGIN = 260, 60                   # shown area, and what the blur needs around it

    def __init__(self, image, run, config):
        self.run, self.config = run, config
        self.photo = small_copy(image, 1 << 20)          # flattened, at full size
        self.area = None
        small = small_copy(self.photo, self.SIDE)
        self.overview = render(small, None)
        small.delete()
        self.dark = self.overview.composite_color_simple(
            self.overview.get_width(), self.overview.get_height(), GdkPixbuf.InterpType.NEAREST, 110, 8, 0, 0)
        self.live = Live(self.update, lambda: None)

        self.pictures = [Gtk.Image() for _i in range(3)]
        clickable = Gtk.EventBox()
        clickable.add(self.pictures[0])
        clickable.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
        clickable.connect("button-press-event", self.on_click)
        clickable.connect("motion-notify-event", self.on_click)
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        row = Gtk.Box(spacing=10)
        for text, child in ((_("Click to choose the area"), clickable), (_("Tone and color"), self.pictures[1]),
                            (_("Texture"), self.pictures[2])):
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            column.pack_start(Gtk.Label(label=text), False, False, 0)
            child.set_valign(Gtk.Align.START)
            child.set_halign(Gtk.Align.CENTER)
            column.pack_start(child, False, False, 0)
            column.set_size_request(self.SIDE, -1)
            row.pack_start(column, True, True, 0)
        self.widget.pack_start(row, False, False, 0)
        hint = Gtk.Label(label=_("Raise the radius until pores and spots move from Tone and color to Texture."),
                         wrap=True, max_width_chars=80)
        self.widget.pack_start(hint, False, False, 0)
        self.choose(0.5, 0.4)

    def on_click(self, widget, event):
        # The event box is as large as the picture, so its coordinates are the picture's.
        self.choose(event.x / self.overview.get_width(), event.y / self.overview.get_height())
        self.live.request()
        return True

    def choose(self, fx, fy):
        """Cut the area around a point (0-1) out of the full-size photo."""
        width, height = self.photo.get_width(), self.photo.get_height()
        w, h = min(self.SIDE, width), min(self.SIDE, height)
        x = min(max(0, round(fx * width - w / 2)), width - w)
        y = min(max(0, round(fy * height - h / 2)), height - h)
        left, top = min(self.MARGIN, x), min(self.MARGIN, y)
        right, bottom = min(self.MARGIN, width - x - w), min(self.MARGIN, height - y - h)
        self.inner = (left, top, w, h)
        cut = Gimp.Image.new(w + left + right, h + top + bottom, Gimp.ImageBaseType.RGB)
        cut.undo_disable()
        layer = Gimp.Layer.new_from_drawable(self.photo.get_layers()[0], cut)
        cut.insert_layer(layer, None, 0)
        layer.set_offsets(left - x, top - y)
        layer.resize_to_image_size()
        if self.area:
            self.area.delete()
        self.area = cut
        # Overview: everything dark except the chosen area.
        kx, ky = self.overview.get_width() / width, self.overview.get_height() / height
        bx, by = int(x * kx), int(y * ky)
        bw = max(6, min(self.overview.get_width() - bx, round(w * kx)))
        bh = max(6, min(self.overview.get_height() - by, round(h * ky)))
        bx, by = min(bx, self.overview.get_width() - bw), min(by, self.overview.get_height() - bh)
        shown = self.dark.copy()
        source = self.overview
        if source.get_has_alpha() != shown.get_has_alpha():
            shown = shown.add_alpha(False, 0, 0, 0)
        source.copy_area(bx, by, bw, bh, shown, bx, by)
        self.pictures[0].set_from_pixbuf(shown)

    def update(self):
        trial = self.area.duplicate()
        trial.undo_disable()
        try:
            self.run(trial, self.config)
            texture, tone = trial.get_layers()[0].get_children()
            for picture, layer in ((self.pictures[1], tone), (self.pictures[2], texture)):
                picture.set_from_pixbuf(thumbnail(layer).new_subpixbuf(*self.inner))
        finally:
            trial.delete()

    def close(self):
        self.live.stop()
        self.photo.delete()
        self.area.delete()


class PerspectivePreview:
    """The photo with four corners to drag."""
    REACH = 26

    def __init__(self, image, _run, config):
        self.config, self.held = config, None
        width, height = screen_size()
        small = small_copy(image, max(260, min(760, width - 200, height - 260)))
        self.picture = thumbnail(small)
        small.delete()
        self.w, self.h = self.picture.get_width(), self.picture.get_height()
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.canvas.set_size_request(self.w, self.h)
        mask = Gdk.EventMask
        self.canvas.add_events(mask.BUTTON_PRESS_MASK | mask.BUTTON_RELEASE_MASK | mask.BUTTON1_MOTION_MASK)
        self.canvas.connect("draw", self.on_draw)
        self.canvas.connect("button-press-event", self.on_press)
        self.canvas.connect("motion-notify-event", self.on_move)
        self.canvas.connect("button-release-event", self.on_release)
        self.widget.pack_start(self.canvas, False, False, 0)
        self.widget.pack_start(Gtk.Label(label=_("Drag the corners onto what should become a straight rectangle.")), False, False, 0)
        self.live = Live(self.canvas.queue_draw, lambda: None)

    def corners(self):
        return [(self.config.get_property("x%d" % i) / 100.0 * self.w, self.config.get_property("y%d" % i) / 100.0 * self.h)
                for i in range(1, 5)]

    def on_draw(self, _widget, cr):
        Gdk.cairo_set_source_pixbuf(cr, self.picture, 0, 0)
        cr.paint()
        points = self.corners()

        def outline():
            cr.move_to(*points[0])
            for point in points[1:]:
                cr.line_to(*point)
            cr.close_path()
        cr.set_fill_rule(1)                  # even-odd: darken only outside the frame
        cr.rectangle(0, 0, self.w, self.h)
        outline()
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.fill()
        for width, shade in ((3, 0), (1.5, 1)):
            cr.set_source_rgb(shade, shade, shade)
            cr.set_line_width(width)
            outline()
            for (ax, ay), (bx, by), (cx, cy), (dx, dy) in (points, points[1:] + points[:1]):
                for t in (1 / 3, 2 / 3):
                    cr.move_to(ax + (bx - ax) * t, ay + (by - ay) * t)
                    cr.line_to(dx + (cx - dx) * t, dy + (cy - dy) * t)
            cr.stroke()
        for x, y in points:
            cr.arc(x, y, 7, 0, 6.2832)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(2)
            cr.stroke()

    def on_press(self, _widget, event):
        distance, nearest = min((((x - event.x) ** 2 + (y - event.y) ** 2) ** 0.5, i) for i, (x, y) in enumerate(self.corners(), 1))
        self.held = nearest if distance <= self.REACH else None
        return True

    def on_move(self, _widget, event):
        if self.held:
            self.config.set_property("x%d" % self.held, min(100.0, max(0.0, event.x / self.w * 100)))
            self.config.set_property("y%d" % self.held, min(100.0, max(0.0, event.y / self.h * 100)))
        return True

    def on_release(self, *_args):
        self.held = None
        return True

    def close(self):
        self.live.stop()


class StraightPreview:
    """The corrected photo with a grid, and at its side the photo with the lines that were used. To draw lines, the other way round."""
    REACH, SHORT = 12, 14                    # pixels: to take the end of a line, and what is too short to be one

    def __init__(self, image, _run, config):
        self.config, self.held, self.drawing, self.last, self.result = config, None, None, None, None
        self.problem, self.on_change = None, lambda: None
        for name in ("turn", "vertical", "horizontal"):          # they are of each photo
            config.set_property(name, 0.0)
        config.set_property("strength", 100.0)
        config.set_property("lines", "")
        if config.get_property("mode") == "hand":
            config.set_property("mode", "auto")
        self.study = leaning.study_of(image)
        leaning.ready[:] = [self.study]
        width, height = screen_size()
        room = (max(300, min(760, width - 620)), max(260, min(620, height - 300)))
        self.image = small_copy(image, max(room), flat=False)
        layer = Gimp.Layer.new_from_visible(self.image, self.image, "Photo")
        self.image.insert_layer(layer, None, 0)
        for one in self.image.get_layers()[1:]:
            self.image.remove_layer(one)
        k = min(1.0, *(space / side for space, side in zip(room, (self.image.get_width(), self.image.get_height()))))
        self.image.scale(max(1, round(self.image.get_width() * k)), max(1, round(self.image.get_height() * k)))
        if not layer.has_alpha():
            layer.add_alpha()
        self.layer, self.picture = layer, thumbnail(self.image)
        self.w, self.h = self.picture.get_width(), self.picture.get_height()
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.canvas.set_size_request(self.w, self.h)
        mask = Gdk.EventMask
        self.canvas.add_events(mask.BUTTON_PRESS_MASK | mask.BUTTON_RELEASE_MASK | mask.BUTTON1_MOTION_MASK | mask.POINTER_MOTION_MASK)
        for signal, act in (("draw", self.on_draw), ("button-press-event", self.on_press), ("motion-notify-event", self.on_move),
                            ("button-release-event", self.on_release)):
            self.canvas.connect(signal, act)
        self.widget.pack_start(self.canvas, False, False, 0)
        row = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER)
        self.grid, self.before = Gtk.CheckButton(label=_("Show the grid"), active=True), Gtk.ToggleButton(label=_("Show before"))
        self.back, self.clear = Gtk.Button(label=_("Undo last")), Gtk.Button(label=_("Start over"))
        for one in (self.grid, self.before):
            one.connect("toggled", lambda _b: self.redraw())
        self.back.connect("clicked", lambda _b: self.keep(self.lines[:-1]))
        self.clear.connect("clicked", lambda _b: self.keep([]))
        for one in (self.grid, self.before, self.back, self.clear):
            one.set_no_show_all(one in (self.back, self.clear))
            row.pack_start(one, False, False, 0)
        self.widget.pack_start(row, False, False, 0)
        self.hint = Gtk.Label(wrap=True, max_width_chars=70, justify=Gtk.Justification.CENTER)
        self.hint.set_size_request(-1, 40)   # its place is always there, so that the window does not jump
        self.widget.pack_start(self.hint, False, False, 0)
        self.aside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        k = min(1.0, 330 / self.w, 220 / self.h)
        self.small = max(1, round(self.w * k)), max(1, round(self.h * k))
        self.other = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.other.set_size_request(*self.small)
        self.other.connect("draw", self.on_other)
        self.note = Gtk.Label(wrap=True, max_width_chars=44, justify=Gtk.Justification.CENTER)
        self.aside.pack_start(self.other, False, False, 0)
        self.aside.pack_start(self.note, False, False, 0)
        if not ToolPreview.ASIDE:
            self.widget.pack_start(self.aside, False, False, 0)
        self.lines, self.plan = [], None
        self.live = Live(self.update, self.update, self.forget)

    def forget(self):
        self.last = None

    def by_hand(self):
        return self.config.get_property("mode") == "hand"

    def redraw(self):
        self.canvas.queue_draw()
        self.other.queue_draw()

    def update(self):
        now = [str(self.config.get_property(p.name)) for p in self.config.list_properties()]
        if now == self.last:
            return
        self.last = now
        self.plan = plan = leaning.Plan(self.study, self.config)
        self.result = self.corrected(plan)
        self.problem = plan.problem
        self.note.set_text(plan.problem or leaning.said(plan))
        self.hint.set_text(_("Draw a line over something that should be upright or level. Two or more also correct what leans. Drag an end to move it, and right click to remove it.")
                           if self.by_hand() else "")
        for one in (self.back, self.clear):
            one.set_visible(self.by_hand())
            one.set_sensitive(bool(self.lines))
        self.before.set_visible(not self.by_hand())
        self.redraw()
        self.on_change()

    def corrected(self, plan):
        if plan.problem:
            return self.picture
        layer = self.layer.copy()
        self.image.insert_layer(layer, None, 0)
        self.layer.set_visible(False)
        fill = self.config.get_property("fill")
        try:
            layer = leaning.transform(layer, plan.matrix(self.w, self.h, fill), fill)
            return thumbnail(self.image)
        finally:
            self.layer.set_visible(True)
            self.image.remove_layer(layer)

    # What is seen

    def draw_lines(self, cr, lines, k, thick, chosen=False):
        for shade, more in ((0.0, 2.0), (1.0, 0.0)):
            for x0, y0, x1, y1 in lines:
                level = abs(x1 - x0) > abs(y1 - y0)
                cr.set_source_rgb(*((0, 0, 0) if not shade else (0.35, 0.85, 1.0) if level else (1.0, 0.75, 0.2)))
                cr.set_line_width(thick + more)
                cr.move_to(x0 * k, y0 * k)
                cr.line_to(x1 * k, y1 * k)
                cr.stroke()
                if chosen:
                    for x, y in ((x0, y0), (x1, y1)):
                        cr.arc(x * k, y * k, 4 + more / 2, 0, 6.2832)
                        cr.fill()

    def paint(self, cr, picture, k=1.0):
        if picture is None:
            return
        for y in range(0, round(self.h * k), 12):                # where there is nothing
            for x in range(0, round(self.w * k), 12):
                cr.set_source_rgb(*[0.45 if (x + y) // 12 % 2 else 0.6] * 3)
                cr.rectangle(x, y, min(12, self.w * k - x), min(12, self.h * k - y))
                cr.fill()
        cr.save()
        cr.scale(k, k)
        Gdk.cairo_set_source_pixbuf(cr, picture, 0, 0)
        cr.paint()
        cr.restore()

    def paint_grid(self, cr, width, height):
        side = max(width, height) / 12
        for shade, line in ((0.0, 2.0), (1.0, 0.8)):
            cr.set_source_rgba(shade, shade, shade, 0.35 + 0.2 * shade)
            cr.set_line_width(line)
            for n in range(-6, 7):
                for middle, size, upright in ((width / 2, height, True), (height / 2, width, False)):
                    at = middle + n * side
                    if 0 < at < 2 * middle:
                        cr.move_to(*((at, 0) if upright else (0, at)))
                        cr.line_to(*((at, size) if upright else (size, at)))
            cr.stroke()

    def on_draw(self, _widget, cr):
        if self.by_hand():
            self.paint(cr, self.picture)
            lines = [[v * (self.w, self.h)[n % 2] for n, v in enumerate(one)] for one in self.lines]
            self.draw_lines(cr, lines + ([self.drawing] if self.drawing else []), 1.0, 2.0, True)
            return
        before = self.before.get_active()
        self.paint(cr, self.picture if before else self.result)
        if self.grid.get_active():
            self.paint_grid(cr, self.w, self.h)

    def on_other(self, _widget, cr):
        k = self.small[0] / self.w
        if self.by_hand():
            self.paint(cr, self.result, k)
            if self.grid.get_active():
                self.paint_grid(cr, *self.small)
        else:
            self.paint(cr, self.picture, k)
            if self.plan:
                self.draw_lines(cr, self.plan.used, self.small[0] / self.study.width, 1.2)

    # Drawing the lines

    def keep(self, lines):
        self.lines = lines
        self.config.set_property("lines", json.dumps([[round(v, 5) for v in one] for one in lines]) if lines else "")
        self.redraw()

    def end_at(self, x, y):
        """The end of a line that is under the pointer: (line, 0 or 2), or None."""
        ends = [(math.hypot(one[n] * self.w - x, one[n + 1] * self.h - y), (i, n)) for i, one in enumerate(self.lines) for n in (0, 2)]
        return min(ends)[1] if ends and min(ends)[0] <= self.REACH else None

    def line_at(self, x, y):
        for i, one in enumerate(self.lines):
            x0, y0, x1, y1 = one[0] * self.w, one[1] * self.h, one[2] * self.w, one[3] * self.h
            size = math.hypot(x1 - x0, y1 - y0) or 1.0
            along = ((x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / size
            if -self.REACH < along < size + self.REACH and abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) / size < self.REACH / 1.5:
                return i
        return None

    def on_press(self, _widget, event):
        if not self.by_hand():
            return False
        x, y = event.x, event.y
        if event.button == 3:
            found = self.line_at(x, y)
            if found is not None:
                self.keep(self.lines[:found] + self.lines[found + 1:])
        elif event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            held = self.end_at(x, y)
            if held:                         # the other end stays
                i, n = held
                one = self.lines[i]
                self.drawing = [one[2 - n] * self.w, one[3 - n] * self.h, x, y]
                self.keep(self.lines[:i] + self.lines[i + 1:])
            else:
                self.drawing = [x, y, x, y]
        return True

    def on_move(self, _widget, event):
        if self.drawing:
            self.drawing[2:] = [min(self.w, max(0.0, event.x)), min(self.h, max(0.0, event.y))]
            self.canvas.queue_draw()
        elif self.by_hand():
            name = "grab" if self.end_at(event.x, event.y) else "crosshair"
            self.canvas.get_window().set_cursor(Gdk.Cursor.new_from_name(self.canvas.get_display(), name))
        elif self.canvas.get_window():
            self.canvas.get_window().set_cursor(None)
        return True

    def on_release(self, _widget, event):
        if self.drawing and event.button == 1:
            line, self.drawing = self.drawing, None
            if math.dist(line[:2], line[2:]) >= self.SHORT:
                k = self.study.width / self.w
                line = [v / k for v in self.study.close_to([v * k for v in line])]
                self.keep(self.lines + [[v / (self.w, self.h)[n % 2] for n, v in enumerate(line)]])
            self.redraw()
        return True

    def close(self):
        self.live.stop()
        self.image.delete()


class LiquifyPreview:
    """One face from close, as it will be. With several in the photo, a small picture to choose which one."""
    ASIDE = 520                              # fifteen sliders that go both ways: long enough to aim
    SEEN = 1.9                               # how much of the photo is seen, in lengths of the width of the face

    def __init__(self, image, _run, config):
        self.config, self.last, self.now, self.others = config, None, 0, {}
        self.problem, self.on_change = None, lambda: None
        for name in liquify.CONTROLS:        # they are of each photo
            config.set_property(name, 0.0)
        config.set_property("faces", "")
        self.study = liquify.Faces.ready = liquify.Faces(image)
        self.full = visible_copy(image, flat=False)[0]
        width, height = screen_size()
        self.side = max(260, min(640, width - self.ASIDE - 80, height - 290))
        self.view, self.picture, self.result = None, None, None
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.canvas.set_size_request(self.side, self.side)
        self.canvas.connect("draw", self.on_draw)
        self.widget.pack_start(self.canvas, False, False, 0)
        row = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER)
        self.before, clear = Gtk.ToggleButton(label=_("Show before")), Gtk.Button(label=_("Start over"))
        self.before.connect("toggled", lambda _b: self.canvas.queue_draw())
        clear.connect("clicked", self.on_clear)
        for one in (self.before, clear):
            row.pack_start(one, False, False, 0)
        if len(self.study.forms) > 1:
            small = small_copy(self.full, 400)
            self.small = thumbnail(small)
            small.delete()
            k = min(1.0, 260 / self.small.get_width(), 120 / self.small.get_height())
            self.small = self.small.scale_simple(max(1, round(self.small.get_width() * k)), max(1, round(self.small.get_height() * k)), GdkPixbuf.InterpType.BILINEAR)
            self.chooser = Gtk.DrawingArea()
            self.chooser.set_size_request(self.small.get_width(), self.small.get_height())
            self.chooser.set_tooltip_text(_("Click on another face to change it too"))
            self.chooser.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.chooser.connect("draw", self.on_chooser)
            self.chooser.connect("button-press-event", self.on_choose)
            self.aside = Gtk.Box(halign=Gtk.Align.CENTER)
            self.aside.pack_start(self.chooser, False, False, 0)
        self.widget.pack_start(row, False, False, 0)
        self.note = Gtk.Label(wrap=True, max_width_chars=60)
        self.widget.pack_start(self.note, False, False, 0)
        self.live = Live(lambda: self.update(True), self.update, self.forget)
        if self.study.forms:
            self.look_at(0)
        else:
            small = small_copy(self.full, self.side)
            self.picture = self.result = thumbnail(small)
            small.delete()

    def forget(self):
        self.last = None

    def memo(self):
        """What the tool needs to know besides the sliders: which face they are of, and what the others have."""
        others = {n: one for n, one in self.others.items() if any(one.values())}
        return json.dumps({"face": self.now, "others": others}) if self.now or others else ""

    def look_at(self, number):
        """A piece of the photo with one face, at the size of the window."""
        self.now, form = number, self.study.forms[number]
        if self.view:
            self.view.delete()
        long, wide = self.study.long, self.SEEN * form.face.width
        limits = liquify.around(form, self.full.get_width(), self.full.get_height())
        x, y = form.face.x * long, form.face.y * long
        left, top = max(limits[0], round(x - wide * long / 2)), max(limits[1], round(y - wide * long / 2))
        right, bottom = min(limits[2], round(x + wide * long / 2)), min(limits[3], round(y + wide * long / 2))
        self.view = self.full.duplicate()
        self.view.undo_disable()
        self.view.crop(right - left, bottom - top, left, top)
        self.scale = self.side / max(right - left, bottom - top)
        self.view.scale(max(1, round((right - left) * self.scale)), max(1, round((bottom - top) * self.scale)))
        self.start, self.last = (round(left * self.scale), round(top * self.scale)), None
        self.picture = self.result = thumbnail(self.view)
        self.canvas.queue_draw()

    def update(self, quick=False):
        if not self.study.forms:
            self.problem = _("No face was found in this photo.")
        else:
            if self.config.get_property("faces") != self.memo():
                # Start values, or saved settings: they are for the sliders. The faces of another photo say nothing here.
                if not self.config.get_property("faces"):
                    self.others = {}
                self.config.set_property("faces", self.memo())
            values = liquify.read_values(self.config)
            now = values[self.now]
            if self.last not in ((now, False), (now, quick)):
                layer = self.view.get_layers()[0]
                if now:
                    copy = layer.copy()
                    self.view.insert_layer(copy, None, 0)
                    layer.set_visible(False)
                    try:
                        liquify.bend(self.view, copy, self.study.forms[self.now], now, self.study.long * self.scale, *self.start, quick)
                        self.result = thumbnail(self.view)
                    finally:
                        layer.set_visible(True)
                        self.view.remove_layer(copy)
                else:
                    self.result = self.picture
                self.last = now, quick
                self.canvas.queue_draw()
            self.problem = None if any(values.values()) else _("Move some of the sliders.")
        self.note.set_text(self.problem or "")
        self.on_change()

    def on_draw(self, _widget, cr):
        picture = self.picture if self.before.get_active() else self.result
        if picture:
            Gdk.cairo_set_source_pixbuf(cr, picture, (self.side - picture.get_width()) // 2, (self.side - picture.get_height()) // 2)
            cr.paint()

    def on_clear(self, _button):
        for name in liquify.CONTROLS:
            self.config.set_property(name, 0.0)

    # Which face

    def boxes(self):
        k = max(self.small.get_width(), self.small.get_height())
        for form in self.study.forms:
            face = form.face
            yield (face.x - 0.55 * face.width) * k, (face.y - 0.6 * face.height) * k, 1.1 * face.width * k, 1.2 * face.height * k

    def on_chooser(self, _widget, cr):
        Gdk.cairo_set_source_pixbuf(cr, self.small, 0, 0)
        cr.paint()
        for n, box in enumerate(self.boxes()):
            for line, tone in ((3.5, (0, 0, 0)), (2, (0.35, 0.85, 1.0) if n == self.now else (1, 1, 1))):
                cr.set_source_rgb(*tone)
                cr.set_line_width(line if n == self.now else line / 2)
                cr.rectangle(*box)
                cr.stroke()

    def on_choose(self, _widget, event):
        near = [(math.hypot(event.x - x - w / 2, event.y - y - h / 2) / w, n) for n, (x, y, w, h) in enumerate(self.boxes())]
        away, chosen = min(near)
        if away < 1.2 and chosen != self.now:
            self.live.stop()
            self.others[self.now] = {name: self.config.get_property(name) / 100.0 for name in liquify.CONTROLS}
            mine = self.others.pop(chosen, {})
            self.look_at(chosen)
            self.config.set_property("faces", self.memo())
            for name in liquify.CONTROLS:
                self.config.set_property(name, 100.0 * mine.get(name, 0.0))
            self.chooser.queue_draw()
            self.live.request()
        return True

    def close(self):
        self.live.stop()
        if self.view:
            self.view.delete()
        self.full.delete()


GLYPHS = (("Accents", ((0xC0, 0x17F),)), ("Punctuation", ((0xA1, 0xBF), (0x2010, 0x205E))), ("Numbers", ((0x2070, 0x209C), (0x2150, 0x218B), (0x2460, 0x24FF))),
          ("Currency", ((0x20A0, 0x20C0), (0xA2, 0xA5))), ("Arrows", ((0x2190, 0x21FF), (0x2794, 0x27BE))), ("Mathematics", ((0x2200, 0x22FF),)),
          ("Symbols", ((0x2600, 0x26FF), (0x2701, 0x2767), (0x2100, 0x214F))), ("Shapes", ((0x25A0, 0x25FF),)),
          ("Greek", ((0x391, 0x3CE),)), ("Cyrillic", ((0x400, 0x45F),)))


class GlyphPicker:
    """A table of characters. Clicking one adds it to the text field of the dialog."""

    def __init__(self, image, _run, config):
        self.config = config
        self.live = Live(lambda: None, lambda: None)
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.combo = Gtk.ComboBoxText()
        for name, _ranges in GLYPHS:
            self.combo.append(name, _(name))
        self.combo.connect("changed", self.fill)
        self.widget.pack_start(self.combo, False, False, 0)
        self.model = Gtk.ListStore(str, str)
        view = Gtk.IconView(model=self.model, item_width=30, margin=2, item_padding=3, tooltip_column=1)
        cell = Gtk.CellRendererText(xalign=0.5, size_points=17)
        try:
            font = selected_text(image)[0].get_font().get_pango_font_description()
            cell.set_property("family", font.get_family())
        except (ValueError, AttributeError):
            pass
        view.pack_start(cell, True)
        view.add_attribute(cell, "text", 0)
        view.connect("item-activated", lambda _view, path: self.add(path))       # Enter key
        view.connect("button-release-event", self.on_click)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_size_request(520, 300)
        scroll.add(view)
        self.widget.pack_start(scroll, True, True, 0)
        config.set_property("text", "")
        self.combo.set_active(6)

    def fill(self, *_args):
        self.model.clear()
        for low, high in dict(GLYPHS)[self.combo.get_active_id()]:
            for code in range(low, high + 1):
                name = unicodedata.name(chr(code), "")
                if name and unicodedata.category(chr(code))[0] not in "CZ":
                    self.model.append([chr(code), "U+%04X %s" % (code, name.capitalize().replace("&", "&amp;"))])

    def on_click(self, view, event):
        shown = view.get_visible_range()
        if event.button != 1 or not shown:
            return False

        def distance(row):                   # the nearest one: GTK only counts clicks right on the ink
            area = view.get_cell_rect(Gtk.TreePath.new_from_indices([row]), None)[1]
            return max(abs(event.x - area.x - area.width / 2), abs(event.y - area.y - area.height / 2))
        row = min(range(shown[0].get_indices()[0], shown[1].get_indices()[0] + 1), key=distance)
        if distance(row) <= 26:
            self.add(Gtk.TreePath.new_from_indices([row]))
        return False

    def add(self, path):
        self.config.set_property("text", (self.config.get_property("text") or "") + self.model[path][0])

    def close(self):
        self.live.stop()


PREVIEWS = {"frequencies": FrequencyPreview, "blend-if": LayeredPreview, "layer-style": LayeredPreview, "erase-color": LayeredPreview,
            "apply-image": LayeredPreview, "path-blur": LayeredPreview, "mask-options": MaskPreview, "opentype": FontPreview, "puppet-warp": PinPreview, "image-stack": LayeredPreview, "merge-exposures": ExposurePreview, "content-scale": ShapePreview, "straighten": StraightPreview, "focus-stack": LayeredPreview, "shape-ops": LayeredPreview,
            "warp-text": LayeredPreview, "text-on-path": LayeredPreview, "placeholder": LayeredPreview,
            "fit-text": AreaPreview, "shape": PlacePreview, "edit-shape": LayeredPreview, "vector-mask": LayeredPreview, "frame": PlacePreview, "patch": PatchPreview, "content-move": MovePreview,
            "color-range": SelectionPreview, "focus-area": FocusPreview, "quick-select": FocusPreview, "refine-edge": EdgePreview, "calculations": SelectionPreview,
            "remove-background": CutoutPreview, "select-subject": SubjectPreview,
            "select-object": ObjectPreview, "select-parts": PartsPreview, "liquify-face": LiquifyPreview, "select-sky": SkyPreview, "replace-sky": NewSkyPreview, "subject-blur": SubjectBlurPreview, "depth-blur": DepthPreview, "reduce-noise": NoisePreview, "smooth-skin": SkinPreview, "enlarge": LargerPreview,
            "smart-sharpen": DetailPreview, "selective": RangePreview, "perspective-crop": PerspectivePreview, "glyphs": GlyphPicker}
# The network that each tool needs, and what each one is for.
NEEDS = {"select-parts": ("parts", "face"), "smooth-skin": ("parts", "face"), "liquify-face": "face", "content-scale": "subject", "select-sky": "sky", "replace-sky": "sky", "remove-background": "subject", "select-subject": "subject", "subject-blur": "subject", "select-object": "object", "depth-blur": "depth",
         "reduce-noise": "noise", "enlarge": "enlarge"}
WITHOUT = "Without them, the subject is found from colors and sharpness. It is less exact, and you will use the brush more."
NETWORK_USES = {"subject": "Find the subject", "parts": "Tell the parts of a person", "face": "Find faces", "sky": "Find the sky", "object": "Find an object", "depth": "Measure the distance", "noise": "Reduce noise", "enlarge": "Enlarge photos"}
# These write files, or change something that a picture of the photo does not show.
# Tools whose preview finds the same problems the tool would: a missing file, a move out of the image, too few shapes.
BESIDE = {"select-parts", "liquify-face", "replace-sky", "merge-exposures", "content-scale", "straighten"}
CHECKED = {"select-parts", "liquify-face", "replace-sky", "merge-exposures", "content-scale", "straighten", "match-color", "lookup", "double-exposure", "content-move", "shape-ops", "vector-mask"}
NO_PREVIEW = {"actions", "action-folder", "variables", "snapshots", "comps", "text-style", "find-text", "guides", "contact-sheet",
              "export-sizes", "export-layers", "sponge", "thin-selection", "print-file", "psd-text", "psd-adjustments", "artboard", "artboard-size", "artboard-arrange", "artboard-export"}


def ready_to_type(widget):
    """Put the cursor in the first text field, and let Enter accept the dialog."""
    fields, pending = [], [widget]
    while pending:
        item = pending.pop(0)
        if isinstance(item, Gtk.Entry) and not isinstance(item, Gtk.SpinButton):
            fields.append(item)
        elif isinstance(item, Gtk.Container):
            pending = item.get_children() + pending
    for field in fields:
        field.set_activates_default(True)
    if fields:
        fields[0].grab_focus()
        # The proposed name comes selected: typing replaces it instead of adding to it.
        GLib.idle_add(lambda: fields[0].select_region(0, -1) or False)


SAVING = ("save", "stop", "capture")          # these need a new name, the rest one that exists
NEW_NAMES = {"text-style": "Style %d", "comps": "Version %d", "snapshots": "Snapshot %d", "actions": "Action %d"}
HINTS = {
    "text-style": {"save": "Remembers the format of the selected text under this name. The image does not change.",
                   "apply": "Gives the saved format to the text layers that are selected.",
                   "delete": "Forgets this style. The texts that already have it stay the same."},
    "comps": {"save": "Remembers which layers are visible, how opaque they are and where they are.",
              "apply": "Goes back to this version of the design.", "delete": "Forgets this version. The layers stay the same."},
    "snapshots": {"save": "Keeps a full copy of the image, as it is now.", "open": "Opens the copy as a new image. This one does not change.",
                  "delete": "Deletes the copy."},
    "actions": {"apply": "Repeats the saved steps on this image.",
                "record": "From now on, each Nortlight tool you use is noted down.",
                "stop": "Ends the recording and saves the steps under this name.",
                "capture": "Saves the filters of the selected layer, to use them on other images.", "delete": "Forgets this action."},
    "variables": "Write {column} in a text, or name a layer {column} to put photos there. Each row of the table makes one image.",
    "sponge": "Adds two layers with a black mask. Paint white on the mask where you want the change.",
}
NOTHING_SAVED = "There is nothing saved yet. Save one first."


def name_row(label, names, config, name, new_name):
    """A field to type a name or choose one that exists. It proposes one that fits what is going to be done."""
    row = Gtk.Box(spacing=12)
    combo = Gtk.ComboBoxText.new_with_entry()
    for option in names:
        combo.append_text(option)
    entry = combo.get_child()
    entry.connect("changed", lambda e: config.set_property(name, e.get_text()))
    free = next(new_name % i for i in range(1, len(names) + 2) if new_name % i not in names) if new_name else ""

    def propose(*_args, opening=False):
        saving = bool(config.find_property("do")) and config.get_property("do") in SAVING
        text = entry.get_text()
        # On opening, a name kept from last time (maybe deleted since) is not chosen now: offer a free one.
        if saving and (opening and free or not text or text in names):
            entry.set_text(free)
        elif not saving and text not in names:
            entry.set_text(names[-1] if names else "")
    entry.set_text(config.get_property(name) or "")
    propose(opening=True)
    if config.find_property("do"):
        row.handler = config.connect("notify::do", propose)
        row.connect("destroy", lambda r: config.disconnect(r.handler))
    config.set_property(name, entry.get_text())
    text = Gtk.Label(label=label, xalign=0)
    text.set_mnemonic_widget(entry)
    row.pack_start(text, False, False, 0)
    row.pack_start(combo, True, True, 0)
    return row


def hint_label(key, image, config, names):
    """A sentence that says what the tool will do with the current options. Returns (label, function to update it)."""
    label = Gtk.Label(xalign=0, wrap=True, max_width_chars=48, margin=12)

    def update(*_args):
        hint = HINTS.get(key, "")
        if key == "find-text":
            label.set_text(search_note(image, config)[1])
        elif key == "export-layers":
            label.set_text(layer_files.describe(image, config))
        elif key == "psd-text":
            label.set_text(psdtext.describe(image, config))
        elif key == "psd-adjustments":
            label.set_text(psdlayers.describe(image, config))
        elif names is not None and not names and (not config.find_property("do") or config.get_property("do") in ("apply", "open", "delete")):
            label.set_text(_(NOTHING_SAVED))
        else:
            label.set_text(_(hint[config.get_property("do")]) if isinstance(hint, dict) else _(hint) if hint else "")
    update()
    return label, update


class Split:
    """Two versions of a picture with a line between them that follows the mouse."""

    def __init__(self, before, after):
        self.before, self.after, self.at = before, after, 0.5
        self.canvas = Gtk.DrawingArea(halign=Gtk.Align.CENTER)
        self.canvas.set_size_request(after.get_width(), after.get_height())
        self.canvas.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK)
        self.canvas.connect("draw", self.on_draw)
        self.canvas.connect("motion-notify-event", self.on_move)

    def on_move(self, _widget, event):
        self.at = min(1.0, max(0.0, event.x / self.after.get_width()))
        self.canvas.queue_draw()
        return True

    def on_draw(self, _widget, cr):
        w, h = self.after.get_width(), self.after.get_height()
        line = round(self.at * w)
        for picture, x, width in ((self.before, 0, line), (self.after, line, w - line)):
            cr.save()
            cr.rectangle(x, 0, width, h)
            cr.clip()
            Gdk.cairo_set_source_pixbuf(cr, picture, 0, 0)
            cr.paint()
            cr.restore()
        for width, shade in ((4, 0), (2, 1)):
            cr.set_source_rgb(shade, shade, shade)
            cr.set_line_width(width)
            cr.move_to(line, 0)
            cr.line_to(line, h)
            cr.stroke()


def compare_window(image):
    width, height = screen_size()
    side = min(1000, width - 80, round((height - 200) * max(1.0, image.get_width() / image.get_height())))
    small = small_copy(image, side)
    after = thumbnail(small)
    small.delete()
    file, original = image.get_file(), None
    if file and file.query_exists(None):
        original = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, file)
    if original:
        note = _("Left: the saved file. Right: the image as it is now.")
    else:
        note = _("Left: the lowest layer. Right: the image as it is now.")
        original = image.duplicate()
        for layer in original.get_layers()[:-1]:
            layer.set_visible(False)
        original.get_layers()[-1].set_visible(True)
    small = small_copy(original, side)
    before = thumbnail(small)
    small.delete()
    original.delete()
    if (before.get_width(), before.get_height()) != (after.get_width(), after.get_height()):
        before = enlarge(before, after)
    dialog = GimpUi.Dialog(title=_("Compare with the original"), role="nortlight-compare", use_header_bar=False)
    on_top(dialog)
    dialog.add_button(_("_Close"), CANCEL)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=10)
    box.pack_start(Split(before, after).canvas, True, True, 0)
    box.pack_start(Gtk.Label(label=note), False, False, 0)
    dialog.get_content_area().add(box)
    dialog.show_all()
    dialog.run()
    dialog.destroy()


def tool_dialog(proc, config, image, key, title, run, arguments):
    """GIMP's standard dialog plus a preview that follows the sliders."""
    if key in NEEDS:
        photo_of(image, key != "remove-background", check=True)
        name = NEEDS[key]
        # To find the subject there is another way, and the network of the objects completes it.
        ready = networks.is_ready(files_folder(), name) or (bring_files((name, "object"), without=True) if name == "subject" else bring_files(name, without=key in ("select-sky", "replace-sky", "smooth-skin")))
        if not ready:
            return False
    dialog = GimpUi.ProcedureDialog.new(proc, config, title)
    above.follow(dialog)
    standard = []
    for kind, name, *_rest in arguments:
        if kind == "scale":
            entry = dialog.get_scale_entry(name, 1.0)
            if _rest[2] > 5000:              # so that small numbers can also be chosen with the slider
                entry.set_logarithmic(True)
        if kind not in ("hidden", "pick", "memo"):
            standard.append(name)
    # With many options, they go next to the picture: below it, there would be no room for the picture.
    beside = key in BESIDE and (screen_size()[0] >= 1100 or len(standard) > 12)
    if beside:
        options = dialog.fill_box("nortlight-options", standard)
        dialog.fill(["nortlight-options"])
    elif standard:
        dialog.fill(standard)
    area = dialog.get_content_area()
    names = None
    for kind, name, label, *rest in arguments:
        if kind == "pick":
            names = rest[0](image)
            row = name_row(_(label), names, config, name, _(NEW_NAMES[key]) if key in NEW_NAMES else "")
            row.set_border_width(12)
            area.pack_start(row, False, False, 0)
            row.show_all()
    ready_to_type(area)
    if key in NO_PREVIEW:
        label, update = hint_label(key, image, config, names)
        handler = config.connect("notify", update)
        if label.get_text():
            area.pack_start(label, False, False, 0)
            area.reorder_child(label, 0)
            label.show()
        links = link_sizes(config) if key == "artboard" else 0
        accepted = dialog.run()
        for one in filter(None, (handler, links)):
            config.disconnect(one)
        dialog.destroy()
        return accepted
    ToolPreview.ROWS, ToolPreview.ASIDE = (0, 430) if beside else (len(arguments), 0)
    preview = PREVIEWS.get(key, ToolPreview)(image, run, config)
    aside = getattr(preview, "ASIDE", 430)
    preview.widget.set_size_request(min(560, screen_size()[0] - aside - 60) if beside else 560, -1)          # room for sliders that can be aimed at
    if beside:
        options.get_parent().remove(options)
        options.set_size_request(aside - 30, -1)
        options.set_valign(Gtk.Align.CENTER)
        if len(standard) > 12:
            make_compact(options)
        row = Gtk.Box(spacing=18, border_width=6)
        row.pack_start(preview.widget, True, True, 0)
        if hasattr(preview, "aside"):        # a second picture, over the options
            side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
            side.pack_start(preview.aside, False, False, 0)
            side.pack_start(options, False, False, 0)
            row.pack_start(side, False, False, 0)
            side.show_all()
        else:
            row.pack_start(options, False, False, 0)
        area.pack_start(row, False, False, 6)
        area.reorder_child(row, 0)
        row.show()
    else:
        area.pack_start(preview.widget, False, False, 6)
        area.reorder_child(preview.widget, 0)
    preview.widget.show_all()
    if key in CHECKED:                       # what would fail is said before accepting, and Accept waits for it
        preview.on_change = lambda: dialog.set_response_sensitive(Gtk.ResponseType.OK, preview.problem is None)
    handler = config.connect("notify", preview.live.request)
    dialog.connect("response", lambda *_args: Work.stop(closing=True))
    preview.live.request()
    accepted = dialog.run()
    config.disconnect(handler)
    preview.close()
    for kept in (Healing.ready, Skin.ready):               # accepted, the tool uses them once more
        if kept and not accepted:
            kept.close()
    if not accepted:
        Picture.forget()
        Exposures.forget()
    dialog.destroy()
    return accepted


def autosave_dialog():
    """Turn the copies on or off, and open the ones that were kept."""
    dialog = GimpUi.Dialog(title=_("Auto-save and recover"), role="nortlight-autosave", use_header_bar=False)
    on_top(dialog)
    dialog.add_button(_("_Close"), CANCEL)
    area = dialog.get_content_area()
    area.set_spacing(10)
    area.set_border_width(14)
    settings = autosave.read_settings()
    switch = Gtk.CheckButton(label=_("Keep a copy of the images with unsaved changes"), active=settings["on"])
    minutes = Gtk.SpinButton.new_with_range(1, 120, 1)
    minutes.set_value(max(1, settings["minutes"]))
    row = Gtk.Box(spacing=8)
    row.pack_start(Gtk.Label(label=_("Minutes between copies")), False, False, 0)
    row.pack_start(minutes, False, False, 0)
    about = Gtk.Label(label=_("Your own files are never touched. When you save or close an image its copy is deleted, "
                              "and the ones of a session that ended badly stay here for %d days.") % autosave.DAYS,
                      wrap=True, max_width_chars=60, xalign=0)
    found = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
    found.set_placeholder(Gtk.Label(label=_("There are no copies."), margin=16, visible=True))
    frame = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, min_content_height=150, min_content_width=420)
    frame.add(found)
    buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
    recover, delete = Gtk.Button(label=_("Open as a new image")), Gtk.Button(label=_("Delete copy"))

    def fill():
        for child in found.get_children():
            child.destroy()
        for copy in autosave.copies():
            when = GLib.DateTime.new_from_unix_local(int(copy["time"])).format("%x  %H:%M")
            line = Gtk.Box(spacing=16, margin=6)
            line.pack_start(Gtk.Label(label=copy["name"], xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE), True, True, 0)
            line.pack_start(Gtk.Label(label=when), False, False, 0)
            line.pack_start(Gtk.Label(label=GLib.format_size(copy["size"])), False, False, 0)
            item = Gtk.ListBoxRow()
            item.path = copy["path"]
            item.add(line)
            found.add(item)
        found.show_all()
        choose()

    def choose(*_args):
        for button in (recover, delete):
            button.set_sensitive(found.get_selected_row() is not None)

    def on_recover(*_args):
        if found.get_selected_row():
            autosave.recover(found.get_selected_row().path)

    def on_delete(*_args):
        autosave.forget(found.get_selected_row().path)
        fill()

    def on_change(*_args):
        autosave.write_settings(switch.get_active(), minutes.get_value())
        row.set_sensitive(switch.get_active())
    switch.connect("toggled", on_change)
    minutes.connect("value-changed", on_change)
    row.set_sensitive(settings["on"])
    recover.connect("clicked", on_recover)
    delete.connect("clicked", on_delete)
    found.connect("row-selected", choose)
    found.connect("row-activated", on_recover)
    for button in (delete, recover):
        buttons.pack_start(button, False, False, 0)
    for item in (switch, row, about, Gtk.Label(label=_("Copies you can recover"), xalign=0), frame, buttons):
        area.pack_start(item, item is frame, item is frame, 0)
    fill()
    dialog.show_all()
    dialog.run()
    dialog.destroy()


def files_dialog():
    """The networks that were downloaded, how much each one takes, and a button to delete it."""
    dialog = GimpUi.Dialog(title=_("Downloaded files"), role="nortlight-files", use_header_bar=False)
    on_top(dialog)
    dialog.add_button(_("_Close"), CANCEL)
    area = dialog.get_content_area()
    area.set_border_width(14)
    area.set_spacing(10)
    grid = Gtk.Grid(row_spacing=8, column_spacing=16)
    text = Gtk.Label(xalign=0, wrap=True, max_width_chars=64, selectable=True, can_focus=False)
    area.pack_start(grid, False, False, 0)
    area.pack_start(text, True, True, 0)

    def delete(_button, name):
        try:
            networks.forget(files_folder(), name)
            fill()
        except OSError as e:
            fill(_("It could not be deleted. Close the windows of Nortlight, restart GIMP and try again.") + "\n(%s)" % e)

    def fill(error=""):
        for child in grid.get_children():
            child.destroy()
        sizes = networks.stored(files_folder())
        rows = [(name, _(label)) for name, label in NETWORK_USES.items() if sizes.get(name)]
        for row, (name, label) in enumerate(rows):
            button = Gtk.Button(label=_("Delete"))
            button.connect("clicked", delete, name)
            for column, widget in enumerate((Gtk.Label(label=label, xalign=0, hexpand=True), Gtk.Label(label=GLib.format_size(sizes[name]), xalign=1), button)):
                grid.attach(widget, column, row, 1, 1)
        if sizes:
            grid.attach(Gtk.Label(label=_("What runs them"), xalign=0), 0, len(rows), 1, 1)
            grid.attach(Gtk.Label(label=GLib.format_size(sizes.get("", 0)), xalign=1), 1, len(rows), 1, 1)
            grid.attach(Gtk.Label(label=_("Total"), xalign=0), 0, len(rows) + 1, 1, 1)
            grid.attach(Gtk.Label(label=GLib.format_size(sum(sizes.values())), xalign=1), 1, len(rows) + 1, 1, 1)
            button = Gtk.Button(label=_("Delete all"))
            button.connect("clicked", delete, None)
            grid.attach(button, 2, len(rows) + 1, 1, 1)
        about = [_("If you delete one, its tool offers to download it again the next time. Your images do not change."), files_folder()
                 ] if sizes else [_("Nothing downloaded. Nortlight takes no more space than the plug-in itself.")]
        text.set_text("\n\n".join(about + ([error] if error else [])))
        grid.show_all()
    fill()
    dialog.show_all()
    dialog.run()
    dialog.destroy()


def folder_dialog():
    dialog = GimpUi.Dialog(title=_("Apply look to a folder"), role="nortlight-batch", use_header_bar=False)
    on_top(dialog)
    dialog.add_button(_("_Close"), CANCEL)
    dialog.add_button(_("_Process"), OK)
    grid = Gtk.Grid(row_spacing=10, column_spacing=12, border_width=14)
    dialog.get_content_area().add(grid)
    folder = Gtk.FileChooserButton(title=_("Folder with photos"), action=Gtk.FileChooserAction.SELECT_FOLDER, hexpand=True)
    look = Gtk.ComboBoxText()
    for name, (category, _recipe) in all_looks().items():
        look.append(name, name if category == "Mine" else _(name))
    look.set_active(0)
    intensity = Gtk.SpinButton.new_with_range(1, 100, 1)
    intensity.set_value(100)
    side = Gtk.SpinButton.new_with_range(0, 20000, 10)
    for i, (text, widget) in enumerate(((_("Folder"), folder), (_("Look"), look), (_("Intensity (%)"), intensity),
                                        (_("Long side in px (0 = original size)"), side))):
        grid.attach(Gtk.Label(label=text, xalign=0), 0, i, 1, 1)
        grid.attach(widget, 1, i, 1, 1)
    bar = Gtk.ProgressBar(show_text=True, text=_("Exports JPG to a subfolder; originals are not touched"))
    grid.attach(bar, 0, 4, 2, 1)
    dialog.show_all()

    def progress(i, total, name):
        bar.set_fraction(i / total)
        bar.set_text("%d / %d: %s" % (i + 1, total, name))
        while Gtk.events_pending():
            Gtk.main_iteration()

    while dialog.run() == OK:
        path = folder.get_filename()
        if not path:
            bar.set_text(_("Choose a folder"))
            continue
        dialog.set_sensitive(False)
        try:
            count, failures, _dest = process_folder(path, look.get_active_id(), intensity.get_value(),
                                                    side.get_value_as_int(), progress)
        except OSError as e:
            count, failures = 0, [str(e)]
        dialog.set_sensitive(True)
        bar.set_fraction(1 if count else 0)
        bar.set_text(_("Photos exported: %d") % count if count or failures else _("There are no photos in that folder"))
        if failures:
            Gimp.message(_("Could not process:") + "\n" + "\n".join(failures[:15]))
    dialog.destroy()
