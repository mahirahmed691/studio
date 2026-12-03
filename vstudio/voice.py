"""Voiceover + timings. Output for every path: wav, words [{text,start,end}], lines [{text,start,end}]."""
import json
import os
import re
import shutil
import subprocess

from .util import StudioError, file_key, hkey, probe, run, warn


def _cache_dir(ctx, *parts):
    return os.path.join(ctx.root, ".cache", "voice", hkey(*parts))


def _place(src, dst):
    """Put a cached file in the run folder: a hard link (no extra disk) when possible, else a copy."""
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _cached(cdir, outs):
    names = [os.path.basename(o) for o in outs]
    if all(os.path.exists(os.path.join(cdir, n)) for n in names):
        os.makedirs(os.path.dirname(outs[0]), exist_ok=True)
        for n, o in zip(names, outs):
            _place(os.path.join(cdir, n), o)
        return True
    return False


def _store(cdir, outs):
    tmp = cdir + f".tmp{os.getpid()}"
    os.makedirs(tmp, exist_ok=True)
    for o in outs:
        if os.path.exists(o):
            shutil.copy2(o, os.path.join(tmp, os.path.basename(o)))
    shutil.rmtree(cdir, ignore_errors=True)
    os.replace(tmp, cdir)


def _split_lines(script):
    lines = [l.strip() for l in script.splitlines() if l.strip()]
    if len(lines) == 1:
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lines[0]) if s.strip()]
    return lines


def kokoro(script, out_dir, v, brand, ctx):
    tts_py = os.path.join(ctx.root, ".venv-tts", "bin", "python")
    if not os.path.exists(tts_py):
        raise StudioError("Kokoro isn't installed — run ./setup-voice.sh (or set VOICE_ENGINE=\"none\")")
    txt = os.path.join(ctx.stage, f"vo-v{v}.txt")
    open(txt, "w", encoding="utf-8").write("\n".join(_split_lines(script)) + "\n")
    wav, wj, lj = (os.path.join(out_dir, f"v{v}{ext}") for ext in (".wav", ".words.json", ".lines.json"))
    tool = os.path.join(ctx.root, "tools", "tts.py")
    # the same words in the same voice are never synthesised twice: draft → final, or a caption/look/edit tweak,
    # reuses the read (Kokoro is the slowest stage on an 8 GB Mac after the effects)
    cdir = _cache_dir(ctx, "kokoro", 1, open(txt, encoding="utf-8").read(), brand.KOKORO_VOICE, brand.VOICE_SPEED,
                      brand.LINE_PAUSE, file_key(tool))
    if _cached(cdir, [wav, wj, lj]):
        ctx.log.write(f"voice v{v}: cached read ({os.path.basename(cdir)})")
    else:
        env = dict(os.environ, PYTORCH_ENABLE_MPS_FALLBACK="1")
        run([tts_py, tool, "--text-file", txt, "--out", wav,
             "--voice", brand.KOKORO_VOICE, "--speed", str(brand.VOICE_SPEED), "--pause", str(brand.LINE_PAUSE),
             "--timings-out", wj, "--lines-out", lj], ctx.log, "kokoro", env=env)
        _store(cdir, [wav, wj, lj])
    words = json.load(open(wj))
    lines = json.load(open(lj)) if os.path.exists(lj) else []
    if not lines:
        lines = lines_from_words(words, _split_lines(script))
    return wav, words, lines, probe(wav)["duration"]


# ── dead air: long pauses in a recorded voiceover are shortened before anything is timed against it
SILENCE_DB = -38


def silences(wav, min_len):
    """[(start, end)] of silences at least min_len long (ffmpeg silencedetect)."""
    p = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", wav, "-af",
                        f"silencedetect=noise={SILENCE_DB}dB:d={min_len}", "-f", "null", "-"], capture_output=True, text=True)
    out, start = [], None
    for m in re.finditer(r"silence_(start|end): (-?[\d.]+)", p.stderr):
        if m.group(1) == "start":
            start = max(0.0, float(m.group(2)))
        elif start is not None:
            out.append((start, float(m.group(2))))
            start = None
    if start is not None:                                    # silent to the end
        out.append((start, probe(wav)["duration"]))
    return out


def dead_air(gaps, total, max_pause, keep=0.3, edge=0.15):
    """Spans to cut so no pause is longer than max_pause: inner pauses shrink to `keep` (half each side, so
    breaths and word tails survive); silence before the first word and after the last shrinks to `edge`."""
    cuts = []
    for s, e in gaps:
        if s <= 0.05:                                        # leading silence
            if e - edge > 0.05:
                cuts.append((0.0, round(e - edge, 3)))
        elif e >= total - 0.05:                              # trailing silence
            if total - s > edge + 0.05:
                cuts.append((round(s + edge, 3), round(total, 3)))
        elif e - s > max_pause:
            cuts.append((round(s + keep / 2, 3), round(e - keep / 2, 3)))
    return [(a, b) for a, b in cuts if b - a > 0.05]


def tighten(src, dst, brand, log):
    """Write dst with dead air removed; returns seconds removed (0 = nothing to do, dst is just src)."""
    max_pause = float(brand.DEAD_AIR or 0)
    total = probe(src)["duration"]
    cuts = dead_air(silences(src, min(0.35, max_pause) if max_pause else 0.35), total, max_pause) if max_pause > 0 else []
    if not cuts:
        if src != dst:
            shutil.copy2(src, dst)
        return 0.0
    expr = "+".join(f"between(t,{a},{b})" for a, b in cuts)
    tmp = dst + ".tight.wav"
    run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", src, "-af",
         f"aselect='not({expr})',asetpts=N/SR/TB,afade=t=in:d=0.01", tmp], log, "tighten voice")
    os.replace(tmp, dst)
    return round(sum(b - a for a, b in cuts), 2)


def own_voice(voice_file, script, out_dir, v, brand, ctx):
    os.makedirs(out_dir, exist_ok=True)
    wj = os.path.join(out_dir, f"v{v}.words.json")
    wav = os.path.join(out_dir, f"v{v}.wav")
    run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", voice_file, "-ac", "1", "-ar", "48000", wav],
        ctx.log, "convert voice")
    cut = tighten(wav, wav, brand, ctx.log)                  # your file is never touched; this is the run's copy
    if cut:
        from . import ui
        ui.step(f"v{v} voice", f"tightened {cut:.1f}s of dead air (pauses over {float(brand.DEAD_AIR):g}s)")
    tool = os.path.join(ctx.root, "tools", "align.py")
    args = [ctx.py, tool, "--audio", wav, "--out", wj, "--model", brand.ALIGN_MODEL]
    if script:
        sp = os.path.join(ctx.stage, f"al-v{v}.txt")
        open(sp, "w", encoding="utf-8").write(script)
        args += ["--script", sp]
    words = []
    cdir = _cache_dir(ctx, "align", 1, file_key(voice_file), script or "", brand.ALIGN_MODEL, brand.DEAD_AIR, file_key(tool))
    try:
        if _cached(cdir, [wj]):
            ctx.log.write(f"voice v{v}: cached alignment")
        else:
            run(args, ctx.log, "align (faster-whisper)")
            _store(cdir, [wj])
        words = json.load(open(wj))
    except StudioError as e:
        warn(f"couldn't align your voiceover — captions/cuts will be estimated ({str(e).splitlines()[0]})")
    total = probe(wav)["duration"]
    if not words:
        words = estimate_words(script or "", total)
    return wav, words, lines_from_words(words, _split_lines(script or "")), total


def no_voice(script, v, out_dir, ctx, brand=None):
    """No voiceover: pace the captions at a comfortable reading speed.

    A personal edit spreads its few captions across the target length instead (the first one up straight away as
    the hook), so a 3-caption edit is still a full 20-second video rather than 8 seconds of back-to-back text."""
    if brand is not None and brand.VOICE_STYLE == "edit" and brand.TARGET_SECONDS:
        lines = _split_lines(script)
        if lines:
            return (None,) + spread_captions(lines, max(8.0, float(brand.TARGET_SECONDS)))
    words = estimate_words(script, None)
    total = (words[-1]["end"] + 0.8) if words else 12.0
    return None, words, lines_from_words(words, _split_lines(script)), total


def spread_captions(lines, target, wps=2.4):
    """Captions laid across `target` seconds: each gets an equal slot and stays up long enough to read (at least
    1.8 s, at most 85% of its slot), so there's clean picture between them. → (words, lines, total)."""
    need = sum(max(1.8, len(l.split()) / wps + 0.9) for l in lines) + 0.3
    total = max(target, need / 0.85)                    # never squeeze captions below reading time
    slot = (total - 0.2) / len(lines)
    words, out = [], []
    for i, text in enumerate(lines):
        start = 0.2 + i * slot
        hold = min(slot * 0.85, max(1.8, len(text.split()) / wps + 0.9))
        toks = text.split()
        weights = [len(w) + 2 for w in toks]
        t, span = start, hold * 0.9
        for tok, wgt in zip(toks, weights):
            d = span * wgt / sum(weights)
            words.append({"text": tok, "start": round(t, 3), "end": round(t + d * 0.9, 3)})
            t += d
        out.append({"text": text, "start": round(start, 3), "end": round(start + hold, 3)})
    return words, out, round(total, 3)


def estimate_words(script, total, wps=2.6):
    toks = script.split()
    if not toks:
        return []
    span = total - 0.6 if total else len(toks) / wps
    out, t = [], 0.3
    weights = [len(w) + 2 for w in toks]
    for tok, wgt in zip(toks, weights):
        d = span * wgt / sum(weights)
        out.append({"text": tok, "start": round(t, 3), "end": round(t + d * 0.9, 3)})
        t += d
    return out


def lines_from_words(words, script_lines):
    """Group word timings into lines: by the script's line word counts when they match, else by pauses."""
    if not words:
        return []
    counts = [len(l.split()) for l in script_lines]
    groups = []
    if counts and sum(counts) == len(words):
        i = 0
        for n in counts:
            groups.append(words[i:i + n]); i += n
    else:
        cur = [words[0]]
        for a, b in zip(words, words[1:]):
            if b["start"] - a["end"] > 0.3 or re.search(r"[.!?]$", a["text"]):
                groups.append(cur); cur = []
            cur.append(b)
        groups.append(cur)
    return [{"text": " ".join(w["text"] for w in g), "start": g[0]["start"], "end": g[-1]["end"]} for g in groups if g]
