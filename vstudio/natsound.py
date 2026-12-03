"""The clips' own sound: a laugh, a wave, a cheer, someone saying something, let through the music.

Shots used to be rendered silent, so every edit was music only. Now, for a personal edit with no voiceover
(NAT_SOUND="auto"), studio listens to the part of each clip that a shot uses and picks up to NAT_MAX moments
worth hearing:
  • speech: someone talking in the clip (faster-whisper, when installed). The shot's in-point is nudged so the
    phrase isn't cut mid-word, their words become the captions for that moment, and written captions step aside.
  • a sound moment: a clear peak well above the clip's usual level (a laugh, a splash, a cheer).
The music dips under each moment (eased, not a hard duck) and the clip's audio is faded in and out around it.
Only shots at normal speed qualify (a slowed shot's audio would be out of sync). The hook caption is left alone.
"""
import hashlib
import json
import os
import subprocess

import numpy as np

HOP = 0.05                    # 50 ms loudness frames
SR = 16000
PEAK_MIN_DB = -32.0           # quieter than this isn't worth bringing up
LIFT_MIN_DB = 9.0             # how far above the clip's usual level a sound moment must rise
TARGET_PEAK = -14.0           # nat sound is levelled toward this peak before the final loudness pass
DUCK_DEPTH = 0.78             # music drops to ~22% under a moment
DUCK_RAMP = 0.25


def _key(path, *extra):
    st = os.stat(path)
    return hashlib.sha1("|".join([path, str(st.st_size), str(st.st_mtime), *map(str, extra)]).encode(),
                        usedforsecurity=False).hexdigest()[:16]


def profile(path, cache_dir=None):
    """Loudness (dBFS) per 50 ms over the whole clip, or None when it has no audio."""
    cp = os.path.join(cache_dir, _key(path, "prof", 1) + ".npy") if cache_dir else None
    if cp and os.path.exists(cp):
        a = np.load(cp)
        return a if a.size else None
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
                          "-f", "s16le", "-"], stdin=subprocess.DEVNULL, capture_output=True).stdout
    x = np.frombuffer(raw[: len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768.0
    hop = int(SR * HOP)
    n = x.size // hop
    db = (10 * np.log10(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-10)) if n else np.zeros(0)
    if cp:
        os.makedirs(cache_dir, exist_ok=True)
        np.save(cp, db.astype(np.float32))
    return db if db.size else None


def window_peak(db, t0, dur, span=0.3):
    """The loudest `span`-second stretch inside [t0, t0+dur], in dB (power-averaged)."""
    a, b = int(t0 / HOP), int((t0 + dur) / HOP)
    seg = db[max(0, a):max(a + 1, b)]
    if seg.size == 0:
        return -120.0
    k = max(1, int(span / HOP))
    p = 10 ** (seg / 10)
    if seg.size >= k:
        p = np.convolve(p, np.ones(k) / k, mode="valid")
    return float(10 * np.log10(p.max() + 1e-12))


def usual(db):
    return float(np.median(db)) if db is not None and db.size else -120.0


# ── speech
_WHISPER = {}


def whisper_ok(py):
    if py not in _WHISPER:
        r = subprocess.run([py, "-c", "import faster_whisper"], capture_output=True)
        _WHISPER[py] = r.returncode == 0
    return _WHISPER[py]


def transcribe(clip_path, py, root, model, cache_dir, log=None):
    """Words spoken in the clip ([{text, start, end, p}], source seconds), cached. [] when nobody talks."""
    cp = os.path.join(cache_dir, _key(clip_path, "speech", model, 1) + ".json")
    if os.path.exists(cp):
        return json.load(open(cp))
    os.makedirs(cache_dir, exist_ok=True)
    wav = cp[:-5] + ".wav"
    words = []
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", clip_path, "-vn", "-ac", "1",
                        "-ar", str(SR), "-t", "120", wav], check=True, stdin=subprocess.DEVNULL, capture_output=True)
        out = cp[:-5] + ".raw.json"
        subprocess.run([py, os.path.join(root, "tools", "align.py"), "--audio", wav, "--out", out, "--model", model,
                        "--language", "auto"], check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
        words = [w for w in json.load(open(out)) if w.get("p", 1.0) >= 0.45]
        os.remove(out)
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        if log:
            log.write(f"speech: couldn't transcribe {os.path.basename(clip_path)} ({e})")
    finally:
        if os.path.exists(wav):
            os.remove(wav)
    json.dump(words, open(cp, "w"))
    return words


def phrase_in(words, t0, dur):
    """Words that overlap [t0, t0+dur]."""
    return [w for w in words if w["end"] > t0 and w["start"] < t0 + dur]


def fit_speech(words, src_in, dur, clip_dur):
    """A new in-point so the phrase under this shot starts just after the cut and isn't cut mid-word,
    and the words that then sit fully inside the shot. → (src_in, words) or (src_in, [])."""
    ph = phrase_in(words, src_in, dur)
    if len(ph) < 2:
        return src_in, []
    new_in = min(max(0.0, ph[0]["start"] - 0.15), max(0.0, clip_dur - dur))
    inside = [w for w in words if w["start"] >= new_in + 0.05 and w["end"] <= new_in + dur - 0.05]
    return (round(new_in, 3), inside) if len(inside) >= 2 else (src_in, [])


# ── choosing the moments
def choose(shots, brand, ctx, hook_end=0.0, voiced=False, log=None):
    """Up to NAT_MAX moments → [{i, clip, src_in, start, dur, gain_db, speech:[timeline words], why}].
    May nudge a speech shot's src_in (before it's rendered) so the phrase lands cleanly."""
    if brand.NAT_SOUND != "auto" or voiced or brand.NAT_MAX <= 0:
        return []
    cache = os.path.join(ctx.cache, "natsound")
    use_whisper = whisper_ok(ctx.py)
    cands = []
    for i, sh in enumerate(shots):
        c = sh.clip
        if c is None or c.kind != "video" or getattr(c, "generated", "") or sh.ramp or abs(sh.slow - 1) > 0.01:
            continue
        if sh.dur < 0.9 or sh.start < hook_end:
            continue
        try:
            db = profile(c.path, cache)
        except Exception as e:                               # noqa: BLE001
            if log:
                log.write(f"natsound {c.name}: {e}")
            continue
        if db is None:
            continue
        peak, base = window_peak(db, sh.src_in, sh.dur), usual(db)
        speech, src_in = [], sh.src_in
        if use_whisper and peak >= PEAK_MIN_DB:
            words = transcribe(c.path, ctx.py, ctx.root, brand.ALIGN_MODEL, cache, log)
            src_in, speech = fit_speech(words, sh.src_in, sh.dur, c.duration)
            if speech:
                peak = window_peak(db, src_in, sh.dur)
        lift = peak - base
        if speech:
            score, why = 20 + len(speech), "speech"
        elif peak >= PEAK_MIN_DB and lift >= LIFT_MIN_DB:
            score, why = lift, "sound"
        else:
            continue
        cands.append({"i": i, "score": score, "why": why, "src_in": src_in, "peak": peak, "speech": speech})
    cands.sort(key=lambda e: -e["score"])
    picked = []
    for e in cands:
        if len(picked) >= brand.NAT_MAX:
            break
        if any(abs(e["i"] - p["i"]) < 2 for p in picked):       # spread out: never two moments back to back
            continue
        picked.append(e)
    events = []
    for e in sorted(picked, key=lambda e: e["i"]):
        sh = shots[e["i"]]
        sh.src_in = e["src_in"]                                  # the nudge lands before the shot is rendered
        off = sh.start - sh.src_in
        events.append({"i": e["i"], "clip": sh.clip.path, "name": sh.clip.name, "src_in": sh.src_in,
                       "start": round(sh.start, 3), "dur": round(sh.dur, 3), "why": e["why"],
                       "gain_db": round(min(12.0, max(-6.0, TARGET_PEAK - e["peak"])), 1),
                       "speech": [{"text": w["text"], "start": round(w["start"] + off, 3), "end": round(w["end"] + off, 3)}
                                  for w in e["speech"]]})
    return events


def still_valid(events, shots):
    """Moments whose shot still uses the same clip and in-point (the director may have swapped some)."""
    out = []
    for e in events:
        i = e["i"]
        if i < len(shots) and shots[i].clip and shots[i].clip.path == e["clip"] \
                and abs(shots[i].src_in - e["src_in"]) < 1e-3 and abs(shots[i].start - e["start"]) < 1e-3:
            out.append(e)
    return out


def caption_words(words, events):
    """Written caption words with spoken moments' words in their place (written words step aside there)."""
    spans = [(e["start"] - 0.2, e["start"] + e["dur"] + 0.2) for e in events if e.get("speech")]
    kept = [w for w in words if not any(a <= w["start"] <= b for a, b in spans)]
    spoken = [w for e in events for w in e.get("speech", [])]
    return sorted(kept + spoken, key=lambda w: w["start"])


def duck_expr(events, Di, depth=DUCK_DEPTH, ramp=DUCK_RAMP):
    """ffmpeg volume expression (eval=frame) that eases the music down under every moment."""
    terms = []
    for e in events:
        a, b = Di + e["start"], Di + e["start"] + e["dur"]
        terms.append(f"(1-{depth}*min(1,max(0,(t-{a - ramp:.3f})/{ramp}))*min(1,max(0,({b + ramp:.3f}-t)/{ramp})))")
    return "*".join(terms) if terms else "1"


def mix_inputs(events, Di, n0):
    """(ffmpeg input args, filter chains, mix labels) for the moments, input indexes from n0."""
    args, fc, labels = [], [], []
    for k, e in enumerate(events):
        n = n0 + k
        d = e["dur"]
        args += ["-ss", f"{e['src_in']:.3f}", "-t", f"{d:.3f}", "-i", e["clip"]]
        fc.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={e['gain_db']}dB,"
                  f"afade=t=in:d=0.08,afade=t=out:st={max(0.0, d - 0.15):.3f}:d=0.15,"
                  f"adelay=delays={int((Di + e['start']) * 1000)}:all=1[nat{n}]")
        labels.append(f"[nat{n}]")
    return args, fc, labels
