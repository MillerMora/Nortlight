# Nortlight

**Photo studio tools for GIMP.** Non-destructive looks, adjustment layers and retouching tools for **GIMP 3.2+**, for photographers who are used to Adobe Photoshop and want the same workflow, without generative AI.

![Looks lab window](docs/looks-lab.png)

## Features

Everything lives in the **Nortlight** menu.

| Menu | What you get |
| --- | --- |
| **Looks lab** | 32 looks (social, cinema, film, black and white, creative) previewed on your own photo, 19 sliders, a mixer for the hue, saturation and luminance of eight colors, a random look generator, and your own saved looks. On the whole photo, only on the subject or only on the background |
| **Adjustment layer** | Curves, levels, exposure, shadows and highlights, vibrance, hue and saturation, color balance, temperature, channel mixer, black and white, duotone, plus light, clarity, dehaze, photo filter, black and white by color, gradient map, match color, selective color, automatic tone, contrast and color, and `.cube` LUTs, with a live preview. Also brings back the adjustment layers of a PSD file, which GIMP opens empty |
| **Layers** | Layer styles, layer comps, color, gradient and pattern fill layers, clipping masks, vector masks, mask properties, photo frames, Apply Image, Blend If |
| **Text** | Warp text, text on a path, text styles, find and replace, fit to an area, placeholder text, glyphs, OpenType features, editable text from PSD files |
| **Shapes** | 13 vector shapes that can be edited later, and unite, subtract, intersect or exclude |
| **Selection** | Color range (highlights, midtones, shadows, skin, colors), focus area (what is in focus, or what is blurred), quick selection, refine edge for hair, calculations, single row or column. **Remove background**, **select subject**, **select object**, **select sky** and **select parts of a person** (skin, hair, clothes, eyes, lips, teeth) find things by themselves |
| **Retouch** | Puppet warp, **patch and spot healing** (a click on each blemish), **smooth skin** that keeps its pores, **liquify face** (eyes, nose, mouth, jaw and more, with sliders), move and fill, frequency separation, dodge and burn, sponge, smart sharpen, high pass sharpening, erase a color, paint back the original, stamp visible, **reduce noise** |
| **Combine photos** | **Merge exposures** (HDR with a natural look, also with photos taken by hand), auto-align layers, focus stacking, image stacks (median, mean, lightest, darkest) |
| **Effects** | **Replace sky** with the one of another photo of yours, **blur behind the subject**, **depth blur**, halation, Orton effect, background blur, path blur, light leak, cinema bars, double exposure |
| **Artboards** | Several canvases in one image, with common sizes for social media, video and paper. Resize, arrange, and export each one as PNG, JPG or WebP, or all of them as a PDF |
| **Workflow** | **Straighten** (horizons and buildings that lean, by itself or with lines drawn by hand), **content-aware scale** (another shape for the photo, without squashing the people in it), **enlarge photo**, timeline (animations as GIF, WebP or PNG files), actions (also on a folder), snapshots, templates from a `.csv` table, perspective crop, export at several sizes, export each layer to its own file, contact sheet, print inks and CMYK files, guide layouts, compare with the original |
| **Auto-save and recover** | Copies of the images with unsaved changes every few minutes. Off until you tick the box in *Nortlight > Auto-save and recover*; your own files are never touched |
| **Apply look to a folder** | Exports JPG copies to a subfolder; your originals are never touched |

![The 32 looks](docs/looks.jpg)

![Layer styles, warped text and text on a path](docs/design.jpg)

## Install

You need **GIMP 3.2 or later**. Close GIMP first, and open it again when you finish: there is a new **Nortlight** menu.

**Windows**

Download `Nortlight-…-setup.exe` from the [latest release](https://github.com/MillerMora/Nortlight/releases/latest) and open it. It does not ask for an administrator, and you can remove it from *Settings > Apps*.

The installer is not signed, because a certificate costs money every year, so Windows may show a blue warning: choose *More info* and *Run anyway*. If you prefer, this line in PowerShell does the same without the warning:

```powershell
irm https://raw.githubusercontent.com/MillerMora/Nortlight/main/install.ps1 | iex
```

**macOS and Linux**

Paste this line in a terminal. It works with GIMP from Flatpak, Snap, AppImage or your distribution, and with the one for macOS. All of them on Linux use the same folder, `~/.config/GIMP/3.2/plug-ins`:

```bash
curl -fsSL https://raw.githubusercontent.com/MillerMora/Nortlight/main/install.sh | sh
```

To remove it, change the end to `| sh -s -- --uninstall`.

**By hand, on any system**

Download `nortlight.zip` from the [latest release](https://github.com/MillerMora/Nortlight/releases/latest), and unpack it in the plug-ins folder of *Edit > Preferences > Folders > Plug-ins*. On macOS and Linux, use `nortlight.tar.gz`, so that `nortlight.py` stays executable.

**Update**: do the same again. Your saved looks, styles and actions are kept.

Each version is tested by installing it and using its tools in GIMP on Windows, macOS and Linux: Flatpak, Snap, AppImage, and the packages of Arch, Debian, Ubuntu, Fedora and openSUSE. GIMP from the Microsoft Store has not been tested. On openSUSE, also install `gimp-plugin-python3`: GIMP leaves it out there, and the installer tells you.

## Which selection tool to use

| You want to select | Tool |
| --- | --- |
| Who or what the photo is about | *Select subject*, or *Remove background* to have it already cut out |
| One thing in particular, such as a cup on a table | *Select object* |
| An area that is not an object, such as part of a wall | *Quick selection* |
| What is in focus, or what is blurred | *Focus area* |
| A color or a tone, wherever it is | *Color range* |
| A better border for a selection that you already have, also through hair | *Refine edge and hair* |

## How it works

Each look is a layer group in *Pass Through* mode with filters on it, so your photo is never modified.

- **Strength:** change the opacity of the group. Looks with grain add it as a separate layer.
- **Only part of the photo:** choose the subject or the background in the lab, make a selection first, or paint black on the group's mask.
- **Edit a value:** click the **fx** icon of the layer.
- **Keep the transparent "base" layer** inside the group: it gives the mask its size.

Save your work as `.xcf` to keep everything editable.

## Known limits

- RGB images only.
- Dehaze, color lookup, Blend If, selective color and black and white by color read the photo when you apply them. If you change the layers below, apply them again.
- Selective color is close to Photoshop's but not identical: GIMP blends partly affected colors in linear light.
- Warped text and text on a path are vector layers. The original text stays hidden below: edit it, and use the tool again to update the result.
- Warped text takes one color: the one of most of its letters.
- *Focus area* measures how sharp each part is: it does not know what things are. Smooth areas have no detail to measure, so some need a brush stroke.
- *Everything in focus* can leave out a blue sky, but not a gray sky or a sunset.
- Actions record Nortlight's own tools and the filters of a layer. GIMP does not let a plug-in record its menus or brushes.
- Joined shapes are traced again, so their curves are very close to the originals but not identical.
- *Patch and spot healing* and *Move and fill* copy another area of the photo. They work best on textures such as skin, sky, grass or wood, and worse on tall areas with little free background around them. For a spot next to a marked edge, use a brush just a little larger than the spot.
- *Merge exposures* works with 2 to 9 photos of the same size. What moved comes from only one of them, so there it has less detail in the highlights or in the shadows, and something very similar to its background can still look double. Three photos of 30 MP take about 50 seconds on a 2-core machine.
- *Replace sky*: very thin things in front of the sky, such as a wire fence, can disappear with the old one, and a bit of the old sky can stay in the corners behind a railing. The brush helps. The reflection of the sky in water does not change. A 24 MP photo takes about 15 seconds on a 2-core machine.
- *Smooth skin* also works without its download: then it finds the skin only by its color, and wood, sand or an orange wall can have the same one. A short stroke over the skin, or a selection made before, says which one counts.
- *Select parts of a person* works best when the person takes a good part of the photo. In a group seen from far, hair and clothes are less exact, and the brush corrects them. It finds up to 12 faces.
- *Liquify face* needs to see the face: it does not find one from the side or almost covered. Glasses move with the eyes, and very strong settings can bend them. The smaller the face, the less exact the eyes and the lips.
- *Straighten* needs straight lines. Without them it cannot know how the camera was held, and a tower that is narrower at the top, or a shore that goes away, can look like something that leans: use *Lines by hand* there. A strong correction stretches one end of the photo, which looks less sharp.
- *Content-aware scale* stretches areas instead of removing lines of pixels: what is upright or level stays straight, but a slanted line can bend a little outside of what is protected. When the subject takes almost the whole photo, there is nothing to take from: the window says so, and cropping is better.
- *Export layers* saves each layer by itself. An adjustment that is over several of them is not seen in the files.
- Thirteen tools use small neural networks that run on your computer, without an account or prompts, and without sending your photos anywhere: *Remove background*, *Select subject*, *Content-aware scale* and *Blur behind the subject* (60 MB), *Select object* (11 MB, already in those 60), *Depth blur* (26 MB), *Select sky* and *Replace sky* (2.3 MB), *Reduce noise* (1.7 MB), *Enlarge photo* (3.7 MB), *Select parts of a person* and *Smooth skin* (8.3 MB, and the one of the next tool) and *Liquify face* (2.8 MB). Nortlight asks before downloading each one, only once, and what runs them comes with the first (6 to 8 MB to download, about 22 MB on the disk). *Nortlight > Downloaded files* shows what they take and deletes them. They work on Windows, macOS 13 or later and Linux with common processors.
- *Remove background*, *Select subject* and *Blur behind the subject* may miss an arm or keep part of the background. With several people or things, they choose by themselves. A box, a click or a brush stroke in the same window corrects it. They also work without the download: then the subject is found from its color, place and sharpness, which is less exact and needs some brush strokes.
- *Reduce noise* takes about 50 seconds for a 24 MP photo on a 2-core machine, and very strong settings erase fine texture. *Enlarge photo* takes about 15 seconds for each megapixel, or half of that to make it 2 times larger, and sharpens what is there: it cannot know what a blurred face or letter was. Its result, made small again, is the original photo.
- *Depth blur* guesses the distance from a single photo, so reflections and glass can confuse it.
- Quick selection and refine edge work by color: where hair and background look alike, for example dark hair over a shadow, some background may stay.
- After you edit the path of a vector mask, use *Update vector masks*. GIMP does not tell a plug-in that a path has changed.
- Mask properties are not live filters, which GIMP does not have for masks: the layer remembers the painted mask, and each change starts from it. If you paint on the mask later, that becomes the new start.
- Puppet warp makes a new layer, and the original stays hidden below. To change the pins, start again from the original. A whole 24 MP photo takes about 12 seconds; a cutout takes less, because empty areas are skipped.
- GIMP's text tool forgets the OpenType options when you edit the text. Open *OpenType features* again and accept: Nortlight remembers them.
- GIMP works in RGB, so CMYK is a last step: *Separate inks* shows what each ink prints, and *Save for print* writes a TIFF or JPEG file with a print profile. You cannot paint on the inks. Ask your print shop for its profile.
- A plug-in cannot act while you paint, so a mixer brush and stronger stroke smoothing are not possible.
- Text from a PSD needs a file saved by Photoshop: other programs save texts as pixels. Fonts that you do not have are replaced, and the window tells you which ones. Rotated and warped texts are written straight, so they stay hidden next to their original picture.
- Adjustment layers from a PSD: curves, levels, brightness and contrast, exposure, invert, posterize, threshold, gradient map, color balance, vibrance, photo filter and simple changes of hue and saturation come back as filters that you can edit. Black and white, channel mixer, selective color, color lookup and the rest of hue and saturation do not exist in GIMP in the same way: they come back as a layer with Photoshop's colors, which does not follow later changes below it. Compared with pictures saved by Photoshop, most differ by less than 1 level of 255; the modern brightness and contrast by 3 on average. Color balance, vibrance and photo filter are GIMP's own version. Only RGB files. A 24 MP file with 16 adjustments takes about a minute and a half on a 2-core machine.
- An artboard is a group with a mask and a layer of paper that says where it is. Do not delete the paper. The canvas of GIMP covers all of them, so export them with *Export artboards*.
- When a text, a shape or a drawing changes between frames, the timeline keeps its old version as one more layer, hidden, called *(earlier frames)*. Do not delete it: the frames that show it need it. To correct something in all the frames, change it and press *Use changes in every frame*. GIF files have 256 colors; WebP looks better and takes less space. With about 50 layers the window takes about 10 seconds to open.
- Auto-save stops GIMP for a moment while it writes: 0.7 seconds for a 24 MP image with 4 layers. With heavy images it saves less often.
- In a document with more than 8 layers, previews leave out what is above the selected layer.
- Spell check is not included: the Flatpak version of GIMP has no dictionaries that a plug-in could use.
- A look on a 24 MP photo took 7 to 18 seconds on a 2-core machine. Stacking two heavy looks took almost a minute.

## Languages

The plug-in follows the language set in GIMP. It includes Brazilian Portuguese, Chinese (Simplified), French, German, Italian, Japanese, Russian and Spanish. In any other language it reuses the words GIMP has already translated and shows the rest in English.

The translations have not been reviewed by native speakers yet. [Corrections and new languages](CONTRIBUTING.md#translations) are very welcome.

## Roadmap

See [ROADMAP.md](ROADMAP.md) for what is coming.

## License

[GPL v3 or later](LICENSE). Copyright 2026 Surnight.

You can use Nortlight for anything, including paid work, and the photos you edit are yours. If you distribute it, changed or not, you must share the source code under the same license.

*Remove background* and its related tools download [U²-Net](https://github.com/xuebinqin/U-2-Net) (Apache 2.0), by Xuebin Qin and others, in the ONNX version of [rembg](https://github.com/danielgatis/rembg), and [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT), by Microsoft. The one that finds the sky is a small U²-Net trained by [xiongzhu666](https://github.com/xiongzhu666/Sky-Segmentation-and-Post-processing) (MIT), in another file format. The other networks come from [EfficientSAM](https://github.com/yformer/EfficientSAM) (Apache 2.0), [Depth Anything V2 Small](https://github.com/DepthAnything/Depth-Anything-V2) (Apache 2.0), [FFDNet](https://github.com/cszn/KAIR) (MIT), [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (BSD 3-Clause) and [2xNomosUni_compact_multijpg_ldl](https://github.com/Phhofm/models/releases/tag/2xNomosUni_compact_multijpg_ldl) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), by Philip Hofmann, stored with fewer digits. The ones that find faces and the parts of a person are from [MediaPipe](https://github.com/google-ai-edge/mediapipe) (Apache 2.0), by Google, in another file format; the branch [networks](https://github.com/MillerMora/Nortlight/tree/networks) has all of them and says how they were prepared. None of them is part of the plug-in.

---

Not affiliated with or endorsed by the GIMP project or Adobe. Photoshop is a trademark of Adobe. Sample photo: *Chelsea* by Stéfan van der Walt (CC0), from scikit-image.
