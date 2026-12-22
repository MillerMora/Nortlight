# Roadmap

The goal is to bring the non-AI features of Adobe Photoshop to GIMP. They were compared one by one: of 140 features, GIMP 3.2 has 53, has something similar for 31 and lacks 56.

GIMP's own developers are working on some of these. This project does not wait for them: when GIMP ships its own version, the two will be compared, and ours will stay if it is better, adds to it, or helps people who remain on an older GIMP.

Order and content may change. Items marked *(study)* may turn out to be impossible for a plug-in.

## Phase 1: photography

- [ ] Color lookup (`.cube` LUTs)
- [x] Dehaze
- [ ] Selective color
- [x] Photo filter
- [x] Match color between photos
- [ ] Blend If
- [ ] Fill layers (color, gradient, pattern)
- [ ] Clipping mask in one click
- [x] Light (highlights, shadows, whites, blacks)
- [x] Clarity as its own adjustment
- [x] Black and white by color
- [x] Editable gradient map

## Phase 2: design and workflow

- [ ] Layer styles with presets
- [ ] Layer comps
- [ ] Warp text
- [ ] Dynamic text and custom placeholder text
- [ ] Character and paragraph styles
- [ ] Find and replace text
- [ ] Color range (highlights, midtones, shadows, skin)
- [ ] Sponge
- [ ] Auto tone, contrast and color
- [ ] Apply image and calculations
- [ ] Perspective crop
- [ ] Export at several sizes
- [ ] Contact sheet
- [ ] History snapshots
- [ ] Guide layouts
- [ ] Quick compare

## Phase 3: advanced

- [ ] Actions
- [ ] Patch and content-aware move
- [ ] Focus area
- [ ] Auto-align layers and focus stacking
- [ ] Image stacks (mean, median)
- [ ] Smart sharpen and path blur
- [ ] Data-driven templates (variables)
- [ ] Frame tool
- [ ] Editable text on a path, glyphs panel, spell check
- [ ] Custom shapes and shape operations
- [ ] History brush, magic eraser, single row and column selection

## Phase 4: ahead of GIMP

- [ ] Live shapes (rectangle, ellipse, polygon, star)
- [ ] Quick selection, and refine edge for hair
- [ ] Vector masks
- [ ] Auto-save
- [ ] OpenType features *(study)*
- [ ] Editable text and adjustment layers from PSD files *(study)*
- [ ] Artboards *(study)*
- [ ] Animation timeline *(study)*
- [ ] Filters on layer masks *(study)*
- [ ] CMYK separations *(study)*
- [ ] Puppet warp *(study)*
- [ ] Mixer brush and stronger stroke smoothing *(study)*

## Out of scope

- Generative AI.
- What good free tools already do: [Resynthesizer](https://github.com/bootchk/resynthesizer) (content-aware fill), [G'MIC](https://gmic.eu) (hundreds of filters), [PhotoGIMP](https://github.com/Diolinux/PhotoGIMP) (Photoshop shortcuts and layout), [Hugin](https://hugin.sourceforge.io) (panoramas), [darktable](https://www.darktable.org) (RAW).
