# Nortlight

**Photo studio tools for GIMP.** Non-destructive looks, adjustment layers and retouching tools for **GIMP 3.2+**, for photographers who are used to Adobe Photoshop and want the same workflow, without generative AI.

![Looks lab window](docs/looks-lab.png)

## Features

Everything lives in the **Nortlight** menu.

| Menu | What you get |
| --- | --- |
| **Looks lab** | 32 looks (social, cinema, film, black and white, creative) previewed on your own photo, 19 sliders, a random look generator, and your own saved looks |
| **Adjustment layer** | Curves, levels, exposure, shadows and highlights, vibrance, hue and saturation, color balance, temperature, channel mixer, black and white, duotone, plus light, clarity, dehaze, photo filter, black and white by color, gradient map, match color, selective color and `.cube` LUTs, with a live preview |
| **Layers** | Color, gradient and pattern fill layers, clipping masks, Blend If |
| **Retouch** | Frequency separation, dodge and burn, high pass sharpening, stamp visible |
| **Effects** | Halation, Orton effect, background blur, light leak, cinema bars, double exposure |
| **Apply look to a folder** | Exports JPG copies to a subfolder; your originals are never touched |

![The 32 looks](docs/looks.jpg)

## Install

You need GIMP 3.2 or later. Developed on Linux and tested with GIMP 3.2.2.

**Linux (Flatpak or distribution package)**

```bash
git clone https://github.com/MillerMora/nortlight.git
cd nortlight
./install.sh
```

Then restart GIMP. To remove it: `./install.sh --uninstall`.

**Windows and macOS (not tested yet)**

Copy the `nortlight` folder into the plug-ins folder listed in *Edit > Preferences > Folders > Plug-ins*, and restart GIMP. Reports are welcome.

## How it works

Each look is a layer group in *Pass Through* mode with filters on it, so your photo is never modified.

- **Strength:** change the opacity of the group. Looks with grain add it as a separate layer.
- **Only part of the photo:** make a selection first, or paint black on the group's mask.
- **Edit a value:** click the **fx** icon of the layer.
- **Keep the transparent "base" layer** inside the group: it gives the mask its size.

Save your work as `.xcf` to keep everything editable.

## Known limits

- RGB images only.
- Dehaze, color lookup, Blend If, selective color and black and white by color read the photo when you apply them. If you change the layers below, apply them again.
- Selective color is close to Photoshop's but not identical: GIMP blends partly affected colors in linear light.
- A look on a 24 MP photo took 7 to 18 seconds on a 2-core machine. Stacking two heavy looks took almost a minute.

## Languages

The plug-in follows the language set in GIMP. It includes Brazilian Portuguese, Chinese (Simplified), French, German, Italian, Japanese, Russian and Spanish. In any other language it reuses the words GIMP has already translated and shows the rest in English.

The translations have not been reviewed by native speakers yet. [Corrections and new languages](CONTRIBUTING.md#translations) are very welcome.

## Roadmap

See [ROADMAP.md](ROADMAP.md) for what is coming.

## License

[GPL v3 or later](LICENSE). Copyright 2026 Surnight.

You can use Nortlight for anything, including paid work, and the photos you edit are yours. If you distribute it, changed or not, you must share the source code under the same license.

---

Not affiliated with or endorsed by the GIMP project or Adobe. Photoshop is a trademark of Adobe. Sample photo: *Chelsea* by Stéfan van der Walt (CC0), from scikit-image.
