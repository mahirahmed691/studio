"""Picture richness helpers: colour matching between clips, procedural light leaks, beat punches."""
import json
import os
import subprocess

import numpy as np

from .util import TAGS, TO_YUV, file_key


def mean_rgb(clip, cache_dir):
    cp = os.path.join(cache_dir, "color", file_key(clip.path, 1) + ".json")
    if os.path.exists(cp):
        return json.load(open(cp))
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", clip.path]
    vf = "scale=32:56,format=rgb24" if clip.kind == "photo" else "fps=2,scale=32:56,format=rgb24"
    raw = subprocess.run(args + ["-vf", vf, "-frames:v", "12", "-f", "rawvideo", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True).stdout
    a = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(float) if raw else np.full((1, 3), 128.0)
    a = a[(a.sum(1) > 30) & (a.sum(1) < 720)] if len(a) > 50 else a     # ignore crushed/blown pixels
    m = [round(float(x), 2) for x in (a.mean(0) if len(a) else [128, 128, 128])]
    os.makedirs(os.path.dirname(cp), exist_ok=True)
    json.dump(m, open(cp, "w"))
    return m


def color_gains(clips, cache_dir, limit=0.12):
    """Per-clip RGB gains that pull each clip's average colour toward the reference (first hero, else the best clip)."""
    if not clips:
        return {}
    heroes = sorted([c for c in clips if c.hero], key=lambda c: c.name.lower())
    ref = heroes[0] if heroes else max(clips, key=lambda c: c.quality)
    r = np.array(mean_rgb(ref, cache_dir))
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
