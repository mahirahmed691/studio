"""Clip quality: per-frame sharpness, exposure and motion; best window; near-duplicates.

Frames are decoded small and grey (144x256 at 6 fps), so analysing 30 clips takes seconds.
Results are cached per file in .cache/analysis/.
"""
import json
import os
import subprocess

import numpy as np

from .util import file_key

SAMPLE_FPS = 6
FW, FH = 144, 256
VERSION = 4


def _frames(path, kind):
    if kind == "photo":
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-frames:v", "1",
               "-vf", f"scale={FW}:{FH},format=gray", "-f", "rawvideo", "-"]
    else:
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path,
               "-vf", f"fps={SAMPLE_FPS},scale={FW}:{FH},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True).stdout
    n = len(raw) // (FW * FH)
    if n == 0:
        return np.zeros((0, FH, FW), np.float32)
    return np.frombuffer(raw[: n * FW * FH], np.uint8).reshape(n, FH, FW).astype(np.float32)


def _sharp(f):
    lap = -4 * f[1:-1, 1:-1] + f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:]
    return float(np.log1p(lap.var()))


def _dhash(f):
    from PIL import Image
    im = Image.fromarray(f.astype(np.uint8)).resize((9, 8), Image.BILINEAR)
    a = np.asarray(im, np.int16)
    bits = (a[:, 1:] > a[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def analyze_clip(clip, cache_dir):
    key = file_key(clip.path, VERSION)
    cp = os.path.join(cache_dir, key + ".json")
    if os.path.exists(cp):
        clip.analysis = json.load(open(cp))
        return clip.analysis
    fr = _frames(clip.path, clip.kind)
    if len(fr) == 0:
        clip.analysis = {"ok": False}
        return clip.analysis
    sharp = np.array([_sharp(f) for f in fr])
    bright = fr.mean(axis=(1, 2))
    clipped = (fr > 250).mean(axis=(1, 2)) + (fr < 5).mean(axis=(1, 2))
    motion = np.concatenate([[0.0], np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))]) if len(fr) > 1 else np.zeros(1)
    # exposure penalty: far from mid-grey or lots of crushed/blown pixels
    expo_pen = np.clip(np.abs(bright - 125) / 125 - 0.35, 0, 1) + np.clip(clipped * 3 - 0.15, 0, 1)
    # shake penalty: big frame-to-frame change (camera jerks). Gentle subject motion is fine.
    shake_pen = np.clip((motion - 6) / 18, 0, 1)
    score = sharp - 2.5 * expo_pen - 2.0 * shake_pen
    a = {
        "ok": True, "n": int(len(fr)), "fps": SAMPLE_FPS if clip.kind == "video" else 0,
        "score": [round(float(x), 4) for x in score],
        "motion": [round(float(x), 2) for x in motion],
        "sharp": round(float(np.median(sharp)), 3), "bright": round(float(bright.mean()), 1),
        "shake": round(float(np.percentile(motion, 80)), 2),
        "dhash": _dhash(fr[len(fr) // 2]),
    }
    json.dump(a, open(cp, "w"))
    clip.analysis = a
    return a


def best_window(clip, need_src, trim_head, trim_tail, avoid=()):
    """Start time (source seconds) of the best `need_src`-second window, inside the trims,
    preferring windows that don't overlap ranges already used in this video."""
    a = clip.analysis
    if clip.kind == "photo" or not a.get("ok") or a.get("n", 0) < 2:
        return 0.0
    lo = min(trim_head, max(0.0, clip.duration - need_src))
    hi = max(lo, clip.duration - trim_tail - need_src)
    if hi <= lo:
        return max(0.0, min(lo, clip.duration - need_src))
    s = np.array(a["score"])
    k = max(1, int(round(need_src * SAMPLE_FPS)))
    best, best_t = -1e9, lo
    ai = a.get("ai_window")                                # the moment Gemini picked, if it watched this clip
    bonus = (float(s.max() - s.min()) or 1.0) * 0.6 if ai else 0.0
    for t in np.arange(lo, hi + 1e-6, 1.0 / SAMPLE_FPS):
        i = int(t * SAMPLE_FPS)
        win = s[i: i + k]
        if len(win) == 0:
            continue
        val = float(win.mean())
        if ai and t + need_src > ai[0] and t < ai[1]:     # overlaps its best moment: more the more it covers
            val += bonus * (min(t + need_src, ai[1]) - max(t, ai[0])) / need_src
        if any(t < e and t + need_src > b for b, e in avoid):
            val -= 5.0                                     # strongly prefer fresh footage
        if val > best:
            best, best_t = val, float(t)
    return round(best_t, 3)


def rank(clips, drop_weakest=0.15):
    """Set clip.quality (0..1 within the folder), mark near-duplicates and the weakest share as unused."""
    ok = [c for c in clips if c.analysis.get("ok")]
    if not ok:
        return [], []
    raw = {c.id: max(c.analysis["score"]) if c.kind == "photo" else float(np.percentile(c.analysis["score"], 75))
           for c in ok}
    lo, hi = min(raw.values()), max(raw.values())
    for c in ok:
        c.quality = round((raw[c.id] - lo) / (hi - lo), 3) if hi > lo else 0.5
    # near-duplicates (same shot filmed twice): keep the better one
    dupes = set()
    order = sorted(ok, key=lambda c: -c.quality)
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            if b.id in dupes or a.id in dupes:
                continue
            if bin(a.analysis["dhash"] ^ b.analysis["dhash"]).count("1") <= 5:
                dupes.add(b.id)
    keep = [c for c in ok if c.id not in dupes]
    # drop the weakest share, but never heroes and never below 6 clips
    n_drop = int(len(keep) * drop_weakest)
    weak = [c for c in sorted(keep, key=lambda c: c.quality) if not c.hero and not getattr(c, "generated", "")][:n_drop] \
        if len(keep) - n_drop >= 6 else []                 # scenes were asked for: never set aside as "weak"
    weak_ids = {c.id for c in weak}
    usable = [c for c in keep if c.id not in weak_ids]
    dropped = [c for c in ok if c.id in dupes or c.id in weak_ids]
    return usable, dropped


def peak_motion(clip, src_in, length):
    """Source time (from src_in) of the most action inside [src_in, src_in+length] — where a ramp should slow down."""
    a = clip.analysis
    if clip.kind == "photo" or not a.get("ok") or "motion" not in a:
        return length / 2
    m = np.array(a["motion"], dtype=float)
    i0, i1 = int(src_in * SAMPLE_FPS), int((src_in + length) * SAMPLE_FPS) + 1
    seg = m[i0:i1]
    if len(seg) < 3 or seg.max() <= 0:
        return length / 2
    seg = np.convolve(seg, np.ones(3) / 3, mode="same")
    return float(np.argmax(seg)) / SAMPLE_FPS
