# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows: the looks lab and the folder dialog."""
from gi.repository import Gdk, GdkPixbuf, Gimp, GimpUi, GLib, Gtk, Pango

from . import engine
from .batch import process_folder
from .engine import all_looks, apply_look, user_looks, user_looks_path
from .i18n import _
from .looks import CATEGORIES, DEFAULTS, LOOKS, PARAMS, random_look, save_user_looks

OK, CANCEL = Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL


def small_copy(image, side, flat=True):
    """A small copy, to preview without touching the original."""
    copy = image.duplicate()
    copy.undo_disable()
    Gimp.Selection.none(copy)
    if flat:
        copy.flatten()
    k = min(1.0, side / max(copy.get_width(), copy.get_height()))
    if k < 1.0:
        copy.scale(max(1, round(copy.get_width() * k)), max(1, round(copy.get_height() * k)))
    return copy


def thumbnail(item):
    """Pixels of an image or a layer, at its own size."""
    return item.get_thumbnail(item.get_width(), item.get_height(), Gimp.PixbufTransparency.KEEP_ALPHA)


def render(image, recipe, intensity=100):
    # The grain keeps its seed: otherwise it would flicker while a slider moves.
    layers = apply_look(image, recipe, intensity=intensity, seed=1) if recipe else []
    try:
        return thumbnail(image)
    finally:
        for layer in layers:
            image.remove_layer(layer)


def enlarge(pixbuf, like):
    return pixbuf.scale_simple(like.get_width(), like.get_height(), GdkPixbuf.InterpType.BILINEAR)


class Live:
    """Redraws while a slider moves: a quick draft on every step, the sharp version once it rests."""
    DRAFT = 300                               # long side of the draft, in pixels

    def __init__(self, draw_draft, draw_final):
        self.draw_draft, self.draw_final = draw_draft, draw_final
        self.idle = self.timer = 0

    @property
    def busy(self):
        return bool(self.idle or self.timer)

    def request(self, *_args):
        # Idle, not a timer: the slider and the window are always served first.
        if not self.idle:
            self.idle = GLib.idle_add(self.on_idle)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(180, self.on_rest)

    def on_idle(self):
        self.idle = 0
        self.draw_draft()
        return False

    def on_rest(self):
        self.timer = 0
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        self.draw_final()
        return False

    def stop(self):
        for source in (self.idle, self.timer):
            if source:
                GLib.source_remove(source)
        self.idle = self.timer = 0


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


class LooksLab(GimpUi.Dialog):
    THUMB = 120

    def __init__(self, image):
        super().__init__(title=_("Looks lab"), role="nortlight", use_header_bar=False)
        width, height = screen_size()
        preview = max(320, min(620, width - 720, height - 220))
        self.set_default_size(min(1180, width - 40), min(760, height - 60))
        self.add_button(_("_Cancel"), CANCEL)
        self.add_button(_("_Apply"), OK)
        self.set_default_response(OK)
        self.preview, self.thumb = small_copy(image, preview), small_copy(image, self.THUMB)
        self.draft = small_copy(self.preview, Live.DRAFT)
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
        self.picture = Gtk.Image.new_from_pixbuf(self.before)
        box.pack_start(self.picture, True, True, 0)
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
        self.show(enlarge(render(self.draft, self.recipe, self.intensity.get_value()), self.before))

    def update_preview(self):
        self.show(render(self.preview, self.recipe, self.intensity.get_value()))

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
    """Run the lab. Returns (recipe, name, intensity), or None if cancelled."""
    lab = LooksLab(image)
    accepted = lab.run() == OK
    result = dict(lab.recipe), lab.look_name, lab.intensity.get_value()
    lab.close_lab()
    return result if accepted else None


class ToolPreview:
    """The tool applied to a small copy of the photo."""
    FLAT = True

    def __init__(self, image, run, config):
        width, height = screen_size()
        self.run, self.config = run, config
        self.full = max(image.get_width(), image.get_height())
        self.image = self.copy(image, max(260, min(520, width - 200, height - 460)))
        self.draft = self.copy(self.image, Live.DRAFT)
        self.before = thumbnail(self.image)
        self.widget = Gtk.Image.new_from_pixbuf(self.before)
        self.live = Live(lambda: self.update(self.draft), lambda: self.update(self.image))

    def copy(self, image, side):
        return small_copy(image, side, flat=self.FLAT)

    def update(self, image):
        trial = image.duplicate()
        trial.undo_disable()
        engine.preview_scale = max(image.get_width(), image.get_height()) / self.full
        try:
            self.run(trial, self.config)
            self.widget.set_from_pixbuf(enlarge(thumbnail(trial), self.before))
        except Exception:                    # e.g. no photo chosen yet
            self.widget.set_from_pixbuf(self.before)
        finally:
            engine.preview_scale = 1.0
            trial.delete()

    def close(self):
        self.live.stop()
        self.image.delete()
        self.draft.delete()


class LayeredPreview(ToolPreview):
    """For tools that work on the selected layer: the copy keeps its layers."""
    FLAT = False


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


PREVIEWS = {"frequencies": FrequencyPreview, "blend-if": LayeredPreview}


def tool_dialog(proc, config, image, key, title, run, arguments):
    """GIMP's standard dialog plus a preview that follows the sliders."""
    dialog = GimpUi.ProcedureDialog.new(proc, config, title)
    for kind, name, *_rest in arguments:
        if kind == "scale":
            dialog.get_scale_entry(name, 1.0)
    dialog.fill(None)
    preview = PREVIEWS.get(key, ToolPreview)(image, run, config)
    area = dialog.get_content_area()
    area.pack_start(preview.widget, False, False, 6)
    area.reorder_child(preview.widget, 0)
    preview.widget.show_all()
    handler = config.connect("notify", preview.live.request)
    preview.live.request()
    accepted = dialog.run()
    config.disconnect(handler)
    preview.close()
    dialog.destroy()
    return accepted


def folder_dialog():
    dialog = GimpUi.Dialog(title=_("Apply look to a folder"), role="nortlight-batch", use_header_bar=False)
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
