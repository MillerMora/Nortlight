# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with: python3 -m unittest discover tests  (GIMP is not needed)."""
import ast
import importlib.util
import json
import math
import os
import re
import struct
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
PLUGIN = os.path.join(ROOT, "nortlight")
sys.path.insert(0, PLUGIN)
from nortlight_core import edges, focus, geometry, looks, lut, markup, matching, regions, sky, straight, stretching  # noqa: E402
from nortlight_core import frames, networks, psd, psdcolor, puppet, subject  # noqa: E402
from nortlight_core import i18n  # noqa: E402


class Looks(unittest.TestCase):
    def test_built_in_looks_are_valid(self):
        for name, recipe in looks.LOOKS.items():
            self.assertIn(recipe["category"], looks.CATEGORIES, name)
            for key, value in recipe.items():
                if key != "category":
                    self.assertIn(key, looks.PARAMS, name)
                    self.assertEqual(looks.normalize(recipe)[key], value, name)

    def test_defaults_change_nothing(self):
        self.assertTrue(all(looks.is_identity(fn) for fn in looks.tone_curves(looks.DEFAULTS)))

    def test_curves_stay_in_range(self):
        for _ in range(200):
            for fn in looks.tone_curves(looks.normalize(looks.random_look())):
                for i in range(33):
                    self.assertTrue(0.0 <= fn(i / 32) <= 1.0)

    def test_normalize_survives_bad_data(self):
        p = looks.normalize({"contrast": 9999, "grain": "abc", "glow": None, "unknown": 1})
        self.assertEqual((p["contrast"], p["grain"], p["glow"]), (100, 0, 0))
        self.assertEqual(set(p), set(looks.PARAMS))

    def test_save_load_and_legacy_names(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "looks.json")
            self.assertEqual(looks.load_user_looks(path), {})
            recipe = looks.normalize({"contrast": 12})
            looks.save_user_looks(path, {"Ñandú": recipe})
            self.assertEqual(looks.load_user_looks(path), {"Ñandú": recipe})
            with open(path, "w") as f:
                json.dump({"Viejo": {"contraste": 40, "vineta": 7}}, f)
            old = looks.load_user_looks(path)["Viejo"]
            self.assertEqual((old["contrast"], old["vignette"]), (40, 7))


class Mixer(unittest.TestCase):
    def test_color_of(self):
        for name, (_hue, sample) in looks.COLORS.items():
            self.assertEqual(looks.color_of([int(sample[i:i + 2], 16) / 255 for i in (1, 3, 5)]), name)
        self.assertEqual(looks.color_of((0.35, 0.43, 0.16)), "yellow")        # leaves look green, and are yellow
        self.assertEqual(looks.color_of((0.9, 0.2, 0.25)), "red")             # the wheel ends where it begins
        self.assertIsNone(looks.color_of((0.5, 0.52, 0.51)))

    def test_old_looks_have_no_mixer(self):
        self.assertEqual({looks.normalize({"contrast": 20})[c + "_lum"] for c in looks.COLORS}, {0})


def source_texts():
    """Every text the plug-in passes to _(), read from the source code."""
    texts = set(looks.CATEGORIES) | {p[0] for p in looks.PARAMS.values()} | set(looks.LOOKS)
    texts |= {name.capitalize() for name in looks.COLORS} | set(looks.ZONES.values())
    for folder, _dirs, files in os.walk(PLUGIN):
        for name in files:
            if not name.endswith(".py"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_"
                        and isinstance(node.args[0], ast.Constant)):
                    texts.add(node.args[0].value)
                # These tables are translated when they are used.
                table = getattr(node.targets[0], "id", "") if isinstance(node, ast.Assign) else ""
                if table.endswith("TOOLS") or table in ("FORMATS", "TINTS", "ADJUSTMENTS"):
                    for entry in node.value.values:
                        texts.update(e.value for e in entry.elts
                                     if isinstance(e, ast.Constant) and isinstance(e.value, str)
                                     and not e.value.startswith("#"))
                if table in ("STYLES", "SHAPE_NAMES", "OPERATIONS", "CHANNELS", "BLENDS", "SAVE_APPLY_DELETE", "NETWORK_USES") and isinstance(node.value, ast.Dict):
                    texts.update(e.value for e in node.value.values)
                if table in ("HINTS", "NEW_NAMES"):
                    texts.update(v.value for d in ast.walk(node.value) if isinstance(d, ast.Dict)
                                 for v in d.values if isinstance(v, ast.Constant))
                if table == "SIZES":
                    texts.update(e.elts[0].value for e in node.value.values)
                if table in ("NOTHING_SAVED", "HELP", "MIXER_HELP", "WITHOUT", "NOTHING") and node.value.value:
                    texts.add(node.value.value)
                if table == "GLYPHS":
                    texts.update(entry.elts[0].value for entry in node.value.elts)
                if table == "WARPS":
                    texts.update(e.value.capitalize() for e in node.value.elts)
                # Labels of the dialogs: ("scale", "amount", "Amount", ...)
                if isinstance(node, ast.Tuple) and len(node.elts) > 2 and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts[:3]):
                    if node.elts[0].value in ("scale", "choice", "color", "file", "gradient", "pattern", "switch", "folder",
                                              "text", "pick", "memo"):
                        texts.add(node.elts[2].value)
                        for options in (e for e in node.elts[3:] if isinstance(e, ast.Dict)):
                            texts.update(e.value for e in options.values if isinstance(e, ast.Constant))
    return texts | {"Reds", "Yellows", "Greens", "Cyans", "Blues", "Magentas", "Whites", "Neutrals", "Blacks",
                    "Auto tone", "Auto contrast", "Auto color", "Red", "Green", "Blue"}


class Adjustments(unittest.TestCase):
    ZERO = dict.fromkeys(("contrast", "highlights", "shadows", "whites", "blacks"), 0)

    def test_light_at_zero_changes_nothing(self):
        self.assertTrue(looks.is_identity(looks.light_curve(self.ZERO)))

    def test_light_moves_the_right_tones(self):
        lifted = looks.light_curve(dict(self.ZERO, shadows=100))
        self.assertGreater(lifted(0.25) - 0.25, 3 * abs(lifted(0.85) - 0.85))
        self.assertGreater(looks.light_curve(dict(self.ZERO, whites=50))(0.9), 0.9)
        self.assertLess(looks.light_curve(dict(self.ZERO, blacks=-50))(0.1), 0.1)

    def test_photo_filter_keeps_brightness(self):
        r, g, b = looks.filter_gains((0.9, 0.5, 0.0), 0.4)
        self.assertAlmostEqual(0.2126 * r + 0.7152 * g + 0.0722 * b, 1.0)
        self.assertEqual(looks.filter_gains((0.9, 0.5, 0.0), 0.0), [1.0, 1.0, 1.0])

    def test_match_color(self):
        fn = looks.match_curve((0.5, 0.2), (0.6, 0.1))
        self.assertAlmostEqual(fn(0.5), 0.6)
        self.assertAlmostEqual(fn(0.7), 0.7)
        self.assertTrue(looks.is_identity(looks.match_curve((0.5, 0.2), (0.6, 0.1), 0.0)))


class BlendIf(unittest.TestCase):
    def test_everything_shows_by_default(self):
        fn = looks.blend_if_curve(0, 0.15, 1, 0.15)
        self.assertTrue(all(fn(i / 16) == 1.0 for i in range(17)))

    def test_hides_with_soft_edges(self):
        fn = looks.blend_if_curve(0.2, 0.2, 0.9, 0.2)
        self.assertEqual((fn(0.1), fn(0.5), fn(0.95)), (0.0, 1.0, 0.0))
        self.assertAlmostEqual(fn(0.3), 0.5)
        self.assertAlmostEqual(fn(0.8), 0.5)

    def test_zero_softness_is_a_hard_edge(self):
        fn = looks.blend_if_curve(0.5, 0, 1, 0)
        self.assertEqual((fn(0.49), fn(0.5), fn(1)), (0.0, 1.0, 1.0))


class Lut(unittest.TestCase):
    CUBE = "TITLE \"swap # red and blue\"\n# comment\nLUT_3D_SIZE 2\n" + "\n".join(
        "%d %d %d" % (b, g, r) for b in (0, 1) for g in (0, 1) for r in (0, 1))

    def test_reads_and_interpolates(self):
        cube = lut.parse_cube(self.CUBE)
        for got, wanted in zip(cube((0.2, 0.5, 0.9)), (0.9, 0.5, 0.2)):
            self.assertAlmostEqual(got, wanted)

    def test_one_dimension_and_domain(self):
        cube = lut.parse_cube("LUT_1D_SIZE 2\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 2 2 2\n0 0 0\n1 1 1\n")
        self.assertAlmostEqual(cube((1.0, 0.5, 0.0))[0], 0.5)

    def test_rejects_broken_files(self):
        for text in ("", "hello", "LUT_3D_SIZE 2\n0 0 0\n", "LUT_3D_SIZE 500\n", self.CUBE + "\n1 1 1"):
            with self.assertRaises(ValueError):
                lut.parse_cube(text)

    def test_profile_is_well_formed(self):
        data = lut.make_profile(lut.parse_cube(self.CUBE), 9)
        self.assertEqual(int.from_bytes(data[:4], "big"), len(data))
        self.assertEqual((data[36:40], data[16:20], data[20:24]), (b"acsp", b"RGB ", b"Lab "))
        self.assertAlmostEqual(lut.srgb_to_lab((1, 1, 1))[0], 100, places=2)


class Geometry(unittest.TestCase):
    SQUARE = geometry.polyline([(0, 0), (100, 0), (100, 40), (0, 40)])

    def test_subdividing_keeps_the_outline(self):
        cut = geometry.subdivide(self.SQUARE, 4)
        self.assertEqual(len(cut[0]), 16)
        self.assertEqual(geometry.bounds([cut]), (0, 0, 100, 40))
        self.assertIn((25, 0), [tuple(round(v, 6) for v in a[1]) for a in cut[0]])

    def test_bending_adds_only_the_anchors_it_needs(self):
        same, = geometry.bend([self.SQUARE], lambda x, y: (x, y))
        self.assertEqual((len(same[0]), same[1]), (4, True))
        self.assertEqual(geometry.bounds([same]), (0, 0, 100, 40))
        for style in geometry.WARPS:
            fn = geometry.warp_function(style, 0.6, 100, 40)

            def move(x, y):
                return fn(x - 50, y - 20)
            bent, = geometry.bend([self.SQUARE], move)
            exact, = geometry.transform([geometry.subdivide(self.SQUARE, 24)], move)
            self.assertLessEqual(len(bent[0]), 32, style)
            for got, wanted in zip(geometry.bounds([geometry.subdivide(bent, 12)]), geometry.bounds([exact])):
                self.assertAlmostEqual(got, wanted, delta=0.4, msg=style)

    def test_rounded_corners(self):
        self.assertEqual(geometry.round_corners(self.SQUARE, 0.0)[0][0][1], (0, 0))
        round_one = geometry.round_corners(self.SQUARE, 1.0)
        self.assertEqual((len(round_one[0]), round_one[1]), (8, True))
        self.assertEqual(geometry.bounds([round_one]), (0, 0, 100, 40))
        # The corner is an arc of radius 20 around the point 20, 20.
        for x, y in (a[1] for a in geometry.subdivide(round_one, 8)[0]):
            if x < 20 and y < 20:
                self.assertAlmostEqual((x - 20) ** 2 + (y - 20) ** 2, 400, delta=1.5)
        circle = [geometry.ellipse(0, 0, 5, 5)]
        self.assertEqual([geometry.round_corners(s, 1.0) for s in circle], circle)

    def test_finds_out_how_a_shape_was_changed(self):
        points = [a[1] for a in geometry.regular(5, 0.4)[0]]
        moved = [(2 * x - y + 7, x + 3 * y - 4) for x, y in points]
        for got, wanted in zip(geometry.affine_between(points, moved), (2, -1, 1, 3, 7, -4)):
            self.assertAlmostEqual(got, wanted)
        self.assertRaises(ValueError, geometry.affine_between, points, moved[:3])

    def test_bending_keeps_open_lines_and_dots(self):
        line, dot = geometry.polyline([(0, 0), (50, 0), (100, 0)], False), geometry.polyline([(3, 4)])
        bent = geometry.bend([line, dot], lambda x, y: (x + 1, y))
        self.assertEqual([(len(a), closed) for a, closed in bent], [(3, False), (1, True)])
        self.assertEqual(geometry.bounds(bent[:1]), (1, 0, 101, 0))

    def test_flat_round_trip(self):
        self.assertEqual(geometry.from_flat(geometry.to_flat(self.SQUARE), True), self.SQUARE)

    def test_no_bend_changes_nothing(self):
        for style in geometry.WARPS:
            fn = geometry.warp_function(style, 0.0, 200, 50)
            for point in ((-100, -25), (0, 0), (60, 20)):
                for got, wanted in zip(fn(*point), point):
                    self.assertAlmostEqual(got, wanted, msg=style)

    def test_shapes_fit_their_box(self):
        for name, build in geometry.SHAPES.items():
            for v in geometry.bounds(build(5)):
                self.assertTrue(-0.001 <= v <= 1.001, name)


class Matching(unittest.TestCase):
    def test_homography(self):
        source, target = [(10, 12), (90, 5), (95, 88), (3, 80)], [(0, 0), (100, 0), (100, 50), (0, 50)]
        m = matching.homography(source, target)
        for point, wanted in zip(source, target):
            for a, b in zip(matching.project(m, *point), wanted):
                self.assertAlmostEqual(a, b, places=6)

    def test_convex(self):
        self.assertTrue(matching.convex([(0, 0), (9, 0), (9, 9), (0, 9)]))
        self.assertFalse(matching.convex([(0, 0), (9, 9), (9, 0), (0, 9)]))

    def test_percentiles(self):
        self.assertEqual(matching.percentiles([10] * 5 + [100] * 990 + [250] * 5, 0.01, 0.01), [100, 100])
        self.assertEqual(matching.percentiles([10] * 5 + [100] * 990 + [250] * 5, 0, 0), [10, 250])

    def test_similarity_ignores_bad_pairs(self):
        fit = (0.99, 0.05, 12.0, -7.0)
        points = [(x, y) for x in range(0, 100, 20) for y in range(0, 100, 20)]
        pairs = [(p, matching.apply_similarity(fit, *p)) for p in points] + [((50, 50), (900, 3)), ((10, 90), (-400, 70))]
        for got, wanted in zip(matching.fit_similarity(pairs), fit):
            self.assertAlmostEqual(got, wanted, places=6)

    def test_a_source_that_is_also_going_to_be_covered(self):
        """Two marks on stripes: neither can be copied over the other, and the stripes go on."""
        width, height = 40, 24
        pixels = [(200, 200, 200) if x % 6 < 3 else (90, 90, 90) for _y in range(height) for x in range(width)]
        marks = [{y * width + x for y in range(9, 13) for x in range(left, left + 4)} for left in (10, 16)]
        for i in marks[0] | marks[1]:
            pixels[i] = (150, 20, 20)
        dx, dy = matching.best_source(pixels, width, height, marks[0], avoid=marks[1], wide=2)
        self.assertEqual(dx % 6, 0)
        moved = {i + dy * width + dx for i in marks[0]}
        self.assertFalse(moved & (marks[0] | marks[1]))
        some = matching.best_source(pixels, width, height, marks[0], avoid=marks[1], wide=2, some=4)
        self.assertEqual((len(some), sorted(some)), (4, some))
        self.assertIn((dx, dy), [shift for score, shift in some if score == some[0][0]])

    def test_colors_go_on_through_a_hole(self):
        """A slope goes on as it was."""
        width, height = 30, 20
        slope = [2.0 * (i % width) + i // width for i in range(width * height)]
        hole = [5 <= i % width < 25 and 4 <= i // width < 20 for i in range(width * height)]
        filled = matching.smooth_fill([0.0 if h else v for v, h in zip(slope, hole)], hole, width, height)
        self.assertLess(max(abs(a - b) for i, (a, b) in enumerate(zip(filled, slope)) if i // width < 12), 3.0)

    def test_patch_comes_from_the_same_pattern(self):
        width = height = 24                  # stripes 6 px wide: the best shift keeps them in place
        pixels = [(255, 255, 255) if x // 3 % 2 else (0, 0, 0) for _y in range(height) for x in range(width)]
        hole = {y * width + x for y in range(9, 13) for x in range(9, 13)}
        for i in hole:
            pixels[i] = (200, 0, 0)
        dx, dy = matching.best_source(pixels, width, height, hole)
        self.assertEqual(dx % 6, 0)
        self.assertTrue(abs(dx) >= 4 or abs(dy) >= 4)


class Markup(unittest.TestCase):
    TEXT = '<markup><span foreground="#ff0000" size="1024">Hola <b>a &amp; b</b></span></markup>'

    def test_source_has_nothing_strange_inside(self):
        """The sea around two places is the same, but there is a boat in the nearest one."""
        width, height = 60, 30
        pixels = [(200, 40, 30) if 20 <= x < 25 and 13 <= y < 17 else (40, 80, 120 + (x * 7 + y * 5) % 4) for y in range(height) for x in range(width)]
        hole = {y * width + x for y in range(11, 19) for x in range(32, 41)}
        dx, dy = matching.best_source(pixels, width, height, hole)
        self.assertFalse(any(pixels[i + dy * width + dx][0] == 200 for i in hole), (dx, dy))

    def test_words_and_format(self):
        self.assertEqual(markup.plain(self.TEXT), "Hola a & b")
        self.assertEqual(markup.main_values(self.TEXT), {"color": "#ff0000", "size": "1024", "font": None})
        self.assertIn('size="2048"', markup.scale(self.TEXT, 2))
        self.assertEqual(markup.map_text("<b>span</b>", str.upper), "<b>SPAN</b>")

    def test_strip_leaves_valid_markup(self):
        self.assertEqual(markup.strip(self.TEXT, markup.COLOR + markup.SIZE), "<markup>Hola <b>a &amp; b</b></markup>")
        self.assertIn("size", markup.strip(self.TEXT, markup.COLOR))

    def test_append_keeps_the_format(self):
        self.assertTrue(markup.append(self.TEXT, "<").endswith("b&lt;</b></span></markup>"))


class Focus(unittest.TestCase):
    def test_noise_is_not_focus(self):
        import random
        random.seed(1)
        w, h = 90, 60
        inside = [20 <= i % w < 60 and 15 <= i // w < 45 for i in range(w * h)]
        # Fine detail: noise everywhere, texture inside. Coarse detail: also strong in the blurred background.
        fine = [0.2 + random.uniform(-0.1, 0.1) + (0.3 if x else 0) for x in inside]
        coarse = [0.1 + random.uniform(-0.05, 0.05) + (0.3 if x else 0.25 if i % w > 70 else 0) for i, x in enumerate(inside)]
        found = focus.focus_map(fine, coarse, w, h)
        both = sum(a and b for a, b in zip(found, inside))
        self.assertGreater(both / sum(a or b for a, b in zip(found, inside)), 0.8)

    def test_outline_follows_the_color(self):
        w, h = 64, 48                        # a red square on blue, and a mask that reaches 3 cells past it
        square = [20 <= i % w < 44 and 14 <= i // w < 36 for i in range(w * h)]
        rough = [17 <= i % w < 47 and 11 <= i // w < 39 for i in range(w * h)]
        colors = [[0.8 if s else 0.1 for s in square], [0.1] * (w * h), [0.1 if s else 0.8 for s in square]]
        pixels = bytes(round(255 * channel[i]) for i in range(w * h) for channel in colors)
        alpha = focus.Matte(colors, rough, w, h).alpha(pixels, w, h)
        self.assertEqual([a > 127 for a in alpha], square)

    def test_holes_and_specks(self):
        w, h = 40, 40
        cells = [10 <= i % w < 30 and 10 <= i // w < 30 for i in range(w * h)]
        broken = list(cells)
        broken[20 * w + 20], broken[2 * w + 2] = False, True
        self.assertEqual(focus.clean(broken, w, h, 5), cells)


class Edges(unittest.TestCase):
    W, H = 120, 90

    def test_finds_the_border_of_a_rough_selection(self):
        """A dark disc with thin hairs on a light ground, selected as a circle that is a bit too large."""
        true = []
        for i in range(self.W * self.H):
            x, y = i % self.W - 60, i // self.W - 45
            hair = y % 6 == 0 and 20 <= abs(x) < 27 and abs(y) < 14
            true.append(x * x + y * y < 400 or hair)
        colors = [[a if t else b for t in true] for a, b in ((0.15, 0.85), (0.1, 0.8), (0.1, 0.7))]
        rough = [float((i % self.W - 60) ** 2 + (i // self.W - 45) ** 2 < 24 ** 2) for i in range(self.W * self.H)]
        pixels = bytes(round(255 * c[i]) for i in range(self.W * self.H) for c in colors)
        alpha = edges.Edge(colors, rough, self.W, self.H, 8).alpha(pixels, self.W, self.H)
        wrong = [abs(a / 255 - t) for a, t in zip(alpha, true)]
        before = sum(abs(r - t) for r, t in zip(rough, true))
        self.assertLess(sum(wrong), 0.2 * before)
        self.assertEqual((alpha[45 * self.W + 60], alpha[0]), (255, 0))
        # A part of the photo, to see it from closer, gives the same as cutting it out of the whole one.
        for found in (edges.Edge(colors, rough, self.W, self.H, 8), focus.Matte(colors, rough, self.W, self.H)):
            whole, cut = found.alpha(pixels, self.W, self.H), [y * self.W + x for y in range(30, 60) for x in range(60, 100)]
            part = found.alpha(b"".join(pixels[3 * i:3 * i + 3] for i in cut), 40, 30, (60 / self.W, 30 / self.H, 100 / self.W, 60 / self.H))
            self.assertEqual(part, bytes(whole[i] for i in cut))
        self.assertEqual(focus.resample(list(range(100)), 10, 10, 5, 5, (0.5, 0.5, 1, 1)), [y * 10 + x for y in range(5, 10) for x in range(5, 10)])

    def test_guide_follows_a_mask_that_depends_on_color(self):
        colors = [[(i * k % 97) / 97 for i in range(400)] for k in (3, 7, 11)]
        wanted = [0.2 + 0.5 * r + 0.1 * g + 0.1 * b for r, g, b in zip(*colors)]
        planes = edges.Guide(colors, 20, 20, 3, 1e-9).follow(wanted)
        for w, x, y, z, one, r, g, b in zip(wanted, *planes, *colors):
            self.assertAlmostEqual(w, x * r + y * g + z * b + one, places=4)

    def test_nothing_and_everything(self):
        flat, pixels = [[0.5] * 400] * 3, bytes([128]) * 1200
        for value in (0.0, 1.0):
            self.assertEqual(set(edges.Edge(flat, [value] * 400, 20, 20, 2).alpha(pixels, 20, 20)), {round(255 * value)})


class RegionsTest(unittest.TestCase):
    W, H = 90, 60

    def scene(self):
        """A red circle in the middle of green ground, and another in a corner."""
        colors, circle = [[], [], []], []
        for i in range(self.W * self.H):
            x, y = i % self.W, i // self.W
            inside = (x - 45) ** 2 + (y - 30) ** 2 < 225
            corner = x > 74 and y > 44
            pixel = (0.8, 0.1, 0.1) if inside else (0.1, 0.2, 0.8) if corner else (0.2, 0.5 + 0.1 * ((x + y) % 2), 0.2)
            for channel, value in zip(colors, pixel):
                channel.append(value)
            circle.append(inside)
        return regions.Regions(colors, self.W, self.H), circle

    def overlap(self, found, wanted):
        return sum(a and b for a, b in zip(found, wanted)) / sum(a or b for a, b in zip(found, wanted))

    def test_finds_the_subject(self):
        photo, circle = self.scene()
        self.assertGreater(self.overlap(photo.cells(photo.select()), circle), 0.95)

    def test_quick_selection_takes_what_was_painted(self):
        photo, circle = self.scene()
        self.assertFalse(any(photo.quick(set(), set())))
        for place, wanted in (([0.5, 0.5], circle), ([0.92, 0.9], [i % self.W > 74 and i // self.W > 44 for i in range(self.W * self.H)])):
            keep, leave = photo.marked([{"keep": True, "size": 0.02, "points": [place]}])
            self.assertGreater(self.overlap(photo.cells(photo.quick(keep, leave)), wanted), 0.95)

    def test_strokes_win(self):
        photo, circle = self.scene()
        strokes = [{"keep": True, "size": 0.02, "points": [[0.9, 0.85], [0.95, 0.95]]}, {"keep": False, "size": 0.02, "points": [[0.5, 0.5]]}]
        found = photo.cells(photo.select(*photo.marked(strokes)))
        self.assertTrue(found[55 * self.W + 85])
        self.assertLess(self.overlap(found, circle), 0.1)


class SkyTest(unittest.TestCase):
    W, H = 120, 90

    def picture(self, top):
        """A sky that gets lighter downwards, with a cloud, a pole, and a person on the ground."""
        data = []
        for y in range(self.H):
            for x in range(self.W):
                t = y / self.H
                pixel = [c + (d - c) * t for c, d in zip(top, (0.5, 0.7, 0.9))]
                if 10 <= x < 30 and 20 <= y < 28:
                    pixel = [c + (1 - c) * 0.6 for c in pixel]
                if y >= 70:
                    pixel = [0.5, 0.45, 0.2]
                if 100 <= x < 103 and y > 10:
                    pixel = [0.9, 0.9, 0.9]
                if 45 <= x < 75 and y > 25:
                    pixel = [0.6, 0.1, 0.1]
                data.append(pixel)
        return data

    def test_blue_sky(self):
        data = self.picture((0.05, 0.3, 0.7))
        found = sky.Sky([list(c) for c in zip(*data)], self.W, self.H)
        self.assertTrue(found.found)
        pixels = bytes(round(v * 255) for p in data for v in p)
        alpha = found.remove(b"\xff" * len(data), pixels, self.W, self.H)
        alpha = found.remove_loose(alpha, self.W, self.H)

        def at(x, y):
            return alpha[y * self.W + x]
        self.assertEqual([at(5, 5), at(20, 24), at(90, 60), at(101, 30)], [0, 0, 0, 0])       # sky, cloud, low sky, pole
        self.assertEqual([at(60, 40), at(60, 80), at(20, 85)], [255, 255, 255])              # person and ground

    def test_a_gray_wall_is_not_a_sky(self):
        data = self.picture((0.7, 0.7, 0.7))
        self.assertFalse(sky.Sky([[0.6] * len(data)] * 3, self.W, self.H).found)


class Bands(unittest.TestCase):
    def test_smooth_band(self):
        fn = looks.smooth_band(0.2, 0.4, 0.6, 0.8)
        self.assertEqual((fn(0.1), fn(0.5), fn(0.9)), (0, 1, 0))
        self.assertAlmostEqual(fn(0.3), 0.5)


class Libraries(unittest.TestCase):
    def test_every_library_has_a_fixed_version(self):
        """An unpinned import breaks the plug-in where GTK 4 is also installed."""
        used = set()
        for folder, _dirs, files in os.walk(PLUGIN):
            for name in (n for n in files if n.endswith(".py")):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module == "gi.repository":
                        used.update(alias.name for alias in node.names)
                    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "LIBRARIES":
                        pinned = ast.literal_eval(node.value)
        self.assertEqual(used - set(pinned), set())


class Puppet(unittest.TestCase):
    PINS = [((10, 10), (10, 10)), ((90, 10), (90, 10)), ((50, 90), (70, 80))]

    def test_pins_arrive_where_they_were_dragged(self):
        for mode in puppet.MODES:
            fn = puppet.follow_pins(self.PINS, mode)
            for start, now in self.PINS:
                for x, y, z in zip(fn(start[0] + 0.001, start[1]), fn(*start), now):
                    self.assertAlmostEqual(x, z, delta=0.1)
                    self.assertAlmostEqual(y, z, delta=0.1)

    def test_still_pins_change_nothing(self):
        for mode in puppet.MODES:
            for x, y in ((0, 0), (33, 71), (120, -5)):
                u, v = puppet.follow_pins([(a, a) for a, _b in self.PINS], mode)(x, y)
                self.assertAlmostEqual(u, x)
                self.assertAlmostEqual(v, y)

    def test_one_pin_moves_and_two_turn(self):
        self.assertEqual(puppet.follow_pins([((0, 0), (5, 7))])(10, 10), (15, 17))
        x, y = puppet.follow_pins([((0, 0), (0, 0)), ((10, 0), (0, 10))])(5, 0)
        self.assertAlmostEqual(x, 0)
        self.assertAlmostEqual(y, 5)

    def test_pins_in_one_place_or_line(self):
        for pins in ([((5, 5), (5, 5)), ((5, 5), (9, 9))], [((0, 0), (0, 0)), ((5, 5), (6, 5)), ((9, 9), (9, 9))]):
            for mode in puppet.MODES:
                self.assertTrue(all(abs(v) < 1000 for v in puppet.follow_pins(pins, mode)(20, 3)))


class Features(unittest.TestCase):
    def test_round_trip(self):
        for text in ("plain", "<markup>a <b>b</b></markup>"):
            done = markup.set_features(text, ["smcp=1", "liga=0"])
            self.assertEqual(markup.get_features(done), {"smcp": 1, "liga": 0})
            self.assertEqual(markup.plain(done), markup.plain(text))
            self.assertEqual(done, markup.set_features(done, ["smcp=1", "liga=0"]))
            self.assertEqual(markup.get_features(markup.set_features(done, [])), {})


class Frames(unittest.TestCase):
    A = {"a": [True, 100.0, 0, 0], "b": [False, 80.0, 5, 5], "g": [True, 100.0, None, None]}
    B = {"a": [True, 0.0, 100, 50], "b": [True, 80.0, 5, 5], "g": [True, 50.0, None, None]}

    def film(self):
        return [{"ms": 100, "state": self.A}, {"ms": 200, "state": self.B}]

    def test_the_way_from_one_frame_to_another(self):
        self.assertEqual(frames.between(self.A, self.B, 0.5),
                         {"a": [True, 50.0, 50, 25], "b": [True, 40.0, 5, 5], "g": [True, 75.0, None, None]})
        self.assertEqual(frames.between(self.A, self.B, 1)["a"], self.B["a"])
        hidden = {"b": [False, 80.0, 5, 5]}
        self.assertEqual(frames.between(hidden, hidden, 0.5), hidden)

    def test_layers_that_are_in_one_of_them_appear_little_by_little(self):
        self.assertEqual(frames.between({}, {"n": [True, 100.0, 7, 8]}, 0.25), {"n": [True, 25.0, 7, 8]})

    def test_tween_goes_between_and_closes_the_circle(self):
        film = frames.tween(self.film(), 0, 3, False)
        self.assertEqual([f["ms"] for f in film], [100, 100, 100, 100, 200])
        self.assertEqual([f["state"]["a"][2] for f in film], [0, 25, 50, 75, 100])
        self.assertEqual([f["state"]["a"][2] for f in frames.tween(self.film(), 1, 1, True)], [0, 100, 50])

    def test_equal_frames_are_joined(self):
        self.assertEqual([f["ms"] for f in frames.joined(self.film() + self.film()[1:])], [100, 400])

    def test_move(self):
        self.assertEqual(frames.moved(list("abcd"), [1, 2], 1), (list("adbc"), [2, 3]))
        self.assertEqual(frames.moved(list("abcd"), [1, 2], -1), (list("bcad"), [0, 1]))
        self.assertEqual(frames.moved(list("ab"), [0], -1), (list("ab"), [0]))

    def test_drag(self):
        self.assertEqual(frames.dropped(list("abcd"), [0], 4), (list("bcda"), [3]))
        self.assertEqual(frames.dropped(list("abcd"), [3], 0), (list("dabc"), [0]))
        self.assertEqual(frames.dropped(list("abcde"), [0, 3], 2), (list("badce"), [1, 2]))
        self.assertEqual(frames.dropped(list("abc"), [1], 1), (list("abc"), [1]))

    def test_other_frames_keep_the_old_version(self):
        film = self.film()
        self.assertTrue(frames.seen(film, "b"))
        self.assertFalse(frames.seen(film[:1], "b"))
        new = frames.use_copy(film, {"a": "a2"})
        self.assertEqual([f["state"]["a2"] for f in new], [f["state"]["a"] for f in film])
        self.assertFalse(frames.seen(new, "a"))
        self.assertEqual(film, self.film())

    def test_one_frame_per_layer(self):
        film = frames.one_per_layer(self.B, ["a", "b"], 80, {"b"})
        self.assertEqual([[k for k, v in f["state"].items() if v[0]] for f in film], [["a", "b", "g"]])
        self.assertEqual(len(frames.one_per_layer(self.B, ["a", "b"], 80)), 2)

    def test_damaged_data(self):
        for data in (None, [], {}, {"frames": [1, {"ms": "x"}, {"ms": 5, "state": {"a": [1]}}]}):
            self.assertTrue(all(f["ms"] >= frames.SHORTEST and not f["state"] for f in frames.usable(data)))
        film = self.film()
        self.assertEqual(frames.usable({"frames": film}), film)


class Photoshop(unittest.TestCase):
    ENGINE = (b"<< /EngineDict << /Editor << /Text (\xfe\xff\x00H\x00\\(\x00\\)\x00\r) >> /StyleRun << /RunArray [ << /StyleSheet << /StyleSheetData "
              b"<< /Font 1 /FontSize 10.0 /FillColor << /Type 1 /Values [ 1.0 1.0 .5 0.0 ] >> /Tracking 50 >> >> >> ] /RunLengthArray [ 4 ] >> "
              b"/ParagraphRun << /RunArray [ << /ParagraphSheet << /Properties << /Justification 2 >> >> >> ] >> >> "
              b"/ResourceDict << /FontSet [ << /Name (\xfe\xff\x00A) >> << /Name (\xfe\xff\x00B) >> ] >> >>")

    def block(self):
        matrix = struct.pack(">H6d", 1, 2.0, 0.0, 0.0, 2.0, 0.0, 0.0)
        return matrix + b"....EngineDatatdta" + struct.pack(">I", len(self.ENGINE)) + self.ENGINE + b"warpStyle warpNone"

    def test_text(self):
        text = psd.read_type(self.block())
        self.assertEqual((text["text"], text["align"], text["warped"], text["angle"], text["box"]), ("H()\n", "center", False, 0.0, None))
        length, style = text["runs"][0]
        self.assertEqual((length, style["font"], style["size"], style["color"], style["tracking"]), (4, "B", 20.0, "#ff8000", 1.0))

    def file(self, version=1):
        long = ">Q" if version == 2 else ">I"
        extra = struct.pack(">II", 0, 0) + b"\x02Hi\0" + b"8BIMTySh" + struct.pack(">I", len(self.block())) + self.block()
        record = struct.pack(">4iH", 1, 2, 3, 4, 0) + b"8BIMnorm" + bytes(4) + struct.pack(">I", len(extra)) + extra
        layers = struct.pack(">h", 1) + record
        section = struct.pack(long, len(layers)) + layers
        return b"8BPS" + struct.pack(">H", version) + bytes(20) + struct.pack(">II", 0, 0) + struct.pack(long, len(section)) + section

    def read(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.psd")
            with open(path, "wb") as f:
                f.write(data)
            return psd.read_texts(path)

    def test_files(self):
        for version in (1, 2):
            texts = self.read(self.file(version))
            self.assertEqual([(t["name"], t["bounds"], t["text"]) for t in texts], [("Hi", (2, 1, 4, 3), "H()\n")])

    def test_broken_files_say_so(self):
        for data in (b"", b"GIF89a", self.file()[:60], self.file()[:200]):
            with self.assertRaises(psd.BadFile):
                self.read(data)


class PhotoshopColors(unittest.TestCase):
    """The numbers come from pictures that Photoshop saved, or from the definition of each adjustment."""

    def test_reads_blocks(self):
        self.assertEqual(psdcolor.read_adjustment({"nvrt": b""}), ("invert", {}))
        self.assertEqual(psdcolor.read_adjustment({"post": struct.pack(">HH", 4, 0)}), ("posterize", {"levels": 4}))
        self.assertEqual(psdcolor.read_adjustment({"thrs": struct.pack(">HH", 90, 0)}), ("threshold", {"level": 90}))
        self.assertIsNone(psdcolor.read_adjustment({}))

    def test_damaged_blocks_are_not_understood(self):
        for key in psd.ADJUSTMENT_KEYS - {b"nvrt"}:
            for data in (b"", b"\0", b"\xff" * 7, b"\xff" * 64):
                found = psdcolor.read_adjustment({key.decode(): data})
                self.assertTrue(found is None or len(found) == 2, key)

    def test_hue_and_saturation(self):
        def shown(options, *rgb):
            return tuple(round(255 * v) for v in psdcolor.hue_saturation(*options)([v / 255 for v in rgb]))
        self.assertEqual(shown((None, (0, 50, 0), []), 200, 100, 50), (250, 83, 0))
        self.assertEqual(shown((None, (40, 0, 0), []), 200, 100, 50), (200, 200, 50))
        self.assertEqual(shown((None, (0, -100, 0), []), 200, 100, 50), (125, 125, 125))
        self.assertEqual(shown(((40, 60, 0), (0, 0, 0), []), 255, 0, 0), (204, 153, 51))
        reds = [((315, 345, 15, 45), (120, 0, 0))]
        self.assertEqual(shown((None, (0, 0, 0), reds), 255, 0, 0), (0, 255, 0))
        self.assertEqual(shown((None, (0, 0, 0), reds), 0, 0, 255), (0, 0, 255))

    def test_curves(self):
        line = psdcolor.natural_spline([(0.0, 0.0), (0.5, 0.5), (1.0, 1.0)])
        self.assertTrue(all(abs(line(i / 10) - i / 10) < 1e-9 for i in range(11)))
        for options in ((0, 0, False), (0, 0, True)):
            curve = psdcolor.brightness_curve(*options)
            self.assertTrue(all(abs(curve(i / 10) - i / 10) < 0.003 for i in range(11)), options)

    def test_color_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.psd")
            with open(path, "wb") as f:
                f.write(b"8BPS" + struct.pack(">H6sHIIHH", 1, b"", 3, 10, 10, 8, 4))
            self.assertEqual(psd.color_mode(path), 4)


class FadedBlacks(unittest.TestCase):
    def test_matte_blacks_and_live_midtones(self):
        plain, faded = (looks.tone_curves(looks.normalize({"fade": fade}))[0] for fade in (0, 100))
        self.assertAlmostEqual(faded(0.0), 0.24, places=3)
        self.assertAlmostEqual(faded(1.0), 0.95, places=3)
        slope = (faded(0.6) - faded(0.4)) / (plain(0.6) - plain(0.4))
        self.assertGreater(slope, 0.75)      # pressing all the tones left 0.71
        for contrast in (-100, 0, 100):
            curve = looks.tone_curves(looks.normalize({"fade": 100, "contrast": contrast}))[0]
            values = [curve(i / 100.0) for i in range(101)]
            self.assertEqual(values, sorted(values))        # no tone passes another


class SelectiveColor(unittest.TestCase):
    def test_each_range_keeps_its_inks(self):
        memo = json.dumps({"greens": [0, 50, 0, 0], "reds": [10, 0, 0, 0], "blues": [0, 0, 0, 0]})
        found = psdcolor.range_inks(memo, "reds", [80.0, 0.0, 0.0, 0.0])
        self.assertEqual(found, {"reds": (80, 0, 0, 0), "greens": (0, 50, 0, 0)})          # the sliders win over the memo
        self.assertEqual(psdcolor.range_inks(json.dumps(found), "reds", [0, 0, 0, 0]), {"greens": (0, 50, 0, 0)})

    def test_actions_of_earlier_versions(self):
        """They have only one range, without the memo."""
        self.assertEqual(psdcolor.range_inks("", "blacks", [0, 0, 0, -20]), {"blacks": (0, 0, 0, -20)})
        self.assertEqual(psdcolor.range_inks("", "reds", [0, 0, 0, 0]), {})

    def test_a_damaged_memo_does_no_harm(self):
        for memo in ("{", "[1]", "3", '{"reds": 5, "greens": [1, 2], "pinks": [1, 1, 1, 1], "blues": ["a", 0, 0, 0]}'):
            self.assertEqual(psdcolor.range_inks(memo, "whites", [0, 0, 500, 0]), {"whites": (0, 0, 100, 0)})


class WholeSubject(unittest.TestCase):
    def picture(self, *rows):
        return [c == "#" for row in rows for c in row], len(rows[0]), len(rows)

    def test_depths_count_the_edge_of_the_photo(self):
        found = subject.depths(*self.picture("#####", "#####", "#####", "....."))
        self.assertEqual(found[:5], [1, 1, 1, 1, 1])
        self.assertEqual(found[5:10], [1, 2, 2, 2, 1])
        self.assertEqual(found[15:], [0] * 5)

    def test_points_are_inside_and_apart(self):
        cells = [True] * (60 * 20)
        points = subject.inner_points(list(range(1200)), subject.depths(cells, 60, 20), 60, 3)
        self.assertEqual(len(points), 3)
        self.assertTrue(all(2 < x < 57 and 2 < y < 17 for x, y in points))
        self.assertGreater(min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in points for b in points if a != b), 10)

    def test_holes(self):
        cells, width, height = self.picture("######", "#..#..", "#..#.#", "######")
        found = subject.holes(cells, width, height)
        self.assertEqual([i for i, v in enumerate(found) if v], [7, 8, 13, 14])

    def complete(self, found, first, large=None, sure=0.95, width=100, height=60):
        asked, subject.objects_at = subject.objects_at, lambda *_args: [(sure, [float(v) for v in found])]
        try:
            return subject.complete("", None, [float(v) for v in first], [1.0] * 6000 if large is None else large, width, height)
        finally:
            subject.objects_at = asked

    def area(self, *boxes):
        return [any(a <= i % 100 < c and b <= i // 100 < d for a, b, c, d in boxes) for i in range(6000)]

    def test_adds_what_was_missing_and_takes_away_what_was_left_over(self):
        body, knee, statue, stick = (20, 10, 50, 50), (10, 30, 20, 45), (50, 30, 62, 45), (30, 0, 31, 10)
        result = [v > 0.5 for v in self.complete(self.area(body, knee), self.area(body, statue, stick))]
        self.assertTrue(result[35 * 100 + 12])       # the knee
        self.assertFalse(result[37 * 100 + 57])      # the statue
        self.assertTrue(result[2 * 100 + 30])        # what is thin stays

    def test_the_hole_of_a_wheel_stays_empty(self):
        wheel = [a and not b for a, b in zip(self.area((20, 5, 70, 55)), self.area((30, 15, 60, 45)))]
        self.assertFalse(self.complete(self.area((20, 5, 70, 55)), wheel)[30 * 100 + 45] > 0.5)

    def test_without_a_sure_answer_nothing_changes(self):
        first = self.area((20, 10, 50, 50))
        self.assertEqual([v > 0.5 for v in self.complete(self.area((0, 0, 90, 60)), first)], first)
        self.assertEqual([v > 0.5 for v in self.complete(self.area((20, 10, 50, 58)), first, sure=0.5)], first)


class Networks(unittest.TestCase):
    def test_every_file_is_known(self):
        engines = [(name, networks.WHEELS + wheel, *rest) for name, wheel, *rest in networks.ENGINES.values()]
        for name, url, start, size, digest in engines + [part for files in networks.FILES.values() for part in files]:
            self.assertTrue(url.startswith("https://") and start >= 0 and 2e5 < size < 5e7 and re.fullmatch("[0-9a-f]{64}", digest), name)
            self.assertTrue(not url.startswith(networks.WHEELS) or "onnxruntime-%s-" % networks.VERSION in url, name)

    def test_networks_come_from_our_branch(self):
        """Another repository could delete them, and the tools would stop working. A commit never changes."""
        for name, url, *_rest in [part for files in networks.FILES.values() for part in files]:
            self.assertRegex(url, "^https://raw.githubusercontent.com/MillerMora/Nortlight/[0-9a-f]{40}/%s$" % re.escape(name))

    def test_readme_tells_the_real_sizes(self):
        with open(os.path.join(PLUGIN, "..", "README.md"), encoding="utf-8") as f:
            limits = next(line for line in f if "use small neural networks" in line)
        titles = {"sky": "*Select sky* and *Replace sky*", "subject": "*Blur behind the subject*", "object": "*Select object*", "depth": "*Depth blur*",
                  "noise": "*Reduce noise*", "enlarge": "*Enlarge photo*", "parts": "*Select parts of a person* and *Smooth skin*", "face": "*Liquify face*"}
        for name, files in networks.FILES.items():
            if name == "subject":            # it is downloaded together with the one that completes it
                files = files + networks.FILES["object"]
            size = sum(part[3] for part in files) / 1e6
            self.assertIn("%s (%s MB" % (titles[name], "%.1f" % size if size < 10 else round(size)), limits)

    def test_packages_have_the_same_lines_on_all_systems(self):
        build = importlib.util.spec_from_file_location("build", os.path.join(ROOT, "packaging", "build.py"))
        module = importlib.util.module_from_spec(build)
        build.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "one.py")
            with open(path, "wb") as f:
                f.write(b"#!/usr/bin/env python3\r\nx = 1\r\n")
            self.assertEqual(module.content(path), b"#!/usr/bin/env python3\nx = 1\n")
            module.build(folder)
            with tarfile.open(os.path.join(folder, "nortlight.tar.gz")) as package:
                for entry in package:
                    self.assertNotIn(b"\r\n", package.extractfile(entry).read(), entry.name)

    def test_download_waits_for_a_busy_server(self):
        answers, asked, waits = ["HTTP Error 503: busy", "curl: (22) The requested URL returned error: 502"], [], networks.WAITS

        def fetch(*_args):
            asked.append(1)
            if len(asked) <= len(answers):
                raise networks.Problem("download", answers[len(asked) - 1])
            return b"data"
        real, networks.fetch, networks.WAITS = networks.fetch, fetch, (0, 0, 0)
        try:
            self.assertEqual(networks.patient("", 0, 4, lambda n: None), b"data")
            self.assertEqual(len(asked), 3)
            answers[:], asked[:] = ["curl: (6) Could not resolve host"], []      # no internet: no waiting
            self.assertRaises(networks.Problem, networks.patient, "", 0, 4, lambda n: None)
            self.assertEqual(len(asked), 1)
            answers[:], asked[:] = ["503"] * 9, []
            self.assertRaises(networks.Problem, networks.patient, "", 0, 4, lambda n: None)
            self.assertEqual(len(asked), 4)
        finally:
            networks.fetch, networks.WAITS = real, waits

    def test_download_checks_what_arrives(self):
        fetch = networks.fetch
        try:
            networks.fetch = lambda *_args: b"something else"
            with tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(networks.Problem) as seen:
                    networks.download(folder, "noise")
                self.assertEqual((seen.exception.kind, os.listdir(folder), networks.is_ready(folder, "noise")), ("damaged", [], False))
        finally:
            networks.fetch = fetch

    def test_forget(self):
        with tempfile.TemporaryDirectory() as folder:
            files = os.path.join(folder, "files")
            networks.forget(files)
            self.assertEqual(networks.stored(files), {})
            os.mkdir(files)
            for name in ("noise", "depth"):
                for part in networks.missing(files, name):
                    with open(networks.place(files, part), "wb") as f:
                        f.write(b"12345")
            self.assertEqual(networks.stored(files), {"noise": 5, "depth": 5, "": 5})
            self.assertTrue(networks.is_ready(files, "noise"))
            networks.forget(files, "noise")
            self.assertEqual(networks.stored(files), {"depth": 5, "": 5})
            networks.forget(files, "depth")
            self.assertFalse(os.path.exists(files))


class Subjects(unittest.TestCase):
    def test_painted_area(self):
        strokes = [{"keep": True, "size": 0.1, "points": [[0.2, 0.5], [0.8, 0.5]]}, {"keep": False, "size": 0.05, "points": [[0.5, 0.5]]}]
        found = regions.painted(strokes, 60, 40)
        self.assertEqual((found[20 * 60 + 20], found[20 * 60 + 30], found[0], found[20 * 60 + 58]), (255, 0, 0, 0))
        self.assertEqual(len(found), 2400)
        ring = [{"keep": True, "size": 0.03, "points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8], [0.2, 0.2]]}]
        cells = [v > 127 for v in regions.painted(ring, 60, 40)]
        inside = regions.enclosed(cells, 60, 40)
        self.assertEqual((cells[20 * 60 + 30], inside[20 * 60 + 30], inside[0]), (False, True, False))

    def test_what_goes_only_takes_away(self):
        """The network answers with a square around the place, and with everything: a click must not add or remove the rest."""
        side = 40

        def fake(_folder, _seen, marks, width, height):
            xs, ys = [m[0] * width for m in marks if m[2] != 1] or [marks[0][0] * width], [m[1] * height for m in marks if m[2] != 1] or [marks[0][1] * height]
            more = 0 if len(xs) > 1 else 4
            near = [float(min(xs) - more <= i % width <= max(xs) + more and min(ys) - more <= i // width <= max(ys) + more) for i in range(width * height)]
            return [(0.9, [1.0] * (width * height)), (0.8, near), (0.1, near)] if len(marks) == 1 else [(0.9, near)]
        real, subject.objects_at = subject.objects_at, fake
        try:
            first = subject.follow("", None, [(True, (0.1, 0.1, 0.8, 0.8))], side, side)
            for place in ((0.4, 0.4), (0.3, 0.3, 0.95, 0.6)):
                after = subject.follow("", None, [(False, place)], side, side, first)
                self.assertTrue(all(a <= b for a, b in zip(after, first)))
                self.assertTrue(0.3 * sum(first) < sum(after) < sum(first))
                self.assertEqual(after[int(0.4 * side) * side + int(0.4 * side)], 0.0)
            more = subject.follow("", None, [(True, (0.92, 0.92))], side, side, first)
            self.assertTrue(all(a >= b for a, b in zip(more, first)))
            self.assertEqual(sum(subject.follow("", None, [(False, (0.4, 0.4))], side, side)), 0)
        finally:
            subject.objects_at = real

    def test_objects_without_specks_or_holes(self):
        values = [0.9 if 5 <= x < 35 and 5 <= y < 35 and (x, y) != (20, 20) or (x, y) == (0, 0) else 0.0 for y in range(40) for x in range(40)]
        clean = subject.fill(values, 40, 40)
        self.assertEqual((clean[0], clean[20 * 40 + 20], clean[10 * 40 + 10], clean[39]), (0.0, 1.0, 0.9, 0.0))

    def test_spread(self):
        self.assertEqual(subject.spread([0.5] * 6, 3, 2, 7, 5), [0.5] * 35)
        row = subject.spread([0.0, 1.0], 2, 1, 4, 1)
        self.assertEqual((row[0], row[-1], row), (0.0, 1.0, sorted(row)))

    def test_a_box_finds_the_object_and_not_what_surrounds_it(self):
        side, box = 60, (0.2, 0.2, 0.8, 0.8)
        disc = [float((i % side - 30) ** 2 + (i // side - 30) ** 2 < 120) for i in range(side * side)]
        rest = [1.0 - v for v in disc]
        sheet = [float(12 <= i % side < 48 and 12 <= i // side < 48) for i in range(side * side)]
        self.assertEqual([subject.surrounds(v, box, side, side)[0] for v in (disc, rest, sheet)], [False, True, False])
        real, asked = subject.objects_at, []

        def fake(_folder, _seen, marks, _width, _height):
            asked.append(marks)
            return [(0.95, rest), (0.4, disc)] if marks[0][0] < 0.21 else [(0.9, disc), (0.8, rest)]
        subject.objects_at = fake
        try:
            self.assertEqual(subject.in_box("", None, box, side, side), disc)
            self.assertEqual(len(asked), 4)
        finally:
            subject.objects_at = real

    @unittest.skipUnless(sys.platform == "linux", "only Linux")
    def test_a_library_that_does_not_load_says_why(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "broken.so")
            with open(path, "wb") as f:
                f.write(b"nothing")
            for wrong in (path, path + ".none", "libnothing-nortlight.so"):
                with self.assertRaises(networks.Problem) as told:
                    networks.load(wrong, [folder])
                self.assertEqual(told.exception.kind, "library")

    def test_looks_again_only_at_small_subjects(self):
        side = subject.SIDE
        small = [float(100 < i % side < 140 and 100 < i // side < 160) for i in range(side * side)]
        left, top, right, bottom = subject.closer(small, 1000, 800)
        self.assertTrue(left < 312 and top < 250 and right > 437 and bottom > 400 and (right - left) * (bottom - top) < 560000)
        self.assertIsNone(subject.closer([1.0] * side * side, 1000, 800))
        self.assertIsNone(subject.closer([0.0] * side * side, 1000, 800))

    def test_tidy_and_correct(self):
        values = [0.9 if x < 20 else 0.6 if x == 38 and y == 0 else 0.0 for y in range(30) for x in range(40)]
        clean = subject.tidy(values, 40, 30)
        self.assertEqual((clean[0], clean[38], clean[30]), (1.0, 0.0, 0.0))
        self.assertEqual(subject.tidy([0.0] * 12, 4, 3), [0.0] * 12)
        self.assertEqual(subject.correct([1.0, 1.0, 0.6, 0.0], [True, False, False, False], [True, True, True, False], False), [0.0, 1.0, 0.0, 0.0])


class Stretching(unittest.TestCase):
    N = stretching.COLUMNS

    def grid(self, *boxes):
        """A grid where some boxes (left, top, right, bottom) matter."""
        return [float(any(a <= x < c and b <= y < d for a, b, c, d in boxes)) for y in range(self.N) for x in range(self.N)]

    def worst(self, weights, across, down):
        return max(stretching.shape(across[i % self.N], down[i // self.N]) for i, w in enumerate(weights) if w)

    def test_what_matters_keeps_its_shape(self):
        weights = self.grid((8, 10, 16, 30))
        for across, down in ((0.5, 1.0), (1.0, 0.6), (1.5, 1.0), (0.4, 0.8)):
            columns, rows = stretching.sizes(weights, across, down)
            self.assertAlmostEqual(sum(columns) / self.N, across, 6)
            self.assertAlmostEqual(sum(rows) / self.N, down, 6)
            self.assertGreater(min(columns + rows), 0)
            self.assertLess(self.worst(weights, columns, rows), 0.35)

    def test_a_small_head_counts_as_much_as_a_large_body(self):
        weights = self.grid((14, 1, 20, 9), (2, 10, 34, 36))
        columns, rows = stretching.sizes(weights, 1.0, 0.43)
        self.assertLessEqual(self.worst(weights, columns, rows), stretching.shape(1.0, 0.43) + 1e-6)

    def test_nothing_changes_without_a_change(self):
        columns, rows = stretching.sizes(self.grid((8, 10, 16, 30)), 1.0, 1.0)
        self.assertTrue(all(abs(v - 1) < 1e-6 for v in columns + rows))

    def test_the_faster_way_to_solve_gives_the_same(self):
        matrix = [[4.0, 1, 0, 1], [1, 3, 1, 1], [0, 1, 5, 0], [1, 1, 0, 0]]
        for one, other in zip(stretching.solve_even(matrix, [1.0, 2, 3, 4]), matching.solve(matrix, [1.0, 2, 3, 4])):
            self.assertAlmostEqual(one, other)

    def test_quick_picture(self):
        width, height = 40, 30
        pixels = bytes(v for y in range(height) for x in range(width) for v in (x, y, 7))
        quick, same = stretching.Quick(pixels, width, height), [1.0] * self.N
        self.assertEqual(quick.picture(same, same, width, height), bytes(v for y in range(height) for x in range(width) for v in (x, y, 7, 255)))
        half = quick.picture(same, same, 20, 30)
        self.assertEqual(len(half), 20 * 30 * 4)          # each one is one of the two that it covers
        self.assertTrue(all(half[4 * x] in (2 * x, 2 * x + 1) for x in range(20)))

    def test_places_go_from_one_end_to_the_other(self):
        columns, _rows = stretching.sizes(self.grid((0, 10, 9, 30)), 0.5, 1.0)
        places = stretching.places(columns, 700)
        self.assertEqual((places[0], round(places[-1], 9), len(places)), (0.0, 1.0, 701))
        self.assertTrue(all(a < b for a, b in zip(places, places[1:])))


class Straight(unittest.TestCase):
    SIZE = 400, 300

    def scene(self, roll, pitch, upright=True):
        """A wall with windows, or only a horizon, as a camera held like that sees it."""
        width, height = self.SIZE
        f = straight.LENS * width
        back = straight.inverse(straight.held(math.radians(roll), math.radians(pitch), 0.0))
        out = straight.times([f, 0, width / 2, 0, f, height / 2, 0, 0, 1], straight.times(back, [1 / f, 0, -width / 2 / f, 0, 1 / f, -height / 2 / f, 0, 0, 1]))
        real = straight.inverse(out)

        def light(x, y):
            if not upright:
                return 60 if y > 150 else 200
            return 60 if (x // 1 % 60) < 25 and -200 < y < 500 else 200
        data = bytearray()
        for y in range(height):
            for x in range(width):               # four samples: without steps
                total = 0
                for dx, dy in ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)):
                    total += light(*straight.goes_to(real, x + dx, y + dy))
                data.append(total // 4)
        return bytes(data)

    def test_finds_how_the_camera_was_held(self):
        for roll, pitch in ((0, 0), (3, 0), (-4, -8), (2, 7)):
            study = straight.Study(self.scene(roll, pitch), *self.SIZE)
            self.assertTrue(study.sure, (roll, pitch))
            found = study.angles("vertical")
            self.assertLess(abs(found[0] - roll), 0.3, (roll, pitch, found[:3]))
            self.assertLess(abs(found[1] - pitch), 1.0, (roll, pitch, found[:3]))
            self.assertEqual(study.angles("level")[1:3], (0.0, 0.0))

    def test_a_horizon_and_nothing(self):
        for roll in (2, -3):
            study = straight.Study(self.scene(roll, 0, False), *self.SIZE)
            self.assertTrue(study.level_sure)
            self.assertLess(abs(study.angles("auto")[0] - roll), 0.2)
        self.assertIsNone(straight.Study(bytes([90]) * 120000, *self.SIZE).angles("auto"))

    def test_lines_by_hand(self):
        width, height = 900, 600
        for angles in ((3.0, -8.0, 0.0), (-2.0, 6.0, 15.0), (0.0, 0.0, 0.0)):
            back = straight.inverse(straight.correction(width, height, *angles, fill=False))
            drawn = [straight.goes_to(back, *a) + straight.goes_to(back, *b) for a, b in (
                ((150, 100), (150, 500)), ((750, 500), (750, 100)), ((150, 120), (750, 120)), ((750, 480), (150, 480)))]
            for one, other in zip(straight.from_lines(drawn, width, height), angles):
                self.assertAlmostEqual(one, other, 1)
        one = straight.from_lines([(100, 300, 800, 340)], width, height)          # a single line only turns the photo
        self.assertAlmostEqual(one[0], -math.degrees(math.atan2(40, 700)), 2)
        self.assertLess(max(map(abs, one[1:])), 0.01)

    def test_there_are_no_empty_corners(self):
        for angles in ((10, 0, 0), (-3, 20, 0), (2, -15, 40), (0, 0, 0), (0, 45, 60)):
            for width, height in ((900, 600), (500, 800)):
                angles = straight.limited(width, height, *angles, straight.LENS)
                back = straight.inverse(straight.correction(width, height, *angles))
                for corner in ((0, 0), (width, 0), (width, height), (0, height), (width / 2, height / 2)):
                    x, y = straight.goes_to(back, *corner)
                    self.assertTrue(-0.5 <= x <= width + 0.5 and -0.5 <= y <= height + 0.5, (angles, corner, x, y))
        same = straight.correction(900, 600, 0, 0, 0)
        self.assertLess(max(abs(a / same[8] - b) for a, b in zip(same, (1, 0, 0, 0, 1, 0, 0, 0, 1))), 1.6)


class Translations(unittest.TestCase):
    def files(self):
        for name in sorted(os.listdir(i18n.LOCALE_DIR)):
            if name.endswith(".po"):
                yield name, i18n.read_po(os.path.join(i18n.LOCALE_DIR, name))

    def test_template_has_every_text(self):
        with open(os.path.join(i18n.LOCALE_DIR, "nortlight.pot"), encoding="utf-8") as f:
            template = {ast.literal_eval(m) for m in re.findall(r'^msgid (".*")$', f.read(), re.M)} - {""}
        self.assertEqual(source_texts() - template, set())

    def test_translations_are_usable(self):
        for name, entries in self.files():
            with self.subTest(name):
                self.assertGreater(len(entries), 0)
                for source, text in entries.items():
                    self.assertEqual(re.findall(r"%[sd]", source), re.findall(r"%[sd]", text), source)
                    self.assertEqual(source.count("_"), text.count("_"), source)

    def test_spanish_is_complete(self):
        self.assertEqual(source_texts() - set(dict(self.files())["es.po"]), set())

    def test_language_order(self):
        order = i18n.languages
        self.assertEqual(order({"LANG": "es_CO.UTF-8"}), ["es_CO", "es"])
        self.assertEqual(order({"LANGUAGE": "pt_PT:fr", "LANG": "de_DE"}), ["pt_PT", "pt_BR", "pt", "fr"])
        self.assertEqual(order({"LANG": "zh_TW.UTF-8"}), ["zh_TW"])
        self.assertEqual(order({"LANG": "sr@latin"}), ["sr@latin", "sr"])
        self.assertEqual(order({"LANG": "C.UTF-8"}), [])
        self.assertEqual(order({"LANGUAGE": "en_GB:es"}), [])


if __name__ == "__main__":
    unittest.main()
