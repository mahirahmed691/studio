#!/usr/bin/env python3
"""Word timings from any voiceover, used for captions when you supply your own voice (-v).

Uses faster-whisper (already in MoneyPrinterTurbo's venv). If you also give the script,
and the word counts line up, the script's spelling is used with whisper's timing.

  align.py --audio vo.m4a --out timings.json [--script script.txt] [--model small]
"""
import argparse
import json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--script")
    ap.add_argument("--model", default="small")
    ap.add_argument("--language", default="en", help="'auto' to detect (speech found in your own clips)")
    a = ap.parse_args()

    from faster_whisper import WhisperModel
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    lang = None if a.language == "auto" else a.language
    segments, _ = model.transcribe(a.audio, word_timestamps=True, vad_filter=True, language=lang)
    words = [{"text": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3),
              "p": round(float(getattr(w, "probability", 1.0) or 0), 3)}
             for seg in segments for w in (seg.words or []) if w.word.strip()]

    if a.script:
        script_words = open(a.script).read().split()
        if len(script_words) == len(words):
            for w, s in zip(words, script_words):
                w["text"] = s
        else:
            print(f"align: script has {len(script_words)} words, audio {len(words)} — using transcript spelling")

    json.dump(words, open(a.out, "w"), indent=0)
    print(f"align: {len(words)} words")


if __name__ == "__main__":
    main()
