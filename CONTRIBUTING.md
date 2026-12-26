# Contributing

Issues and pull requests are welcome. Please write them in English, and the commit messages too.

## Reporting a problem

Include your GIMP version, your system (and whether GIMP is a Flatpak), the tool you used and the error message.

## Code

| File | What it does |
| --- | --- |
| `nortlight/nortlight.py` | Registers the menus and runs the tools |
| `nortlight/nortlight_core/looks.py` | Look recipes and the tone curve maths (no GIMP needed) |
| `nortlight/nortlight_core/engine.py` | Adjustment groups, filters, grain |
| `nortlight/nortlight_core/tools.py` | One function per tool |
| `nortlight/nortlight_core/adjustments.py` | Adjustments that open a dialog |
| `nortlight/nortlight_core/layers.py` | Fill layers, clipping masks and Blend If |
| `nortlight/nortlight_core/styles.py` | Layer styles |
| `nortlight/nortlight_core/vectors.py`, `geometry.py` | Text and shapes, and the math of their outlines |
| `nortlight/nortlight_core/selections.py`, `regions.py`, `edges.py`, `focus.py`, `sky.py` | Color range, focus area, quick selection and refine edge, and the math that finds the subject, its exact border, what is in focus and what is sky |
| `nortlight/nortlight_core/shapes.py` | Shapes that can be edited later, and vector masks |
| `nortlight/nortlight_core/masks.py`, `puppet.py` | Mask properties and puppet warp, and the math of the pins |
| `nortlight/nortlight_core/printing.py` | Print inks and CMYK files |
| `nortlight/nortlight_core/networks.py` | Downloads small neural networks and runs them, without NumPy or other packages (no GIMP imports). The files are in the branch `networks`, which published versions need: do not delete it |
| `nortlight/nortlight_core/subject.py`, `cutout.py` | Finds the subject or an object, and the tools that use it |
| `nortlight/nortlight_core/depths.py`, `rebuild.py` | Depth blur; less noise and larger photos |
| `nortlight/nortlight_core/psd.py`, `psdtext.py` | Reads the texts of a Photoshop file, and makes text layers with them |
| `nortlight/nortlight_core/psdcolor.py`, `psdlayers.py` | What each adjustment of Photoshop does to the colors (no GIMP imports), and the layers and filters that do it in GIMP |
| `nortlight/nortlight_core/artboards.py` | Artboards |
| `nortlight/nortlight_core/frames.py`, `timeline.py`, `timeline_ui.py` | Animation: the frames, their pictures and files, and the window |
| `nortlight/nortlight_core/autosave.py` | The background process that keeps copies |
| `nortlight/nortlight_core/markup.py` | Texts with their own colors and sizes |
| `nortlight/nortlight_core/skies.py` | Select and replace the sky |
| `nortlight/nortlight_core/skin.py` | Smooth skin |
| `nortlight/nortlight_core/retouch.py`, `matching.py` | Patch and spot healing, align, sharpen, levels and perspective, and the math behind them |
| `nortlight/nortlight_core/stacks.py` | Image stacks and focus stacking |
| `nortlight/nortlight_core/workflow.py` | Guides, contact sheet, exports and frames |
| `nortlight/nortlight_core/library.py` | Things saved by name: actions, text styles, comps, snapshots; and templates |
| `nortlight/nortlight_core/lut.py` | `.cube` files and the ICC profiles that apply them (no GIMP needed) |
| `nortlight/nortlight_core/batch.py` | Folder processing |
| `nortlight/nortlight_core/ui.py` | Windows |
| `nortlight/nortlight_core/i18n.py` | Translations |

- **Add a look:** add a line to `LOOKS` in `looks.py`.
- **Add a tool:** write a function in `tools.py` and list it in `TOOLS`. If it has options, describe them in `ARGUMENTS` and the dialog, with its preview, is built for you. If it writes files, add it to `NO_PREVIEW` in `ui.py`: the preview runs the tool every time an option changes.
- **Add a network:** put the file and its license in the branch `networks`, in a new commit, and use the address of that commit in `networks.py`: never the address of another repository. Add its size and its author to `README.md`.
- **New text:** wrap it in `_()` and add it to `locale/nortlight.pot` and `locale/es.po`. The tests fail if you forget.

Run the tests, which do not need GIMP:

```bash
python3 -m unittest discover tests
```

Then run `./install.sh`, restart GIMP and try your change on a large photo (24 MP) and in a document with 50 layers. Use one filter for several channels (`add_curves`): GIMP goes through the whole photo for every filter when anything changes. Avoid nesting groups with filters: GIMP can take minutes to draw them.

## Translations

1. Copy `nortlight/locale/nortlight.pot` to `nortlight/locale/<language>.po`, using GIMP's language code (`ko`, `pt_BR`, `zh_TW`...).
2. Fill in the `msgstr` lines by hand or with [Poedit](https://poedit.net). Leave blank what you are unsure of: English is shown instead.
3. Keep `%s` and `%d`, and one `_` before the shortcut letter where the English text has one.
4. Run the tests and open a pull request.

There is nothing to compile. To fix an existing translation, edit its `.po` file.

## License of contributions

By contributing you agree that your work is distributed under the [GPL v3 or later](LICENSE).

## Tests on each system

`tests/in_gimp.py` uses the installed plug-in inside a real GIMP: `python3 tests/in_gimp.py gimp-console`. On GitHub, the *Systems* workflow installs GIMP and Nortlight on Windows, macOS and Linux, and runs it for each pull request.

## Releases

1. Change `__version__` in `nortlight/nortlight_core/__init__.py`, and `CHANGELOG.md`.
2. Publish a release on GitHub with the tag `v` and the version, such as `v1.6.0`.
3. The *Release* workflow makes the packages and adds them after some minutes. It stops if the tag and the version are not the same.
