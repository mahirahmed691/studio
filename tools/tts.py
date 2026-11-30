#!/usr/bin/env python3
"""Kokoro voiceover for make-video.sh.

Reads a script, speaks it one line at a time with a pause between lines
(the pause is what gives the delivery its cinematic feel), and writes a 24 kHz WAV.

  tts.py --text-file script.txt --out vo.wav --voice bm_george --speed 0.92 --pause 0.45
  tts.py --samples out_dir/ --text "Pure Libyan honey."   # one sample per British voice
"""
import argparse
import os
import re
import sys

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import numpy as np
import soundfile as sf

SR = 24000
BRITISH_VOICES = ["bf_emma", "bf_isabella", "bf_alice", "bf_lily",
                  "bm_george", "bm_fable", "bm_lewis", "bm_daniel"]
_pipelines = {}


def pipeline_for(voice):
    from kokoro import KPipeline
    lang = voice[0] if voice[:1] in "abefhijpz" else "a"
    if lang not in _pipelines:
        _pipelines[lang] = KPipeline(lang_code=lang)
    return _pipelines[lang]


def to_np(audio):
    if audio is None:
        return np.zeros(0, dtype=np.float32)
    if hasattr(audio, "detach"):
        audio = audio.detach().cpu().numpy()
    return np.asarray(audio, dtype=np.float32).reshape(-1)


def speak(text, voice, speed):
    """Returns (audio, words). words = [{text,start,end}] relative to this audio, from Kokoro's
    token timestamps when available, else spread across the audio by character length."""
    chunks, words, offset = [], [], 0.0
    for result in pipeline_for(voice)(text, voice=voice, speed=speed, split_pattern=None):
        audio = getattr(result, "audio", None)
        if audio is None:                      # older kokoro: (graphemes, phonemes, audio)
            audio = result[2]
        a = to_np(audio)
        toks = getattr(result, "tokens", None) or []
        got = []
        for t in toks:
            st, en = getattr(t, "start_ts", None), getattr(t, "end_ts", None)
            txt = (getattr(t, "text", "") or "").strip()
            if st is None or en is None or not txt:
                continue
            if re.fullmatch(r"[^\w]+", txt) and got:  # punctuation token → attach to previous word
                got[-1]["text"] += txt; continue
            got.append({"text": txt, "start": offset + float(st), "end": offset + float(en)})
        if not got:
            got = spread(getattr(result, "graphemes", None) or text, offset, offset + len(a) / SR)
        words += got
        chunks.append(a)
        offset += len(a) / SR
    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    return audio, words


def spread(text, start, end):
    toks = text.split()
    total = sum(len(t) for t in toks) or 1
    out, t = [], start
    for tok in toks:
        d = (end - start) * len(tok) / total
        out.append({"text": tok, "start": t, "end": t + d}); t += d
    return out


def render(text, voice, speed, pause, lead=0.25, tail=0.6, timings=None, line_spans=None):
    lines = [l.strip() for l in re.split(r"\n+", text) if l.strip()]
    if len(lines) == 1:                        # single paragraph: split into sentences
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lines[0]) if s.strip()]
    gap = np.zeros(int(SR * pause), dtype=np.float32)
    out = [np.zeros(int(SR * lead), dtype=np.float32)]
    t = lead
    for i, line in enumerate(lines):
        a, words = speak(line, voice, speed)
        if line_spans is not None:
            line_spans.append({"text": line, "start": round(t, 3), "end": round(t + len(a) / SR, 3)})
        if timings is not None:
            timings += [{"text": w["text"], "start": round(t + w["start"], 3), "end": round(t + w["end"], 3)} for w in words]
        out.append(a); t += len(a) / SR
        if i < len(lines) - 1:
            out.append(gap); t += pause
    out.append(np.zeros(int(SR * tail), dtype=np.float32))
    audio = np.concatenate(out)
    peak = float(np.max(np.abs(audio))) or 1.0
    return audio * (0.89 / peak)              # normalise to about -1 dBFS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text-file")
    ap.add_argument("--text")
    ap.add_argument("--out")
    ap.add_argument("--voice", default="bm_george")
    ap.add_argument("--speed", type=float, default=0.92)
    ap.add_argument("--pause", type=float, default=0.45)
    ap.add_argument("--timings-out", help="write word timings JSON for captions")
    ap.add_argument("--lines-out", help="write per-line spans JSON for the shot planner")
    ap.add_argument("--samples", help="write one sample per British voice into this folder")
    a = ap.parse_args()

    text = a.text or (open(a.text_file).read() if a.text_file else "")
    if not text.strip():
        sys.exit("tts.py: no text")

    if a.samples:
        os.makedirs(a.samples, exist_ok=True)
        for v in BRITISH_VOICES:
            try:
                sf.write(os.path.join(a.samples, f"{v}.wav"), render(text, v, a.speed, a.pause), SR)
                print(f"  ✓ {v}")
            except Exception as e:             # a voice missing upstream shouldn't stop the rest
                print(f"  ✗ {v}: {e}")
        return

    if not a.out:
        sys.exit("tts.py: --out required")
    import json
    timings, spans = [], []
    sf.write(a.out, render(text, a.voice, a.speed, a.pause, timings=timings, line_spans=spans), SR)
    if a.timings_out:
        json.dump(timings, open(a.timings_out, "w"), indent=0)
    if a.lines_out:
        json.dump(spans, open(a.lines_out, "w"), indent=0)


if __name__ == "__main__":
    main()
