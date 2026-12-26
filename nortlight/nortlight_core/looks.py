# SPDX-FileCopyrightText: 2026 Surnight
# SPDX-License-Identifier: GPL-3.0-or-later
"""Look recipes and the maths behind them. No GIMP imports, so it can be unit-tested."""
import colorsys
import json
import math
import os
import random

# key: (label, minimum, maximum, tab)
PARAMS = {
    "exposure":         ("Exposure", -100, 100, "Light"),
    "contrast":         ("Contrast", -100, 100, "Light"),
    "highlights":       ("Highlights", -100, 100, "Light"),
    "shadows":          ("Shadows", -100, 100, "Light"),
    "fade":             ("Faded blacks", 0, 100, "Light"),
    "clarity":          ("Clarity", 0, 100, "Light"),
    "temperature":      ("Temperature", -100, 100, "Color"),
    "tint":             ("Tint (green/magenta)", -100, 100, "Color"),
    "vibrance":         ("Vibrance", -100, 100, "Color"),
    "saturation":       ("Saturation", -100, 100, "Color"),
    "bw":               ("Black and white", 0, 100, "Color"),
    "shadow_hue":       ("Shadow color (°)", 0, 360, "Color"),
    "shadow_amount":    ("Shadow color amount", 0, 100, "Color"),
    "highlight_hue":    ("Highlight color (°)", 0, 360, "Color"),
    "highlight_amount": ("Highlight color amount", 0, 100, "Color"),
    "glow":             ("Glow", 0, 100, "Texture"),
    "grain":            ("Grain", 0, 100, "Texture"),
    "grain_size":       ("Grain size", 0, 100, "Texture"),
    "vignette":         ("Vignette", 0, 100, "Texture"),
}
# The colors of the color mixer: (hue in degrees, sample)
COLORS = {"red": (0, "#e0433a"), "orange": (30, "#ea8a2f"), "yellow": (60, "#e6cf35"), "green": (120, "#4fae4a"),
          "aqua": (180, "#36b5b3"), "blue": (225, "#3f6fe0"), "purple": (275, "#8a4fd6"), "magenta": (315, "#d646b0")}
MIX = {"hue": "Hue", "sat": "Saturation", "lum": "Luminance"}
# Where a look goes. Without a selection, the first one is the whole photo too.
ZONES = {"selection": "The selection", "all": "Whole photo", "subject": "Only the subject", "background": "Only the background"}
PARAMS.update({"%s_%s" % (color, part): (MIX[part], -100, 100, "Mixer") for color in COLORS for part in MIX})
DEFAULTS = {k: 0 for k in PARAMS}
DEFAULTS["grain_size"] = 30

CATEGORIES = ("Social", "Cinema", "Film", "B&W", "Creative")


def _look(category, **params):
    return dict(params, category=category)


LOOKS = {
    # Social: bright and direct
    "Clean and Bright": _look("Social", exposure=14, contrast=12, highlights=-12, shadows=28, vibrance=22, clarity=10),
    "Golden Sand":      _look("Social", temperature=34, contrast=-6, shadows=14, fade=28, highlight_hue=42, highlight_amount=30, saturation=-8),
    "Retro Summer":     _look("Social", temperature=22, contrast=14, fade=36, shadow_hue=330, shadow_amount=24, highlight_hue=48, highlight_amount=36, vignette=22),
    "Pastel":           _look("Social", exposure=14, contrast=-26, fade=34, saturation=-20, shadow_hue=280, shadow_amount=22, highlight_hue=20, highlight_amount=16),
    "Soft Pink":        _look("Social", exposure=8, contrast=-10, fade=22, tint=22, shadow_hue=320, shadow_amount=26, highlight_hue=345, highlight_amount=18, glow=18),
    "Cold Air":         _look("Social", temperature=-28, exposure=8, contrast=8, fade=18, saturation=-14, shadow_hue=205, shadow_amount=24),
    "Coffee":           _look("Social", temperature=20, contrast=12, saturation=-24, fade=20, shadow_hue=24, shadow_amount=34, vignette=26, clarity=14),
    "Vivid Color":      _look("Social", contrast=30, vibrance=48, saturation=8, clarity=22, shadows=10),
    # Cinema
    "Teal and Orange":  _look("Cinema", contrast=26, shadow_hue=192, shadow_amount=52, highlight_hue=30, highlight_amount=46, vibrance=12, vignette=20),
    "Blockbuster":      _look("Cinema", contrast=40, highlights=-20, shadows=-8, saturation=-14, shadow_hue=200, shadow_amount=44, highlight_hue=36, highlight_amount=28, clarity=26, vignette=32, grain=10),
    "Neon Night":       _look("Cinema", contrast=24, temperature=-18, shadow_hue=255, shadow_amount=60, highlight_hue=315, highlight_amount=42, vibrance=34, glow=30, vignette=24),
    "Green Thriller":   _look("Cinema", contrast=28, saturation=-34, tint=-20, shadow_hue=160, shadow_amount=48, highlight_hue=62, highlight_amount=22, vignette=40, grain=14),
    "Desert":           _look("Cinema", temperature=44, contrast=30, highlights=-14, saturation=-10, shadow_hue=28, shadow_amount=30, highlight_hue=44, highlight_amount=46, clarity=24, vignette=26),
    "Bleach Bypass":    _look("Cinema", contrast=52, saturation=-58, clarity=34, highlights=-10, grain=22, vignette=22),
    "Nordic Winter":    _look("Cinema", temperature=-34, contrast=16, saturation=-38, fade=16, shadow_hue=212, shadow_amount=36, vignette=20),
    "Soft Romance":     _look("Cinema", exposure=6, contrast=-10, temperature=16, fade=20, glow=40, highlight_hue=34, highlight_amount=28, grain=8),
    "Day for Night":    _look("Cinema", exposure=-48, contrast=14, temperature=-46, saturation=-32, shadow_hue=222, shadow_amount=40, vignette=42),
    # Film
    "Warm Negative":    _look("Film", temperature=16, contrast=10, highlights=-14, shadows=16, fade=20, shadow_hue=170, shadow_amount=14, highlight_hue=40, highlight_amount=24, grain=22, vibrance=10),
    "Green Negative":   _look("Film", contrast=8, tint=-12, fade=22, saturation=-10, shadow_hue=150, shadow_amount=26, highlight_hue=52, highlight_amount=14, grain=26),
    "Slide Film":       _look("Film", contrast=38, vibrance=30, saturation=12, shadows=-10, shadow_hue=235, shadow_amount=16, grain=8),
    "Instant Photo":    _look("Film", contrast=-8, exposure=6, fade=46, temperature=12, shadow_hue=185, shadow_amount=32, highlight_hue=50, highlight_amount=36, saturation=-14, vignette=30, grain=12),
    "Cross Process":    _look("Film", contrast=42, shadow_hue=215, shadow_amount=66, highlight_hue=66, highlight_amount=62, saturation=14, vignette=24),
    "Expired Roll":     _look("Film", contrast=-14, fade=54, shadow_hue=300, shadow_amount=44, highlight_hue=58, highlight_amount=36, saturation=-20, grain=46, grain_size=55, vignette=28),
    # Black and white
    "Classic B&W":      _look("B&W", bw=100, contrast=24, clarity=16, grain=10),
    "Dramatic B&W":     _look("B&W", bw=100, contrast=66, highlights=-12, clarity=44, vignette=40, grain=24),
    "Matte B&W":        _look("B&W", bw=100, contrast=-6, fade=50, grain=20),
    "Old Sepia":        _look("B&W", bw=100, contrast=8, fade=30, shadow_hue=28, shadow_amount=50, highlight_hue=42, highlight_amount=46, vignette=44, grain=30),
    "Selenium":         _look("B&W", bw=100, contrast=28, shadow_hue=265, shadow_amount=30, highlight_hue=30, highlight_amount=10, clarity=18),
    # Creative
    "Unreal Sunset":    _look("Creative", contrast=18, shadow_hue=275, shadow_amount=74, highlight_hue=26, highlight_amount=78, vibrance=24, glow=26),
    "Cyan and Magenta": _look("Creative", contrast=22, shadow_hue=186, shadow_amount=78, highlight_hue=322, highlight_amount=70, fade=18),
    "Dream":            _look("Creative", exposure=10, contrast=-18, glow=72, fade=26, shadow_hue=255, shadow_amount=34, highlight_hue=335, highlight_amount=26),
    "Enchanted Forest": _look("Creative", exposure=-8, contrast=20, tint=-18, shadow_hue=175, shadow_amount=50, highlight_hue=74, highlight_amount=40, glow=34, vignette=44),
}

# Parameter names used by the Spanish prototype ("Estudio Foto"), to import its saved looks.
LEGACY_KEYS = dict(zip(
    "exposicion contraste luces sombras desvanecido claridad temperatura tinte vibracion saturacion byn "
    "tono_sombras cant_sombras tono_luces cant_luces resplandor grano tam_grano vineta".split(), PARAMS))


def normalize(recipe):
    """Fill in missing parameters and clamp the ones out of range."""
    result = dict(DEFAULTS)
    for key, (_label, low, high, _tab) in PARAMS.items():
        try:
            result[key] = min(high, max(low, float(recipe.get(key, result[key]))))
        except (TypeError, ValueError):
            pass
    return result


def color_of(rgb):
    """The color of the mixer that changes a color (0-1 per channel) the most, or None if it is almost gray."""
    if max(rgb) - min(rgb) < 0.05:
        return None
    hue = colorsys.rgb_to_hsv(*rgb)[0] * 360
    return min(COLORS, key=lambda name: abs((hue - COLORS[name][0] + 180) % 360 - 180))


def load_user_looks(path):
    """Read saved looks. A missing file is not an error; a broken one raises ValueError."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("not a look file")
    looks = {}
    for name, recipe in data.items():
        if isinstance(recipe, dict):
            looks[str(name)] = normalize({LEGACY_KEYS.get(k, k): v for k, v in recipe.items()})
    return looks


def save_user_looks(path, looks):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(looks, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def random_look():
    """A random recipe with rules: related hues and moderate values."""
    hue = random.uniform(0, 360)
    offset = random.choice([150, 180, 180, 210, 30])
    p = dict(DEFAULTS)
    p.update(
        exposure=random.uniform(-10, 14), contrast=random.uniform(-20, 45),
        highlights=random.uniform(-25, 10), shadows=random.uniform(-10, 30),
        fade=max(0, random.uniform(-25, 45)), clarity=max(0, random.uniform(-20, 30)),
        temperature=random.uniform(-30, 35), tint=random.uniform(-12, 12),
        vibrance=random.uniform(-10, 40), saturation=random.uniform(-35, 12),
        shadow_hue=hue, shadow_amount=random.uniform(12, 62),
        highlight_hue=(hue + offset) % 360, highlight_amount=random.uniform(8, 55),
        glow=max(0, random.uniform(-40, 45)), grain=max(0, random.uniform(-20, 32)),
        vignette=max(0, random.uniform(-15, 40)))
    return {k: round(v) for k, v in p.items()}


def tone_curves(params):
    """Turn the light and color sliders into one tone function (0-1 to 0-1) per RGB channel."""
    n = {k: v / 100.0 for k, v in params.items()}

    def tint_vector(hue):
        rgb = colorsys.hls_to_rgb((hue % 360) / 360.0, 0.5, 1.0)
        mean = sum(rgb) / 3.0           # subtract the mean: tint without changing brightness
        return [v - mean for v in rgb]

    shadow, light = tint_vector(params["shadow_hue"]), tint_vector(params["highlight_hue"])
    tint = (n["tint"] * 0.5, -n["tint"], n["tint"] * 0.5)

    def tone(x):
        y = x - 0.85 * n["contrast"] * math.sin(2 * math.pi * x) / (2 * math.pi)
        y += 0.9 * n["shadows"] * x * (1 - x) ** 3
        y += 0.9 * n["highlights"] * x ** 3 * (1 - x)
        # Only the ends: pressing all the tones together took the life out of the midtones.
        return y + n["fade"] * (0.24 * (1 - y) ** 3 - 0.05 * y ** 3)

    def channel(i):
        def fn(x):
            y = tone(x)
            y += 0.40 * n["shadow_amount"] * shadow[i] * (1 - x) ** 2 * (0.35 + 1.6 * x)
            y += 0.34 * n["highlight_amount"] * light[i] * x * (0.3 + 1.7 * (1 - x)) * (0.4 + 0.6 * x)
            y += 0.10 * tint[i] * 4 * x * (1 - x)
            return min(1.0, max(0.0, y))
        return fn
    return [channel(i) for i in range(3)]


def is_identity(fn):
    return all(abs(fn(i / 8.0) - i / 8.0) <= 0.002 for i in range(9))


def light_curve(values):
    """One tone curve from contrast, highlights, shadows, whites and blacks (-100 to 100)."""
    n = {k: v / 100.0 for k, v in values.items()}

    def fn(x):
        y = x - 0.85 * n["contrast"] * math.sin(2 * math.pi * x) / (2 * math.pi)
        y += 0.9 * n["shadows"] * x * (1 - x) ** 3
        y += 0.9 * n["highlights"] * x ** 3 * (1 - x)
        y += 0.22 * n["whites"] * x ** 4
        y += 0.22 * n["blacks"] * (1 - x) ** 4
        return min(1.0, max(0.0, y))
    return fn


def blend_if_curve(shadows, shadow_softness, highlights, highlight_softness):
    """Visibility (0-1) by brightness: hidden below shadows and above highlights, with soft edges."""
    def fn(x):
        up = 1.0 if shadows <= 0 or x >= shadows + shadow_softness else 0.0 if x < shadows else (x - shadows) / shadow_softness
        down = (1.0 if highlights >= 1 or x <= highlights - highlight_softness else 0.0 if x > highlights
                else (highlights - x) / highlight_softness)
        return min(up, down)
    return fn


def filter_gains(rgb, density):
    """Channel gains of a colored glass, scaled so that grays keep their brightness."""
    gains = [1.0 - density * (1.0 - c) for c in rgb]
    brightness = 0.2126 * gains[0] + 0.7152 * gains[1] + 0.0722 * gains[2]
    return [g / brightness for g in gains]


def match_curve(source, target, strength=1.0):
    """Move a channel's mean and spread, each as (mean, deviation), towards another photo's."""
    ratio = min(2.0, max(0.5, target[1] / max(source[1], 0.01)))

    def fn(x):
        matched = (x - source[0]) * ratio + target[0]
        return min(1.0, max(0.0, x + (matched - x) * strength))
    return fn


def smooth_band(a, b, c, d):
    """1 between b and c, 0 below a and above d, with smooth steps between them."""
    def step(x, low, high):
        if high <= low:
            return 1.0 if x >= high else 0.0
        t = min(1.0, max(0.0, (x - low) / (high - low)))
        return t * t * (3 - 2 * t)
    return lambda x: step(x, a, b) * (1.0 - step(x, c, d))
