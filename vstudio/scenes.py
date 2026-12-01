"""Scenes: your real product or person, cut out of a photo, composited into a generated (or drawn) moving scene.

Layers, bottom to top:
  1. background plate     generate.py: FastMetal from a prompt, your own background clip, or a studio backdrop
  2. camera               slow push-in on the plate, softened like a shallow depth of field
  3. contact shadow       so the subject sits on the floor instead of floating over it
  4. subject              the photo's subject (subject.py's ISNet matte, or a PNG's own transparency),
                          colour-matched to the plate, pushed in faster than the background (parallax)
  5. light wrap           the plate's light spilling over the subject's edges
The film look, grain, captions (Behind included), music and sound are added later by the normal edit, which is
what finally glues the layers into one picture.

SCENES=photos in a brand (or render --scenes) turns every photo in the clips folder into a scene shot.
SCENE_PROMPT describes the place ('rainy neon street at night'); empty = the AI picks one for the brand.
SCENE_PLATE uses a background clip of your own instead of generating one.
SCENE_PRODUCT names the product to cut out ("black cap") for busy photos (SAM 3, productcut.py).
"""
import json
import os
import subprocess

from .util import StudioError, encoder_done, encoder_write, file_key, hkey, pipe_encoder, probe, part_path

VERSION = 1


# ───────────────────────────────────────────────────────── the subject
def cutout(root, photo, product="", point=None, cache=None, log=None):
    """Photo → RGBA cut-out (uint8) trimmed to the product, and how it was found (productcut.py).
    product: what to cut out ("black cap"; SAM 3 when installed). point: (x, y) fractions of a tap on it."""
    import numpy as np
    from . import productcut
    rgb, a, info = productcut.matte(root, photo, product, point, cache, log)
    if info["by"] != "png":
        a = refine(a)
    ys, xs = np.where(a > 0.06)
    if len(ys) < 0.004 * a.size:
        raise StudioError(f"no clear subject in {os.path.basename(photo)}")
    pad = 4
    y0, y1 = max(0, ys.min() - pad), min(a.shape[0], ys.max() + pad + 1)
    x0, x1 = max(0, xs.min() - pad), min(a.shape[1], xs.max() + pad + 1)
    return np.dstack([rgb[y0:y1, x0:x1], (a[y0:y1, x0:x1] * 255).astype(np.uint8)]), info


def refine(a):
    """Matte clean-up: pull the edge in a pixel (kills the old background's halo), then soften it."""
    import cv2
    import numpy as np
    a = np.clip(a.astype(np.float32), 0, 1)
    k = max(1, int(round(max(a.shape) / 900)))
    a = cv2.erode(a, np.ones((2 * k + 1, 2 * k + 1), np.uint8))
    return np.clip(cv2.GaussianBlur(a, (0, 0), 0.8 * k), 0, 1)


def colour_match(rgb, alpha, target, strength=0.45):
    """Nudge the subject's colour and contrast toward the plate (Lab mean/std), so it looks lit by the same scene."""
    import cv2
    import numpy as np
    m = alpha > 0.5
    if m.sum() < 50:
        return rgb
    src = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    tgt = cv2.cvtColor(target, cv2.COLOR_RGB2LAB).astype(np.float32).reshape(-1, 3)
    sm, ss = src[m].mean(0), src[m].std(0) + 1e-3
    tm, ts = tgt.mean(0), tgt.std(0) + 1e-3
    gain = np.array([1.0, 1.0, 1.0], np.float32) + strength * (np.clip(ts / ss, 0.6, 1.5) - 1)
    gain[0] = 1 + strength * 0.5 * (np.clip(ts[0] / ss[0], 0.75, 1.25) - 1)      # keep the product's own contrast
    shift = strength * (tm - sm) * np.array([0.35, 0.3, 0.3], np.float32)        # a hint of the scene's light: a product keeps its real colour
    out = (src - sm) * gain + sm + shift
    return cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)


# ───────────────────────────────────────────────────────── the plate
def plate_reader(plate, W, H, fps, seconds):
    """Background plate → a stream of W×H RGB frames at fps for `seconds`: interpolated up from 16 fps,
    played forwards then backwards when it's shorter than the shot (no jump)."""
    p = probe(plate)
    if not p or not p["has_video"]:
        raise StudioError(f"background plate unreadable: {plate}")
    pre = []
    if p["fps"] and p["fps"] < fps - 1:                      # generated plates are 16 fps
        pre.append(f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    pre.append(f"fps={fps}")
    chain = ",".join(pre)
    fit = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic,crop={W}:{H},format=rgb24"
    if p["duration"] and p["duration"] < seconds - 0.05:
        fc = f"[0:v]{chain},split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1,loop=loop=-1:size=32767,{fit}[v]"
    else:
        fc = f"[0:v]{chain},{fit}[v]"
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", plate, "-filter_complex", fc, "-map", "[v]",
                             "-t", f"{seconds:.3f}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    return proc


# ───────────────────────────────────────────────────────── compositing
def _place(cut, W, H, place, scale):
    """Base size and position of the subject: (h, w, cx, bottom_y)."""
    ch, cw = cut.shape[:2]
    h = H * scale
    w = h * cw / ch
    if w > W * 0.82:
        w = W * 0.82; h = w * ch / cw
    bottom = H * 0.86 if place == "ground" else H * 0.5 + h / 2
    return h, w, W / 2, bottom


def _shadow(W, H, cx, bottom, w, h):
    """Contact shadow: a tight dark core where it touches, a wider soft falloff."""
    import numpy as np
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    core = np.exp(-(((xx - cx) / (w * 0.42)) ** 2 + ((yy - bottom) / max(3.0, h * 0.018)) ** 2))
    soft = np.exp(-(((xx - cx) / (w * 0.70)) ** 2 + ((yy - bottom - h * 0.01) / max(6.0, h * 0.06)) ** 2))
    return np.clip(core * 0.55 + soft * 0.30, 0, 0.75)


def light_of(rgb):
    """Where the scene's light comes from: x in −1 (left) … +1 (right), and how strongly directional (0..1)."""
    import cv2
    import numpy as np
    g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(rgb, (96, 170)), cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 6)
    hi = g >= np.percentile(g, 85)
    xs = np.where(hi)[1]
    if not len(xs):
        return 0.0, 0.0
    x = float(xs.mean() / (g.shape[1] - 1) * 2 - 1)
    contrast = float((g[hi].mean() - g.mean()) / max(1.0, g.mean()))
    return max(-1.0, min(1.0, x)), max(0.0, min(1.0, contrast * 1.5))


def relight(rgb, alpha, lx, strength):
    """Brighten the side facing the scene's light and shade the other, a touch of top light: lit by the same sun."""
    import numpy as np
    h, w = rgb.shape[:2]
    xx = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
    yy = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    gain = 1 + 0.16 * strength * lx * xx - 0.05 * yy
    return np.clip(rgb.astype(np.float32) * gain[..., None], 0, 255).astype(np.uint8)


def cast_shadow(alpha, bw, bh, W, H, cx, bottom, lx):
    """The subject's own shape laid on the floor, away from the light: squashed, sheared, soft, fading out."""
    import cv2
    import numpy as np
    a = cv2.resize(alpha, (max(2, int(bw)), max(2, int(bh))), interpolation=cv2.INTER_AREA)
    sh_h = max(2, int(bh * 0.20))
    flat = cv2.resize(a[::-1], (a.shape[1], sh_h), interpolation=cv2.INTER_AREA)
    flat *= np.linspace(1.0, 0.15, sh_h, dtype=np.float32)[:, None]          # fades with distance from the base
    shear = -lx * 0.9                                                         # falls away from the light
    M = np.float32([[1, shear, max(0.0, -shear * sh_h)], [0, 1, 0]])
    wide = a.shape[1] + int(abs(shear) * sh_h) + 2
    flat = cv2.warpAffine(flat, M, (wide, sh_h))
    out = np.zeros((H, W), np.float32)
    x0 = int(round(cx - a.shape[1] / 2 - (wide - a.shape[1]) * (1 if shear < 0 else 0)))
    y0 = int(round(bottom - sh_h * 0.08))
    X0, Y0, X1, Y1 = max(0, x0), max(0, y0), min(W, x0 + wide), min(H, y0 + sh_h)
    if X1 > X0 and Y1 > Y0:
        out[Y0:Y1, X0:X1] = flat[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
    return cv2.GaussianBlur(out, (0, 0), max(3.0, bh * 0.025)) * 0.38


def glossy_floor(rgb):
    """True when the floor under the subject looks smooth enough to reflect (studio sweeps, polished plinths)."""
    import cv2
    import numpy as np
    h = rgb.shape[0]
    g = cv2.cvtColor(rgb[int(h * 0.80):], cv2.COLOR_RGB2GRAY).astype(np.float32)
    g = cv2.GaussianBlur(g, (0, 0), 1.5 * h / 960)          # fine noise and grain aren't texture
    return float(np.abs(cv2.Laplacian(g, cv2.CV_32F)).mean()) < 0.25


def noise_of(rgb):
    """Fine noise level (0-255 units) of an image, from its high frequencies."""
    import cv2
    import numpy as np
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return float(np.median(np.abs(g - cv2.GaussianBlur(g, (0, 0), 1.2)))) * 1.4826


def composite(cut, plate, out, W=1080, H=1920, fps=30, seconds=5.0, place="ground", scale=0.56, dof=0.6,
              wrap=0.35, match=0.45, push=0.07, log=None, reflect=None):
    """RGBA cut-out + background plate → a layered scene clip at W×H. reflect: None = when the floor looks glossy."""
    import cv2
    import numpy as np
    rd = plate_reader(plate, W, H, fps, seconds)
    size = W * H * 3
    n = int(round(seconds * fps))
    first = rd.stdout.read(size)
    if len(first) < size:
        raise StudioError("background plate gave no frames")
    first_rgb = np.frombuffer(first, np.uint8).reshape(H, W, 3)
    rgb0, a0 = cut[..., :3], cut[..., 3].astype(np.float32) / 255.0
    rgb0 = colour_match(rgb0, a0, cv2.resize(first_rgb, (W // 4, H // 4)), match)
    lx, ls = light_of(first_rgb)
    rgb0 = relight(rgb0, a0, lx, ls)                          # lit from the scene's side
    sub_noise, bg_noise = noise_of(rgb0), noise_of(first_rgb)
    bh, bw, cx, bottom = _place(cut, W, H, place, scale)
    shadow = None
    if place == "ground":
        shadow = np.maximum(_shadow(W, H, cx, bottom, bw, bh), cast_shadow(a0, bw, bh, W, H, cx, bottom, lx) * (0.5 + 0.5 * ls))
    reflect = (place == "ground" and glossy_floor(first_rgb)) if reflect is None else (reflect and place == "ground")
    grain = max(0.0, bg_noise - sub_noise) / 255.0                # a crisp photo in a softer, noisier scene: match it
    rng = np.random.default_rng(7)
    if log:
        log.write(f"scene light x={lx:+.2f} strength={ls:.2f} reflect={reflect} grain={grain * 255:.1f}")
    sig_bg = max(0.0, dof) * H / 260                         # depth of field on the plate (also hides its 480p)
    tmp = part_path(out, ".mp4")
    wr = pipe_encoder(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
                       "-crf", "15", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp])
    buf = first
    for i in range(n):
        if i:
            nxt = rd.stdout.read(size)
            buf = nxt if len(nxt) == size else buf           # plate ran short: hold its last frame
        t = i / max(1, n - 1)
        e = t * t * (3 - 2 * t)                              # ease in-out
        bg = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        zb = 1 + push * 0.45 * e                             # background pushes in slower: parallax
        M = cv2.getRotationMatrix2D((W / 2, H * 0.55), 0, zb)
        bg = cv2.warpAffine(bg, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        if sig_bg > 0.3:
            bg = cv2.GaussianBlur(bg, (0, 0), sig_bg)
        f = bg.astype(np.float32) / 255.0
        zs = 1 + push * e
        bob = 0.0 if place == "ground" else np.sin(t * 3.1416 * 1.2) * H * 0.006
        if shadow is not None:
            sh = cv2.warpAffine(shadow, cv2.getRotationMatrix2D((W / 2, H * 0.55), 0, zs), (W, H))
            f *= (1 - sh)[..., None]
        sw, shh = max(2, int(bw * zs)), max(2, int(bh * zs))
        srgb = cv2.resize(rgb0, (sw, shh), interpolation=cv2.INTER_AREA if zs <= 1 else cv2.INTER_CUBIC)
        sa = cv2.resize(a0, (sw, shh), interpolation=cv2.INTER_LINEAR)
        x0 = int(round(cx - sw / 2))
        y0 = int(round(bottom + (bottom - H * 0.55) * (zs - 1) - shh + bob))   # grows from the camera's centre
        X0, Y0, X1, Y1 = max(0, x0), max(0, y0), min(W, x0 + sw), min(H, y0 + shh)
        if reflect:                                           # a faint, fading mirror image on a glossy floor
            ry0, rh = y0 + shh, int(shh * 0.35)
            RY1 = min(H, ry0 + rh)
            if RY1 > ry0 and X1 > X0:
                rr = srgb[::-1][:RY1 - ry0, X0 - x0:X1 - x0].astype(np.float32) / 255.0
                ra = sa[::-1][:RY1 - ry0, X0 - x0:X1 - x0, None] * np.linspace(0.16, 0, RY1 - ry0, dtype=np.float32)[:, None, None]
                f[ry0:RY1, X0:X1] = rr * ra + f[ry0:RY1, X0:X1] * (1 - ra)
        if X1 > X0 and Y1 > Y0:
            s = srgb[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0].astype(np.float32) / 255.0
            if grain > 0.002:
                s = np.clip(s + rng.normal(0, grain, s.shape[:2]).astype(np.float32)[..., None], 0, 1)
            a = sa[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0][..., None]
            roi = f[Y0:Y1, X0:X1]
            if wrap > 0:                                     # light wrap: the scene's light bleeds over the edges
                k = max(3, int(min(sw, shh) * 0.035)) | 1
                inner = cv2.GaussianBlur(cv2.erode(a[..., 0], np.ones((k, k), np.uint8)), (0, 0), k * 0.5)[..., None]
                edge = np.clip(a - inner, 0, 1)
                glow = cv2.GaussianBlur(roi, (0, 0), max(4.0, k * 1.5))
                side = 1 + 0.6 * ls * lx * np.linspace(-1, 1, s.shape[1], dtype=np.float32)[None, :, None]   # rim on the lit side
                s = 1 - (1 - s) * (1 - np.clip(glow * edge * wrap * 2.2 * side, 0, 1))
            f[Y0:Y1, X0:X1] = s * a + roi * (1 - a)
        if not encoder_write(wr, (np.clip(f, 0, 1) * 255 + 0.5).astype(np.uint8).tobytes()):
            break
    rd.stdout.close(); rd.wait()
    encoder_done(wr, "scene encode", tmp)
    os.replace(tmp, out)
    if log:
        log.write(f"scene: {os.path.basename(out)} {W}x{H} {seconds:.1f}s place={place}")
    return out


# ───────────────────────────────────────────────────────── whole scenes
def make(root, photo, cache, log, brand=None, prompt="", plate="", seconds=5.0, W=1080, H=1920, fps=30,
         place="", llm=None, say=None, generator="", product=None, point=None):
    """A photo → a layered scene clip (cached). Returns {"path", "plate", "generator", "prompt"}."""
    from . import generate
    accent = getattr(brand, "ACCENT", "") if brand else ""
    place = place or (getattr(brand, "SCENE_PLACE", "") if brand else "") or "ground"
    if plate:
        gen, plate_file, full = "your clip", plate, ""
    else:
        gname = generator or generate.pick(root)[0]
        full = generate.write_prompt(prompt, brand, llm if gname != "backdrop" else None, log=log) if gname != "backdrop" else ""
        plate_file, gen = generate.generate(root, full, cache, log, gname,
                                            llm_unload=getattr(llm, "unload", None) if llm else None, say=say) if full else ("", "backdrop")
        if not plate_file:
            plate_file = generate.backdrop(cache, accent, seconds=seconds, fps=24, log=log)
            gen = "backdrop"
    if product is None:
        product = getattr(brand, "SCENE_PRODUCT", "") if brand else ""
    pt = [round(float(v), 4) for v in point] if point else None
    out = os.path.join(cache, "scenes", hkey(file_key(photo), file_key(plate_file), W, H, fps, round(seconds, 2), place,
                                             product.strip().lower(), pt, VERSION) + ".mp4")
    meta = out[:-4] + ".json"
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        cut, info = cutout(root, photo, product, pt, cache, log)
        composite(cut, plate_file, out, W, H, fps, seconds, place, log=log)
        json.dump({"photo": os.path.basename(photo), "generator": gen, "prompt": full or prompt, "product": product,
                   "cut": info.get("by", "")}, open(meta, "w"))
    cut_by = (json.load(open(meta)) if os.path.exists(meta) else {}).get("cut", "")
    return {"path": out, "plate": plate_file, "generator": gen, "prompt": full or prompt, "cut": cut_by}


def apply(clips, brand, root, cache, log, llm=None, W=1080, H=1920, say=None):
    """Turn photo clips into scene clips (brand SCENES=photos). Photos that can't be done stay photos."""
    if getattr(brand, "SCENES", "off") != "photos":
        return clips, []
    made = []                                                # (a PNG with transparency works even without the model)
    for c in clips:
        if c.kind != "photo":
            continue
        try:
            r = make(root, c.path, cache, log, brand, brand.SCENE_PROMPT, brand.path("SCENE_PLATE") if brand.SCENE_PLATE else "",
                     max(3.0, float(brand.SCENE_SECONDS)), W, H, brand.FPS, llm=llm, say=say)
        except StudioError as e:
            log.write(f"scene {c.name}: skipped ({e})")
            if say:
                say(f"{c.name}: {str(e).splitlines()[0]} — kept as a photo")
            continue
        p = probe(r["path"])
        c.path, c.kind, c.duration, c.width, c.height, c.fps = r["path"], "video", p["duration"], p["width"], p["height"], p["fps"] or brand.FPS
        c.name = f"scene-{c.name}"
        c.generated = r["generator"]
        made.append({"clip": c.name, "generator": r["generator"], "prompt": r["prompt"]})
    return clips, made
