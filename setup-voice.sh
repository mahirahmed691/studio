#!/usr/bin/env bash
# setup-voice.sh — install the Kokoro voice engine in its own venv (.venv-tts),
# kept separate so its torch/numpy pins can't break the main .venv.
# Re-runnable. Finishes by rendering a sample of every British voice so you can pick one.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="$ROOT/.venv-tts"

echo "▸ system deps"
command -v brew >/dev/null || { echo "✖ Homebrew needed: https://brew.sh"; exit 1; }
brew list espeak-ng >/dev/null 2>&1 || brew install espeak-ng

PYBIN="$(command -v python3.12 || command -v python3.11 || true)"
[[ -n "$PYBIN" ]] || { echo "✖ need python3.12 or 3.11 — brew install python@3.12"; exit 1; }

echo "▸ venv: $VENV ($("$PYBIN" --version))"
[[ -x "$VENV/bin/python" ]] || "$PYBIN" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q "kokoro>=0.9.4" soundfile "misaki[en]"
"$VENV/bin/python" -m spacy download en_core_web_sm -q >/dev/null 2>&1 || true

echo "▸ rendering voice samples (first run downloads the model, ~350 MB)"
OUT="$ROOT/output/voice-samples"
"$VENV/bin/python" "$ROOT/tools/tts.py" --samples "$OUT" \
  --text $'Most honey in UK shops isn\'t what you think it is.\nThis is Libyan honey. Raw, thick, and never blended.'

echo
echo "✓ done. Listen and pick a voice, then set it in brands/<brand>.env:"
echo "    VOICE_ENGINE=\"kokoro\""
echo "    KOKORO_VOICE=\"bm_george\""
[[ "$(uname)" == "Darwin" ]] && open "$OUT" || true
