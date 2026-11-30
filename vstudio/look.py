"""Picture richness helpers: colour matching between clips, procedural light leaks, beat punches."""
import json
import os
import subprocess

import numpy as np

from .util import TAGS, TO_YUV, file_key, to_rgb, tonemap_filters


def clip_stats(clip, cache_dir):
    """Average colour (crushed/blown pixels ignored) and luma percentiles 2/50/98 of a small sample of the clip."""
    cp = os.path.join(cache_dir, "color", file_key(clip.path, 1) + "-v2.json")
    if os.path.exists(cp):
        return json.load(open(cp))
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", clip.path]
    tm = tonemap_filters(getattr(clip, "transfer", ""))           # measure HDR clips as they will look after tone-mapping
    vf = ",".join(tm + (["scale=32:56,format=rgb24"] if clip.kind == "photo" else ["fps=2,scale=32:56,format=rgb24"]))
    raw = subprocess.run(args + ["-vf", vf, "-frames:v", "12", "-f", "rawvideo", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True).stdout
    a = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(float) if raw else np.full((1, 3), 128.0)
    luma = a @ np.array([0.2126, 0.7152, 0.0722])
    pct = [round(float(x) / 255, 4) for x in np.percentile(luma, [2, 50, 98])]
    a = a[(a.sum(1) > 30) & (a.sum(1) < 720)] if len(a) > 50 else a     # ignore crushed/blown pixels
    m = [round(float(x), 2) for x in (a.mean(0) if len(a) else [128, 128, 128])]
    out = {"mean": m, "luma": pct}
    os.makedirs(os.path.dirname(cp), exist_ok=True)
    json.dump(out, open(cp, "w"))
    return out


def mean_rgb(clip, cache_dir):
    return clip_stats(clip, cache_dir)["mean"]


def _reference(clips):
    heroes = sorted([c for c in clips if c.hero], key=lambda c: c.name.lower())
    return heroes[0] if heroes else max(clips, key=lambda c: c.quality)


def tone_curve(src, ref, limit=0.10, amount=1.0):
    """curves points mapping this clip's black point / midtone / highlight (luma 2/50/98 %) toward the reference's.

    Each point moves at most `limit`, the curve stays strictly increasing, and nothing near-identical
    is returned (None), so well-matched clips skip the filter entirely."""
    pts = [(0.0, 0.0)]
    for x, r, lo, hi in zip(src, ref, (0.0, 0.08, 0.55), (0.4, 0.92, 1.0)):
        if not lo + 0.02 < x < hi - 0.02 or (x < 0.04 and r < 0.04) or (x > 0.96 and r > 0.96):
            continue                                               # clipped or out-of-band: leave that end alone
        y = x + amount * float(np.clip(r - x, -limit, limit))
        if x - pts[-1][0] < 0.08:
            continue
        y = max(y, pts[-1][1] + 0.04)
        pts.append((x, y))
    pts = [p for p in pts if 1.0 - p[0] >= 0.06 and p[1] <= 0.96] or [(0.0, 0.0)]
    pts.append((1.0, 1.0))
    if max(abs(y - x) for x, y in pts) < 0.012:
        return None
    return " ".join(f"{x:.3f}/{y:.3f}" for x, y in pts)


def tone_curves(clips, cache_dir, limit=0.10):
    """Per-clip curves that pull exposure and contrast toward the reference clip (first hero, else the best)."""
    if not clips:
        return {}
    ref = clip_stats(_reference(clips), cache_dir)["luma"]
    out = {}
    for c in clips:
        cv = tone_curve(clip_stats(c, cache_dir)["luma"], ref, limit)
        if cv:
            out[c.id] = cv
    return out


def color_gains(clips, cache_dir, limit=0.12):
    """Per-clip RGB gains that pull each clip's average colour toward the reference (first hero, else the best clip)."""
    if not clips:
        return {}
    r = np.array(mean_rgb(_reference(clips), cache_dir))
    out = {}
    for c in clips:
        m = np.array(mean_rgb(c, cache_dir))
        g = np.clip(r / np.maximum(m, 1), 1 - limit, 1 + limit)
        out[c.id] = [round(float(x), 3) for x in g]
    return out


def leak_track(path, W, H, fps, dur, windows, seed=3):
    """A warm light-leak layer (black where there's no leak) for screen-blending; low-res, scaled up later."""
    if os.path.exists(path):
        return path
    w, h = 144, 256
    n = int(round(dur * fps))
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    frames = np.zeros((n, h, w, 3), np.uint8)
    col = np.array([1.0, 0.58, 0.22], np.float32)
    for (t0, t1, peak) in windows:
        cx0, cy0 = rng.uniform(-0.2, 0.3) * w, rng.uniform(0.1, 0.5) * h
        for i in range(int(t0 * fps), min(n, int(t1 * fps))):
            p = min(1.0, max(0.0, (i / fps - t0) / max(t1 - t0, 1e-3)))
            inten = peak * np.sin(np.pi * p) ** 1.5
            cx, cy = cx0 + p * w * 0.9, cy0 + p * h * 0.25
            blob = np.exp(-(((xx - cx) / (w * 0.42)) ** 2 + ((yy - cy) / (h * 0.30)) ** 2))
            blob2 = np.exp(-(((xx - cx * 0.6 - w * 0.5) / (w * 0.25)) ** 2 + ((yy - cy - h * 0.25) / (h * 0.18)) ** 2)) * 0.6
            frames[i] = np.clip(frames[i] + (blob + blob2)[..., None] * col * inten * 255, 0, 255).astype(np.uint8)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", f"scale={W}:{H}:flags=bicubic,gblur=sigma=6,{TO_YUV}",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", *TAGS, path],
                       input=frames.tobytes(), capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode()[-300:])
    return path


def punch_filter(times, fps, amount=0.04, decay=0.09):
    """Sub-pixel zoom punch: +amount instantly at each time, easing back over ~3×decay seconds."""
    if not times:
        return None
    t = f"(in/{fps})"
    z = "+".join(f"gte({t},{tk:.3f})*exp(-({t}-{tk:.3f})/{decay})" for tk in times)
    m = f"(1+{amount}*({z}))"
    x0, y0 = f"W/2*(1-1/{m})", f"H/2*(1-1/{m})"
    return (f"perspective=x0='{x0}':y0='{y0}':x1='W-{x0}':y1='{y0}':x2='{x0}':y2='H-{y0}':"
            f"x3='W-{x0}':y3='H-{y0}':interpolation=cubic:eval=frame")


def detail_filters(brand, draft=False):
    """Clarity (large-radius local contrast on luma) + contrast-adaptive sharpening. Phone footage often looks
    soft after scaling and grading; this brings back texture (crystallised honey, wood grain, fabric weave)
    without halos. DETAIL 0 = off."""
    d = float(brand.DETAIL)
    if d <= 0 or draft:
        return []
    return [f"unsharp=lx=13:ly=13:la={0.25 * d:.3f}:cx=3:cy=3:ca=0",
            f"cas=strength={min(0.9, 0.35 * d + 0.1):.3f}"]


def beat_fx(times, W, H, amount=0.5):
    """Hits on the beat, on top of the zoom punch: a short exposure flash, a chroma split and a decaying micro-shake.
    All three fade in ~0.1 s, so they read as energy, not glitches. amount 0..1."""
    if not times or amount <= 0:
        return []
    a = float(amount)
    pulse = "+".join(f"gte(t,{t:.3f})*exp(-(t-{t:.3f})/0.06)" for t in times[:12])
    m = max(2, int(round(min(W, H) * 0.008 * a))) // 2 * 2           # shake margin in px
    out = [f"eq=brightness='{0.07 * a:.3f}*({pulse})':eval=frame"]
    for t in times[:12]:
        out.append(f"chromashift=cbh={int(6 * a) or 1}:crh={-int(6 * a) or -1}:enable='between(t,{t:.3f},{t + 0.07:.3f})'")
    out += [f"crop=w=iw-{2 * m}:h=ih-{2 * m}:x='{m}+{m}*sin(t*97)*min(1,{pulse})':y='{m}+{m}*cos(t*89)*min(1,{pulse})'",
            f"scale={W}:{H}:flags=bicubic"]
    return out


def grain_graph(src, dst, W, H, fps, dur, amount=5.0, size=1.6, seed=7):
    """Film grain as a filtergraph fragment: [src] -> [dst].

    Monochrome noise is generated at W/size, softened and scaled up, so it clumps like silver halide
    instead of sitting on single pixels. Then it's overlay-blended: strongest in the midtones, leaving
    deep blacks and clean whites clean, the way scanned film looks (digital noise hits them all equally)."""
    size = max(1.0, float(size))
    gw, gh = max(2, int(W / size) // 2 * 2), max(2, int(H / size) // 2 * 2)
    strength = min(60, round(float(amount) * 1.35 * size ** 0.5, 2))   # softening costs amplitude; give it back
    return (f"color=c=0x808080:s={gw}x{gh}:r={fps}:d={dur + 1:.3f},format=gray,"
            f"noise=alls={strength}:allf=t:all_seed={seed},gblur=sigma=0.55,"
            f"scale={W}:{H}:flags=bicubic,format=gbrp[{dst}_g];"
            f"[{src}]{to_rgb('gbrp')}[{dst}_b];[{dst}_b][{dst}_g]blend=all_mode=overlay:shortest=1[{dst}]")
