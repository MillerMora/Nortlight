# Changelog

## 3.0.0 - 2026-12-27

For portraits: select the parts of a person, and change a face with sliders. With them, the list of tools is complete.

- New: *Select parts of a person*, in the Selection menu. Skin of the face or of the body, hair, clothes, hats and glasses, eyes, iris, eyebrows, lips and teeth. Choose several at once, and correct the result with the brush
- New: *Liquify face*, in the Retouch menu. 15 sliders for the eyes, the nose, the mouth, the jaw, the chin and the forehead. The background does not bend, and the result is a new layer over your photo
- With several people, click on each face: every one keeps its own changes
- *Smooth skin* now knows what skin is, and no longer takes wood or sand for it. It offers a download for that, and also works without it
- The new tools use small neural networks by Google (11 MB in total) that run on your computer. Nortlight asks before downloading them
- From here on, Nortlight gets fixes and support for new versions of GIMP. New tools come if the people who use it ask for them

## 2.9.0 - 2026-12-27

Straighten a photo by itself: horizons that are not level, and buildings that lean.

- New: *Straighten*, in the Workflow menu. It opens with the photo already corrected, over a grid, and shows the lines it used
- *Automatic* corrects only what is clear. In a portrait, a forest or a mountain without clear lines it says so, and leaves the photo as it is
- You can also choose only to *level* it, to leave the *buildings upright*, or to see a wall *from the front*
- *Lines by hand*: draw a line over something that should be upright or level, and it takes the edge below it. With two or more, it also corrects what leans
- *Strength* leaves a bit of the original, because a building that is completely straight can look unnatural. There are also controls to turn and lean the photo by hand
- *Fill the frame* leaves no empty corners. The result is a new layer, with yours hidden below it
- It is geometry: there is nothing to download

## 2.8.0 - 2026-12-27

The windows follow the mouse while they work, also with large photos.

- Painting, moving a slider or zooming no longer waits for the previous result: you can go on at once, and closing a window in the middle of its work is immediate. Before, some windows stopped for one to five seconds after each stroke
- *Patch*: each thing you started to cover gets finished, even if you go on painting others
- *Move and fill* and *Merge exposures* are about twice as fast, and *Auto tone, contrast and color* four times
- *Pattern fill* with a small scale is ready at once. Before, it needed many times the memory of the photo
- *Select subject*, *Remove background*, *Blur behind the subject* and *Content-aware scale* take up to three times less memory
- Windows, with GIMP 3.2.0 to 3.2.4: the window of a tool stays in front of GIMP when you click on the photo. From 3.2.6 GIMP does it by itself

## 2.7.0 - 2026-12-26

Give a photo another shape without squashing the people in it, and save each layer in its own file.

- New: *Content-aware scale*, in the Workflow menu. Choose a format, such as 4:5, 9:16 or 16:9, or any width and height, and see the result beside the photo
- It finds the subject by itself. A box, a click or the brush protects more things, or leaves them free
- The space comes from the areas that matter less, and straight walls and horizons stay straight. The result is a new layer, with yours hidden below it
- New: *Export layers*, in the Workflow menu. The selected ones, the visible ones or all, as PNG, JPG or WebP, at several sizes, and cropped to what each one has. A group is saved as a single picture, and no file is overwritten
- The windows that save files start at the folder of the image

## 2.6.0 - 2026-12-26

Join photos of the same scene with more and less light, to see both the highlights and the shadows.

- New: *Merge exposures*, in the Combine photos menu. Open one photo and choose the others, or open them all as layers
- It puts them in place by itself, so they can be taken by hand, and it removes what moved from one photo to another
- *Natural look* decides how much of the light of the scene stays, and there is more or less detail in the highlights and in the shadows. The result is a new layer: your photos do not change
- *Auto-align layers* also works with photos that have more or less light than each other

## 2.5.0 - 2026-12-26

Select the sky in one step, or put the sky of another of your photos in its place.

- New: *Select sky*, in the Selection menu. It finds it with clouds, between leaves and curls, and behind a railing. It is useful to darken it, or to give it a look of its own
- New: *Replace sky*, in the Effects menu. Choose any of your photos: if it is a landscape, only its sky is used. The old sky does not stay in the borders of leaves and hair, and the ground takes some of the light of the new one
- The result is a group with three layers and their masks, so that everything can be corrected afterwards
- Both use a very small neural network (2.3 MB, asked before downloading, and it works on your computer). They also work without it: then the sky is found from its colors, which is less exact
- A brush stroke adds or removes what is needed, and there is zoom as in the other windows

## 2.4.0 - 2026-12-26

Remove blemishes with a click, smooth skin that keeps its pores, and zoom in the windows where you paint.

- *Patch* is now *Patch and spot healing*: click on each blemish, and each one takes what is close to it. Before, everything that you painted took the same place, and pieces of something else could appear
- What you see is the result, on the photo at its real size, and each new spot is added in about half a second. Lines and edges go on better, and the color no longer leaves a lighter patch. This also improves *Move and fill*
- New: *Smooth skin*. It evens out the tone and does not touch the pores, in a layer: its opacity is the strength, and its mask is where. If something else counts as skin, a short stroke says which one it is
- Zoom with the mouse wheel, or with the buttons, in the windows where you paint: Patch, Move and fill, Quick selection, Focus area, Select subject, Select object, Remove background, Blur behind the subject and Smooth skin. The brush keeps its size on the screen, so from closer it is finer, and a circle shows it
- Color range: *Skin tones* also finds very light and very dark skin

## 2.3.0 - 2026-12-26

The Looks lab mixes each color on its own, and a look can go only on the subject or only on the background.

- Looks lab, new *Mixer* tab: hue, saturation and luminance of eight colors, as in Photoshop. Grays stay as they are
- With that tab open, a click on the photo chooses the color of that point. Leaves, for example, are almost always yellow and not green
- In black and white, the luminance of each color makes the sky darker or the skin lighter
- Looks lab, *Apply to*: the whole photo, only the subject or only the background. The subject is found by itself, and your own selection stays as it was
- If something is selected, the preview shows the look only there, as the result does. Before, it showed it on the whole photo
- The mixer is saved with your looks, and actions remember where a look was applied
- In a 24 MP photo, each color that you change adds 1 or 2 seconds

## 2.2.0 - 2026-12-25

Select subject finds whole people and things, and works without downloads too.

- Select subject, Remove background and Blur behind the subject: they bring back parts that were missing, such as a knee or a shoulder, and leave out things that are behind the subject. They take about 2 seconds more
- For this they use the network of Select object too: 60 MB instead of 49 the first time. If you had the others, a button in the window downloads the one that is missing (11 MB)
- The three of them now work without downloading anything. The result is less exact, and a short brush stroke adds or removes a whole part
- Focus area is only about focus: it selects everything in focus or, new, everything out of focus. To find the subject, use Select subject. The actions that you recorded still work
- Downloads try again by themselves if the server is busy for a moment
- The README has a table to know which selection tool to use

## 2.1.0 - 2026-12-25

Looks with more life, clarity without black edges, and cinema bars for vertical photos.

- Clarity: dark areas next to a bright one keep their detail, instead of turning black. It is softer than before, so raise it if you want the same strength. In very large photos it takes a few seconds more
- Faded blacks, in the Looks lab: the blacks are as matte as before, but the rest of the photo keeps more of its contrast
- The looks that use them change a little, also the ones that you saved. Images that you already edited stay as they are
- Cinema bars: new thin bars, which vertical photos use from the start, and a position to choose what is seen

## 2.0.1 - 2026-12-24

Layer styles no longer close GIMP, and Selective color works with all the color ranges at once.

- Fixed: GIMP could close while you used a layer style with a shadow to one side, such as Drop shadow, Inner shadow, Sticker or Gold. If you have an image with one of them, apply the style again to correct it
- Selective color: each color range keeps its own values when you change to another, and all of them are applied together. A line says which ranges have changes
- The networks that find the subject are now downloaded from Nortlight's own repository. If you already have them, nothing is downloaded again

## 2.0.0 - 2026-12-24

Faster, and the preview shows what you will get.

- Enlarge photo ×2 takes about half the time, with its own network for that size
- The preview of tools that use a neural network gets ready sooner, and a long tool tells how long it will take
- Remove background and Select subject keep hair, glasses and thin parts much better. They need a larger download, 49 MB instead of 5, and Nortlight asks before
- The preview of adjustment tools respects the selection, and grain looks the same size as in the result
- Each tool shows its name and progress in GIMP's status bar
- Background blur: with a selection, everything selected stays sharp, with a soft edge
- Tools that would fail say why before you accept, and Accept waits until it is fixed
- A shape that does not close tells you so, instead of failing without a word
- Tools that only save something, such as snapshots or actions, leave no empty step in the undo history
- Saved choices such as "Delete" are not remembered for the next time, so one Enter too many loses nothing
- Exporting several sizes adds numbers to copies instead of replacing files, and Exporting a folder says how many photos were saved and where
- Light leak and Orton effect are softer by default, and the adjustment layers open with the layer selected, not its mask
- Windows: double-click install.cmd to install. The installer also installs the copy next to it, without downloading

## 1.9.1 - 2026-12-23

Show each tool what you mean, inside its own window.

- Remove background, Select subject and Blur behind the subject: they still find the subject by themselves, and now you can also draw a box around what should stay, or click on what is missing or left over. The brush is still there for small details
- A box around something finds the thing itself, also when the box is much larger. Before, it could choose the background around it. This also improves Select object
- Patch, and Move and fill: paint over the area, or trace around it, in the same window. A selection made before still works
- Patch, and Move and fill choose better which part of the photo to copy from
- Undo last and Start over, in all these windows
- The tools that use a neural network now also work in GIMP from Snap and from the AppImage
- The installer tells you if your GIMP lacks what plug-ins in Python need, as on openSUSE
- Every change is also tested in GIMP from Snap, AppImage, Arch, Debian, Ubuntu, Fedora and openSUSE

## 1.9.0 - 2026-12-22

Five more tools that recognize things, without prompts and without creating images.

- Select object: draw a box around something, or click on it, and it finds its outline. Boxes and clicks add up, and with the right button they take away
- Blur behind the subject: the subject stays sharp and the background is out of focus, like with a bright lens
- Depth blur: click on what should be in focus. The farther something is from that point, the more it is blurred
- Reduce noise: cleans the grain of photos taken with little light. It measures the noise of the photo to suggest a strength, and can clean only the spots of color
- Enlarge photo: opens a copy 2, 3 or 4 times larger, sharper than with ordinary scaling
- Each one uses a small neural network that works on your computer. Nortlight asks before downloading it, only once
- Downloaded files: a list with each network, to delete only the ones you do not use

## 1.8.0 - 2026-12-22

Remove the background with one click.

- Remove background: finds the subject of the selected layer and puts it in a layer of its own, with a mask. The background can be transparent or of one color. If something is missing or left over, a brush stroke in the same window corrects it. The original stays below, hidden
- Select subject: the same, as a selection
- Both use a small neural network that works on your computer, without an account and without sending your photos. Nortlight asks before downloading it, only once (10 to 13 MB). It creates no images
- Downloaded files: shows how much space they take, and deletes them

## 1.7.0 - 2026-12-22

End of phase 4: the traditional tools are complete.

- Adjustment layers from PSD: GIMP opens the adjustment layers of a Photoshop file as empty layers, so the photo looks as if nobody had edited it. This tool puts each adjustment back in its place, with its mask, opacity, blend mode and clipping. The ones that GIMP can do are filters that you can edit; the others are layers with Photoshop's colors. The window tells you how many there are of each before you accept

## 1.6.0 - 2026-12-22

Nortlight on Windows and macOS.

- An installer for Windows, which can be removed from the settings of the system, and a line for PowerShell
- One line to install on macOS and Linux. It installs in every GIMP that you have opened, from 3.2 on
- `nortlight.zip` and `nortlight.tar.gz`, to install by hand
- Every change is tested by installing it and using the tools in GIMP on Windows, macOS and Linux (Flatpak)
- Nortlight follows the language of Windows and macOS, and finds the print profiles of both

## 1.5.0 - 2026-12-22

Last part of phase 4.

- Artboards: several canvases in one image, with common sizes for social media, video and paper. What you already have can become the first one. Resize them, arrange them in rows, and export each one as a file or all of them as a PDF
- Timeline: frames that remember which layers show, how opaque they are and where they are. Each frame keeps what it had when a text, a shape or a drawing changes later. Drag the frames to reorder them, add in-between frames, set how long each one lasts, play them, and save the animation as GIF, WebP or a series of PNG files. The window stays open while you work in GIMP
- Editable text from PSD: turns the texts of a Photoshop file into text layers with their font, size, color, spacing and place. The original pictures stay below, hidden. It tells you which fonts are missing and what it uses instead
- Previews of images with many filters open faster

## 1.4.0 - 2026-12-22

Second part of phase 4.

- Puppet warp: click to put pins on a layer and drag them to bend it. The pins that do not move hold their place. Rigid, normal or flexible
- Mask properties: soft edges, shrink or grow, contrast, density and invert. Every change starts from the mask as it was painted, so it never wears out, and all of them can be changed again later
- OpenType features: ligatures, small capitals, fractions, superscript, old-style figures, swashes, alternative styles and more. The window says which ones change your text with its font
- Separate inks (CMYK): one layer for each print ink, made with a print profile, and the highest total of ink
- Save for print (CMYK): a TIFF or JPEG file with its print profile inside
- Fixed: every tool was grayed out in the menu while the mask of a layer was active, for example right after adding one
- The roadmap now says why a mixer brush and stronger stroke smoothing are not possible for a plug-in

## 1.3.1 - 2026-12-22

A performance release, after measuring every tool on its own, mixed with others, and in documents with many layers.

- Documents with many layers: the windows that work on one layer open about three times faster, and their previews follow the slider at once. With more than 8 layers they show the selected layer over what lies below it
- Looks, duotone, gradient map, match color and automatic levels use one filter instead of three. GIMP draws large photos up to three times faster with them, each time that something changes
- Large photos: match color is about seven times faster, and path blur and focus stacking take about a third less
- Export at several sizes, templates and actions on a folder save PNG files up to seven times faster. The files are about 6 % larger and the picture is exactly the same
- Color lookup is six times faster in documents with many layers
- Patch, move and fill, refine edge, quick selection and auto-align do less work for the same result
- Fixed: path blur had no preview since 1.2.1

## 1.3.0 - 2026-12-22

First part of phase 4: things that GIMP does not have yet.

- Quick selection: paint over something and it finds its border
- Refine edge and hair: the exact border of a rough selection or mask, as a selection, a mask, or a new layer without the color of the old background
- Edit shape: every shape remembers how it was made, so its corners, points, size, rotation, fill and outline can be changed later, even after moving, scaling or rotating it with GIMP's tools
- Shapes can have round corners, rotation and an outline from the start
- Vector mask: a mask with the shape of a path that can still be edited; "Update vector masks" makes it again
- Auto-save and recover: copies of the images with unsaved changes every few minutes, without touching your files. It is off until you turn it on
- Focus area opens faster with large photos
- Previews no longer stop following the slider when the first one was slow to load, and the windows of the tools are wider
- Fixed: an error about `gimp-image-set-selected-layers` when no layer was selected, and tools that left no layer selected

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
