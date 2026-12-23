# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Texts of a Photoshop file as text layers. GIMP opens only their pictures."""
import re
import shutil
import subprocess

from gi.repository import Gimp

from . import psd
from .engine import MARK_FLAGS, color, every_layer, give_id, layer_id, without_selection
from .i18n import _
from .markup import escape

# Fonts that are seldom outside Windows, macOS and Adobe, and free ones with letters of the same width.
ALIKE = {"arial": "liberationsans", "helvetica": "liberationsans", "helveticaneue": "liberationsans", "timesnewroman": "liberationserif",
         "times": "liberationserif", "couriernew": "liberationmono", "courier": "liberationmono", "calibri": "carlito", "cambria": "caladea",
         "georgia": "gelasio", "verdana": "dejavusans"}
WRITTEN = "nortlight-psd-text"               # parasite on a picture: which text layer was made from it
STYLES = re.compile(r"(regular|roman|book|normal|bold|italic|oblique|psmt|mt|ps)+$")


def plain(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


class Fonts:
    """Finds GIMP's font for a PostScript name, such as MyriadPro-BoldIt."""

    def __init__(self):
        self.known = {plain(font.get_name()): font for font in reversed(Gimp.fonts_get_list(""))}
        self.found, self.missing = {}, {}

    def get(self, name, bold=False, italic=False):
        key = (name, bold, italic)
        if key not in self.found:
            self.found[key] = self.search(name, bold, italic)
        return self.found[key]

    def search(self, name, bold, italic):
        """Returns (font, whether it is the same one, bold still missing, italic still missing)."""
        family, _dash, style = name.partition("-")
        whole = plain(re.sub(r"(PS)?MT\b", "", name)).replace("psbold", "bold").replace("psitalic", "italic")
        for word in (plain(name), whole, whole + "regular", re.sub("regular$|roman$", "", whole), re.sub("it$", "italic", whole)):
            if word in self.known:
                return self.known[word], True, bold, italic
        exact = self.ask_system(name)
        if exact:
            return exact, True, bold, italic
        bold = bold or bool(re.search("bold|black|heavy", name, re.I))
        italic = italic or bool(re.search("ital|obli|it$", name, re.I))
        base = STYLES.sub("", plain(re.sub(r"(PS)?(MT)?$", "", family))) or plain(family)
        ending = ("bold" if bold else "") + ("italic" if italic else "")
        full = plain(re.sub(r"(PS)?(MT)?$", "", family))       # "roman" is a style, but not in Times New Roman
        for start in (base, ALIKE.get(full) or ALIKE.get(base), "sansserif"):
            for word in (start + ending, start + ending.replace("italic", "oblique"), start + (ending or "regular")) if start else ():
                if word in self.known:
                    self.missing[name] = self.known[word].get_name()
                    return self.known[word], False, False, False
            if start and start in self.known:
                self.missing[name] = self.known[start].get_name()
                return self.known[start], False, bold, italic
        self.missing[name] = Gimp.context_get_font().get_name()
        return Gimp.context_get_font(), False, bold, italic

    def ask_system(self, name):
        """Fontconfig knows the PostScript names. Its program is not everywhere."""
        if not shutil.which("fc-match") or not re.fullmatch(r"[\w-]+", name):
            return None
        try:
            answer = subprocess.run(["fc-match", "-f", "%{postscriptname}|%{family[0]}|%{style[0]}", ":postscriptname=" + name],
                                    capture_output=True, text=True, timeout=5).stdout.split("|")
        except (OSError, subprocess.SubprocessError):
            return None
        if len(answer) != 3 or answer[0] != name:
            return None
        return self.known.get(plain(answer[1] + answer[2])) or (self.known.get(plain(answer[1])) if answer[2] in ("Regular", "Book", "Roman") else None)


def split_runs(entry):
    """The text in pieces, each with its format. Photoshop counts letters in UTF-16."""
    data, at, result = entry["text"].rstrip("\n").encode("utf-16-le"), 0, []
    for length, style in entry["runs"]:
        piece = data[at:at + 2 * length].decode("utf-16-le", "replace")
        at += 2 * length
        if not piece:
            continue
        if result and result[-1][1] == style:
            result[-1] = (result[-1][0] + piece, style)
        else:
            result.append((piece, style))
    return result


def file_of(image, config):
    file = config.get_property("file")
    for option in (file, image.get_imported_file(), image.get_file()):
        path = option.get_path() if option else None
        if path and (option is file or path.lower().endswith((".psd", ".psb"))):
            return path
    raise ValueError(_("Open a .psd file first, or choose the one that this image comes from."))


def entries_of(image, config):
    try:
        entries = psd.read_texts(file_of(image, config))
    except (OSError, psd.BadFile):
        raise ValueError(_("This Photoshop file could not be read.")) from None
    entries = [entry for entry in entries if entry["text"].strip() and entry["runs"]]
    if not entries:
        raise ValueError(_("This file has no editable texts. Programs other than Photoshop often save them as pixels."))
    return entries


def pictures_of(image, entries):
    """Which layer has the picture of each text. By name; if there are several, the one closest to its place."""
    free, result = [layer for layer in every_layer(image.get_layers()) if not layer.is_group() and not layer.is_text_layer()], []

    def simple(name):
        return re.sub(r"\s+", " ", re.sub(r"( \(Photoshop\))?( #\d+)?$", "", name)).strip()
    for entry in reversed(entries):
        name = simple(entry["name"])
        same = [layer for layer in free if simple(layer.get_name()) == name]
        left, top, right, bottom = entry["bounds"]

        def far(layer):
            x, y = layer.get_offsets()[1:]
            return abs(x - left) + abs(y - top) + abs(layer.get_width() - right + left) + abs(layer.get_height() - bottom + top)
        best = min(same, key=far, default=None)
        if best:
            free.remove(best)
        result.append((entry, best))
    return result


def ink_box(bench, layer):
    """The part of a layer that is not empty: left, top, right, bottom."""
    bench.select_item(Gimp.ChannelOps.REPLACE, layer)
    _ok, some, *box = Gimp.Selection.bounds(bench)
    Gimp.Selection.none(bench)
    return box if some else None


def write(layer, pieces, fonts, k, base):
    """Letters and format. Returns whether all the fonts are the original ones."""
    _ok, _across, down = layer.get_image().get_resolution()
    first, all_same = pieces[0][1], True
    usual = fonts.get(base["font"], base["bold"], base["italic"])
    layer.set_font(usual[0])
    layer.set_font_size(base["size"] * k, Gimp.Unit.pixel())
    layer.set_color(color(base["color"]))
    layer.set_justification({"left": Gimp.TextJustification.LEFT, "right": Gimp.TextJustification.RIGHT,
                             "center": Gimp.TextJustification.CENTER}.get(first["align"], Gimp.TextJustification.FILL))
    layer.set_letter_spacing(base["tracking"] * k)
    text = ""
    for piece, style in pieces:
        font, same, bold, italic = fonts.get(style["font"], style["bold"], style["italic"])
        all_same &= same
        marks = []
        if font.get_name() != usual[0].get_name():
            marks.append('font="%s"' % font.get_pango_font_description().to_string())
        if abs(style["size"] - base["size"]) > 0.01:
            marks.append('size="%d"' % round(style["size"] * k * 72 / down * 1024))
        if style["color"] != base["color"]:
            marks.append('foreground="%s"' % style["color"])
        for wanted, mark in ((bold, 'weight="bold"'), (italic, 'style="italic"'), (style["underline"], 'underline="single"'),
                             (style["strike"], 'strikethrough="true"'), (style["caps"] == 1, 'font_features="smcp=1"')):
            if wanted:
                marks.append(mark)
        if abs(style["tracking"] - base["tracking"]) > 0.01:
            marks.append('letter_spacing="%d"' % round(style["tracking"] * k * 72 / down * 1024))
        if abs(style["shift"] - base["shift"]) > 0.01:
            marks.append('rise="%d"' % round((style["shift"] - base["shift"]) * k * 72 / down * 1024))
        piece = escape(piece.upper() if style["caps"] == 2 else piece)
        text += "<span %s>%s</span>" % (" ".join(marks), piece) if marks else piece
    if "<span" in text:
        layer.set_markup("<markup>%s</markup>" % text)
    else:
        layer.set_text("".join(piece.upper() if style["caps"] == 2 else piece for piece, style in pieces))
    return all_same


def line_gap(layer, base, k, fonts):
    """GIMP adds pixels between lines; Photoshop says how far apart they are."""
    probe = Gimp.TextLayer.new(layer.get_image(), "Xg", fonts.get(base["font"], base["bold"], base["italic"])[0], base["size"] * k, Gimp.Unit.pixel())
    layer.get_image().insert_layer(probe, None, 0)
    one = probe.get_height()
    probe.set_text("Xg\nXg")
    natural = probe.get_height() - one
    layer.get_image().remove_layer(probe)
    return base["leading"] * k - natural


def bring_texts(image, config):
    """A text layer for each text of the Photoshop file. The picture that GIMP opened stays below it, hidden."""
    fonts, done, lost, special = Fonts(), [], 0, 0
    names, before = {layer_id(layer) for layer in every_layer(image.get_layers())} - {None}, 0
    _ok, across, down = image.get_resolution()
    with without_selection(image):
        for entry, picture in pictures_of(image, entries_of(image, config)):
            if picture is None:
                lost += 1
                continue
            mark = picture.get_parasite(WRITTEN)
            if mark and bytes(mark.get_data()).decode() in names:
                before += 1
                continue
            pieces = [(piece, {**style, "align": entry["align"]}) for piece, style in split_runs(entry)]
            weights = {}
            for piece, style in pieces:
                key = tuple(sorted(style.items()))
                weights[key] = weights.get(key, 0) + len(piece.strip())
            base = dict(max(weights, key=weights.get))
            left, top, right, bottom = entry["bounds"]
            k = picture.get_height() / max(1, bottom - top)          # in case the image has been scaled
            if picture.get_width() >= image.get_width() or not 0.02 < k < 50:
                k = 1.0
            straight = abs(entry["angle"]) < 0.1 and not entry["warped"]
            bench = Gimp.Image.new(max(1, image.get_width()), max(1, image.get_height()), Gimp.ImageBaseType.RGB)
            try:
                bench.undo_disable()
                bench.set_resolution(across, down)
                layer = Gimp.TextLayer.new(bench, "x", Gimp.context_get_font(), 10, Gimp.Unit.pixel())
                bench.insert_layer(layer, None, 0)
                same = write(layer, pieces, fonts, k, base)
                many = "\n" in entry["text"].strip("\n") or entry["box"]
                if many:
                    layer.set_line_spacing(line_gap(layer, base, k, fonts))
                if entry["box"]:
                    layer.resize(round(entry["box"][0] * k) + 1, max(round(entry["box"][1] * k), layer.get_height()) + 1)
                goal = Gimp.Layer.new_from_drawable(picture, bench)
                bench.insert_layer(goal, None, 1)
                layer.set_offsets(0, 0)
                bench.resize_to_layers()
                want, have = ink_box(bench, goal), ink_box(bench, layer)
                if want and have and not same and straight and not entry["box"]:
                    # Another font: make it as wide as the original, so that the design keeps its proportions.
                    fit = min(1.4, max(0.7, (want[2] - want[0]) / max(1, have[2] - have[0])))
                    write(layer, pieces, fonts, k * fit, base)
                    if many:
                        layer.set_line_spacing(line_gap(layer, base, k * fit, fonts) + base["leading"] * k * (1 - fit))
                    bench.resize_to_layers()
                    want, have = ink_box(bench, goal), ink_box(bench, layer)
                if want and have:
                    x, y = layer.get_offsets()[1:]
                    side = {"right": want[2] - have[2], "center": (want[0] + want[2] - have[0] - have[2]) / 2}.get(entry["align"], want[0] - have[0])
                    down_by = want[1] - have[1] if straight else (want[1] + want[3] - have[1] - have[3]) / 2
                    # Where the picture is now: the bench has moved, the image has not.
                    shift = [a - b for a, b in zip(picture.get_offsets()[1:], goal.get_offsets()[1:])]
                    place = round(x + side + shift[0]), round(y + down_by + shift[1])
                else:
                    place = tuple(picture.get_offsets()[1:])
                result = Gimp.Layer.new_from_drawable(layer, image)
            finally:
                bench.delete()
            image.insert_layer(result, picture.get_parent(), image.get_item_position(picture))
            result.set_offsets(*place)
            picture.set_name("%s (Photoshop)" % entry["name"].strip())
            result.set_name(re.sub(r"\s+", " ", entry["name"]).strip() or _("Text"))
            result.set_mode(picture.get_mode())
            result.set_opacity(picture.get_opacity())
            copy_filters(picture, result)
            if picture.get_mask():
                image.select_item(Gimp.ChannelOps.REPLACE, picture.get_mask())
                result.add_mask(result.create_mask(Gimp.AddMaskType.SELECTION))
                Gimp.Selection.none(image)
            result.set_visible(picture.get_visible() and straight)
            if straight:
                picture.set_visible(False)
            else:
                special += 1
            picture.attach_parasite(Gimp.Parasite.new(WRITTEN, MARK_FLAGS, give_id(result).encode()))
            done.append(result)
    if not done and before:
        raise ValueError(_("These texts are already editable. To make one again, delete its text layer first."))
    if not done:
        raise ValueError(_("No layer of this image matches the texts of the file."))
    image.set_selected_layers(done)
    Gimp.message("\n".join(report(len(done), fonts.missing, special, lost)))


def report(count, missing, special, lost):
    lines = [_("Editable texts: %d. Their original pictures stay below, hidden.") % count]
    if missing:
        lines.append(_("Fonts you do not have, and what was used instead:"))
        lines += ["    %s → %s" % pair for pair in sorted(missing.items())]
    if special:
        lines.append(_("Rotated or warped texts, left hidden because GIMP writes them straight: %d") % special)
    if lost:
        lines.append(_("Texts without a layer in this image: %d") % lost)
    return lines


def copy_filters(source, target):
    """GIMP imports some of Photoshop's layer styles as filters."""
    for old in source.get_filters():
        new = Gimp.DrawableFilter.new(target, old.get_operation_name(), old.get_name())
        before, after = old.get_config(), new.get_config()
        for spec in before.list_properties():
            try:
                after.set_property(spec.name, before.get_property(spec.name))
            except (TypeError, ValueError):
                continue
        new.set_opacity(old.get_opacity())
        new.set_blend_mode(old.get_blend_mode())
        new.set_visible(old.get_visible())
        new.update()
        target.append_filter(new)


def describe(image, config):
    """Before accepting: how many texts there are, and which fonts are missing."""
    try:
        entries = entries_of(image, config)
    except ValueError as e:
        return str(e)
    fonts = Fonts()
    for entry in entries:
        for _length, style in entry["runs"]:
            fonts.get(style["font"], style["bold"], style["italic"])
    text = _("Texts in the file: %d") % len(entries)
    if fonts.missing:
        text += "\n" + _("Fonts you do not have, and what was used instead:") + "\n" + "\n".join("    %s → %s" % pair for pair in sorted(fonts.missing.items()))
    return text


PSD_TOOLS = {"psd-text": ("Text", "Editable text from PSD...", bring_texts, "Turns the texts of a Photoshop file into text layers")}
ORIGIN = [("file", "file", "Photoshop file (only if this image is no longer the .psd)")]
PSD_ARGUMENTS = {"psd-text": ORIGIN, "psd-adjustments": ORIGIN}
