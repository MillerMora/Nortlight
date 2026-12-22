# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows: the looks lab and the folder dialog."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GimpUi", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gimp, GimpUi, GLib, Gtk, Pango  # noqa: E402

from .batch import process_folder  # noqa: E402
from .engine import all_looks, apply_look, user_looks, user_looks_path  # noqa: E402
from .i18n import _  # noqa: E402
from .looks import CATEGORIES, DEFAULTS, LOOKS, PARAMS, random_look, save_user_looks  # noqa: E402

OK, CANCEL = Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL


def small_copy(image, side):
    """A small flattened copy, to preview without touching the original."""
    copy = image.duplicate()
    copy.undo_disable()
    Gimp.Selection.none(copy)
    copy.flatten()
    k = min(1.0, side / max(copy.get_width(), copy.get_height()))
    if k < 1.0:
        copy.scale(max(1, round(copy.get_width() * k)), max(1, round(copy.get_height() * k)))
    return copy


def render(image, recipe, intensity=100):
    layers = apply_look(image, recipe, intensity=intensity) if recipe else []
    try:
        return image.get_thumbnail(image.get_width(), image.get_height(), Gimp.PixbufTransparency.KEEP_ALPHA)
    finally:
        for layer in layers:
            image.remove_layer(layer)


def screen_size():
    """Usable size of the smallest monitor, so the window fits wherever it opens."""
    display = Gdk.Display.get_default()
    areas = [display.get_monitor(i).get_workarea() for i in range(display.get_n_monitors())]
    return min(a.width for a in areas), min(a.height for a in areas)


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
        self.before = self.after = render(self.preview, None)
        self.recipe, self.look_name = dict(DEFAULTS), _("Custom look")
        self.pending = self.task = 0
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
        self.intensity = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.intensity.set_value(100)
        self.intensity.set_value_pos(Gtk.PositionType.RIGHT)
        self.intensity.connect("value-changed", lambda *a: self.schedule())
        row.pack_start(self.intensity, True, True, 0)
        box.pack_start(row, False, False, 0)
        return box

    def build_controls(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tabs = Gtk.Notebook()
        self.sliders = {}
        for tab in ("Light", "Color", "Texture"):
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, border_width=8)
            for key, (label, low, high, where) in PARAMS.items():
                if where != tab:
                    continue
                page.pack_start(Gtk.Label(label=_(label), xalign=0), False, False, 0)
                slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 1)
                slider.set_value_pos(Gtk.PositionType.RIGHT)
                if low < 0:
                    slider.add_mark(0, Gtk.PositionType.BOTTOM, None)
                slider.set_value(DEFAULTS[key])
                slider.connect("value-changed", self.on_slide, key)
                page.pack_start(slider, False, False, 0)
                self.sliders[key] = slider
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
        self.schedule()

    def on_slide(self, slider, key):
        if not self.loading:
            self.recipe[key] = slider.get_value()
            self.schedule()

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

    # The preview is computed once the slider stops moving.
    def schedule(self):
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(120, self.update_preview)

    def update_preview(self):
        self.pending = 0
        self.after = render(self.preview, self.recipe, self.intensity.get_value())
        self.show_before.set_active(False)
        self.draw()
        return False

    def draw(self):
        self.picture.set_from_pixbuf(self.before if self.show_before.get_active() else self.after)

    def close_lab(self):
        for source in (self.pending, self.task):
            if source:
                GLib.source_remove(source)
        self.pending = self.task = 0
        self.preview.delete()
        self.thumb.delete()
        self.destroy()


def ask_look(image):
    """Run the lab. Returns (recipe, name, intensity), or None if cancelled."""
    lab = LooksLab(image)
    accepted = lab.run() == OK
    result = dict(lab.recipe), lab.look_name, lab.intensity.get_value()
    lab.close_lab()
    return result if accepted else None


def tool_dialog(proc, config, image, title, run, arguments, with_preview=True):
    """GIMP's standard dialog plus a preview made by running the tool on a small copy."""
    dialog = GimpUi.ProcedureDialog.new(proc, config, title)
    for kind, name, *_rest in arguments:
        if kind == "scale":
            dialog.get_scale_entry(name, 1.0)
    dialog.fill(None)
    if not with_preview:
        accepted = dialog.run()
        dialog.destroy()
        return accepted

    width, height = screen_size()
    small = small_copy(image, max(260, min(520, width - 200, height - 460)))
    before = render(small, None)
    picture = Gtk.Image.new_from_pixbuf(before)
    area = dialog.get_content_area()
    area.pack_start(picture, False, False, 6)
    area.reorder_child(picture, 0)
    picture.show()
    pending = [0]

    def update():
        pending[0] = 0
        trial = small.duplicate()
        trial.undo_disable()
        try:
            run(trial, config)
            picture.set_from_pixbuf(trial.get_thumbnail(trial.get_width(), trial.get_height(),
                                                        Gimp.PixbufTransparency.KEEP_ALPHA))
        except Exception:                    # e.g. no photo chosen yet
            picture.set_from_pixbuf(before)
        finally:
            trial.delete()
        return False

    def schedule(*_args):
        if pending[0]:
            GLib.source_remove(pending[0])
        pending[0] = GLib.timeout_add(150, update)

    handler = config.connect("notify", schedule)
    schedule()
    accepted = dialog.run()
    config.disconnect(handler)
    if pending[0]:
        GLib.source_remove(pending[0])
    dialog.destroy()
    small.delete()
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
