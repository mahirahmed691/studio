#!/usr/bin/env bash
# The local video model for scene backgrounds: FastMetal (FastVideo, Hao AI Lab) on Apple Silicon via MLX.
#   ./studio generate setup          FastMetal-1.3B-QAD (480p, ~4 GB while generating, fits 8 GB Macs) ~14 GB download
#   ./studio generate setup 5b       FastMetal-5B-QAD (720p, needs 16 GB+)
# Installs into .gen/ (FastVideo code), .venv-gen/ (its own Python 3.12) and models/ — studio's own env is untouched.
# Re-run any time: finished steps are skipped. Remove everything with: rm -rf .gen .venv-gen models/FastMetal-*
set -euo pipefail
cd "$(dirname "$0")"
say() { printf "\n\033[1m%s\033[0m\n" "$1"; }
ok() { printf "  \033[32m✓\033[0m %s\n" "$1"; }
warn() { printf "  \033[33m!\033[0m %s\n" "$1"; }

MODEL="${1:-1.3b}"
case "$MODEL" in
  1.3b) REPO="FastVideo/FastMetal-1.3B-QAD"; DIR="models/FastMetal-1.3B-QAD" ;;
  5b)   REPO="FastVideo/FastMetal-5B-QAD";   DIR="models/FastMetal-5B-QAD" ;;
  *) echo "usage: $0 [1.3b|5b]"; exit 1 ;;
esac

[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || { echo "FastMetal runs on Apple Silicon Macs only."; exit 1; }
FREE_GB=$(df -g . | awk 'NR==2 {print $4}')
if (( FREE_GB < 25 )); then warn "only ${FREE_GB} GB free on this disk; the model needs ~15 GB (more for 5b)"; fi

say "1. FastVideo"
mkdir -p .gen
if [[ ! -d .gen/FastVideo/.git ]]; then
  git clone --depth 1 https://github.com/hao-ai-lab/FastVideo.git .gen/FastVideo && ok "cloned"
else
  ok "already here (git -C .gen/FastVideo pull to update)"
fi

say "2. its Python (3.12)"
if [[ ! -x .venv-gen/bin/python ]]; then
  if command -v uv >/dev/null; then
    uv venv --python 3.12 --seed .venv-gen
  else
    PY=$(command -v python3.12 || true)
    [[ -n "$PY" ]] || { echo "needs Python 3.12: brew install python@3.12 (or install uv)"; exit 1; }
    "$PY" -m venv .venv-gen
  fi
fi
if ! .venv-gen/bin/python -c "import mlx, fastvideo" 2>/dev/null; then
  if command -v uv >/dev/null; then
    (cd .gen/FastVideo && VIRTUAL_ENV="$PWD/../../.venv-gen" uv pip install -e ".[mlx]")
  else
    .venv-gen/bin/python -m pip install -q --upgrade pip
    .venv-gen/bin/python -m pip install -e ".gen/FastVideo[mlx]"
  fi
fi
.venv-gen/bin/python -m pip show huggingface_hub >/dev/null 2>&1 || .venv-gen/bin/python -m pip install -q "huggingface_hub[cli]"
ok "MLX + FastVideo"

say "3. the model ($REPO)"
mkdir -p models
HF=.venv-gen/bin/hf; [[ -x "$HF" ]] || HF=".venv-gen/bin/huggingface-cli"
"$HF" download "$REPO" --local-dir "$DIR"
if [[ "$MODEL" == "1.3b" ]]; then                     # the 1.3B script reads transformer/config.json
  mkdir -p "$DIR/transformer"
  ln -sf ../mlx_dit.json "$DIR/transformer/config.json"
  ln -sf ../mlx_dit.safetensors "$DIR/transformer/diffusion_pytorch_model.safetensors"
fi
ok "downloaded to $DIR"

say "4. check"
.venv-gen/bin/python - <<'PY' && ok "MLX sees the GPU" || warn "MLX didn't start — see the error above"
import mlx.core as mx
print("  MLX", mx.__version__, mx.default_device())
PY
echo
echo "Next: ./studio generate test \"a quiet marble kitchen in morning light\"  (2-4 min on an 8 GB Mac; close other apps)"
echo "Then: ./studio scene photo.jpg -p \"rainy neon street at night\"   or   ./studio render <brand> <clips> --scenes"
