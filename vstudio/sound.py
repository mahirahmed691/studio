"""Sound design: put the right foley on the right shot, and a whoosh into every speed ramp.

Your library is brands/assets/sfx/; a file's tag is its name up to the first '-', '_' or digit
(pour-1.wav, pop_lid.m4a, clink2.wav). Several takes per tag rotate so repeats don't sound looped.
"""
import json
import math
import os
import re
import subprocess
import wave

import numpy as np

from . import ramp as R

AUDIO = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff")
TAG_WORDS = {
    "pour": ("pour", "drip", "drizzl", "ribbon", "fold", "dipper", "flow", "honey falling"),
    "pop": ("lid", "open", "twist", "seal", "unscrew"),
    "clink": ("spoon", "glass", "tap", "clink", "rim"),
    "crunch": ("toast", "bread", "crunch", "knife", "cut", "comb"),
    "stir": ("stir", "tea", "mix", "cup"),
}


def library(sfx_dir, exclude=()):
    """{tag: [files]} from one folder or several (your brands/assets/sfx plus any extras packs)."""
    lib = {}
    for d in ([sfx_dir] if isinstance(sfx_dir, str) else list(sfx_dir or [])):
        if not d or not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if f.startswith(".") or os.path.splitext(f)[1].lower() not in AUDIO or p in exclude:
                continue
            tag = re.split(r"[-_\d.]", f.lower(), maxsplit=1)[0]
            if tag:
                lib.setdefault(tag, []).append(p)
    return lib


def whoosh(path, seconds=0.7, sr=48000, seed=7):
    """A soft riser-whoosh: filtered noise sweeping up, swelling into the ramp."""
    if os.path.exists(path):
        return path
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    noise = rng.standard_normal(n)
    t = np.linspace(0, 1, n)
    cutoff = 300 + 5200 * t ** 2                          # sweep 300 Hz → 5.5 kHz
    alpha = 1 - np.exp(-2 * np.pi * cutoff / sr)
    y, s = np.empty(n), 0.0
    for i in range(n):                                     # one-pole low-pass with moving cutoff
        s += alpha[i] * (noise[i] - s)
        y[i] = s
    env = np.sin(np.pi * np.clip(t * 1.15, 0, 1) / 2) ** 2 * np.exp(-((t - 0.82) / 0.13) ** 2 * (t > 0.82))
    y = y * env
    y = y / (np.abs(y).max() or 1) * 0.7
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((y * 32767).astype(np.int16).tobytes())
    return path


def kit_events(shots, brand, cache_dir, gfx=None, intro_len=0.0, main_dur=0.0, outro=False):
    """The built-in sound design: intro sparkle + hit, title impact + shimmer, label ticks, ramp drips,
    a riser into the end card with a landing hit, and room tone under everything. Times are main-timeline
    seconds (negative = during the intro)."""
    if not brand.SFX_KIT:
        return []
    from . import sfxkit
    k = brand.SFX_KIT_LEVEL
    get = lambda n, **kw: sfxkit.get(n, cache_dir, **kw)
    ev = []
    if intro_len > 0:
        ev += [(get("shimmer"), round(-intro_len + 0.15, 3), 0.30 * k), (get("boom"), round(-intro_len + 0.55, 3), 0.45 * k)]
    title = (gfx or {}).get("title")
    if title:
        n_words = len(title["text"].split())
        ev += [(get("boom"), round(title["start"] + 0.02, 3), 0.70 * k),
               (get("shimmer"), round(title["start"] + 0.16 * max(0, n_words - 1) + 0.2, 3), 0.35 * k)]
    for lab in (gfx or {}).get("labels", []):
        ev.append((get("tick"), round(lab["start"], 3), 0.45 * k))
    for sh in shots:
        if sh.ramp and any(w in f"{sh.clip.description} {sh.clip.name}".lower() for w in TAG_WORDS["pour"]):
            peak = sh.ramp["a"] + sh.ramp["w"] / 2
            ev.append((get("drip"), round(sh.start + R.f_out(sh.ramp, peak), 3), 0.40 * k))
    if outro and main_dur and not brand.SFX_CTA:
        ev += [(get("riser"), round(max(0.0, main_dur - 1.8), 3), 0.45 * k), (get("boom"), round(main_dur, 3), 0.65 * k)]
    total = intro_len + main_dur + (brand.OUTRO_SECONDS if outro else 0)
    if brand.ROOM_TONE and total:
        ev.append((get("air", seconds=round(total + 0.5, 1)), round(-intro_len, 3), 0.06 * k))
    return ev


def events(shots, brand, sfx_dir, cache_dir, exclude=(), extra_tags=None):
    """[(file, seconds on the main timeline, volume)] for this cut. extra_tags: more {tag: words} from packs."""
    out, used, rot = [], set(), {}
    lib = library(sfx_dir, exclude) if brand.SFX_AUTO else {}
    tag_words = {**TAG_WORDS, **{k: v for k, v in (extra_tags or {}).items() if k not in TAG_WORDS}}
    for i, sh in enumerate(shots):
        text = f"{sh.clip.description} {sh.clip.name}".lower()
        if lib:
            for tag, words in tag_words.items():
                if tag in lib and any(wd in text for wd in words):
                    # don't repeat the same sound on consecutive shots
                    if i > 0 and (tag, i - 1) in used:
                        break
                    files = lib[tag]
                    f = files[rot.get(tag, 0) % len(files)]
                    rot[tag] = rot.get(tag, 0) + 1
                    at = sh.start + (R.f_out(sh.ramp, sh.ramp["a"]) * 0.6 if sh.ramp and tag == "pour" else 0.05)
                    out.append((f, round(at, 3), brand.SFX_VOLUME))
                    used.add((tag, i))
                    break
        if sh.ramp and brand.RAMP_WHOOSH:
            from . import sfxkit
            w = lib.get("whoosh", [None])[0] or sfxkit.get("whoosh", cache_dir)
            at = sh.start + sh.ramp["a"] - 0.55                # swell lands as the slow-down begins
            out.append((w, round(max(0.0, at), 3), brand.SFX_VOLUME * 0.7))
    return out


# ── how busy the sound design is: SFX=off|subtle|balanced|full (or --sfx)
LEVELS = {            # keep events with priority ≥ min_pri, at least `gap` s apart, scaled by `gain`
    "subtle":   {"min_pri": 3, "gap": 2.0, "gain": 0.75},
    "balanced": {"min_pri": 2, "gap": 1.2, "gain": 0.9},
    "full":     {"min_pri": 0, "gap": 0.0, "gain": 1.0},
}


def priority(path):
    """3 = structural hits (intro/title/end card), 2 = action sounds tied to a shot, 1 = sparkle/ticks."""
    n = os.path.basename(str(path)).lower()
    if n.startswith(("boom", "hit", "riser")):
        return 3
    if n.startswith(("shimmer", "tick")):
        return 1
    return 2


def is_bed(path):
    return os.path.basename(str(path)).lower().startswith("air")


def thin(events, level="balanced"):
    """Tone the sound design down (or not). Room tone stays unless level is 'off'.
    Returns events in time order; louder/more important cues win when two compete for the same moment."""
    if level == "off":
        return []
    cfg = LEVELS.get(level, LEVELS["balanced"])
    beds = [e for e in events if is_bed(e[0])]
    cues = sorted((e for e in events if not is_bed(e[0]) and priority(e[0]) >= cfg["min_pri"]),
                  key=lambda e: (-priority(e[0]), -e[2], e[1]))
    kept = []
    for f, at, vol in cues:
        if all(abs(at - k[1]) >= cfg["gap"] for k in kept):
            kept.append((f, at, round(vol * cfg["gain"], 3)))
    return sorted(kept + beds, key=lambda e: e[1])


# ── mastering: two-pass loudness on the finished file (audio only; the picture is copied untouched)
TRUE_PEAK = -1.5            # dBTP: AAC overshoots a little, -1.5 keeps every platform's limiter out of it


def measure(path, target=-14.0, tp=TRUE_PEAK):
    """ffmpeg loudnorm's measurement of a file: {'input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset'}."""
    p = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", path, "-vn", "-af",
                        f"loudnorm=I={target}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr)
    if p.returncode or not m:
        return None
    d = json.loads(m.group(0))
    try:
        return {k: float(d[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (KeyError, ValueError):
        return None


def master(path, target, log, tp=TRUE_PEAK, tolerance=0.5):
    """Put a finished video on target loudness exactly. Returns {'lufs', 'tp', 'corrected'} or None (no audio)."""
    m = measure(path, target, tp)
    if not m or not math.isfinite(m["input_i"]) or m["input_i"] < -60:
        return None                                             # no audio, or silence: nothing to master
    if abs(m["input_i"] - target) <= tolerance and m["input_tp"] <= tp + 0.3:          # AAC overshoots ~0.1-0.2 dB
        return {"lufs": round(m["input_i"], 1), "tp": round(m["input_tp"], 1), "corrected": False}
    tmp = path + ".master.mp4"
    af = (f"loudnorm=I={target}:TP={tp}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    from .util import ffmpeg
    ffmpeg(["-i", path, "-map", "0:v?", "-map", "0:a", "-c:v", "copy", "-af", af, "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", "-movflags", "+faststart", tmp], log, "master loudness")
    os.replace(tmp, path)
    after = measure(path, target, tp) or {}
    over = after.get("input_tp", tp) - tp
    if over > 0.3:              # a big boost made loudnorm fall back to dynamic mode and it still peaked: never ship clipping,
        ffmpeg(["-i", path, "-map", "0:v?", "-map", "0:a", "-c:v", "copy", "-af", f"volume={-(over + 0.2):.2f}dB",   # trade a little
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", tmp], log, "master: peak trim")   # loudness
        os.replace(tmp, path)
        after = measure(path, target, tp) or after
    return {"lufs": round(after.get("input_i", target), 1), "tp": round(after.get("input_tp", tp), 1), "corrected": True}
