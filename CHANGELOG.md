# Changelog

## 1.2.1 - 2026-12-22

A performance release. The tools do the same as before, with less work for GIMP.

- Text on a path, warp text and fit text no longer fill the memory: they measured the text in huge hidden layers, and
  every letter left a copy of the whole outline in the undo history. That also slowed down everything done afterwards
- Focus area does not repeat the analysis when you accept, or when an option does not change the preview
- Selections, masks and photo stacks copy only what they need, not the whole document with all its layers
- Large photos: focus stacking, smart sharpen, color range and focus area take about half the time
- Previews that are slow, such as those of very long texts, wait until you stop moving the slider
- Lines of text longer than GIMP can paint are measured correctly
- Calculations: the selected layer stays selected when the result is a channel

## 1.2.0 - 2026-12-22

Phases 2 and 3 of the roadmap together: 38 new tools.

- Layers: 12 layer styles, layer comps, photo frames, Apply Image
- Text: warp text, text on a path, text styles, find and replace, fit to an area, placeholder text, glyphs
- Shapes: 13 vector shapes, and unite, subtract, intersect or exclude
- Selection: color range, focus area (finds the subject, with a brush to correct it), calculations, single row or column
- Retouch: patch, move and fill, sponge, smart sharpen, erase a color, paint back the original
- Combine photos: auto-align, focus stacking, image stacks
- Effects: path blur
- Adjustments: automatic tone, contrast and color
- Workflow: actions, snapshots, templates from a table, perspective crop, several sizes, contact sheet, guide layouts, compare
- Previews now say what is missing when a tool cannot work yet

## 1.1.0 - 2026-12-21

- Color lookup: apply `.cube` LUT files, with no extra packages
- Selective color, with nine color ranges
- Color, gradient and pattern fill layers
- Clipping masks: create or release in one click
- Blend If: hide a layer in the darkest or lightest areas
- Looks lab: type the exact value of every slider, in a more compact layout

## 1.0.0 - 2026-12-21

First public version.

- Looks lab with 32 looks, 19 sliders, random looks and user looks
- 18 adjustment layers, 4 retouching tools and 6 effects
- Apply a look to a whole folder
- Live previews that follow the slider while you drag it
- Frequency separation shows both layers at 100 % before you apply it
- Follows GIMP's language, with 8 translations
- Imports the looks saved with the earlier Spanish prototype, "Estudio Foto"
