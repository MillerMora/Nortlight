# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Several canvases in one image. An artboard is a group with a mask of its size and a layer of paper at the bottom.

The paper carries a mark and says where the artboard is, so everything keeps working after the group is moved,
renamed or duplicated with GIMP's own tools.
"""
import os

from gi.repository import Gimp, Gio

from .engine import MARK_FLAGS, every_layer, picked_color, save_image, select_layers, visible_copy, without_selection
from .i18n import _
from .library import chosen_folder, safe_name, unused

PAPER = "nortlight-artboard"
SIZES = {"custom": ("Other size", 0, 0), "square": ("Square post, 1080 × 1080", 1080, 1080), "post": ("Portrait post, 1080 × 1350", 1080, 1350),
         "story": ("Story or reel, 1080 × 1920", 1080, 1920), "hd": ("Full HD, 1920 × 1080", 1920, 1080),
         "thumbnail": ("Video thumbnail, 1280 × 720", 1280, 720), "header": ("Profile header, 1500 × 500", 1500, 500),
         "a4": ("A4 at 300 ppi, 2480 × 3508", 2480, 3508), "letter": ("Letter at 300 ppi, 2550 × 3300", 2550, 3300)}


def boards_of(image):
    """All the artboards as (group, paper), from the lowest to the highest."""
    result, seen = [], set()
    for layer in every_layer(image.get_layers()):
        group = layer.get_parent()
        if group and layer.get_parasite(PAPER) and group.get_id() not in seen:
            seen.add(group.get_id())
            result.append((group, layer))
    return result[::-1]


def box_of(layer):
    x, y = layer.get_offsets()[1:]
    return x, y, x + layer.get_width(), y + layer.get_height()


def board_at(image, layer):
    """The artboard that a layer belongs to, or None."""
    parents = set()
    while layer:
        parents.add(layer.get_id())
        layer = layer.get_parent()
    return next(((group, paper) for group, paper in boards_of(image) if group.get_id() in parents), None)


def cut_to_paper(image, group, paper):
    """What goes out of the artboard is not seen."""
    if group.get_mask():
        group.remove_mask(Gimp.MaskApplyMode.DISCARD)
    image.select_item(Gimp.ChannelOps.REPLACE, paper)
    group.add_mask(group.create_mask(Gimp.AddMaskType.SELECTION))
    Gimp.Selection.none(image)
    group.set_edit_mask(False)


def make_board(image, name, x, y, width, height, shade):
    group = Gimp.GroupLayer.new(image, name)
    image.insert_layer(group, None, 0)
    paper = Gimp.Layer.new(image, _("Paper"), width, height, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL)
    image.insert_layer(paper, group, 0)
    paper.set_offsets(x, y)
    Gimp.context_push()
    Gimp.context_set_foreground(shade)
    paper.fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    paper.attach_parasite(Gimp.Parasite.new(PAPER, MARK_FLAGS, b"1"))
    return group, paper


def make_room(image):
    """Let the canvas reach all the artboards. It never gets smaller."""
    boxes = [box_of(paper) for _group, paper in boards_of(image)]
    left, top = min(0, *(b[0] for b in boxes)), min(0, *(b[1] for b in boxes))
    right, bottom = max(image.get_width(), *(b[2] for b in boxes)), max(image.get_height(), *(b[3] for b in boxes))
    if (left, top, right, bottom) != (0, 0, image.get_width(), image.get_height()):
        image.resize(right - left, bottom - top, -left, -top)


def gap_of(boxes):
    return max(20, round(0.06 * max(b[2] - b[0] for b in boxes)))


def new_artboard(image, config):
    size = config.get_property("size")
    width, height = SIZES[size][1:] if size != "custom" else (round(config.get_property("width")), round(config.get_property("height")))
    shade, boards = picked_color(config.get_property("color"), "white"), boards_of(image)
    with without_selection(image):
        if not boards and config.get_property("keep") and image.get_layers():
            old = image.get_layers()
            group, paper = make_board(image, _("Artboard %d") % 1, 0, 0, image.get_width(), image.get_height(), shade)
            for i, layer in enumerate(old):
                image.reorder_item(layer, group, i)
            cut_to_paper(image, group, paper)
            boards = boards_of(image)
        boxes = [box_of(paper) for _group, paper in boards]
        x, y = (max(b[2] for b in boxes) + gap_of(boxes), min(b[1] for b in boxes)) if boxes else (0, 0)
        name = (config.get_property("name") or "").strip() or _("Artboard %d") % (len(boards) + 1)
        group, paper = make_board(image, name, x, y, width, height, shade)
        make_room(image)
        cut_to_paper(image, group, paper)
    select_layers(image, [paper])            # new layers go into the artboard of the selected one


def link_sizes(config):
    """In the dialog: a known size fills in the numbers, and other numbers are "Other size"."""
    def on_change(_config, spec):
        size = SIZES[config.get_property("size")][1:]
        now = (round(config.get_property("width")), round(config.get_property("height")))
        if spec.name == "size" and size[0] and size != now:
            config.handler_block(handler)
            config.set_property("width", float(size[0]))
            config.set_property("height", float(size[1]))
            config.handler_unblock(handler)
        elif spec.name in ("width", "height") and size[0] and size != now:
            config.set_property("size", "custom")
    handler = config.connect("notify", on_change)
    size = SIZES[config.get_property("size")][1:]
    if size[0]:
        config.set_property("size", config.get_property("size"))
    return handler


def load_board(image, config):
    """Before the dialog opens: the size of the artboard of the selected layer."""
    board = board_at(image, (image.get_selected_layers() or [None])[0])
    if not board:
        raise ValueError(_("Select an artboard, or a layer inside it."))
    config.set_property("width", float(board[1].get_width()))
    config.set_property("height", float(board[1].get_height()))


def resize_artboard(image, config):
    board = board_at(image, (image.get_selected_layers() or [None])[0])
    if not board:
        raise ValueError(_("Select an artboard, or a layer inside it."))
    group, paper = board
    with without_selection(image):
        paper.scale(round(config.get_property("width")), round(config.get_property("height")), True)
        if config.get_property("arrange"):
            place(image, None, None)
            fit_canvas(image)
        else:
            make_room(image)
        cut_to_paper(image, group, paper)
    select_layers(image, [group])


def rows_of(boards):
    """The artboards in rows, as they are on the canvas: from top to bottom, and each row from left to right."""
    step, rows = max(1, min(paper.get_height() for _group, paper in boards) // 2), []
    for board in sorted(boards, key=lambda board: box_of(board[1])[1]):
        if not rows or box_of(board[1])[1] >= box_of(rows[-1][0][1])[1] + step:
            rows.append([])
        rows[-1].append(board)
    return [sorted(row, key=lambda board: box_of(board[1])[0]) for row in rows]


def place(image, columns, gap):
    """Rows of this many artboards. 0: a single row. None: the rows that there are."""
    rows = rows_of(boards_of(image))
    boards = [board for row in rows for board in row]
    gap = gap_of([box_of(paper) for _group, paper in boards]) if gap is None else gap
    if columns is not None:
        rows = [boards[i:i + (columns or len(boards))] for i in range(0, len(boards), columns or len(boards))]
    y = 0
    for row in rows:
        x, tallest = 0, 0
        for group, paper in row:
            box, (left, top) = box_of(paper), group.get_offsets()[1:]
            if box[:2] != (x, y):
                group.set_offsets(left + x - box[0], top + y - box[1])
            x, tallest = x + box[2] - box[0] + gap, max(tallest, box[3] - box[1])
        y += tallest + gap


def fit_canvas(image):
    boxes = [box_of(paper) for _group, paper in boards_of(image)]
    image.resize(max(b[2] for b in boxes), max(b[3] for b in boxes), 0, 0)


def collect(image):
    """Put each loose layer into the artboard that has most of it."""
    boards = boards_of(image)
    groups = {group.get_id() for group, _paper in boards}
    for layer in reversed(image.get_layers()):
        if layer.get_id() in groups:
            continue
        a, best, most = box_of(layer), None, 0
        for group, paper in boards:
            b = box_of(paper)
            shared = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
            if shared > most:
                best, most = group, shared
        if best:
            image.reorder_item(layer, best, 0)


def arrange_artboards(image, config):
    if not boards_of(image):
        raise ValueError(_("This image has no artboards yet."))
    chosen = image.get_selected_layers()
    with without_selection(image):
        if config.get_property("collect"):
            collect(image)
        place(image, round(config.get_property("columns")), round(config.get_property("gap")))
        fit_canvas(image)
    select_layers(image, chosen)


def export_artboards(image, config):
    """Each artboard as it is seen, in its own file or as a page of a PDF. Hidden ones are left out."""
    boards = [board for board in boards_of(image) if board[0].get_visible()]
    if not boards:
        raise ValueError(_("This image has no artboards yet."))
    folder, extension = chosen_folder(config), config.get_property("format")
    whole, layer = visible_copy(image, False, False)
    pages, used = [], set()
    try:
        whole.resize_to_layers()             # also the ones that are partly out of the canvas
        for group, paper in [board for row in rows_of(boards) for board in row]:
            left, top, right, bottom = box_of(paper)
            page = Gimp.Image.new_with_precision(right - left, bottom - top, Gimp.ImageBaseType.RGB, image.get_precision())
            pages.append(page)
            page.undo_disable()
            profile = image.get_color_profile()
            if profile:
                page.set_color_profile(profile)
            page.set_resolution(*image.get_resolution()[1:])
            piece = Gimp.Layer.new_from_drawable(layer, page)
            page.insert_layer(piece, None, 0)
            x, y = piece.get_offsets()[1:]
            piece.set_offsets(x - left, y - top)
            piece.resize_to_image_size()
            if extension in ("jpg", "pdf"):
                Gimp.context_push()
                Gimp.context_set_background(picked_color(None, "white"))
                page.flatten()
                Gimp.context_pop()
            if extension == "pdf":
                continue
            target = free_path(folder, unused(safe_name(group.get_name()) or _("Artboard"), used), extension)
            if not save_image(page, target):
                raise ValueError(_("could not export"))
            page.delete()
            pages.pop()
        if extension == "pdf":
            source = image.get_file() or image.get_imported_file()
            name = os.path.splitext(source.get_basename())[0] if source else _("Artboards")
            save_pdf(pages, free_path(folder, name, "pdf"))
    finally:
        whole.delete()
        for page in pages:
            page.delete()
    Gimp.message(_("Artboards exported: %d") % len(boards) + "\n" + folder)


def free_path(folder, name, extension):
    """Never overwrite a file."""
    path, number = os.path.join(folder, "%s.%s" % (name, extension)), 2
    while os.path.exists(path):
        path, number = os.path.join(folder, "%s (%d).%s" % (name, number, extension)), number + 1
    return path


def save_pdf(pages, path):
    save = Gimp.get_pdb().lookup_procedure("file-pdf-export-multi")
    if not save:
        raise ValueError(_("could not export"))
    config = save.create_config()
    config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
    config.set_core_object_array("images", pages)
    config.set_property("uri", Gio.File.new_for_path(path).get_uri())
    if save.run(config).index(0) != Gimp.PDBStatusType.SUCCESS:
        raise ValueError(_("could not export"))


ARTBOARD_TOOLS = {
    "artboard":         ("Artboards", "New artboard...", new_artboard, "Another canvas in the same image, next to the others"),
    "artboard-size":    ("Artboards", "Artboard size...", resize_artboard, "Changes the size of the selected artboard. Its contents stay the same"),
    "artboard-arrange": ("Artboards", "Arrange artboards...", arrange_artboards, "Puts the artboards in rows, also after duplicating them"),
    "artboard-export":  ("Artboards", "Export artboards...", export_artboards, "Saves each artboard as a file, or all of them as a PDF"),
}
ARTBOARD_ARGUMENTS = {
    "artboard": [("text", "name", "Name"), ("choice", "size", "Size", {key: value[0] for key, value in SIZES.items()}, "square"),
                 ("scale", "width", "Width (px)", 1, 10000, 1080), ("scale", "height", "Height (px)", 1, 10000, 1080),
                 ("color", "color", "Paper color", "white"), ("switch", "keep", "Turn what is already here into the first artboard", True)],
    "artboard-size": [("scale", "width", "Width (px)", 1, 10000, 1080), ("scale", "height", "Height (px)", 1, 10000, 1080),
                      ("switch", "arrange", "Move the other artboards to make room", True)],
    "artboard-arrange": [("scale", "columns", "Artboards in each row (0: all)", 0, 20, 0), ("scale", "gap", "Space between them (px)", 0, 1000, 80),
                         ("switch", "collect", "Put loose layers into the artboard they are on", True)],
    "artboard-export": [("folder", "folder", "Folder"), ("choice", "format", "Format", {"png": "PNG", "jpg": "JPG", "webp": "WebP", "pdf": "PDF"}, "png")],
}
