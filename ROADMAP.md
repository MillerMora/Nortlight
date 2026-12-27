# Roadmap

The goal is to bring the features of Adobe Photoshop to GIMP, except generative AI. They were compared one by one: of 140 features, GIMP 3.2 has 53, has something similar for 31 and lacks 56.

GIMP's own developers are working on some of these. This project does not wait for them: when GIMP ships its own version, the two will be compared, and ours will stay if it is better, adds to it, or helps people who remain on an older GIMP.

Order and content may change. Items marked *(study)* may turn out to be impossible for a plug-in.

## Phase 1: photography

- [x] Color lookup (`.cube` LUTs)
- [x] Dehaze
- [x] Selective color
- [x] Photo filter
- [x] Match color between photos
- [x] Blend If
- [x] Fill layers (color, gradient, pattern)
- [x] Clipping mask in one click
- [x] Light (highlights, shadows, whites, blacks)
- [x] Clarity as its own adjustment
- [x] Black and white by color
- [x] Editable gradient map

## Phase 2: design and workflow

- [x] Layer styles with presets
- [x] Layer comps
- [x] Warp text
- [x] Dynamic text and custom placeholder text
- [x] Character and paragraph styles
- [x] Find and replace text
- [x] Color range (highlights, midtones, shadows, skin)
- [x] Sponge
- [x] Auto tone, contrast and color
- [x] Apply image and calculations
- [x] Perspective crop
- [x] Export at several sizes
- [x] Contact sheet
- [x] History snapshots
- [x] Guide layouts
- [x] Quick compare

## Phase 3: advanced

- [x] Actions
- [x] Patch and content-aware move
- [x] Focus area
- [x] Auto-align layers and focus stacking
- [x] Image stacks (mean, median)
- [x] Smart sharpen and path blur
- [x] Data-driven templates (variables)
- [x] Frame tool
- [x] Editable text on a path, glyphs panel
- [ ] Spell check *(blocked: the Flatpak version of GIMP has no dictionaries that a plug-in could use)*
- [x] Custom shapes and shape operations
- [x] History brush, magic eraser, single row and column selection

## Phase 4: ahead of GIMP

- [x] Live shapes (rectangle, ellipse, polygon, star)
- [x] Quick selection, and refine edge for hair
- [x] Vector masks
- [x] Auto-save
- [x] OpenType features
- [x] Editable text from PSD files
- [x] Adjustment layers from PSD files
- [x] Artboards
- [x] Animation timeline
- [x] Filters on layer masks (mask properties: soften, grow, contrast, density, invert)
- [x] CMYK separations, and files for print
- [x] Puppet warp
- [ ] Mixer brush and stronger stroke smoothing *(not possible: GIMP does not let a plug-in act while you paint)*

## Phase 5: for everybody

- [x] Installer for Windows
- [x] One line to install on macOS and Linux
- [x] Automatic tests in GIMP on Windows, macOS and Linux (Flatpak)
- [ ] A GIMP extension file (`.gex`) *(blocked: GIMP 3.2 installs it, but removes the permission that a plug-in needs on macOS and Linux)*

## Phase 6: tools that recognize things

Small neural networks with one job. They work on the user's computer, without an account, and are downloaded only if a tool that needs them is opened.

- [x] Remove background
- [x] Select subject
- [x] Select object
- [x] Blur behind the subject, and depth blur
- [x] Reduce noise
- [x] Enlarge photo

## Phase 7: version 2.0

- [x] Use every tool as a user would, and correct what is found
- [x] Faster tools and windows

## Phase 8: after 2.0

Corrections:

- [x] Selective color: each color range keeps its own values when you change to another
- [ ] Light: its preview shows the adjustment layers made before
- [x] Cinema bars: vertical photos do not lose the head of a person
- [x] Select subject: whole people and things, without parts of what is behind them
- [x] Select subject without downloads, for whoever cannot or does not want to
- [x] Focus area: what is in focus or what is blurred, and no longer another *Select subject*
- [x] Clarity: no black edges next to bright areas
- [ ] Windows: some windows open behind GIMP *(study)*

Closer to professional editing:

- [x] Looks lab: only the subject, or only the background
- [x] Hue, saturation and luminance of each color (HSL)
- [x] Looks with more contrast, without washed out blacks
- [x] Remove a blemish with one click
- [x] Softer skin that keeps its texture
- [x] Zoom in the windows where one paints
- [x] Select the sky, or replace it with one of your photos
- [x] Join photos with different exposure (HDR)
- [x] Export layers to files
- [x] Content-aware scale

## Phase 9: the last ones, up to 3.0

With version 3.0 the list of tools is closed. These were the last ones:

- [x] Every window follows the mouse, also with large photos (2.8)
- [x] Straighten by itself: horizons, and buildings that lean (2.9)
- [x] Select the parts of a person: skin, hair, clothes, eyes (3.0)
- [x] Liquify the face with sliders (3.0)

After that, mistakes and new versions of GIMP are always attended to. A new tool comes only if people who use Nortlight ask for it, not because Photoshop has it.

## Out of scope

- Generative AI: assistants, prompts and made-up images.
- What good free tools already do: [Resynthesizer](https://github.com/bootchk/resynthesizer) (content-aware fill), [G'MIC](https://gmic.eu) (hundreds of filters), [PhotoGIMP](https://github.com/Diolinux/PhotoGIMP) (Photoshop shortcuts and layout), [Hugin](https://hugin.sourceforge.io) (panoramas), [darktable](https://www.darktable.org) (RAW).
