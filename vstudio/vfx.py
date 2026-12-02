"""Runway-style finishing for each shot, locally: depth camera moves, depth of field + rack focus,
subject relighting, lens character, anamorphic flare, whip / zoom-through transitions — plus RIFE
frame interpolation for slow-mo (used by edit.render_shot).

Depth comes from Depth Anything V2 Small (ONNX, Apache-2.0) in models/. Without it, VFX=auto skips the
depth effects and keeps the rest; VFX=on falls back to a focus/position heuristic. Everything here is
optional: missing numpy/cv2/onnxruntime just means the shot passes through untouched.

Each processed shot is cached by (shot file, settings, depth source, VERSION), so a re-render is free.
"""
import glob
import json
import os
import shutil
import subprocess
import tempfile

from .util import TAGS, TO_YUV, hkey, to_rgb, venc

VERSION = 3
MODEL_NAME = "depth-anything-v2-small.onnx"
MODEL_URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx"
RIFE_DIR = os.path.join("tools", "bin", "rife-ncnn-vulkan")
MOVES = ("dolly", "orbit", "crane", "dolly-out")
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

LOOKS = {   # brand LOOK presets: applied to settings the brand file doesn't set itself
    "golden":     {"GRADE": "golden", "BEAT_FX": "0.45", "DETAIL": "0.6", "GLOW": "0.45", "LIGHT_LEAKS": "1", "LENS": "0.6", "FLARE": "0.6", "RELIGHT": "0.6",
                   "DOF": "0.6", "VIGNETTE": "1"},
    "clean-luxe": {"GRADE": "luxe", "BEAT_FX": "0.2", "DETAIL": "0.45", "GLOW": "0.2", "LIGHT_LEAKS": "0", "LENS": "0.25", "FLARE": "0.2", "RELIGHT": "0.4",
                   "DOF": "0.5"},
    "noir":       {"GRADE": "noir", "GRAIN": "7", "GRAIN_SIZE": "1.9", "BEAT_FX": "0.6", "DETAIL": "0.7", "GLOW": "0.3", "LIGHT_LEAKS": "0", "LENS": "0.5", "FLARE": "0.3", "RELIGHT": "0.8",
                   "DOF": "0.7", "VIGNETTE": "1"},
    "film":       {"GRADE": "print", "BEAT_FX": "0.35", "DETAIL": "0.4", "GLOW": "0.35", "GRAIN": "8", "GRAIN_SIZE": "2.2", "LENS": "0.7", "FLARE": "0.4", "RELIGHT": "0.4",
                   "DOF": "0.5"},
}


# ───────────────────────────────────────────────────────── capability checks
def _imp(name):
    try:
        return __import__(name)
    except Exception:                                        # noqa: BLE001 — any import failure = not available
        return None


def status(root):
    """What's installed, for doctor/dashboard."""
    cv2, ort = _imp("cv2"), _imp("onnxruntime")
    m = model_path(root)
    return {"opencv": bool(cv2), "onnxruntime": bool(ort), "depth_model": bool(m), "model": m,
            "rife": bool(rife_bin(root)), "providers": ort.get_available_providers() if ort else []}


def model_path(root):
    p = os.path.join(root, "models", MODEL_NAME)
    return p if os.path.exists(p) and os.path.getsize(p) > 1_000_000 else ""


def rife_bin(root):
    for p in (os.path.join(root, RIFE_DIR, "rife-ncnn-vulkan"), shutil.which("rife-ncnn-vulkan") or ""):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def enabled(brand):
    return brand.VFX != "off" and _imp("cv2") is not None and _imp("numpy") is not None


def depth_ready(brand, root):
    """Depth effects run with the model, or with the heuristic when VFX=on."""
    if not enabled(brand):
        return False
    if brand.VFX == "on":
        return True
    return bool(model_path(root)) and _imp("onnxruntime") is not None


# ───────────────────────────────────────────────────────── depth
class Depth:
    """Relative depth per frame, 0 = far … 1 = near. Model when available, else a focus/position heuristic."""

    def __init__(self, root):
        self.session, self.source = None, "heuristic"
        mp = model_path(root)
        ort = _imp("onnxruntime") if mp else None
        if ort:
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            for providers in (["CoreMLExecutionProvider", "CPUExecutionProvider"], ["CPUExecutionProvider"]):
                providers = [p for p in providers if p in ort.get_available_providers()]
                try:
                    self.session = ort.InferenceSession(mp, opts, providers=providers)
                    self.inp = self.session.get_inputs()[0].name
                    self.source = "depth-anything-v2-small"
                    break
                except Exception:                            # noqa: BLE001 — CoreML can refuse a graph; CPU won't
                    self.session = None

    @staticmethod
    def _size(h, w, long_side=518):
        s = long_side / max(h, w)
        return max(14, int(round(h * s / 14)) * 14), max(14, int(round(w * s / 14)) * 14)

    def _model(self, rgb):
        import cv2
        import numpy as np
        h, w = rgb.shape[:2]
        th, tw = self._size(h, w)
        x = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        x = (x - np.array(MEAN, np.float32)) / np.array(STD, np.float32)
        x = x.transpose(2, 0, 1)[None]
        y = self.session.run(None, {self.inp: x})[0]
        y = np.squeeze(y).astype(np.float32)                 # relative inverse depth: larger = nearer
        return cv2.resize(y, (w, h), interpolation=cv2.INTER_LINEAR)

    @staticmethod
    def heuristic(rgb):
        """No model: in-focus regions (local contrast), lower and central parts of frame read as nearer."""
        import cv2
        import numpy as np
        h, w = rgb.shape[:2]
        small = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (w // 4, h // 4)).astype(np.float32)
        sharp = cv2.GaussianBlur(np.abs(cv2.Laplacian(small, cv2.CV_32F)), (0, 0), max(2, w // 60))
        sharp /= sharp.max() + 1e-6
        yy, xx = np.mgrid[0:h // 4, 0:w // 4].astype(np.float32)
        prior = 0.55 * (yy / (h // 4)) + 0.45 * (1 - np.abs(xx / (w // 4) - 0.5) * 2)
        d = 0.65 * sharp + 0.35 * prior
        return cv2.resize(d, (w, h), interpolation=cv2.INTER_LINEAR)

    def __call__(self, rgb):
        return self._model(rgb) if self.session is not None else self.heuristic(rgb)


def normalise(maps):
    """One scale for the whole shot (2nd–98th percentile → 0..1) so depth doesn't breathe frame to frame."""
    import numpy as np
    allv = np.concatenate([m[::8, ::8].ravel() for m in maps])
    lo, hi = np.percentile(allv, 2), np.percentile(allv, 98)
    return [np.clip((m - lo) / max(hi - lo, 1e-6), 0, 1).astype(np.float32) for m in maps]


# ───────────────────────────────────────────────────────── frame IO
def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                          "stream=width,height,nb_read_packets,r_frame_rate", "-of", "json", path],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    s = json.loads(out)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), int(s["nb_read_packets"]), float(n) / float(d)


def read_frames(path):
    import numpy as np
    w, h, n, fps = _probe(path)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-vf", to_rgb("rgb24"),
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)
    return frames, fps


def write_frames(frames, fps, dst, ctx):
    h, w = frames[0].shape[:2]
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", TO_YUV,
                          *venc("inter", ctx.crf_shot, ctx.preset, w, h, getattr(ctx, "draft", False), gop=int(round(fps))), *TAGS, dst],
                         stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(f.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("encode failed")


# ───────────────────────────────────────────────────────── effects
def _ease(t):
    return t * t * (3 - 2 * t)


def _smoothstep(e0, e1, x):
    import numpy as np
    t = np.clip((x - e0) / max(e1 - e0, 1e-6), 0, 1)
    return t * t * (3 - 2 * t)


class Shot:
    """Everything decided once per shot, applied per frame."""

    def __init__(self, frames, depth, sh, brand, i, depth_src="model"):
        import numpy as np
        self.n = len(frames)
        self.h, self.w = frames[0].shape[:2]
        self.depth = depth                                   # list of maps (one per frame) or None
        self.b = brand
        # camera moves warp the picture by depth, so they need real depth — a guessed map makes walls ripple
        self.move = MOVES[i % len(MOVES)] if depth is not None and brand.CAMERA_3D > 0 and depth_src != "heuristic" else None
        hero = sh.clip.name.lower().startswith("hero") or bool(sh.ramp) or sh.slow > 1.01
        self.rack = bool(brand.RACK_FOCUS) and depth is not None and brand.DOF > 0 and (hero or i == 0)
        if depth is not None:
            mid = depth[len(depth) // 2]
            self.focus = float(np.percentile(mid[self.h // 5: -self.h // 5 or None, self.w // 6: -self.w // 6 or None], 88))
        else:
            self.focus = 0.8
        self.trans_in = getattr(sh, "trans_in", None)
        self.trans_out = getattr(sh, "trans_out", None)
        rng = np.random.default_rng(abs(hash(sh.clip.name)) % (2 ** 32))
        walk = np.cumsum(rng.normal(0, 0.18, (self.n, 2)), axis=0)
        walk -= np.linspace(walk[0], walk[-1], self.n)       # weave wanders but returns: no drift
        self.weave = walk * float(brand.LENS)
        yy, xx = np.mgrid[0:self.h, 0:self.w].astype(np.float32)
        self.xx, self.yy = xx, yy
        self.cx, self.cy = (self.w - 1) / 2, (self.h - 1) / 2
        self.r = np.sqrt(((xx - self.cx) / self.w) ** 2 + ((yy - self.cy) / self.h) ** 2) * 2   # 0 centre … ~1.4 corner
        self._ca = []                                        # built once: frames render in parallel threads
        if brand.LENS > 0:
            amt = 0.0016 * float(brand.LENS)
            for sgn in (1, -1):                              # red pushed out, blue pulled in, centre untouched
                k = 1 + sgn * amt * self.r ** 2
                self._ca.append(((self.cx + (xx - self.cx) / k).astype(np.float32),
                                 (self.cy + (yy - self.cy) / k).astype(np.float32)))

    # one frame → one frame
    def frame(self, k, rgb):
        import cv2
        import numpy as np
        b = self.b
        t = k / max(self.n - 1, 1)
        img = rgb.astype(np.float32) / 255.0
        d = self.depth[k] if self.depth is not None else None
        # 1. camera: depth parallax + gentle base zoom + gate weave, as one backward remap
        mx, my = self._camera_maps(t, d, k)
        img = cv2.remap(img, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        if d is not None:
            d = cv2.remap(d, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            # 2. relight: key light on the subject, background eased down
            if b.RELIGHT > 0:
                m = _smoothstep(self.focus - 0.32, self.focus - 0.06, d)[..., None]
                warm = np.array([1.05, 1.0, 0.9], np.float32)
                img = img * (1 + b.RELIGHT * 0.22 * m * warm) * (1 - b.RELIGHT * 0.30 * (1 - m))
            # 3. depth of field (+ rack focus from background to subject)
            if b.DOF > 0:
                f = self.focus
                if self.rack:
                    f = 0.12 + (self.focus - 0.12) * _ease(min(1.0, t / 0.4))
                img = self._dof(img, d, f)
        # 4. lens: chromatic fringing towards the edges, anamorphic flare on highlights
        if b.LENS > 0:
            img = self._fringe(img)
        if b.FLARE > 0:
            img = self._flare(img)
        # 5. transitions on the cut
        img = self._transition(img, k)
        return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)

    def _camera_maps(self, t, d, k):
        import numpy as np
        b = self.b
        A = float(b.CAMERA_3D) if self.move else 0.0
        te = _ease(t)
        base = 1.0 + 0.035 * max(A, 0.6 if b.LENS > 0 else 0.0)     # margin so parallax never shows an edge
        zoom = base
        if self.move == "dolly":
            zoom += 0.045 * A * te
        elif self.move == "dolly-out":
            zoom += 0.045 * A * (1 - te)
        if self.rack and b.LENS > 0:
            zoom += 0.006 * b.LENS * _ease(min(1.0, t / 0.4))         # focus breathing
        wx, wy = self.weave[k]
        mx = self.cx + (self.xx - self.cx) / zoom - wx
        my = self.cy + (self.yy - self.cy) / zoom - wy
        if self.move and d is not None:
            import cv2
            ds = cv2.GaussianBlur(d, (0, 0), max(2.0, self.w * 0.015))   # smooth depth: no rubbery edges
            rel = np.clip(ds - self.focus, -0.6, 0.6)              # + nearer than subject, - behind it
            s = min(self.w, self.h)
            if self.move in ("dolly", "dolly-out"):
                g = (0.05 * A * (te if self.move == "dolly" else 1 - te)) * rel
                mx -= (self.xx - self.cx) * g * 0.5
                my -= (self.yy - self.cy) * g * 0.5
            elif self.move == "orbit":
                mx -= 0.035 * s * A * (te - 0.5) * 2 * rel
            elif self.move == "crane":
                my -= 0.035 * s * A * (te - 0.5) * 2 * rel
        return mx.astype(np.float32), my.astype(np.float32)

    def _dof(self, img, d, focus):
        """Lens-like depth of field. DOF = how strong the background blur gets; DOF_FALLOFF = how quickly it arrives
        (0 gentle, long roll-off like a wide lens · 1 abrupt, macro-like). A band around the subject's depth stays
        fully sharp, blur then grows smoothly with distance, and the sharp/soft seam is feathered at a width that
        scales with the frame, so there's no halo around the subject."""
        import cv2
        import numpy as np
        b = self.b
        amt, fall = float(b.DOF), min(1.0, max(0.0, float(b.DOF_FALLOFF)))
        hs = cv2.resize(img, (self.w // 2, self.h // 2), interpolation=cv2.INTER_AREA)
        s = max(0.8, self.w * 0.0038 * amt)                     # half-res sigma: ~2.5 px at 1080 wide, DOF 0.6
        l1 = cv2.resize(cv2.GaussianBlur(hs, (0, 0), s), (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        l2 = cv2.resize(cv2.GaussianBlur(hs, (0, 0), s * 2.2), (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        band = 0.04 + 0.06 * (1 - fall)                         # in-focus zone around the subject's depth
        span = 0.22 + 0.58 * (1 - fall)                         # depth distance over which blur reaches full
        x = np.clip((np.abs(d - focus) - band) / span, 0, 1)
        coc = x * x * (3 - 2 * x)                               # smoothstep: no sudden onset
        coc = cv2.GaussianBlur(coc, (0, 0), max(3.0, self.w * 0.006))[..., None]   # feathered seam, ~6 px at 1080
        a = np.clip(coc * 1.6, 0, 1)                            # sharp → light blur
        c2 = np.clip(coc * 1.6 - 0.6, 0, 1)                     # light → full blur, overlapping (no step)
        return img * (1 - a) + (l1 * (1 - c2) + l2 * c2) * a

    def _fringe(self, img):
        import cv2
        out = img.copy()
        out[..., 0] = cv2.remap(img[..., 0], *self._ca[0], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        out[..., 2] = cv2.remap(img[..., 2], *self._ca[1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        return out

    def _flare(self, img):
        import cv2
        import numpy as np
        hs = cv2.resize(img, (self.w // 4, self.h // 4), interpolation=cv2.INTER_AREA)
        lum = hs @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        hl = np.clip((lum - 0.82) / 0.18, 0, 1) ** 2
        if hl.max() < 0.02:
            return img
        k = max(9, (self.w // 4) // 3) | 1
        streak = cv2.blur(hl, (k, 1))                               # horizontal: the anamorphic signature
        streak = cv2.GaussianBlur(streak, (0, 0), 1.5)
        streak = cv2.resize(streak, (self.w, self.h), interpolation=cv2.INTER_LINEAR)[..., None]
        tint = np.array(_tint(self.b.ACCENT), np.float32)
        return img + streak * tint * 0.55 * float(self.b.FLARE)

    def _transition(self, img, k):
        import cv2
        import numpy as np
        n = min(5, self.n // 3)
        if n < 2:
            return img
        kind, p = None, 0.0
        if self.trans_out and k >= self.n - n:
            kind, p = self.trans_out, (k - (self.n - n) + 1) / n            # 0 → 1 into the cut
        elif self.trans_in and k < n:
            kind, p = self.trans_in, 1 - k / n                              # 1 → 0 out of the cut
            p = p * p
        if not kind or p <= 0:
            return img
        if kind == "whip":
            sgn = 1 if (self.trans_out and k >= self.n - n) else -1     # out: slides away; in: arrives from the far side
            shift = sgn * self.w * 0.18 * p * p
            M = np.float32([[1, 0, -shift], [0, 1, 0]])
            img = cv2.warpAffine(img, M, (self.w, self.h), borderMode=cv2.BORDER_REFLECT)
            L = max(3, int(self.w * 0.10 * p)) | 1
            return cv2.blur(img, (L, 1))
        # zoom-through: punch in with radial blur
        z = 1 + 0.30 * p
        acc = np.zeros_like(img)
        taps = 5
        for j in range(taps):
            zz = 1 + (z - 1) * (0.6 + 0.4 * j / (taps - 1))
            M = np.float32([[zz, 0, self.cx * (1 - zz)], [0, zz, self.cy * (1 - zz)]])
            acc += cv2.warpAffine(img, M, (self.w, self.h), borderMode=cv2.BORDER_REFLECT)
        return acc / taps


def _tint(accent):
    """Flare colour: the brand accent, else warm amber."""
    a = (accent or "").lstrip("#")
    if len(a) == 6:
        try:
            r, g, b = (int(a[i:i + 2], 16) / 255 for i in (0, 2, 4))
            return (r, g, b)
        except ValueError:
            pass
    return (1.0, 0.72, 0.42)


# ───────────────────────────────────────────────────────── planning
def choose_transitions(shots, brand, gfx=None):
    """Up to TRANSITION_MAX whip / zoom-through cuts, spread out, never inside the title or on the last cut."""
    for s in shots:
        s.trans_in = s.trans_out = None
    if brand.TRANSITIONS == "off" or len(shots) < 3:
        return []
    title_end = (gfx or {}).get("title", {}) or {}
    title_end = title_end.get("start", 0) + title_end.get("dur", 0) if title_end else 0
    cuts = [i for i in range(1, len(shots) - 1) if shots[i].start > title_end + 0.2
            and shots[i - 1].dur > 0.9 and shots[i].dur > 0.9]
    if not cuts:
        return []
    want = min(int(brand.TRANSITION_MAX), len(cuts))
    step = len(cuts) / want
    picked = [cuts[min(len(cuts) - 1, int(step * j + step / 2))] for j in range(want)]
    kinds = ("whip", "zoom") if brand.TRANSITIONS == "auto" else (brand.TRANSITIONS,)
    out = []
    for j, i in enumerate(picked):
        kind = kinds[j % len(kinds)]
        shots[i - 1].trans_out, shots[i].trans_in = kind, kind
        out.append((round(shots[i].start, 2), kind))
    return out


# ───────────────────────────────────────────────────────── apply to a rendered shot
def settings_key(brand, depth_src):
    return [VERSION, depth_src, brand.VFX, brand.CAMERA_3D, brand.DOF, brand.DOF_FALLOFF, brand.RACK_FOCUS, brand.RELIGHT, brand.LENS,
            brand.FLARE, brand.ACCENT]


def apply(shot_file, sh, i, brand, ctx, root, depth_engine=None):
    """Return a processed copy of shot_file (cached), or shot_file unchanged if VFX is off/unavailable."""
    if not enabled(brand):
        return shot_file
    use_depth = depth_ready(brand, root)
    trans = (getattr(sh, "trans_in", None), getattr(sh, "trans_out", None))
    if not (use_depth or brand.LENS > 0 or brand.FLARE > 0 or any(trans)):
        return shot_file
    dsrc = (depth_engine.source if depth_engine else "pending") if use_depth else "none"
    if use_depth and depth_engine is None:
        dsrc = "depth-anything-v2-small" if model_path(root) else "heuristic"
    key = hkey(os.path.basename(shot_file), settings_key(brand, dsrc), trans, i % len(MOVES), sh.clip.name)
    out = os.path.join(ctx.cache, "vfx", key + ".mp4")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    frames, fps = read_frames(shot_file)
    depth = None
    if use_depth:
        eng = depth_engine or Depth(root)
        depth = shot_depth(frames, eng, os.path.join(ctx.cache, "depth", os.path.basename(shot_file) + f".{eng.source}.npz"))
    S = Shot(frames, depth, sh, brand, i, eng.source if use_depth else "none")
    from concurrent.futures import ThreadPoolExecutor             # OpenCV/numpy release the GIL: frames in parallel
    from .util import ram_gb
    cap = 3 if 0 < ram_gb() <= 8.6 else 6                   # an 8 GB Mac: fewer frames in flight, no swapping
    workers = max(1, min(cap, (os.cpu_count() or 2) - 1))
    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(lambda kf: S.frame(*kf), enumerate(frames)))
    tmp = out + ".tmp.mp4"
    write_frames(done, fps, tmp, ctx)
    os.replace(tmp, out)
    ctx.log.write(f"vfx {sh.clip.name}: depth={dsrc} move={S.move} rack={S.rack} trans={trans}")
    return out


def shot_depth(frames, eng, cache):
    """Depth every few frames (cached), normalised per shot, interpolated in between."""
    import numpy as np
    n = len(frames)
    if os.path.exists(cache):
        z = np.load(cache)
        idx, maps = list(z["idx"]), list(z["maps"])
    else:
        step = max(1, n // 8)
        idx = sorted(set(list(range(0, n, step)) + [n - 1]))
        maps = normalise([eng(frames[j]) for j in idx])
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        np.savez_compressed(cache, idx=np.array(idx), maps=np.stack(maps).astype(np.float16))
        maps = [m.astype(np.float32) for m in maps]
    maps = [m.astype(np.float32) for m in maps]
    out = []
    for k in range(n):
        j = max(0, min(len(idx) - 2, np.searchsorted(idx, k, side="right") - 1)) if len(idx) > 1 else 0
        if len(idx) == 1:
            out.append(maps[0])
            continue
        a, b = idx[j], idx[j + 1]
        t = 0 if b == a else (k - a) / (b - a)
        out.append(maps[j] * (1 - t) + maps[j + 1] * t)
    return out


# ───────────────────────────────────────────────────────── RIFE slow-mo
def rife_hfr(src, start, length, factor, W, H, src_fps, ctx, root, pre_filters=()):
    """Source window → frames ×factor with RIFE → an HFR clip at src_fps×factor (cached). None if unavailable."""
    binary = rife_bin(root)
    if not binary or factor < 2:
        return None
    from .util import ffmpeg, file_key
    key = hkey(file_key(src), round(start, 3), round(length, 3), factor, W, H, list(pre_filters), "rife", 1)
    out = os.path.join(ctx.cache, "hfr", key + ".mp4")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="rife-", dir=ctx.cache)
    try:
        a, b = os.path.join(tmp, "in"), os.path.join(tmp, "out")
        os.makedirs(a)
        os.makedirs(b)
        vf = list(pre_filters) + [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}", "setsar=1",
                                  to_rgb("rgb24")]
        ffmpeg(["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", src, "-vf", ",".join(vf), "-fps_mode", "passthrough",
                os.path.join(a, "%08d.png")], ctx.log, "rife: extract")
        n_in = len(glob.glob(os.path.join(a, "*.png")))
        if n_in < 2:
            return None
        model = "rife-v4.6" if os.path.isdir(os.path.join(os.path.dirname(binary), "rife-v4.6")) else "rife-v4"
        p = subprocess.run([binary, "-i", a, "-o", b, "-n", str(n_in * factor), "-m",
                            os.path.join(os.path.dirname(binary), model), "-f", "%08d.png"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=1800)
        n_out = len(glob.glob(os.path.join(b, "*.png")))
        ctx.log.write(f"rife {os.path.basename(src)} ×{factor}: {n_in}→{n_out} frames (exit {p.returncode})")
        if p.returncode != 0 or n_out < n_in * 2:
            return None
        ffmpeg(["-framerate", f"{src_fps * factor:.6f}", "-i", os.path.join(b, "%08d.png"), "-vf", TO_YUV,
                *venc("inter", 14, W=W, H=H, draft=getattr(ctx, "draft", False)), *TAGS, out], ctx.log, "rife: encode")
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rife_factor(max_slow, src_fps, out_fps):
    """Smallest power of two that keeps slow-mo at or above the output frame rate (max 8)."""
    need = max_slow * out_fps / max(src_fps, 1)
    f = 1
    while f < need and f < 8:
        f *= 2
    return f if need > 1.02 else 1


def describe(brand, root):
    st = status(root)
    parts = []
    if not enabled(brand):
        return "off" if brand.VFX == "off" else "unavailable (install: ./install.sh --vfx)"
    parts.append("depth: " + ("model" if st["depth_model"] and st["onnxruntime"] else
                              "heuristic" if brand.VFX == "on" else "off (no model)"))
    parts.append("slow-mo: " + ("RIFE" if st["rife"] else "ffmpeg"))
    return " · ".join(parts)

