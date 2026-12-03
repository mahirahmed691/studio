"""Subject-aware framing: where to crop a wide clip for a tall frame, and when to pan with what moves.

Wide footage (16:9, 4:3) cut to 9:16 used to keep the middle third of the frame, which cuts off whoever stands to
the side: the friend on the left of a group shot, someone walking across. For each shot we sample a few frames of
the window it uses, find the subject (faces first, via OpenCV's bundled detector; else where the detail is, with a
pull toward the centre), and turn that into a crop position at the start and end of the shot. If the subject
moves, the crop pans with it, eased and capped so it never whips; if not, it holds still.

Shot.crop = (a, b): 0 = the crop hugs the left edge, 1 = the right edge, 0.5 = centred; a at the start of the
shot, b at the end. None = centred (the old behaviour).
"""
import hashlib
import json
import os
import subprocess

import numpy as np

SAMPLES = 6
SW = 320                      # analysis width (height follows the source)
MAX_PAN = 0.6                 # never travel more than 60% of the slack in one shot
HOLD = 0.08                   # a drift smaller than this holds still


def slack(src_w, src_h, W, H):
    """Fraction of the source width the tall crop shows; ≥ 1 means there's no room to move."""
    if not src_w or not src_h:
        return 1.0
    return (src_h * W / H) / src_w


def _frames(path, t0, dur, kind, src_w, src_h):
    sh = max(2, int(round(SW * src_h / max(1, src_w) / 2)) * 2)
    if kind == "photo":
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-frames:v", "1",
               "-vf", f"scale={SW}:{sh},format=gray", "-f", "rawvideo", "-"]
    else:
        fps = SAMPLES / max(0.3, dur)
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{t0:.3f}", "-t", f"{max(0.3, dur):.3f}",
               "-i", path, "-vf", f"fps={fps:.4f},scale={SW}:{sh},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True).stdout
    n = len(raw) // (SW * sh)
    if not n:
        return np.zeros((0, sh, SW), np.uint8)
    return np.frombuffer(raw[: n * SW * sh], np.uint8).reshape(n, sh, SW)


_CASCADE = None


def _faces(f):
    """[(x_centre_frac, weight)] for faces in a grey frame, or [] (no OpenCV, or none found)."""
    global _CASCADE
    try:
        import cv2
    except Exception:                                    # noqa: BLE001
        return []
    if _CASCADE is None:
        xml = os.path.join(getattr(getattr(cv2, "data", None), "haarcascades", ""), "haarcascade_frontalface_default.xml")
        _CASCADE = cv2.CascadeClassifier(xml) if os.path.exists(xml) else False
    if not _CASCADE or _CASCADE.empty():
        return []
    h, w = f.shape
    found = _CASCADE.detectMultiScale(f, scaleFactor=1.15, minNeighbors=5, minSize=(max(12, w // 24), max(12, w // 24)))
    return [((x + fw / 2) / w, float(fw * fh)) for x, y, fw, fh in found]


def detail_x(f):
    """Centre of the detail (gradient energy) across the width, pulled gently toward the middle."""
    g = f.astype(np.float32)
    gx = np.abs(np.diff(g, axis=1))[:-1, :]
    gy = np.abs(np.diff(g, axis=0))[:, :-1]
    col = (gx + gy).sum(axis=0)
    w = col.size
    if col.sum() <= 1e-6:
        return 0.5
    xs = (np.arange(w) + 0.5) / w
    prior = np.exp(-((xs - 0.5) ** 2) / (2 * 0.3 ** 2))     # most subjects are framed near the middle
    weight = col * prior
    return float((weight * xs).sum() / weight.sum())


def subject_x(f):
    faces = _faces(f)
    if faces:
        tot = sum(wt for _, wt in faces)
        return sum(x * wt for x, wt in faces) / tot, True
    return detail_x(f), False


def to_crop(x, v):
    """Subject at x (fraction of source width) → crop position 0..1 that centres it, clamped to the frame."""
    if v >= 1:
        return 0.5
    left = min(max(x - v / 2, 0.0), 1.0 - v)
    return left / (1.0 - v)


def plan(xs, v):
    """Subject positions over a shot → (a, b) crop positions: a steady hold, or an eased pan capped at MAX_PAN."""
    if v >= 0.98 or not xs:
        return None
    pos = [to_crop(x, v) for x in xs]
    half = max(1, len(pos) // 2)
    a, b = float(np.median(pos[:half])), float(np.median(pos[half:] or pos))
    if abs(b - a) < HOLD:
        m = float(np.median(pos))
        a = b = m
    elif abs(b - a) > MAX_PAN:
        b = a + MAX_PAN * (1 if b > a else -1)
    return round(a, 3), round(b, 3)


def shot_crop(clip, src_in, need, W, H, cache_dir=None):
    v = slack(clip.width, clip.height, W, H)
    if v >= 0.98:
        return None
    key = None
    if cache_dir:
        st = os.stat(clip.path)
        key = hashlib.sha1(f"{clip.path}|{st.st_size}|{st.st_mtime}|{src_in:.2f}|{need:.2f}|{W}x{H}|2".encode(),
                           usedforsecurity=False).hexdigest()[:16]
        p = os.path.join(cache_dir, key + ".json")
        if os.path.exists(p):
            c = json.load(open(p))["crop"]
            return tuple(c) if c else None
    frames = _frames(clip.path, src_in, need, clip.kind, clip.width, clip.height)
    xs = [subject_x(f)[0] for f in frames]
    c = plan(xs, v)
    if key:
        os.makedirs(cache_dir, exist_ok=True)
        json.dump({"crop": c, "xs": [round(x, 3) for x in xs]}, open(os.path.join(cache_dir, key + ".json"), "w"))
    return c


def apply(shots, brand, W, H, cache_dir, log=None):
    """Set Shot.crop for every shot whose clip is wider than the frame. Returns how many moved off-centre."""
    if brand.SMART_CROP == "off":
        return 0
    moved = 0
    for sh in shots:
        c = sh.clip
        if c is None or getattr(c, "generated", ""):
            continue
        need = (sh.ramp["L_in"] if sh.ramp else sh.dur / sh.slow) if c.kind == "video" else 0.0
        try:
            sh.crop = shot_crop(c, sh.src_in, need, W, H, cache_dir)
        except Exception as e:                               # noqa: BLE001 — framing must never fail a render
            sh.crop = None
            if log:
                log.write(f"framing {c.name}: {e}")
        if sh.crop and (abs(sh.crop[0] - 0.5) > 0.05 or sh.crop[0] != sh.crop[1]):
            moved += 1
    return moved


def crop_filter(W, H, crop, out_dur):
    """ffmpeg crop for a source already scaled to cover W×H: hold at a, or ease from a to b over the shot."""
    if not crop:
        return f"crop={W}:{H}"
    a, b = crop
    if a == b:
        return f"crop={W}:{H}:x='(iw-ow)*{a:.4f}':y='(ih-oh)/2'"
    d = max(0.1, out_dur)
    ease = f"(1-cos(PI*min(1\\,max(0\\,t/{d:.3f}))))/2"          # smooth start and stop
    return f"crop={W}:{H}:x='(iw-ow)*({a:.4f}+({b - a:.4f})*{ease})':y='(ih-oh)/2'"
