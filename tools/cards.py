#!/usr/bin/env python3
"""Intro/outro artwork for make-video.sh (Pillow). make-video.sh animates the output with ffmpeg.

  cards.py tagline --text "Raw · Pure · Libyan" --out t.png [--font F] [--color #FFF]
  cards.py outro   --out card.png --bg blur:last.png|#111111|bg.jpg --logo logo.png \
                   --assets "a.png|b.jpg" --cta "Order yours today" --lines "site.com|@handle" \
                   [--font F --font-heavy H --accent #F5A623]
"""
import argparse
import os

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1920
U = 1920          # type unit: frame height for portrait, scaled up for landscape


def set_size(w, h):
    global W, H, U
    W, H = w, h
    U = h if h >= w else int(h * 1.45)


WEIGHT_AXIS = {"thin": 100, "extralight": 200, "light": 300, "regular": 400, "medium": 500,
               "semibold": 600, "bold": 700, "extrabold": 800, "black": 900}


def load_font(spec, size, fallbacks=("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                                     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
    """spec = 'path' or 'path#Instance' (variable fonts, e.g. PlayfairDisplay[wght].ttf#SemiBold)."""
    for s in (spec,) + tuple(fallbacks):
        if not s:
            continue
        path, _, inst = s.partition("#")
        if not os.path.exists(path):
            continue
        try:
            f = ImageFont.truetype(path, size)
        except Exception:
            continue
        if inst:
            try:
                f.set_variation_by_name(inst)
            except Exception:
                try:
                    axes = f.get_variation_axes()
                    f.set_variation_by_axes([WEIGHT_AXIS.get(inst.lower().replace(" ", ""), 400)] +
                                            [a.get("default", 0) for a in axes[1:]])
                except Exception:
                    pass
        f.spec = s
        return f
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def font(path, size):
    return load_font(path, size)


def rgba(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


def spaced(text, tracking):
    """Letter-spaced caps the way the logo sets HONEY: thin spaces scaled by tracking."""
    if tracking <= 0:
        return text
    gap = " " * max(1, int(round(tracking * 4)))
    return gap.join(text) if tracking >= 0.2 else text


def centered_text(img, text, y, f, fill, shadow=True, max_w=0.86):
    d = ImageDraw.Draw(img)
    while d.textlength(text, font=f) > W * max_w and getattr(f, "spec", None) and f.size > 20:   # shrink to fit
        f = font(f.spec, int(f.size * 0.92))
    w = d.textlength(text, font=f)
    x = (W - w) / 2
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((x + 3, y + 5), text, font=f, fill=(0, 0, 0, 180))
        img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
    d.text((x, y), text, font=f, fill=fill)
    asc, desc = f.getmetrics()
    return y + asc + desc


def cover(im):
    return ImageOps.fit(im.convert("RGB"), (W, H), Image.LANCZOS).convert("RGBA")


def tagline(a):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    centered_text(img, spaced(a.text.upper() if a.tracking >= 0.2 else a.text, a.tracking), int(H * 0.60),
                  font(a.font, U // 46), rgba(a.color))
    img.save(a.out)


def outro(a):
    # background
    if a.bg.startswith("blur:"):
        bg = cover(Image.open(a.bg[5:])).filter(ImageFilter.GaussianBlur(28))
        bg = ImageEnhance.Brightness(bg).enhance(0.45)
    elif a.bg.startswith("#"):
        bg = Image.new("RGBA", (W, H), rgba(a.bg))
    else:
        bg = ImageEnhance.Brightness(cover(Image.open(a.bg))).enhance(0.55)
    img = bg.convert("RGBA")

    assets = [p for p in (a.assets or "").split("|") if p and os.path.exists(p)][:3]
    y = int(H * (0.14 if assets else 0.28))

    if a.logo and os.path.exists(a.logo):
        lg = Image.open(a.logo).convert("RGBA")
        lw = int(min(W, H * 0.75) * (0.40 if assets else 0.55))
        lg = lg.resize((lw, max(1, int(lg.height * lw / lg.width))), Image.LANCZOS)
        img.alpha_composite(lg, ((W - lg.width) // 2, y))
        y += lg.height + int(H * 0.04)

    if assets:   # product shots in a row with rounded corners + soft shadow
        gap = 36
        tile_w = int((min(W, H * 1.2) * 0.86 - gap * (len(assets) - 1)) / len(assets))
        tile_h = min(int(tile_w * 1.25), int(H * 0.34))
        x = (W - (tile_w * len(assets) + gap * (len(assets) - 1))) // 2
        for p in assets:
            tile = ImageOps.fit(Image.open(p).convert("RGBA"), (tile_w, tile_h), Image.LANCZOS)
            mask = Image.new("L", tile.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, tile_w, tile_h), radius=28, fill=255)
            sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle((x + 6, y + 14, x + tile_w + 6, y + tile_h + 14), radius=28, fill=(0, 0, 0, 160))
            img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)))
            img.paste(tile, (x, y), mask)
            x += tile_w + gap
        y += tile_h + int(H * 0.05)
    else:
        y = max(y, int(H * 0.58))

    if a.cta:
        y = centered_text(img, a.cta, y, font(a.font_heavy, U // 22), (255, 255, 255, 255)) + int(H * 0.012)
        d = ImageDraw.Draw(img)                                   # accent rule under the CTA
        d.rounded_rectangle(((W - 140) // 2, y, (W + 140) // 2, y + 8), radius=4, fill=rgba(a.accent))
        y += int(H * 0.035)
    for line in [l for l in (a.lines or "").split("|") if l.strip()]:
        y = centered_text(img, line.strip(), y, font(a.font, U // 40), (235, 235, 235, 255)) + int(H * 0.008)

    img.convert("RGB").save(a.out)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tagline")
    t.add_argument("--text", required=True); t.add_argument("--out", required=True)
    t.add_argument("--font", default=""); t.add_argument("--color", default="#FFFFFF")
    t.add_argument("--tracking", type=float, default=0.0)
    o = sub.add_parser("outro")
    o.add_argument("--out", required=True); o.add_argument("--bg", default="#111111")
    o.add_argument("--logo", default=""); o.add_argument("--assets", default="")
    o.add_argument("--cta", default=""); o.add_argument("--lines", default="")
    o.add_argument("--font", default=""); o.add_argument("--font-heavy", default="")
    o.add_argument("--accent", default="#F5A623")
    for p in (t, o):
        p.add_argument("--w", type=int, default=1080); p.add_argument("--h", type=int, default=1920)
    a = ap.parse_args()
    set_size(a.w, a.h)
    {"tagline": tagline, "outro": outro}[a.cmd](a)


if __name__ == "__main__":
    main()
