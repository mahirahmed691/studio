"""Every aspect ratio from one render.

The 9:16 cut is the master. Other formats reframe its picture (before captions and graphics),
then go through `finish` again at their own size, so text, titles and the end card are laid out
natively rather than squashed or cropped off.
"""
import copy
import os

from .util import TAGS, ffmpeg

SIZES = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}
USE = {"9:16": "TikTok · Reels · Shorts", "4:5": "Instagram / Facebook feed", "1:1": "square feed · ads",
       "16:9": "YouTube · website"}

# Caption centre (fraction of height) per position, clear of each platform's UI:
# 9:16 — TikTok/Reels put the caption, handle and music ticker over the bottom ~20% and buttons on the right.
# 4:5 / 1:1 — feed posts have no overlay, just keep off the very edge.
# 16:9 — player controls sit at the bottom ~10%.
SAFE = {
    "9:16": {"low": 0.70, "midlow": 0.62, "mid": 0.50, "high": 0.24},
    "4:5":  {"low": 0.80, "midlow": 0.68, "mid": 0.50, "high": 0.18},
    "1:1":  {"low": 0.82, "midlow": 0.70, "mid": 0.50, "high": 0.16},
    "16:9": {"low": 0.83, "midlow": 0.72, "mid": 0.50, "high": 0.15},
}
GFX_Y = {"9:16": {"title_y": 0.42, "label_y": 0.17}, "4:5": {"title_y": 0.44, "label_y": 0.13},
         "1:1": {"title_y": 0.45, "label_y": 0.12}, "16:9": {"title_y": 0.45, "label_y": 0.12}}


def parse(spec):
    """'9:16,4:5 16:9' → ['9:16', '4:5', '16:9'] (master first, deduped). Accepts 4x5 / 4-5 / 'all'."""
    raw = (spec or "9:16").replace(" ", ",").lower()
    if raw.strip(",") == "all":
        return list(SIZES)
    out = ["9:16"]
    for tok in filter(None, raw.split(",")):
        f = tok.replace("x", ":").replace("-", ":").replace("/", ":")
        if f not in SIZES:
            raise ValueError(f"unknown format '{tok}' — use any of {', '.join(SIZES)} or 'all'")
        if f not in out:
            out.append(f)
    return out


def tag(fmt):
    return "" if fmt == "9:16" else "-" + fmt.replace(":", "x")


def size(fmt, draft=False):
    w, h = SIZES[fmt]
    return (w // 4 * 2, h // 4 * 2) if draft else (w, h)    # draft: half size, kept even for x264


def graphics_y(fmt):
    return dict(GFX_Y.get(fmt, GFX_Y["9:16"]))


def ctx_for(ctx, fmt):
    """A shallow clone of the render context at another size (shares cache, log and staging)."""
    c = copy.copy(ctx)
    c.W, c.H = size(fmt, ctx.draft)
    c.fmt, c.tag = fmt, tag(fmt)
    return c


def reframe_filter(fmt, W, H, focus_y=0.5):
    """Filtergraph from the 9:16 master picture to fmt at W×H. focus_y: 0 top … 1 bottom for the crop."""
    if fmt == "9:16":
        return f"[0:v]scale={W}:{H},setsar=1[v]"
    if W / H < 1.0 or fmt == "1:1":                      # 4:5, 1:1 — crop the tall frame, biased by focus_y
        fy = min(1.0, max(0.0, focus_y))
        return (f"[0:v]scale={W}:-2:flags=lanczos,crop={W}:{H}:0:'(ih-{H})*{fy:.3f}',setsar=1[v]")
    # landscape — the vertical picture centred on a soft, darkened, blown-up copy of itself
    sig = max(12, H // 24)
    return (f"[0:v]split[a][b];"
            f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"gblur=sigma={sig},eq=brightness=-0.10:saturation=0.85[bg];"
            f"[b]scale=-2:{H}:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:0,setsar=1[v]")


def reframe(main, fmt, ctx, focus_y=0.5):
    """Master main.mov → main-<fmt>.mov (picture reframed, voice copied as-is)."""
    W, H = size(fmt, ctx.draft)
    out = os.path.join(ctx.stage, os.path.basename(main).replace(".mov", f"{tag(fmt)}.mov"))
    ffmpeg(["-i", main, "-filter_complex", reframe_filter(fmt, W, H, focus_y), "-map", "[v]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", ctx.preset, "-crf", str(ctx.crf_shot), "-pix_fmt", "yuv420p", *TAGS,
            "-c:a", "copy", out], ctx.log, f"reframe {fmt}")
    return out
