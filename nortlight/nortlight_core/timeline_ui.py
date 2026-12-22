# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""The window of the timeline. It stays open while the image is changed in GIMP."""
import json
import os
import time

from gi.repository import GdkPixbuf, Gimp, GimpUi, GLib, Gtk

from .frames import LONGEST, SHORTEST, moved, one_per_layer, tween
from .i18n import _
from .timeline import capture_state, export_animation, layer_id, read_timeline, show_state, write_timeline
from .ui import CANCEL, OK, screen_size, small_copy, thumbnail

STRIP = 96                                   # pixels of the small pictures


class Timeline(GimpUi.Dialog):
    def __init__(self, image):
        super().__init__(title=_("Timeline"), role="nortlight-timeline", use_header_bar=False)
        self.add_button(_("_Close"), CANCEL)
        self.image = image
        self.frames, self.loop = read_timeline(image)
        self.pictures, self.stage, self.k = {}, None, 1.0
        self.timer = self.painter = 0
        self.at, self.filling = 0, False
        width, height = screen_size()
        self.side = max(240, min(520, width - 200, height - 470))
        self.build()
        self.new_stage()
        self.fill([0] if self.frames else [])
        self.connect("destroy", lambda _w: self.close_all())

    # The window

    def build(self):
        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(12)
        self.picture = Gtk.Image()
        area.pack_start(self.picture, True, True, 0)
        controls = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.play_button = Gtk.Button.new_from_icon_name("media-playback-start", Gtk.IconSize.BUTTON)
        self.play_button.set_tooltip_text(_("Play or pause"))
        self.play_button.connect("clicked", lambda _b: self.pause() if self.timer else self.play())
        self.note = Gtk.Label()
        self.forever = Gtk.CheckButton(label=_("Repeat forever"), active=self.loop == 0)
        self.forever.connect("toggled", self.on_loop)
        for item in (self.play_button, self.note, self.forever):
            controls.pack_start(item, False, False, 0)
        area.pack_start(controls, False, False, 0)
        self.store = Gtk.ListStore(GdkPixbuf.Pixbuf, str)
        self.strip = Gtk.IconView(model=self.store, pixbuf_column=0, text_column=1, item_width=STRIP, item_padding=4, column_spacing=2,
                                  selection_mode=Gtk.SelectionMode.MULTIPLE)
        self.strip.connect("selection-changed", self.on_choose)
        self.scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                         min_content_width=720, min_content_height=STRIP + 60)
        tall = STRIP * min(1.0, self.image.get_height() / self.image.get_width())
        self.scroll.set_size_request(-1, round(tall) + 56)
        self.scroll.add(self.strip)
        area.pack_start(self.scroll, False, False, 0)
        self.always, self.needs_choice, self.needs_frames = [], [], []
        first = self.row(area, (
            (_("Add frame"), _("A new frame with the layers as they are now"), self.add_frame, self.always),
            (_("Update frame"), _("The chosen frame takes the layers as they are now"), self.update_frame, self.needs_choice),
            (_("Duplicate"), "", self.duplicate, self.needs_choice), (_("Delete"), "", self.delete, self.needs_choice),
            ("◀", _("Move back"), lambda: self.move_chosen(-1), self.needs_choice), ("▶", _("Move forward"), lambda: self.move_chosen(1), self.needs_choice)))
        self.duration = Gtk.SpinButton.new_with_range(SHORTEST, LONGEST, 10)
        self.duration.set_value(100)
        self.duration.connect("value-changed", self.on_duration)
        first.pack_end(self.duration, False, False, 0)
        first.pack_end(Gtk.Label(label=_("Duration (ms)")), False, False, 0)
        second = Gtk.Box(spacing=6)
        self.between = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.between.set_value(8)
        self.smooth = Gtk.CheckButton(label=_("Soft start and end"), active=True)
        second.pack_start(self.button(_("Add in-between frames"), _("From the chosen frame to the next: place and opacity change little by little"),
                                      self.add_between, self.needs_choice), False, False, 0)
        second.pack_start(self.between, False, False, 0)
        second.pack_start(self.smooth, False, False, 0)
        second.pack_end(self.button(_("Save animation..."), _("GIF, WebP or a series of PNG files"), self.export, self.needs_frames), False, False, 0)
        area.pack_start(second, False, False, 0)
        self.row(area, (
            (_("One frame per layer"), _("Each layer becomes a frame. The ones that are selected show in all of them"), self.from_layers, self.always),
            (_("Selected layers in every frame"), _("They look the same in all the frames as they do now"), self.match, self.needs_frames),
            (_("Reload pictures"), _("After painting or changing the contents of a layer"), self.reload, self.always)))
        self.hint = Gtk.Label(label=_("Choose a frame to see it in the image. Show, hide, move or fade layers in GIMP, and then update it or add a new one."),
                              wrap=True, max_width_chars=90, xalign=0)
        area.pack_start(self.hint, False, False, 0)

    def button(self, label, tip, action, group):
        button = Gtk.Button(label=label, tooltip_text=tip or None)
        button.connect("clicked", lambda _b: self.safely(action))
        group.append(button)
        return button

    def row(self, area, buttons):
        row = Gtk.Box(spacing=6)
        for entry in buttons:
            row.pack_start(self.button(*entry), False, False, 0)
        area.pack_start(row, False, False, 0)
        return row

    def safely(self, action):
        """A closed image or a full disk must not leave the window frozen."""
        self.pause()
        try:
            if not self.image.is_valid():
                raise ValueError(_("The image has been closed."))
            action()
        except Exception as e:
            self.tell(str(e))

    def tell(self, text, kind=Gtk.MessageType.ERROR):
        box = Gtk.MessageDialog(transient_for=self, modal=True, message_type=kind, buttons=Gtk.ButtonsType.OK, text=text)
        box.run()
        box.destroy()

    # Pictures

    def new_stage(self):
        """A small copy of the image, where the frames are drawn."""
        if self.stage:
            self.stage.delete()
        capture_state(self.image)            # gives a name to the layers, so that they are found in the copy
        self.stage = small_copy(self.image, self.side, False, whole=True)
        self.k = self.stage.get_width() / self.image.get_width()
        self.pictures = {}

    def picture_of(self, frame):
        key = json.dumps(frame["state"], sort_keys=True)
        if key not in self.pictures:
            show_state(self.stage, frame["state"], self.k)
            big = thumbnail(self.stage)
            k = STRIP / max(big.get_width(), big.get_height())
            small = big.scale_simple(max(1, round(big.get_width() * k)), max(1, round(big.get_height() * k)), GdkPixbuf.InterpType.BILINEAR)
            self.pictures[key] = (big, small)
        return self.pictures[key]

    def fill(self, chosen):
        """Show the frames again. The pictures come one by one, so that the window never waits."""
        if self.painter:
            GLib.source_remove(self.painter)
        self.filling = True
        known = {json.dumps(frame["state"], sort_keys=True) for frame in self.frames}
        self.pictures = {key: value for key, value in self.pictures.items() if key in known}
        self.store.clear()
        k = STRIP / max(self.stage.get_width(), self.stage.get_height())
        self.blank = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, max(1, round(self.stage.get_width() * k)), max(1, round(self.stage.get_height() * k)))
        self.blank.fill(0x80808040)
        for i, frame in enumerate(self.frames):
            self.store.append([self.blank, self.label_of(i, frame)])
        self.strip.set_columns(max(1, len(self.frames)))
        for i in chosen:
            self.strip.select_path(Gtk.TreePath.new_from_indices([i]))
        self.filling = False
        self.at = chosen[-1] if chosen else 0
        self.pending = list(range(len(self.frames)))
        self.painter = GLib.idle_add(self.paint_next) if self.pending else 0
        self.refresh()
        if chosen:
            self.strip.scroll_to_path(Gtk.TreePath.new_from_indices([chosen[-1]]), False, 0, 0)

    @staticmethod
    def label_of(i, frame):
        return "%d · %d ms" % (i + 1, frame["ms"])

    def paint_next(self):
        if not self.pending:
            self.painter = 0
            return False
        i = self.pending.pop(0)
        self.store[i][0] = self.picture_of(self.frames[i])[1]
        return True

    def refresh(self):
        chosen = self.chosen()
        for button in self.needs_choice:
            button.set_sensitive(bool(chosen))
        for button in self.needs_frames:
            button.set_sensitive(bool(self.frames))
        self.play_button.set_sensitive(len(self.frames) > 1)
        self.duration.set_sensitive(bool(chosen))
        total = sum(frame["ms"] for frame in self.frames) / 1000
        self.note.set_text(_("Frames: %d · %s s") % (len(self.frames), "%.2f" % total) if self.frames else _("There are no frames yet."))
        if self.frames:
            self.picture.set_from_pixbuf(self.picture_of(self.frames[self.at])[0])
        else:
            self.picture.set_from_pixbuf(thumbnail(self.stage))

    def chosen(self):
        return sorted(path.get_indices()[0] for path in self.strip.get_selected_items())

    # What the buttons do

    def keep(self, chosen):
        write_timeline(self.image, self.frames, self.loop)
        self.fill(chosen)

    def on_choose(self, _strip):
        if self.filling:
            return
        self.pause()
        chosen = self.chosen()
        if not chosen and self.frames:       # a click on the empty part of the strip
            self.filling = True
            self.strip.select_path(Gtk.TreePath.new_from_indices([self.at]))
            self.filling = False
        elif chosen:
            self.at, self.filling = chosen[0], True
            self.duration.set_value(self.frames[self.at]["ms"])
            self.filling = False
            if self.image.is_valid():
                self.show_in_image(self.frames[self.at]["state"])
        self.refresh()

    def show_in_image(self, state):
        self.image.undo_group_start()
        try:
            show_state(self.image, state)
        finally:
            self.image.undo_group_end()
        Gimp.displays_flush()

    def with_layers_now(self):
        """The state of the image. If there are new layers, the small copy is made again."""
        state = capture_state(self.image)
        known = {layer_id(layer) for layer in self.everything(self.stage)}
        if set(state) - known or not self.same_order():
            self.new_stage()
        return state

    @staticmethod
    def everything(image):
        from .engine import every_layer
        return list(every_layer(image.get_layers()))

    def same_order(self):
        return [layer_id(a) for a in self.everything(self.image)] == [layer_id(b) for b in self.everything(self.stage)]

    def add_frame(self):
        state, chosen = self.with_layers_now(), self.chosen()
        at = chosen[-1] + 1 if chosen else len(self.frames)
        self.frames.insert(at, {"ms": self.frames[at - 1]["ms"] if at else int(self.duration.get_value()), "state": state})
        self.keep([at])

    def update_frame(self):
        chosen = self.chosen()
        self.frames[chosen[0]] = {**self.frames[chosen[0]], "state": self.with_layers_now()}
        self.keep(chosen[:1])

    def duplicate(self):
        chosen = self.chosen()
        end = chosen[-1] + 1
        self.frames[end:end] = [dict(self.frames[i]) for i in chosen]
        self.keep(list(range(end, end + len(chosen))))

    def delete(self):
        chosen = set(self.chosen())
        self.frames = [frame for i, frame in enumerate(self.frames) if i not in chosen]
        self.keep([min(min(chosen), len(self.frames) - 1)] if self.frames else [])

    def move_chosen(self, step):
        self.frames, chosen = moved(self.frames, self.chosen(), step)
        self.keep(chosen)

    def add_between(self):
        if len(self.frames) < 2:
            raise ValueError(_("Two frames are needed."))
        at, count = self.chosen()[-1], int(self.between.get_value())
        self.frames = tween(self.frames, at, count, self.smooth.get_active())
        self.keep([at])

    def from_layers(self):
        if self.frames:
            box = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.OK_CANCEL,
                                    text=_("This replaces the frames that you have now."))
            answer = box.run()
            box.destroy()
            if answer != OK:
                return
        state = self.with_layers_now()
        top = self.image.get_layers()
        chosen = {layer.get_id() for layer in self.image.get_selected_layers()}
        keep = {layer_id(layer) for layer in top if layer.get_id() in chosen} if len(top) > len(chosen) + 1 else set()
        self.frames = one_per_layer(state, [layer_id(layer) for layer in top], int(self.duration.get_value()), keep)
        self.keep([0])

    def match(self):
        state = self.with_layers_now()
        keys = [layer_id(layer) for layer in self.image.get_selected_layers()]
        if not keys:
            raise ValueError(_("Select one or more layers."))
        self.frames = [{**frame, "state": {**frame["state"], **{key: state[key] for key in keys}}} for frame in self.frames]
        self.keep(self.chosen())

    def reload(self):
        self.new_stage()
        self.fill(self.chosen())

    def on_duration(self, spin):
        chosen = self.chosen()
        if self.filling or not chosen:
            return
        for i in chosen:
            self.frames[i] = {**self.frames[i], "ms": int(spin.get_value())}
            self.store[i][1] = self.label_of(i, self.frames[i])
        write_timeline(self.image, self.frames, self.loop)
        self.refresh()

    def on_loop(self, button):
        self.loop = 0 if button.get_active() else 1
        write_timeline(self.image, self.frames, self.loop)

    # Playing

    def play(self):
        self.at = 0
        self.play_button.get_image().set_from_icon_name("media-playback-pause", Gtk.IconSize.BUTTON)
        self.due = time.monotonic()
        self.step()

    def step(self):
        """Each frame has its moment: if one is late, the next ones do not add to the delay."""
        frame = self.frames[self.at]
        self.picture.set_from_pixbuf(self.picture_of(frame)[0])
        self.due = max(self.due + frame["ms"] / 1000, time.monotonic())
        last = self.at + 1 >= len(self.frames)
        if last and self.loop:
            self.timer = GLib.timeout_add(frame["ms"], self.pause)
            return False
        self.at = 0 if last else self.at + 1
        self.timer = GLib.timeout_add(max(1, round(1000 * (self.due - time.monotonic()))), self.step)
        return False

    def pause(self):
        if self.timer:
            source, self.timer = self.timer, 0
            if GLib.MainContext.default().find_source_by_id(source):
                GLib.source_remove(source)
            chosen = self.chosen()
            self.at = chosen[0] if chosen else 0
            self.play_button.get_image().set_from_icon_name("media-playback-start", Gtk.IconSize.BUTTON)
        return False

    # Saving

    def export(self):
        chooser = Gtk.FileChooserDialog(title=_("Save animation"), transient_for=self, modal=True, action=Gtk.FileChooserAction.SAVE)
        chooser.add_buttons(_("_Cancel"), CANCEL, _("_Save"), OK)
        chooser.set_do_overwrite_confirmation(True)
        source = self.image.get_file() or self.image.get_imported_file()
        if source and source.get_path():
            chooser.set_current_folder(os.path.dirname(source.get_path()))
        base = os.path.splitext(source.get_basename())[0] if source else _("Animation")
        kind = Gtk.ComboBoxText()
        for key, label in (("gif", "GIF"), ("webp", "WebP"), ("png", _("PNG files, one per frame"))):
            kind.append(key, label)
        size = Gtk.SpinButton.new_with_range(16, max(self.image.get_width(), self.image.get_height(), 16), 10)
        size.set_value(min(800, max(self.image.get_width(), self.image.get_height())))
        kind.connect("changed", lambda c: chooser.set_current_name("%s.%s" % (os.path.splitext(chooser.get_current_name() or base)[0], c.get_active_id())))
        chooser.set_current_name(base)
        kind.set_active_id("gif")
        extra = Gtk.Box(spacing=8)
        for item in (Gtk.Label(label=_("Format")), kind, Gtk.Label(label=_("Long side (px)")), size):
            extra.pack_start(item, False, False, 0)
        extra.show_all()
        chooser.set_extra_widget(extra)
        answer, path, side = chooser.run(), chooser.get_filename(), int(size.get_value())
        extension = "." + kind.get_active_id()
        chooser.destroy()
        if answer != OK or not path:
            return
        if not path.lower().endswith(extension):
            path = os.path.splitext(path)[0] + extension
        self.set_sensitive(False)
        bar = Gtk.ProgressBar(show_text=True, text=_("Saving..."))
        self.get_content_area().pack_start(bar, False, False, 0)
        bar.show()

        def progress(part):
            bar.set_fraction(part)
            while Gtk.events_pending():
                Gtk.main_iteration()
        stage = None
        try:
            progress(0)
            stage = small_copy(self.image, side, False, whole=True)
            export_animation(stage, stage.get_width() / self.image.get_width(), self.frames, self.loop, path, progress)
        finally:
            if stage:
                stage.delete()
            bar.destroy()
            self.set_sensitive(True)
        text = _("Saved: %s") % path
        if extension != ".png":
            text += "\n" + GLib.format_size(os.path.getsize(path))
        self.tell(text, Gtk.MessageType.INFO)

    def close_all(self):
        self.pause()
        if self.painter:
            GLib.source_remove(self.painter)
            self.painter = 0
        if self.stage:
            self.stage.delete()
            self.stage = None


def timeline_window(image):
    Gimp.progress_init(_("Timeline"))
    window = Timeline(image)
    window.show_all()
    window.run()
    window.destroy()
