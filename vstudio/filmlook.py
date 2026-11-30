"""Film look engine: each look is a 3D LUT built from a small colour pipeline, not a stack of eq filters.

  sRGB → linear → exposure / white balance → filmic tone curve (soft highlight roll-off, no clipping)
       → print-style saturation (rich mids, calmer shadows and highlights) → hue work (honey gold, skin kept)
       → split toning (cool shadows, warm highlights) → print S-curve with a slight matte toe → sRGB

Applied by ffmpeg in 16-bit RGB with tetrahedral interpolation, so gradients (skies, honey, skin) don't band.
GRADE_STRENGTH blends with the untouched image. Old GRADE values (warm, cool, film, mono, punch) still work.
"""
import os

from .util import hkey

VERSION = 2
SIZE = 33

#                 exposure  wb(r,g,b)           contrast sat  sat_hi sat_sh gold  shadow tint          highlight tint       matte mono
LOOKS = {
    "golden":  dict(ev=0.10, wb=(1.04, 1.0, 0.92), con=1.10, sat=1.06, shi=0.80, ssh=0.85, gold=0.16,
                    tsh=(-0.015, 0.0, 0.02), thi=(0.03, 0.012, -0.03), matte=0.02, mono=False),
    "luxe":    dict(ev=0.05, wb=(1.0, 1.0, 1.0), con=1.04, sat=0.94, shi=0.75, ssh=0.85, gold=0.05,
                    tsh=(0.0, 0.0, 0.006), thi=(0.006, 0.004, 0.0), matte=0.035, mono=False),
    "print":   dict(ev=0.0, wb=(1.02, 1.0, 0.97), con=1.14, sat=1.0, shi=0.70, ssh=0.75, gold=0.12,
                    tsh=(-0.02, 0.006, 0.025), thi=(0.025, 0.01, -0.015), matte=0.045, mono=False),
    "noir":    dict(ev=0.0, wb=(1.0, 1.0, 1.0), con=1.28, sat=0.0, shi=1.0, ssh=1.0, gold=0.0,
                    tsh=(0.0, 0.0, 0.008), thi=(0.006, 0.004, 0.0), matte=0.015, mono=True),
    "natural": dict(ev=0.0, wb=(1.0, 1.0, 1.0), con=1.03, sat=1.03, shi=0.85, ssh=0.92, gold=0.0,
                    tsh=(0.0, 0.0, 0.0), thi=(0.0, 0.0, 0.0), matte=0.0, mono=False),
}


def _srgb_to_lin(x):
    import numpy as np
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb(x):
    import numpy as np
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def _filmic(x, peak=1.0, knee=0.6):
    """Highlight shoulder on display-referred light: untouched below the knee, then a smooth roll-off that lands
    the brightest possible value (peak, after exposure/white-balance gains) exactly on white — so warmer or
    brighter looks never clip the jar's highlights, and with no gain it is the identity."""
    import numpy as np
    if peak <= 1.0:
        return np.clip(x, 0, 1)
    a = ((peak - knee) / (1 - knee) - 1) / (peak - knee)
    over = np.maximum(x - knee, 0)
    return np.where(x < knee, x, knee + over / (1 + a * over))


def _hue(rgb):
    """Hue in degrees (0..360) and HSV-style saturation, vectorised."""
    import numpy as np
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = rgb.max(-1), rgb.min(-1)
    d = mx - mn + 1e-9
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
    return h, d / (mx + 1e-9)


def transform(rgb, p, strength=1.0):
    """The look on an array of sRGB values in 0..1 (any shape …×3)."""
    import numpy as np
    x = np.asarray(rgb, np.float64)
    gain = (2 ** p["ev"]) * np.array(p["wb"])
    lin = _srgb_to_lin(x) * gain
    y = _lin_to_srgb(_filmic(lin, peak=float(gain.max())))
    luma = y @ np.array([0.2126, 0.7152, 0.0722])
    if p["mono"]:                                            # red-filter black & white: skin glows, skies deepen
        y = np.repeat((y @ np.array([0.45, 0.42, 0.13]))[..., None], 3, -1)
        luma = y[..., 0]
    else:
        # print saturation: full in the mids, calmer in deep shadows and near white
        w_hi = np.clip((luma - 0.65) / 0.35, 0, 1)
        w_sh = np.clip((0.25 - luma) / 0.25, 0, 1)
        s = p["sat"] * (1 - w_hi * (1 - p["shi"])) * (1 - w_sh * (1 - p["ssh"]))
        # honey / amber / gold (hue 25–55°) gets richer; skin (hue 10–25°, low sat) is protected
        h, hs = _hue(y)
        gold = np.clip(1 - np.abs(h - 40) / 20, 0, 1) * np.clip(hs * 2, 0, 1)
        s = s * (1 + p["gold"] * gold)
        y = luma[..., None] + (y - luma[..., None]) * s[..., None]
        y = y + gold[..., None] * p["gold"] * 0.03 * np.array([1.0, 0.55, -0.2])    # warm the gold a touch
    # split toning
    sh = np.clip(1 - luma / 0.5, 0, 1)[..., None] ** 2
    hi = np.clip((luma - 0.5) / 0.5, 0, 1)[..., None] ** 2
    y = y + sh * np.array(p["tsh"]) + hi * np.array(p["thi"])
    # print contrast: S-curve around 0.45 with a lifted toe (matte)
    c = p["con"]
    y = np.clip(y, 0, 1)
    y = np.where(y < 0.45, 0.45 * (y / 0.45) ** c, 1 - 0.55 * ((1 - y) / 0.55) ** c)
    y = p["matte"] + y * (1 - p["matte"])
    y = np.clip(y, 0, 1)
    return x + (y - x) * strength


def all_looks(root):
    """Built-in looks plus any installed from extras packs."""
    from .extras import looks
    return {**LOOKS, **looks(root, LOOKS)} if root else dict(LOOKS)


def cube_path(look, strength, cache_dir, params=None):
    """Write (once) and return the .cube for a look at a strength."""
    import numpy as np
    p = params or LOOKS[look]
    key = hkey(look, round(strength, 3), sorted(p.items()), VERSION, SIZE)
    path = os.path.join(cache_dir, "luts", f"{look}-{key}.cube")
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    g = np.linspace(0, 1, SIZE)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")        # .cube order: red varies fastest
    grid = np.stack([r, gg, b], -1).reshape(-1, 3)
    out = transform(grid, p, strength)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(f'TITLE "studio {look}"\nLUT_3D_SIZE {SIZE}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n')
        for row in out:
            f.write(f"{row[0]:.6f} {row[1]:.6f} {row[2]:.6f}\n")
    os.replace(tmp, path)
    return path
