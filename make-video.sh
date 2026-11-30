#!/usr/bin/env bash
# make-video.sh — kept for muscle memory; forwards to ./studio.
#   ./make-video.sh honey <clips> [-n 3] [-t …] [-v …] [-c …] [--draft] …   →  ./studio render …
#   ./make-video.sh honey <clips> -n 3 --scripts-only                       →  ./studio scripts my-brand -n 3
# The previous MoneyPrinterTurbo-based version is make-video-legacy.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
[[ $# -lt 2 ]] && exec "$ROOT/studio" render --help
BRAND="$1"; CLIPS="$2"; shift 2
ARGS=(); SCRIPTS_ONLY=0; N=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --scripts-only) SCRIPTS_ONLY=1; shift ;;
    --no-ai) shift ;;                                   # studio needs a script source: -t or Ollama
    -n|--count) N="$2"; ARGS+=("$1" "$2"); shift 2 ;;
    --) shift; break ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
if [[ $SCRIPTS_ONLY -eq 1 ]]; then exec "$ROOT/studio" scripts "$BRAND" -n "$N"; fi
exec "$ROOT/studio" render "$BRAND" "$CLIPS" "${ARGS[@]+"${ARGS[@]}"}"
