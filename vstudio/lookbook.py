"""Look preview: your real frames through every look, side by side, in seconds instead of a full render.

Each frame is prepared the way a render prepares it (HDR tone-mapping, colour + exposure matching to the hero
clip, clarity), then graded with each look exactly as `finish` grades it (same 3D LUTs, same strength).
Grain, glow and leaks are left out: at preview size they hide the colour, which is the thing being judged.
"""
import os
import subprocess

from . import filmlook, look
from .util import StudioError, tonemap_filters, to_rgb

W, H = 324, 576                   # 9:16 thumbnails: big enough to judge colour, small enough to be instant
COLUMNS = ("as shot", "natural", "golden", "luxe", "print", "noir")
WRAP = 8                          # looks per row when one frame is shown against many looks


def pick_frames(clips, n=4):
    """Heroes first, then the best clips; one frame each, from the clip's best moment if known, else 40% in."""
    order = sorted(clips, key=lambda c: (not c.hero, -c.quality, c.name.lower()))
    out = []
    for c in order[:n]:
        t = 0.0
        if c.kind == "video":
            from .analyze import best_window
            t = best_window(c, 1.0, 0.3, 0.3) + 0.5 if c.analysis.get("ok") else c.duration * 0.4
            t = min(max(0.0, t), max(0.0, c.duration - 0.1))
        out.append((c, t))
    return out


def _frame(c, t, ctx, cache):
    """One prepared RGB frame (W x H, 16-bit PNG) of clip c at t."""
    path = os.path.join(cache, f"{c.id}-{t:.2f}.png")
    vf = tonemap_filters(getattr(c, "transfer", "")) + [f"scale={W}:{H}:force_original_aspect_ratio=increase",
                                                         f"crop={W}:{H}", "setsar=1"]
    gains = ctx.get("gains", {}).get(c.id)
    if gains:
        vf += [to_rgb("gbrp"), f"colorchannelmixer=rr={gains[0]}:gg={gains[1]}:bb={gains[2]}"]
    curve = ctx.get("curves", {}).get(c.id)
    if curve:
        vf += [to_rgb("gbrp"), f"curves=all='{curve}'"]
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"]
    args += ["-ss", f"{t:.3f}"] if c.kind == "video" else []
    p = subprocess.run(args + ["-i", c.path, "-vf", ",".join(vf + [to_rgb("rgb48le")]), "-frames:v", "1", path],
                       capture_output=True, text=True)
    if p.returncode or not os.path.exists(path):
        raise StudioError(f"couldn't read a frame from {c.name}: {p.stderr.strip()[:160]}")
    return path


def _grade(src, dst, column, brand, cache):
    vf = list(look.detail_filters(brand))
    looks = filmlook.all_looks(brand.root)
    if column in looks:
        cube = filmlook.cube_path(column, brand.GRADE_STRENGTH, cache, looks[column])
        vf += [to_rgb("gbrp16le"), f"lut3d=file='{cube}':interp=tetrahedral"]
    elif column not in ("as shot",):
        from .finish import GRADES
        vf += list(GRADES.get(column, []))
    vf.append("vignette=angle=PI/5" if brand.VIGNETTE and column != "as shot" else "null")
    p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", src, "-vf", ",".join(vf + [to_rgb("rgb24")]),
                        "-frames:v", "1", dst], capture_output=True, text=True)
    if p.returncode:
        raise StudioError(f"look {column} failed: {p.stderr.strip()[:160]}")
    return dst


def columns(brand, only=None, pack=None):
    """Which looks to compare. only: exact names; pack: that pack's looks. Always 'as shot' and the brand's current
    grade, so there's something to compare against."""
    from .extras import pack_of_looks
    every = filmlook.all_looks(brand.root)
    if only:
        unknown = [x for x in only if x not in every and x not in ("as shot", brand.GRADE)]
        if unknown:
            raise ValueError(f"unknown look(s): {', '.join(unknown)}")
        cols = ["as shot"] + [x for x in only if x != "as shot"]
    elif pack:
        owner = pack_of_looks(brand.root)
        mine = [k for k in every if owner.get(k) == pack]
        if not mine:
            raise ValueError(f"no looks from a pack called {pack!r}")
        cols = ["as shot"] + mine
    else:
        cols = list(COLUMNS) + [k for k in every if k not in COLUMNS]                    # + extras packs' looks
    if brand.GRADE not in cols and brand.GRADE not in ("none", ""):
        cols.insert(1, brand.GRADE)                     # the brand's current grade, so you compare against it
    return cols


def sheet(frames, brand, cache, out, ctx=None, on_tile=None, cols=None):
    """Grid PNG: one row per frame, one column per look. The brand's current choice is outlined in gold."""
    from PIL import Image, ImageDraw, ImageFont
    os.makedirs(cache, exist_ok=True)
    ctx = ctx or {}
    cols = cols or columns(brand)
    pad, head = 10, 40
    # one frame and many looks: wrap into rows of WRAP, each tile labelled; otherwise frames down, looks across
    wrap = len(frames) == 1 and len(cols) > WRAP
    if wrap:
        ncols, nrows, lab = WRAP, -(-len(cols) // WRAP), 34
        grid = Image.new("RGB", (pad + ncols * (W + pad), pad + nrows * (H + lab + pad)), (16, 14, 12))
    else:
        grid = Image.new("RGB", (pad + len(cols) * (W + pad), head + len(frames) * (H + pad)), (16, 14, 12))
    d = ImageDraw.Draw(grid)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 18)
    except OSError:
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
        except OSError:
            font = ImageFont.load_default()
    current = brand.GRADE if brand.GRADE not in ("none", "") else "as shot"
    label = lambda col: (col + ("  ← now" if col == current else ""),                       # noqa: E731
                         (245, 166, 35) if col == current else (230, 226, 220))
    if not wrap:
        for j, col in enumerate(cols):
            text, fill = label(col)
            d.text((pad + j * (W + pad) + 4, 12), text, fill=fill, font=font)
    for i, (c, t) in enumerate(frames):
        src = _frame(c, t, ctx, cache)
        for j, col in enumerate(cols):
            tile = _grade(src, os.path.join(cache, f"{c.id}-{t:.2f}-{col}.png"), col, brand, cache)
            if wrap:
                r, k = divmod(j, WRAP)
                x, y = pad + k * (W + pad), pad + r * (H + lab + pad) + lab
                text, fill = label(col)
                d.text((x + 4, y - lab + 6), text, fill=fill, font=font)
            else:
                x, y = pad + j * (W + pad), head + i * (H + pad)
            grid.paste(Image.open(tile).convert("RGB"), (x, y))
            if col == current:
                d.rectangle([x - 3, y - 3, x + W + 2, y + H + 2], outline=(245, 166, 35), width=3)
            if on_tile:
                on_tile(f"{c.name} · {col}")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    grid.save(out, optimize=True)
    return out, cols
