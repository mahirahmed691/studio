"""Subject layer: who or what the shot is about, as a soft matte, made locally by an open model.

Used for
  · words behind the subject: the "behind" caption look tucks huge words behind the person or product
    (the cut-out is laid back over the captions, only while the words stay readable)
  · subject-aware reframing: 4:5 and 1:1 crops follow where the subject actually sits

Models (ONNX, run by onnxruntime with CoreML when it can; both optional, in models/):
  isnet-general-use.onnx   ISNet / DIS, Apache-2.0 (~180 MB): clean edges, the default
  u2netp.onnx              U²-Net portable, Apache-2.0 (~5 MB): fast, rougher, used for drafts or as the fallback
Both are the files the rembg project publishes (MIT). ./install.sh --vfx downloads them.

The matte is computed once per edited picture (main-v*.mov) and cached by its content, so re-captioning and other
formats reuse it. Missing model / numpy / cv2 / onnxruntime = no subject layer: the captions sit in front as usual.
"""
import json
import os
import subprocess

from .util import StudioError, encoder_done, encoder_write, file_key, hkey, pipe_encoder, probe, part_path

VERSION = 1
MODELS = {   # name: (file, url, input side, mean, std)
    "isnet": ("isnet-general-use.onnx", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
              1024, (0.5, 0.5, 0.5), (1.0, 1.0, 1.0)),
    "u2netp": ("u2netp.onnx", "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
               320, (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)),
}
MATTE_LONG = 960            # matte resolution (long side); ffmpeg scales it to the output with a soft edge
SAMPLE_FPS = 8.0            # model runs per second of video (between samples the matte is interpolated)
CUT_DIFF = 30.0             # mean abs difference (0-255, RGB) on a thumbnail that counts as a cut
COVER_MAX = 0.42            # behind-text: subject covering more of the caption band than this = words go in front
MIN_WINDOW = 0.5            # seconds: shorter behind/front flips are smoothed out


def _imp(name):
    try:
        return __import__(name)
    except Exception:                                        # noqa: BLE001
        return None


def model_file(root, name):
    p = os.path.join(root, "models", MODELS[name][0])
    return p if os.path.exists(p) and os.path.getsize(p) > 1_000_000 else ""


def pick_model(root, prefer="auto", draft=False):
    """The model to use: isnet, then u2netp (drafts prefer u2netp). '' when none is installed."""
    order = ["u2netp", "isnet"] if (draft or prefer == "u2netp") else ["isnet", "u2netp"]
    for name in order:
        if model_file(root, name):
            return name
    return ""


def ready(root, brand=None):
    if brand is not None and getattr(brand, "SUBJECT_LAYER", "auto") == "off":
        return False
    return bool(pick_model(root)) and all(_imp(m) for m in ("numpy", "cv2", "onnxruntime"))


def status(root):
    return {k: bool(model_file(root, k)) for k in MODELS} | {"ready": ready(root)}


# ───────────────────────────────────────────────────────── the model
class Segmenter:
    def __init__(self, root, name):
        import onnxruntime as ort
        self.name = name
        fname, _, side, mean, std = MODELS[name]
        self.side, self.mean, self.std = side, mean, std
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.session = None
        for providers in (["CoreMLExecutionProvider", "CPUExecutionProvider"], ["CPUExecutionProvider"]):
            providers = [p for p in providers if p in ort.get_available_providers()]
            try:
                self.session = ort.InferenceSession(os.path.join(root, "models", fname), opts, providers=providers)
                break
            except Exception:                                # noqa: BLE001 — CoreML can refuse a graph; CPU won't
                continue
        if self.session is None:
            raise StudioError(f"subject model {fname} didn't load")
        self.inp = self.session.get_inputs()[0].name
        shape = self.session.get_inputs()[0].shape
        if len(shape) == 4 and isinstance(shape[2], int) and isinstance(shape[3], int):
            self.side = shape[2]

    def __call__(self, rgb):
        """RGB uint8 frame → matte float32 0..1 at the frame's size."""
        import cv2
        import numpy as np
        h, w = rgb.shape[:2]
        x = cv2.resize(rgb, (self.side, self.side), interpolation=cv2.INTER_AREA).astype(np.float32)
        x /= max(float(x.max()), 1e-6)
        x = (x - np.array(self.mean, np.float32)) / np.array(self.std, np.float32)
        y = self.session.run(None, {self.inp: x.transpose(2, 0, 1)[None]})[0]
        return to_matte(np.squeeze(y), w, h)


def to_matte(pred, w, h):
    """Raw model output → 0..1 matte at w×h. Logits get a sigmoid; a frame with no clear subject stays empty."""
    import cv2
    import numpy as np
    p = np.asarray(pred, np.float32)
    if p.ndim == 3:
        p = p[0]
    if p.min() < -0.05 or p.max() > 1.05:
        p = 1.0 / (1.0 + np.exp(-p))
    p = np.clip(p, 0.0, 1.0)
    if p.max() < 0.25:                                       # nothing salient: don't stretch noise into a subject
        return np.zeros((h, w), np.float32)
    p = np.clip((p - 0.08) / 0.84, 0.0, 1.0)                 # firm up the core, keep soft edges
    return cv2.resize(p, (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 1)


# ───────────────────────────────────────────────────────── a matte for a whole edit
def plan_samples(n, fps, cuts, sample_fps=SAMPLE_FPS):
    """Frames to run the model on: every k-th frame, plus the first and last frame of every scene."""
    k = max(1, int(round(fps / max(0.5, sample_fps))))
    s = set(range(0, n, k)) | {n - 1}
    bounds = sorted(set([0, *cuts, n]))
    for a, b in zip(bounds, bounds[1:]):
        if b > a:
            s.add(a); s.add(b - 1)
    return sorted(i for i in s if 0 <= i < n)


def scenes(cuts, n):
    b = sorted(set([0, *[c for c in cuts if 0 < c < n], n]))
    return list(zip(b, b[1:]))


def interpolate(samples, n, cuts):
    """{frame: matte uint8} at sampled frames → a matte for every frame, never blending across a cut."""
    import numpy as np
    out = [None] * n
    for a, b in scenes(cuts, n):
        keys = sorted(i for i in samples if a <= i < b)
        if not keys:
            continue
        for i in range(a, b):
            lo = max((k for k in keys if k <= i), default=keys[0])
            hi = min((k for k in keys if k >= i), default=keys[-1])
            if lo == hi:
                out[i] = samples[lo]
            else:
                t = (i - lo) / (hi - lo)
                out[i] = (samples[lo].astype(np.float32) * (1 - t) + samples[hi].astype(np.float32) * t).astype(np.uint8)
    return out


def matte_path(main, ctx, model):
    return os.path.join(ctx.cache, "subject", hkey(file_key(main), model, MATTE_LONG, SAMPLE_FPS, VERSION) + ".mkv")


def build(main, ctx, root, model="", log=None):
    """main.mov → <cache>/subject/<key>.mkv (grey matte, same frames as main) and <key>.json (coverage stats).
    Returns the matte path, or '' when the subject layer isn't available."""
    import cv2
    import numpy as np
    model = model or pick_model(root, draft=getattr(ctx, "draft", False))
    if not model:
        return ""
    out = matte_path(main, ctx, model)
    if os.path.exists(out) and os.path.exists(out[:-4] + ".json"):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    p = probe(main)
    if not p or not p["has_video"]:
        return ""
    W, H, fps = p["width"], p["height"], p["fps"] or 30.0
    s = MATTE_LONG / max(W, H)
    mw, mh = max(2, int(W * s) // 2 * 2), max(2, int(H * s) // 2 * 2)
    seg = Segmenter(root, model)
    rd = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", main, "-vf", f"scale={mw}:{mh}:flags=area,format=rgb24",
                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    k = max(1, int(round(fps / SAMPLE_FPS)))
    samples, cuts, prev_thumb, prev_frame, i = {}, [], None, None, 0
    size = mw * mh * 3
    while True:
        buf = rd.stdout.read(size)
        if len(buf) < size:
            break
        f = np.frombuffer(buf, np.uint8).reshape(mh, mw, 3)
        thumb = cv2.resize(f, (48, 84), interpolation=cv2.INTER_AREA).astype(np.float32)   # colour: a cut can keep its brightness
        if prev_thumb is not None and float(np.abs(thumb - prev_thumb).mean()) > CUT_DIFF:
            cuts.append(i)
            if (i - 1) not in samples:                       # last frame of the scene that just ended
                samples[i - 1] = (seg(prev_frame) * 255).astype(np.uint8)
            samples[i] = (seg(f) * 255).astype(np.uint8)
        elif i % k == 0:
            samples[i] = (seg(f) * 255).astype(np.uint8)
        prev_thumb, prev_frame, i = thumb, f, i + 1
    rd.wait()
    n = i
    if n == 0:
        return ""
    if (n - 1) not in samples:
        samples[n - 1] = (seg(prev_frame) * 255).astype(np.uint8)
    frames = interpolate(samples, n, cuts)
    tmp = part_path(out, ".mkv")
    wr = pipe_encoder(["-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{mw}x{mh}", "-r", f"{fps:.5f}", "-i", "-",
                       "-c:v", "ffv1", "-pix_fmt", "gray", tmp])
    smooth = None
    cover, cy = [], []
    for j, m in enumerate(frames):
        m = m if m is not None else np.zeros((mh, mw), np.uint8)
        if j in cuts or smooth is None:
            smooth = m.astype(np.float32)
        else:                                                # light temporal smoothing kills edge flicker
            smooth = smooth * 0.35 + m.astype(np.float32) * 0.65
        mm = smooth.clip(0, 255).astype(np.uint8)
        if not encoder_write(wr, mm.tobytes()):
            break
        rows = mm.astype(np.float32).mean(axis=1) / 255.0   # per-row coverage, kept small for the stats file
        cover.append([round(float(v), 3) for v in rows[:: max(1, mh // 64)]])
        tot = float(rows.sum())
        cy.append(round(float((rows * np.arange(mh)).sum() / tot / mh), 3) if tot > 0.5 else None)
    encoder_done(wr, "subject matte encode", tmp)
    os.replace(tmp, out)
    json.dump({"fps": fps, "frames": n, "cuts": cuts, "model": model, "rows": cover, "cy": cy},
              open(out[:-4] + ".json", "w"))
    if log:
        log.write(f"subject matte {os.path.basename(main)}: {model}, {len(samples)} model runs, {n} frames, {len(cuts)} cuts")
    return out


def stats(matte):
    try:
        return json.load(open(matte[:-4] + ".json"))
    except (OSError, ValueError):
        return {}


# ───────────────────────────────────────────────────────── uses
def behind_windows(st, band, dur, cover_max=COVER_MAX, min_len=MIN_WINDOW):
    """Time windows where the subject may sit in front of the caption band without hiding the words.
    band: (top, bottom) as fractions of the frame height. → [(start, end)] in seconds."""
    rows, fps = st.get("rows") or [], float(st.get("fps") or 30.0)
    if not rows:
        return []
    top, bot = band
    ok = []
    for r in rows:
        a, b = int(top * len(r)), max(int(top * len(r)) + 1, int(bot * len(r)))
        seg = r[a:b] or [0.0]
        ok.append(sum(seg) / len(seg) <= cover_max)
    wins, start = [], None
    for i, good in enumerate(ok + [False]):
        if good and start is None:
            start = i
        elif not good and start is not None:
            wins.append([start / fps, i / fps]); start = None
    merged = []                                              # fill short "front" gaps, drop short "behind" blips
    for w in wins:
        if merged and w[0] - merged[-1][1] < min_len:
            merged[-1][1] = w[1]
        else:
            merged.append(w)
    return [(round(a, 3), round(min(b, dur), 3)) for a, b in merged if b - a >= min_len]


def enable_expr(windows):
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in windows) or "0"


CLEAR_OK = 0.10             # the look's own caption position is kept while the subject covers ≤10% of its band


def busy_rows(main, n=8, long=256):
    """No-model stand-in for the matte stats: per-row share of 'busy' pixels (edges, or far from the frame's own
    background tone) at n frames spread over the video. Same shape as stats()['rows']; [] when it can't read."""
    import cv2
    import numpy as np
    p = probe(main)
    if not p or not p.get("has_video") or not p.get("duration"):
        return []
    W, H = int(p.get("width") or 1080), int(p.get("height") or 1920)
    s = long / max(W, H)
    w, h = max(2, int(W * s) // 2 * 2), max(2, int(H * s) // 2 * 2)
    rate = n / max(0.5, float(p["duration"]))
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", main, "-vf",
                        f"fps={rate:.4f},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    buf, size, rows = r.stdout, w * h, []
    k = np.ones((5, 5), np.uint8)
    for i in range(len(buf) // size):
        f = np.frombuffer(buf[i * size:(i + 1) * size], np.uint8).reshape(h, w)
        g = cv2.GaussianBlur(f, (0, 0), 1.2).astype(np.float32)
        mag = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
        busy = (mag > 48) | (np.abs(g - float(np.median(g))) > 38)
        busy = cv2.morphologyEx(busy.astype(np.uint8), cv2.MORPH_CLOSE, k)
        rr = busy.astype(np.float32).mean(axis=1)
        rows.append([round(float(v), 3) for v in rr[:: max(1, h // 64)]])
    return rows


def band_cover(rows, band):
    """Mean share of the caption band the subject (or busy picture) covers, over all frames."""
    top, bot = band
    vals = []
    for r in rows or []:
        a = int(top * len(r)); b = max(a + 1, int(bot * len(r)))
        seg = r[a:b] or [0.0]
        vals.append(sum(seg) / len(seg))
    return sum(vals) / len(vals) if vals else 0.0


def clear_position(rows, table, scale=1.0, prefer="low"):
    """The caption position whose band the subject covers least. The look's own position (prefer) is kept while
    it is clear enough, or nearly as clear as the best. → (position, {position: cover})."""
    order = [prefer] + [p for p in ("low", "midlow", "high", "mid") if p != prefer and p in table]
    if not rows or prefer not in table:
        return prefer, {}
    cover = {p: round(band_cover(rows, caption_band(table[p], scale)), 3) for p in order}
    best = min(order, key=lambda p: (cover[p], order.index(p)))
    keep = cover[prefer] <= max(CLEAR_OK, cover[best] + 0.04)
    return (prefer if keep else best), cover


def caption_band(y, scale=1.0):
    """Where the caption block sits: its centre (fraction of height) ± about two lines of huge type."""
    half = 0.075 * max(0.6, float(scale))
    return (max(0.0, y - half), min(1.0, y + half))


def crop_frac(fmt):
    """Kept height ÷ 9:16 master height when formats.reframe_filter crops to fmt (1.0 = no crop)."""
    return {"4:5": (5 / 4) / (16 / 9), "1:1": 1 / (16 / 9)}.get(fmt, 1.0)


def focus_y(st, crop_frac):
    """Vertical crop position (0 top … 1 bottom, as formats.reframe_filter wants) that keeps the subject centred.
    crop_frac: kept height ÷ source height. None when the subject isn't clear enough to steer by."""
    cys = sorted(c for c in (st.get("cy") or []) if c is not None)
    if len(cys) < max(3, len(st.get("cy") or []) // 3) or crop_frac >= 0.999:
        return None
    cy = cys[len(cys) // 2]
    return round(min(1.0, max(0.0, (cy - crop_frac / 2) / (1 - crop_frac))), 3)
