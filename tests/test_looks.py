# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with: python3 -m unittest discover tests  (GIMP is not needed)."""
import ast
import json
import os
import re
import sys
import tempfile
import unittest

PLUGIN = os.path.join(os.path.dirname(__file__), "..", "nortlight")
sys.path.insert(0, PLUGIN)
from nortlight_core import looks, lut  # noqa: E402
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


def source_texts():
    """Every text the plug-in passes to _(), read from the source code."""
    texts = set(looks.CATEGORIES) | {p[0] for p in looks.PARAMS.values()} | set(looks.LOOKS)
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
                # The TOOLS and FORMATS tables are translated when they are used.
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in ("TOOLS", "FORMATS", "TINTS", "ADJUSTMENTS",
                                                                                       "LAYER_TOOLS"):
                    for entry in node.value.values:
                        texts.update(e.value for e in entry.elts
                                     if isinstance(e, ast.Constant) and isinstance(e.value, str)
                                     and not e.value.startswith("#"))
                # Labels of the dialogs: ("scale", "amount", "Amount", ...)
                if isinstance(node, ast.Tuple) and len(node.elts) > 2 and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts[:3]):
                    if node.elts[0].value in ("scale", "choice", "color", "file", "gradient", "pattern", "switch"):
                        texts.add(node.elts[2].value)
                        for options in (e for e in node.elts[3:] if isinstance(e, ast.Dict)):
                            texts.update(e.value for e in options.values if isinstance(e, ast.Constant))
    return texts | {"Reds", "Yellows", "Greens", "Cyans", "Blues", "Magentas", "Whites", "Neutrals", "Blacks"}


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
