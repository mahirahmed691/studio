"""Cutting the product out of a photo, even a busy one.

  1. a PNG with real transparency is used as it is
  2. you say what the product is ("black cap"): SAM 3 (Meta, SAM License; MLX build, ~1 GB) finds every instance,
     studio takes the likeliest (or the one you tapped), then ISNet redraws the edges inside it (fabric, hair)
  3. no product named, or SAM 3 not installed: ISNet's most eye-catching thing, specks dropped; a tap keeps
     only the part you tapped
Sanity checks keep a wrong cut-out out of a video: nothing found, or implausibly small or huge, and the photo stays
a photo, with the reason.

SAM 3 runs in the shared Mac AI environment (.venv-ml, `./studio setup sam`; see mlenv.py) as a short-lived worker (tools/sam3_cut.py),
so the model only uses memory while it works. Results are cached per photo, product and tap.
"""
import json
import os
import shutil
import subprocess

from .util import StudioError, file_key, hkey, part_path

MODEL_DIR = os.path.join("models", "sam3-8bit")
MIN_AREA, MAX_AREA = 0.004, 0.92                             # share of the photo a product can plausibly cover
TIMEOUT = 300


def sam_python(root):
    from . import mlenv
    return mlenv.python_for(root, "mlx_vlm")


def sam_ready(root):
    d = os.path.join(root, MODEL_DIR)
    return bool(sam_python(root)) and os.path.isdir(d) and any(f.endswith(".safetensors") for f in os.listdir(d))


def status(root):
    from . import subject
    return {"sam3": sam_ready(root), "isnet": bool(subject.pick_model(root))}


def readable(photo, cache, log=None):
    """iPhone HEIC → a JPEG copy OpenCV can read; anything else as it is."""
    if not photo.lower().endswith((".heic", ".heif")):
        return photo
    out = os.path.join(cache, "heic", hkey(file_key(photo)) + ".jpg")
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        cmd = (["sips", "-s", "format", "jpeg", photo, "--out", out] if shutil.which("sips")
               else ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", photo, out])
        if subprocess.run(cmd, capture_output=True).returncode != 0 or not os.path.exists(out):
            raise StudioError(f"couldn't read {os.path.basename(photo)}")
    return out


# ───────────────────────────────────────────────────────── SAM 3
def candidates(root, photo, prompt, cache, log=None, box=None):
    """SAM 3 instances of `prompt`: {"w", "h", "candidates": [{"i", "score", "box", "mask"}]} (cached)."""
    key = hkey(file_key(photo), prompt.strip().lower(), list(box or []), 1)
    d = os.path.join(cache, "sam3", key)
    cj = os.path.join(d, "candidates.json")
    if not os.path.exists(cj):
        if not sam_ready(root):
            raise StudioError("SAM 3 isn't installed: ./studio sam setup")
        work = part_path(d)
        cmd = [sam_python(root), os.path.join(root, "tools", "sam3_cut.py"), "--image", photo, "--prompt", prompt,
               "--out-dir", work, "--model", os.path.join(root, MODEL_DIR)]
        if box:
            cmd += ["--box", ",".join(f"{v:.1f}" for v in box)]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise StudioError("SAM 3 took too long") from None
        if p.returncode != 0 or not os.path.exists(os.path.join(work, "candidates.json")):
            shutil.rmtree(work, ignore_errors=True)
            tail = " | ".join((p.stderr or p.stdout or "").strip().splitlines()[-4:])
            if log:
                log.write(f"sam3 failed (exit {p.returncode}): {tail}")
            raise StudioError("SAM 3 failed" + (" (out of memory?)" if p.returncode in (-9, 137) else ""))
        if os.path.isdir(d):                                 # another run finished the same search first: keep that
            shutil.rmtree(work, ignore_errors=True)
        else:
            try:
                os.replace(work, d)
            except OSError:
                shutil.rmtree(work, ignore_errors=True)
    r = json.load(open(cj))
    for c in r["candidates"]:
        c["mask"] = os.path.join(d, f"cand-{c['i']}.png")
    return r


def _load_mask(path):
    import cv2
    m = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    return None if m is None else m.astype("float32") / 255.0


def choose(cands, w, h, point=None):
    """The likeliest product: the tapped one, else score × how central and how sensibly sized it is."""
    best, best_s = None, -1.0
    for c in cands:
        m = _load_mask(c["mask"])
        if m is None:
            continue
        area = float((m > 0.5).mean())
        if point is not None:
            x, y = int(point[0] * (m.shape[1] - 1)), int(point[1] * (m.shape[0] - 1))
            if m[y, x] < 0.5:
                continue
            s = c["score"] + (1 - area)                     # tapped: the tightest instance under the finger
        else:
            if not MIN_AREA <= area <= MAX_AREA:
                continue
            x0, y0, x1, y1 = c["box"]
            cx, cy = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h
            central = 1 - min(1.0, ((cx - 0.5) ** 2 + (cy - 0.5) ** 2) ** 0.5 * 1.4)
            s = c["score"] * (0.55 + 0.25 * central + 0.20 * min(1.0, area / 0.12))
        if s > best_s:
            best, best_s = c, s
    return best


# ───────────────────────────────────────────────────────── the matte
def _components(a, point=None, keep_ratio=0.25):
    """Keep the tapped region, or the biggest one plus anything at least keep_ratio of its size (drops specks)."""
    import cv2
    import numpy as np
    n, lab, st, _ = cv2.connectedComponentsWithStats((a > 0.5).astype(np.uint8), 8)
    if n <= 1:
        return a
    if point is not None:
        x, y = int(point[0] * (a.shape[1] - 1)), int(point[1] * (a.shape[0] - 1))
        k = lab[y, x]
        if k == 0:
            return None
        keep = {k}
    else:
        sizes = st[1:, cv2.CC_STAT_AREA]
        big = sizes.max()
        keep = {i + 1 for i, s in enumerate(sizes) if s >= keep_ratio * big}
    region = np.isin(lab, list(keep)).astype(np.float32)
    region = cv2.dilate(region, np.ones((9, 9), np.uint8))
    return a * cv2.GaussianBlur(region, (0, 0), 3)


def _refine(root, rgb, sam_mask, log=None):
    """ISNet's softer edges inside SAM 3's region, when the two agree; SAM 3's mask, feathered, when they don't."""
    import cv2
    import numpy as np
    from . import subject
    H, W = sam_mask.shape
    ys, xs = np.where(sam_mask > 0.5)
    pad = int(0.10 * max(xs.max() - xs.min(), ys.max() - ys.min())) + 4
    x0, y0, x1, y1 = max(0, xs.min() - pad), max(0, ys.min() - pad), min(W, xs.max() + pad + 1), min(H, ys.max() + pad + 1)
    feathered = cv2.GaussianBlur(sam_mask, (0, 0), max(1.0, max(W, H) / 900))
    model = subject.pick_model(root)
    if not model:
        return feathered, "sam3"
    crop = subject.Segmenter(root, model)(rgb[y0:y1, x0:x1])
    m_crop = sam_mask[y0:y1, x0:x1] > 0.5
    inter = float((m_crop & (crop > 0.5)).sum()); union = float((m_crop | (crop > 0.5)).sum()) or 1.0
    if inter / union < 0.6:
        if log:
            log.write(f"product cut: ISNet disagrees with SAM 3 (IoU {inter / union:.2f}) — SAM 3's edges")
        return feathered, "sam3"
    k = max(3, int(max(x1 - x0, y1 - y0) * 0.03)) | 1
    allow = cv2.GaussianBlur(cv2.dilate(m_crop.astype(np.float32), np.ones((k, k), np.uint8)), (0, 0), k / 3)
    out = np.zeros_like(sam_mask)
    out[y0:y1, x0:x1] = np.clip(crop * allow, 0, 1)
    return out, "sam3+isnet"


def matte(root, photo, product="", point=None, cache=None, log=None):
    """→ (rgb uint8, alpha float32 0..1, info {"by", "note"}). Raises StudioError when there's no believable cut-out."""
    import cv2
    import numpy as np
    from . import subject
    cache = cache or os.path.join(root, ".cache")
    photo = readable(photo, cache, log)
    img = cv2.imread(photo, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise StudioError(f"can't read {os.path.basename(photo)}")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    if img.shape[2] == 4 and int(img[..., 3].min()) < 250:
        return cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2RGB), img[..., 3].astype(np.float32) / 255.0, {"by": "png", "note": ""}
    rgb = cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2RGB)
    H, W = rgb.shape[:2]
    product = (product or "").strip()
    note = ""
    if product and sam_ready(root):
        try:
            r = candidates(root, photo, product, cache, log)
            c = choose(r["candidates"], W, H, point)
            if c is None and point is not None:              # tapped something SAM 3 hadn't picked: ask around the tap
                side = 0.22 * min(W, H)
                px, py = point[0] * W, point[1] * H
                r = candidates(root, photo, product, cache, log, box=(px - side, py - side, px + side, py + side))
                c = choose(r["candidates"], W, H, point)
            if c is not None:
                a, by = _refine(root, rgb, _load_mask(c["mask"]), log)
                return rgb, _check(a), {"by": by, "note": f"found {len(r['candidates'])} × {product!r}",
                                        "score": c["score"]}
            note = f"SAM 3 didn't find {product!r}" + (" there" if point is not None else "")
        except StudioError as e:
            note = str(e)
        if log:
            log.write(f"product cut: {note}; falling back to the salient subject")
    elif product and log:
        log.write("product cut: SAM 3 not installed (./studio sam setup) — salient subject instead")
    name = subject.pick_model(root)
    if not name:
        raise StudioError("cutting out needs the subject model: ./install.sh --vfx (or a PNG with transparency)")
    a = subject.Segmenter(root, name)(rgb)
    a2 = _components(a, point)
    if a2 is None:
        raise StudioError("nothing to cut out where you tapped — tap on the product itself")
    return rgb, _check(a2), {"by": "isnet", "note": note}


def _check(a):
    area = float((a > 0.5).mean())
    if area < MIN_AREA:
        raise StudioError("no clear product in this photo")
    if area > MAX_AREA:
        raise StudioError("the cut-out is nearly the whole photo — try a photo with some background around the product")
    return a


def preview(rgb, a, out, max_side=900):
    """What was cut out: the photo dimmed outside the cut, with a gold edge, for checking and tap-to-fix."""
    import cv2
    import numpy as np
    s = min(1.0, max_side / max(rgb.shape[:2]))
    if s < 1:
        rgb = cv2.resize(rgb, (int(rgb.shape[1] * s), int(rgb.shape[0] * s)), interpolation=cv2.INTER_AREA)
        a = cv2.resize(a, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_LINEAR)
    f = rgb.astype(np.float32) / 255.0
    dim = f * 0.22 + 0.04
    o = f * a[..., None] + dim * (1 - a[..., None])
    edge = cv2.morphologyEx((a > 0.5).astype(np.uint8), cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)).astype(bool)
    o[edge] = (0.96, 0.77, 0.26)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cv2.imwrite(out, cv2.cvtColor((o * 255).astype(np.uint8), cv2.COLOR_RGB2BGR))
    return out
