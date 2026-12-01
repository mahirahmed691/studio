"""Background plates: an empty scene, made from a prompt, for a real subject to be composited into (scenes.py).

Generators, best first (all local, all free):
  fastmetal-5b    FastMetal-5B-QAD (Wan 2.2 TI2V 5B, DMD2 3-step, INT8), 720p, for Macs with 16 GB+
  fastmetal-1.3b  FastMetal-1.3B-QAD (Wan 2.1 T2V 1.3B, DMD2 3-step, INT8), 480p, ~4 GB peak: the 8 GB Mac tier
  backdrop        no model at all: a lit studio set in the brand's colour, drawn here (always available)

FastMetal comes from FastVideo (Hao AI Lab, UCSD) and runs on Apple Silicon through MLX, in its own environment
(.venv-gen, Python 3.12) so it can never disturb studio's. ./studio generate setup installs it (~14 GB, mostly
the text encoder). Plates are cached by prompt and size, so a re-render never generates again.

Before generating, studio unloads Ollama's models and checks free memory; if there isn't enough the plate falls
back to the backdrop and the render says why, instead of grinding the Mac to a halt.
"""
import json
import os
import platform
import re
import subprocess
import time

from .util import StudioError, hkey, ram_gb

GEN_DIR = ".gen"
VENV = ".venv-gen"
MODELS = {   # name: (model dir under models/, script, min RAM GB, min free GB, (portrait w, h), frames)
    "fastmetal-5b": ("FastMetal-5B-QAD", "mlx_wan22_generate.py", 16, 10.0, (704, 1280), 121),
    "fastmetal-1.3b": ("FastMetal-1.3B-QAD", "mlx_wan_prompt_to_video.py", 8, 4.5, (480, 832), 81),
}
TIMEOUT = 25 * 60
NEGATIVE = "no people, no hands, no products, no text, no logos, no watermark"


def _script(root, name):
    return os.path.join(root, GEN_DIR, "FastVideo", "examples", "inference", "basic", MODELS[name][1])


def _model_dir(root, name):
    return os.path.join(root, "models", MODELS[name][0])


def python(root):
    p = os.path.join(root, VENV, "bin", "python")
    return p if os.path.isfile(p) else ""


def installed(root, name):
    d = _model_dir(root, name)
    return bool(python(root)) and os.path.isfile(_script(root, name)) and os.path.isfile(os.path.join(d, "mlx_dit.safetensors"))


def free_gb():
    """Memory the generator can have without swapping: free + inactive + purgeable (macOS), MemAvailable (Linux)."""
    try:
        if platform.system() == "Darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(re.search(r"page size of (\d+)", out).group(1))
            n = sum(int(m.group(1)) for k in ("Pages free", "Pages inactive", "Pages purgeable", "Pages speculative")
                    for m in [re.search(rf"{k}:\s+(\d+)", out)] if m)
            return n * page / 1e9
        for ln in open("/proc/meminfo"):
            if ln.startswith("MemAvailable:"):
                return int(ln.split()[1]) * 1024 / 1e9
    except Exception:                                        # noqa: BLE001
        pass
    return 0.0


def pick(root):
    """The best generator this Mac can run: (name, why-not-better). 'backdrop' when no model fits."""
    ram = ram_gb()
    notes = []
    for name, (_, _, min_ram, _, _, _) in MODELS.items():
        if not installed(root, name):
            continue
        if ram and ram + 0.5 < min_ram:
            notes.append(f"{name} needs {min_ram} GB")
            continue
        return name, "; ".join(notes)
    return "backdrop", "; ".join(notes) or "no video model installed (./studio generate setup)"


def status(root):
    name, why = pick(root)
    return {"generator": name, "why": why, "ram_gb": round(ram_gb(), 1), "free_gb": round(free_gb(), 1),
            "installed": [n for n in MODELS if installed(root, n)], "env": bool(python(root))}


# ───────────────────────────────────────────────────────── prompts
PLATE = ("You write prompts for a text-to-video model that makes EMPTY background plates: a real product or person "
         "will be composited in front later, so the scene must have a clear, uncluttered middle and a surface or "
         "open space where something could stand. Never include people, hands, products, text or logos. "
         "Describe one continuous shot in one sentence of 25-45 words: the place, the light, the colours, the "
         "atmosphere, and a slow camera move (slow push-in or gentle drift). Vertical framing. Reply with the "
         "prompt only.")


def write_prompt(brief, brand=None, llm=None, subject_desc="", log=None):
    """A short brief ('rainy neon street', or nothing) → a plate prompt. Uses the AI when given, else a template."""
    brief = (brief or "").strip()
    if llm is not None:
        user = (f"Brand: {getattr(brand, 'SUBJECT', '') if brand else ''}\n"
                + (f"What will stand in front: {subject_desc}\n" if subject_desc else "")
                + f"Brief: {brief or 'pick a setting that flatters it'}")
        try:
            txt = llm.chat(PLATE, user, temperature=0.7, timeout=90).strip().strip('"').splitlines()[0]
            if 8 <= len(txt.split()) <= 80:
                return f"{txt} {NEGATIVE}."
        except Exception as e:                               # noqa: BLE001 — the template is fine
            if log:
                log.write(f"plate prompt: AI unavailable ({e}); using the template")
    place = brief or "a minimal studio set with a soft seamless backdrop and a low plinth"
    return (f"Empty scene: {place}, soft cinematic light, shallow depth of field, clear open space in the middle, "
            f"slow push-in, vertical framing, {NEGATIVE}.")


# ───────────────────────────────────────────────────────── generating
def plate_path(cache, name, prompt, w, h, frames, seed):
    return os.path.join(cache, "plates", hkey(name, prompt, w, h, frames, seed) + ".mp4")


def command(root, name, prompt, out, w, h, frames):
    md = _model_dir(root, name)
    py, script = python(root), _script(root, name)
    if name == "fastmetal-5b":
        return [py, script, "--text-encoder-root", md, "--mlx-checkpoint", md, "--vae-root", os.path.join(md, "vae"),
                "--height", str(h), "--width", str(w), "--num-frames", str(frames),
                "--prompt", prompt, "--output-path", out, "--fast"]
    return [py, script, "--model-root", md, "--mlx-checkpoint", md, "--height", str(h), "--width", str(w),
            "--num-frames", str(frames), "--prompt", prompt, "--output-path", out, "--fast"]


def generate(root, prompt, cache, log, name="", seed=0, llm_unload=None, say=None):
    """Prompt → plate mp4 (cached). Returns (path, generator). Falls back to ('', 'backdrop') with the reason logged."""
    name = name or pick(root)[0]
    if name == "backdrop":
        return "", "backdrop"
    (w, h), frames = MODELS[name][4], MODELS[name][5]
    out = plate_path(cache, name, prompt, w, h, frames, seed)
    if os.path.exists(out) and os.path.getsize(out) > 10_000:
        return out, name
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if llm_unload:
        try:
            llm_unload()                                     # Ollama's ~5 GB back before the video model loads
        except Exception:                                    # noqa: BLE001
            pass
    need, have = MODELS[name][3], free_gb()
    if have and have < need:
        if log:
            log.write(f"plate: {name} needs ~{need:.1f} GB free, {have:.1f} GB available — using the backdrop")
        if say:
            say(f"not enough free memory for {name} ({have:.1f} of ~{need:.0f} GB): close some apps; using a studio backdrop")
        return "", "backdrop"
    tmp = out + ".part.mp4"
    env = dict(os.environ, PYTHONPATH=os.path.join(root, GEN_DIR, "FastVideo"), PYTORCH_ENABLE_MPS_FALLBACK="1")
    t0 = time.time()
    cmd = command(root, name, prompt, tmp, w, h, frames)
    if log:
        log.write(f"plate: {name} {w}x{h}x{frames}: {prompt}")
    try:
        p = subprocess.run(cmd, cwd=os.path.join(root, GEN_DIR), env=env, capture_output=True, text=True,
                           timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        if log:
            log.write(f"plate: {name} timed out after {TIMEOUT // 60} min")
        return "", "backdrop"
    if p.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 10_000:
        tail = (p.stderr or p.stdout or "").strip().splitlines()[-6:]
        if log:
            log.write(f"plate: {name} failed (exit {p.returncode}): " + " | ".join(tail))
        if say:
            killed = p.returncode in (-9, 137) or any("memory" in t.lower() for t in tail)
            say(f"{name} {'ran out of memory' if killed else 'failed'}; using a studio backdrop (details in run.log)")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return "", "backdrop"
    os.replace(tmp, out)
    json.dump({"prompt": prompt, "generator": name, "seconds": round(time.time() - t0, 1)},
              open(out[:-4] + ".json", "w"))
    if log:
        log.write(f"plate: {name} done in {time.time() - t0:.0f}s")
    return out, name


# ───────────────────────────────────────────────────────── the no-model plate
def _rgb(hexs, default=(40, 34, 30)):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", (hexs or "").strip())
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else default


def backdrop(cache, accent="", w=540, h=960, seconds=5.0, fps=24, seed=0, log=None):
    """A lit studio set in the brand's colour: seamless wall, a floor that catches light, a slow moving key light."""
    import cv2
    import numpy as np
    out = os.path.join(cache, "plates", hkey("backdrop", accent, w, h, seconds, fps, seed, 2) + ".mp4")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    base = np.array(_rgb(accent), np.float32) / 255.0
    lum = float(base @ np.array([0.299, 0.587, 0.114], np.float32))
    wall = base * (0.42 / max(lum, 0.05)) if lum > 0.05 else np.array([0.35, 0.33, 0.31], np.float32)
    wall = np.clip(wall * 0.55 + 0.12, 0, 0.85)
    sw, sh = w // 2, h // 2                                  # drawn at half size, then scaled: it's all soft light
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    yn, xn = yy / sh, xx / sw
    horizon = 0.70
    floor = np.clip((yn - horizon) / (1 - horizon), 0, 1)[..., None]
    vgrad = (0.55 + 0.45 * (1 - yn))[..., None]
    rng = np.random.default_rng(seed)
    phase = float(rng.uniform(0, 6.28))
    n = int(round(seconds * fps))
    wr = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-crf", "14", "-preset", "veryfast",
                           "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
    for i in range(n):
        t = i / max(1, n - 1)
        lx = 0.5 + 0.18 * np.sin(phase + t * 1.6)            # the key light drifts across the wall
        key = np.exp(-(((xn - lx) / 0.42) ** 2 + ((yn - 0.38) / 0.30) ** 2))[..., None]
        pool = np.exp(-(((xn - 0.5) / 0.35) ** 2 + ((yn - 0.86) / 0.08) ** 2))[..., None]   # light pool on the floor
        img = wall * vgrad * (0.65 + 0.6 * key)
        img = img * (1 - floor * 0.35) + floor * (wall * 0.75 + 0.25 * pool)
        img = img + 0.06 * key * np.array([1.0, 0.92, 0.8], np.float32)
        img = cv2.GaussianBlur(np.clip(img, 0, 1), (0, 0), 2.0)
        big = cv2.resize(img, (w, h), interpolation=cv2.INTER_CUBIC)
        big += rng.normal(0, 0.006, big.shape).astype(np.float32)        # a whisper of noise: no banding
        wr.stdin.write((np.clip(big, 0, 1) * 255).astype(np.uint8).tobytes())
    wr.stdin.close()
    if wr.wait() != 0:
        raise StudioError("backdrop encode failed")
    if log:
        log.write(f"plate: backdrop in {accent or 'neutral'}")
    return out
