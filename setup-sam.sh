#!/usr/bin/env bash
# SAM 3 (Meta, SAM License) for finding a named product in busy photos: ./studio sam setup
# Its own environment (.venv-sam, Python 3.12 + mlx-vlm) and the 8-bit MLX weights in models/sam3-8bit (~1 GB).
# Remove with: rm -rf .venv-sam models/sam3-8bit
set -euo pipefail
cd "$(dirname "$0")"
ok() { printf "  \033[32m✓\033[0m %s\n" "$1"; }

[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || { echo "SAM 3's MLX build runs on Apple Silicon Macs only."; exit 1; }

if [[ ! -x .venv-sam/bin/python ]]; then
  if command -v uv >/dev/null; then uv venv --python 3.12 --seed .venv-sam
  else
    PY=$(command -v python3.12 || command -v python3.11 || true)
    [[ -n "$PY" ]] || { echo "needs Python 3.11+: brew install python@3.12"; exit 1; }
    "$PY" -m venv .venv-sam
  fi
fi
.venv-sam/bin/python -m pip install -q --upgrade pip
.venv-sam/bin/python -m pip install -q --upgrade mlx-vlm "huggingface_hub[cli]" pillow
ok "mlx-vlm"

mkdir -p models
HF=.venv-sam/bin/hf; [[ -x "$HF" ]] || HF=".venv-sam/bin/huggingface-cli"
"$HF" download mlx-community/sam3-8bit --local-dir models/sam3-8bit
ok "SAM 3 weights (models/sam3-8bit) — Meta's SAM License, see models/sam3-8bit"

.venv-sam/bin/python -c "from mlx_vlm.models.sam3.generate import Sam3Predictor; print('  SAM 3 loads')" \
  || { echo "mlx-vlm installed but SAM 3 didn't import — update: .venv-sam/bin/pip install -U mlx-vlm"; exit 1; }
echo
echo "Try it: ./studio sam test ~/Desktop/photo.jpg \"black cap\"   (writes photo-cut.jpg showing what it found)"
