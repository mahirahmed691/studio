"""Voiceover + timings. Output for every path: wav, words [{text,start,end}], lines [{text,start,end}]."""
import json
import os
import re

from .util import StudioError, probe, run, warn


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
    env = dict(os.environ, PYTORCH_ENABLE_MPS_FALLBACK="1")
    run([tts_py, os.path.join(ctx.root, "tools", "tts.py"), "--text-file", txt, "--out", wav,
         "--voice", brand.KOKORO_VOICE, "--speed", str(brand.VOICE_SPEED), "--pause", str(brand.LINE_PAUSE),
         "--timings-out", wj, "--lines-out", lj], ctx.log, "kokoro", env=env)
    words = json.load(open(wj))
    lines = json.load(open(lj)) if os.path.exists(lj) else []
    if not lines:
        lines = lines_from_words(words, _split_lines(script))
    return wav, words, lines, probe(wav)["duration"]


def own_voice(voice_file, script, out_dir, v, brand, ctx):
    wj = os.path.join(out_dir, f"v{v}.words.json")
    args = [ctx.py, os.path.join(ctx.root, "tools", "align.py"), "--audio", voice_file, "--out", wj,
            "--model", brand.ALIGN_MODEL]
    if script:
        sp = os.path.join(ctx.stage, f"al-v{v}.txt")
        open(sp, "w", encoding="utf-8").write(script)
        args += ["--script", sp]
    words = []
    try:
        run(args, ctx.log, "align (faster-whisper)")
        words = json.load(open(wj))
    except StudioError as e:
        warn(f"couldn't align your voiceover — captions/cuts will be estimated ({str(e).splitlines()[0]})")
    wav = os.path.join(out_dir, f"v{v}.wav")
    run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", voice_file, "-ac", "1", "-ar", "48000", wav],
        ctx.log, "convert voice")
    total = probe(wav)["duration"]
    if not words:
        words = estimate_words(script or "", total)
    return wav, words, lines_from_words(words, _split_lines(script or "")), total


def no_voice(script, v, out_dir, ctx):
    """No voiceover: pace the captions at a comfortable reading speed."""
    words = estimate_words(script, None)
    total = (words[-1]["end"] + 0.8) if words else 12.0
    return None, words, lines_from_words(words, _split_lines(script)), total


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
