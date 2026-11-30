"""Stand-in for tools/tts.py in tests: a tone per line plus the same timing files Kokoro produces."""
import argparse
import json
import subprocess

ap = argparse.ArgumentParser()
ap.add_argument("script", nargs="?")   # the real call passes tools/tts.py first
for a in ("--text-file", "--out", "--voice", "--speed", "--pause", "--timings-out", "--lines-out"):
    ap.add_argument(a)
a = ap.parse_args()
lines = [l.strip() for l in open(a.text_file) if l.strip()]
t, words, spans = 0.25, [], []
for l in lines:
    s = t
    for w in l.split():
        d = 0.12 + 0.03 * len(w)
        words.append({"text": w, "start": round(t, 3), "end": round(t + d, 3)}); t += d + 0.04
    spans.append({"text": l, "start": round(s, 3), "end": round(t, 3)}); t += 0.45
t += 0.15
json.dump(words, open(a.timings_out, "w")); json.dump(spans, open(a.lines_out, "w"))
subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=f=200:d={t:.3f}",
                "-ar", "24000", a.out], check=True)
