#!/usr/bin/env bash
# ./install.sh [--from ~/MoneyPrinterTurbo] [--voice] [--no-brew]
#
# Sets up studio in this folder. Safe to run again: it only adds what's missing.
#   1. system tools (Homebrew): ffmpeg, ollama, fribidi (Arabic shaping)
#   2. .venv with python 3.10+ and the studio package (editable, so `git pull` updates it)
#   3. --from: bring over brand files, logo/assets, caches and the Kokoro voice from an old install
#      (nothing is deleted there; the voice env is linked, not copied, to save disk)
#   4. --voice: install the Kokoro voice (.venv-tts) if you don't have one
#   5. ./studio doctor
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

FROM=""; VOICE=0; BREW=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --from) FROM="${2:?--from needs a folder}"; shift 2 ;;
    --voice) VOICE=1; shift ;;
    --no-brew) BREW=0; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1;33m▸\033[0m %s\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m⚠\033[0m %s\n' "$*"; }
die()  { printf '\033[31m✖ %s\033[0m\n' "$*" >&2; exit 1; }

# ── 1. system tools
say "system tools"
if [[ "$(uname)" == "Darwin" && $BREW == 1 ]]; then
  command -v brew >/dev/null || die "Homebrew is needed: https://brew.sh"
  for f in ffmpeg fribidi; do
    brew list --formula "$f" >/dev/null 2>&1 && ok "$f" || { say "brew install $f"; brew install "$f"; }
  done
  if command -v ollama >/dev/null; then ok "ollama"; else say "brew install --cask ollama"; brew install --cask ollama; fi
else
  for t in ffmpeg ffprobe; do command -v "$t" >/dev/null && ok "$t" || warn "$t not found — install it with your package manager"; done
  command -v ollama >/dev/null && ok "ollama" || warn "ollama not found — https://ollama.com/download"
fi

# ── 2. python env
say "python environment"
PY=""
for c in python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  p="$(command -v "$c" 2>/dev/null || true)"
  [[ -n "$p" ]] || continue
  if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY="$p"; break; fi
done
[[ -n "$PY" ]] || die "python 3.10+ not found (macOS: brew install python@3.12). Note: an 'alias python=/usr/bin/python3' points at 3.9."
if [[ -x .venv/bin/python ]] && .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  ok ".venv ($(.venv/bin/python --version 2>&1))"
else
  rm -rf .venv
  "$PY" -m venv .venv
  ok ".venv created with $("$PY" --version 2>&1)"
fi
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -e ".[align]" || {
  warn "couldn't install faster-whisper — continuing without it (only needed for your own voiceover, -v)"
  .venv/bin/python -m pip install -q -e .
}
ok "studio $(.venv/bin/python -c 'import vstudio; print(vstudio.__version__)') installed (editable)"

# ── 3. migrate from an old install
if [[ -n "$FROM" ]]; then
  FROM="$(cd "$FROM" && pwd)" || die "--from folder not found"
  say "bringing settings over from $FROM"
  for f in "$FROM"/brands/*.env; do
    [[ -e "$f" ]] || continue
    b="$(basename "$f")"
    if [[ -f "brands/$b" ]] && ! cmp -s "$f" "brands/$b"; then
      cp "brands/$b" "brands/$b.repo-template"
      warn "brands/$b replaced by yours (repo template kept as brands/$b.repo-template — merge new settings from it)"
    fi
    cp "$f" "brands/$b"; ok "brand $b"
  done
  if [[ -d "$FROM/brands/assets" ]]; then
    cp -Rn "$FROM/brands/assets/." brands/assets/ 2>/dev/null || true
    ok "brand assets (logo, fonts, music, sfx)"
  fi
  if [[ -d "$FROM/.cache" ]]; then
    mkdir -p .cache
    for d in "$FROM"/.cache/*; do
      [[ -e "$d" && "$(basename "$d")" != "shots" ]] || continue      # re-cut shots are big and rebuilt on demand
      cp -Rn "$d" .cache/ 2>/dev/null || true
    done
    ok "caches (vision descriptions, analysis, beats)"
  fi
  if [[ -x "$FROM/.venv-tts/bin/python" && ! -e .venv-tts ]]; then
    ln -s "$FROM/.venv-tts" .venv-tts && ok "Kokoro voice linked from the old install (no extra disk)"
  fi
  if [[ -f "$FROM/config.toml" && ! -f studio.toml ]]; then
    "$ROOT/.venv/bin/python" - "$FROM/config.toml" <<'PY' && ok "Ollama settings → studio.toml"
import sys, tomllib
app = tomllib.load(open(sys.argv[1], "rb")).get("app", {})
url, model = app.get("ollama_base_url") or "http://localhost:11434/v1", app.get("ollama_model_name") or "qwen2.5:7b"
open("studio.toml", "w").write(f'[ollama]\nbase_url = "{url}"\nmodel = "{model}"\n')
PY
  fi
  if [[ -d "$FROM/output" ]]; then
    touch studio.toml
    if ! grep -q '^\[library\]' studio.toml; then
      printf '\n[library]\nextra = ["%s"]\n' "$FROM/output" >> studio.toml
    fi
    ok "old renders stay in $FROM/output (not copied) and show in the dashboard via studio.toml [library]"
  fi
fi

# ── 4. voice
if [[ $VOICE == 1 && ! -x .venv-tts/bin/python ]]; then
  say "Kokoro voice"; ./setup-voice.sh
elif [[ ! -x .venv-tts/bin/python ]]; then
  warn "no Kokoro voice yet — run ./install.sh --voice (about 1 GB) or use your own voiceover with -v"
fi

chmod +x studio setup-voice.sh make-video.sh 2>/dev/null || true
say "checking everything"
./studio doctor || true
printf '\n\033[1mDone.\033[0m Try: ./studio render honey ~/Desktop/honey-clips -n 1 --draft\n'
