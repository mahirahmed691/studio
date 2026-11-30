"""Match cuts: pick each shot's in-point so the picture flows across the cut.

For every clip we sample a small, already-framed (same crop as the render) greyscale strip at 6 fps and
measure, per moment:
  • where the subject is — centroid of the busiest, most detailed area
  • which way things move — mean optical flow in that area
  • the shape — a tiny edge map
A cut A→B scores well when B's first frame has its subject where A's last frame had it, keeps moving the
same way, and has a similar silhouette (pour → drip → spoon lift). Each shot's in-point slides within
±MATCH_SHIFT seconds of the quality pick to find the best match, never overlapping another shot from the
same clip. Ramps and photos keep their in-points (their timing is already tuned).

Needs OpenCV (the VFX extra). Without it the plan is left exactly as it was.
"""
import os
import subprocess

from .util import file_key, hkey

VERSION = 2
FPS = 6.0


def available():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        return True
    except Exception:                                         # noqa: BLE001
        return False


def _frames(path, W, H, start=0.0, dur=None):
    import numpy as np
    w, h = max(60, W // 6) // 2 * 2, max(106, H // 6) // 2 * 2
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{start:.3f}"]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    args += ["-i", path, "-vf", f"fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=gray",
             "-f", "rawvideo", "-"]
    raw = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL).stdout
    n = len(raw) // (w * h)
    return np.frombuffer(raw[: n * w * h], np.uint8).reshape(n, h, w), w, h


def describe(clip, W, H, cache_dir):
    """Per-sample descriptors for a clip (cached): t, cx, cy, fx, fy, motion, edges."""
    import cv2
    import numpy as np
    key = hkey(file_key(clip.path), W, H, VERSION)
    p = os.path.join(cache_dir, "matchcut", key + ".npz")
    if os.path.exists(p):
        z = np.load(p)
        return {k: z[k] for k in z.files}
    fr, w, h = _frames(clip.path, W, H)
    if len(fr) < 2:
        return None
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy, fx, fy, mag, edges = [], [], [], [], [], []
    prev = None
    for g in fr:
        gf = cv2.GaussianBlur(g.astype(np.float32), (0, 0), 1.2)            # sensor noise isn't a subject
        sal = cv2.GaussianBlur(np.abs(gf - cv2.GaussianBlur(gf, (0, 0), w / 10)), (0, 0), 2.0)   # local contrast
        thr = np.percentile(sal, 90)
        m = (sal >= thr).astype(np.float32) * sal
        s = m.sum() + 1e-6
        cx.append(float((m * xx).sum() / s / w))
        cy.append(float((m * yy).sum() / s / h))
        if prev is not None:
            flow = cv2.calcOpticalFlowFarneback(prev, g, None, 0.5, 2, 9, 2, 5, 1.1, 0)
            wgt = m / s
            vx = float((flow[..., 0] * wgt).sum()) * FPS / w        # frame-widths per second
            vy = float((flow[..., 1] * wgt).sum()) * FPS / h
        else:
            vx = vy = 0.0
        fx.append(vx)
        fy.append(vy)
        mag.append((vx * vx + vy * vy) ** 0.5)
        e = cv2.resize(cv2.magnitude(cv2.Sobel(gf, cv2.CV_32F, 1, 0), cv2.Sobel(gf, cv2.CV_32F, 0, 1)), (12, 21),
                       interpolation=cv2.INTER_AREA).ravel()
        e = (e - e.mean()) / (e.std() + 1e-6)
        edges.append(e)
        prev = g
    if len(fx) > 1:                                           # first sample has no flow: borrow the next one
        fx[0], fy[0], mag[0] = fx[1], fy[1], mag[1]
    d = {"t": np.arange(len(fr), dtype=np.float32) / FPS, "cx": np.array(cx, np.float32), "cy": np.array(cy, np.float32),
         "fx": np.array(fx, np.float32), "fy": np.array(fy, np.float32), "mag": np.array(mag, np.float32),
         "edges": np.array(edges, np.float32)}
    os.makedirs(os.path.dirname(p), exist_ok=True)
    np.savez_compressed(p, **d)
    return d


def _at(d, t):
    i = int(round(t * FPS))
    i = max(0, min(len(d["t"]) - 1, i))
    return {k: d[k][i] for k in ("cx", "cy", "fx", "fy", "mag", "edges")}


def cut_cost(a, b):
    """Lower is better. a = last frame of the outgoing shot, b = first frame of the incoming one."""
    import numpy as np
    pos = ((a["cx"] - b["cx"]) ** 2 + (a["cy"] - b["cy"]) ** 2) ** 0.5            # 0 … ~1.4
    moving = min(a["mag"], b["mag"]) > 0.03
    if moving:
        cos = (a["fx"] * b["fx"] + a["fy"] * b["fy"]) / (a["mag"] * b["mag"] + 1e-6)
        motion = (1 - cos) / 2                                                  # 0 same way … 1 opposite
    else:
        motion = 0.25 * abs(float(a["mag"]) - float(b["mag"])) / (max(float(a["mag"]), float(b["mag"])) + 1e-6)
    shape = (1 - float(np.dot(a["edges"], b["edges"]) / len(a["edges"]))) / 2       # 0 same silhouette … 1
    return 1.0 * float(pos) + 0.8 * float(motion) + 0.6 * shape


def _need(sh):
    if sh.ramp:
        return sh.ramp["L_in"]
    return sh.dur / (sh.slow or 1.0)


def _overlaps(s, e, ranges):
    return any(s < b and a < e for a, b in ranges)


def apply(shots, brand, W, H, cache_dir, log=None):
    """Slide in-points for flowing cuts. Returns [(cut time, before, after)] for the cuts it improved."""
    if not brand.MATCH_CUTS or not available() or len(shots) < 2:
        return []
    desc = {}
    for s in shots:
        c = s.clip
        if c.kind == "video" and c.id not in desc:
            try:
                desc[c.id] = describe(c, W, H, cache_dir)
            except Exception as e:                            # noqa: BLE001 — a bad clip just isn't matched
                desc[c.id] = None
                if log:
                    log.write(f"matchcut: {c.name} not analysed ({e})")
    shift = float(brand.MATCH_SHIFT)
    changes = []
    for i in range(1, len(shots)):
        A, B = shots[i - 1], shots[i]
        da, db = desc.get(A.clip.id), desc.get(B.clip.id)
        if da is None or db is None or B.ramp or B.clip.kind != "video":
            continue
        end_a = _at(da, A.src_in + _need(A))
        need = _need(B)
        lo = max(brand.TRIM_HEAD, B.src_in - shift)
        hi = min(B.clip.duration - brand.TRIM_TAIL - need, B.src_in + shift)
        if hi <= lo:
            continue
        others = [(s.src_in, s.src_in + _need(s)) for j, s in enumerate(shots) if j != i and s.clip.id == B.clip.id]
        base = cut_cost(end_a, _at(db, B.src_in))
        best, best_s = base, B.src_in
        s = lo
        while s <= hi + 1e-6:
            if not _overlaps(s, s + need, others):
                cost = cut_cost(end_a, _at(db, s)) + 0.12 * abs(s - B.src_in)   # stay near the quality pick
                if cost < best - 0.05:
                    best, best_s = cost, s
            s += 1 / FPS
        if best_s != B.src_in:
            changes.append((round(B.start, 2), round(base, 2), round(best, 2)))
            B.src_in = round(best_s, 3)
        B.match = round(1 - min(1.0, best / 2.4), 2)            # 1 = seamless, 0 = jarring (for the plan/review)
    if log and changes:
        log.write(f"matchcut: improved {len(changes)} cut(s): {changes}")
    return changes
