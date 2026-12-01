#!/usr/bin/env bash
# The Mac AI models, in one shared environment (.venv-ml):
#   ./setup-ml.sh sam        SAM 3: finds a named product in busy photos            (~1 GB model + ~1 GB tools)
#   ./setup-ml.sh gen        FastMetal-1.3B: scene backgrounds from a prompt, 8 GB   (~14 GB)
#   ./setup-ml.sh gen5b      FastMetal-5B: 720p backgrounds, 16 GB+ Macs            (~20 GB)
# Usually run through ./studio setup <name>. Shared tools are installed once; if one model needs different
# versions than the other, it gets its own environment instead (never breaks the one already working).
# Downloads skip the Hugging Face chunk cache and pip/uv caches are pruned afterwards, so nothing is stored twice.
set -euo pipefail
cd "$(dirname "$0")"
say() { printf "\n\033[1m%s\033[0m\n" "$1"; }
ok() { printf "  \033[32m✓\033[0m %s\n" "$1"; }
warn() { printf "  \033[33m!\033[0m %s\n" "$1"; }

WHAT="${1:-}"
case "$WHAT" in
  sam)   PKG=mlx_vlm;   NEED_GB=3;  OWN=.venv-sam; DIR="models/sam3-8bit" ;;
  gen)   PKG=fastvideo; NEED_GB=17; OWN=.venv-gen; REPO="FastVideo/FastMetal-1.3B-QAD"; DIR="models/FastMetal-1.3B-QAD" ;;
  gen5b) PKG=fastvideo; NEED_GB=23; OWN=.venv-gen; REPO="FastVideo/FastMetal-5B-QAD";   DIR="models/FastMetal-5B-QAD" ;;
  *) echo "usage: $0 sam|gen|gen5b"; exit 1 ;;
esac
[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || { echo "These models run on Apple Silicon Macs only."; exit 1; }

FREE_GB=$(df -g . | awk 'NR==2 {print $4}')
if (( FREE_GB < NEED_GB )) && [[ "${STUDIO_FORCE:-}" != "1" ]]; then
  echo "Needs about ${NEED_GB} GB free; this disk has ${FREE_GB} GB. Free some space (./studio clean --all) and try again."
  exit 1
fi
export HF_XET_CHUNK_CACHE_SIZE_BYTES=0 HF_HUB_DISABLE_TELEMETRY=1 PIP_DISABLE_PIP_VERSION_CHECK=1

mkvenv() {                                             # $1 = env dir; Python 3.12 (FastVideo needs it)
  [[ -x "$1/bin/python" ]] && return 0
  if command -v uv >/dev/null; then uv venv -q --python 3.12 --seed "$1"
  else
    PY=$(command -v python3.12 || true)
    [[ -n "$PY" ]] || { echo "needs Python 3.12: brew install python@3.12"; exit 1; }
    "$PY" -m venv "$1"
  fi
}
pipi() {                                               # $1 = env, rest = pip args
  local env="$1"; shift
  if command -v uv >/dev/null; then VIRTUAL_ENV="$PWD/$env" uv pip install -q "$@"
  else "$env/bin/python" -m pip install -q "$@"; fi
}
has() { "$1/bin/python" -c "import $2" 2>/dev/null; }

say "1. tools"
SPEC=()
if [[ "$PKG" == fastvideo ]]; then
  mkdir -p .gen
  [[ -d .gen/FastVideo/.git ]] || git clone -q --depth 1 https://github.com/hao-ai-lab/FastVideo.git .gen/FastVideo
  SPEC=(-e ".gen/FastVideo[mlx]" huggingface_hub)
else
  SPEC=(mlx-vlm huggingface_hub pillow)
fi
ENV=.venv-ml
mkvenv "$ENV"
if has "$ENV" "$PKG"; then
  ok "already installed"
else
  OTHER=$([[ "$PKG" == fastvideo ]] && echo mlx_vlm || echo fastvideo)
  if has "$ENV" "$OTHER"; then                         # would this change what the other model uses?
    CHANGES=$("$ENV/bin/python" -m pip install --dry-run --quiet --report - "${SPEC[@]}" 2>/dev/null | "$ENV/bin/python" -c '
import json, sys, importlib.metadata as md
r = json.load(sys.stdin); n = 0
for it in r.get("install", []):
    name, ver = it["metadata"]["name"], it["metadata"]["version"]
    try:
        if md.version(name) != ver: n += 1
    except md.PackageNotFoundError:
        pass
print(n)' 2>/dev/null || echo 1)
    if [[ "$CHANGES" != "0" ]]; then
      warn "this model needs different versions of some shared tools: giving it its own environment ($OWN)"
      ENV=$OWN; mkvenv "$ENV"
    fi
  fi
  pipi "$ENV" "${SPEC[@]}"
  has "$ENV" "$PKG" || { echo "install finished but $PKG doesn't import — see the errors above"; exit 1; }
  ok "installed into $ENV"
fi
if [[ "$ENV" == .venv-ml && -d "$OWN" ]] && has .venv-ml "$PKG"; then
  rm -rf "$OWN"; ok "removed the old separate environment ($OWN)"
fi

say "2. model"
mkdir -p models
HF="$ENV/bin/hf"; [[ -x "$HF" ]] || HF="$ENV/bin/huggingface-cli"
if [[ "$PKG" == mlx_vlm ]]; then
  "$HF" download mlx-community/sam3-8bit --local-dir models/sam3-8bit >/dev/null
  ok "SAM 3 (models/sam3-8bit) — Meta's SAM License, kept with the weights"
  "$ENV/bin/python" -c "from mlx_vlm.models.sam3.generate import Sam3Predictor" \
    || { echo "SAM 3 didn't import — try: $ENV/bin/python -m pip install -U mlx-vlm"; exit 1; }
else
  "$HF" download "$REPO" --local-dir "$DIR"
  if [[ "$WHAT" == gen ]]; then                       # the 1.3B script reads transformer/config.json
    mkdir -p "$DIR/transformer"
    ln -sf ../mlx_dit.json "$DIR/transformer/config.json"
    ln -sf ../mlx_dit.safetensors "$DIR/transformer/diffusion_pytorch_model.safetensors"
  fi
  ok "downloaded to $DIR"
fi
rm -rf "$DIR/.cache" 2>/dev/null || true

say "3. tidy"
"$ENV/bin/python" -m pip cache purge -q >/dev/null 2>&1 || true
command -v uv >/dev/null && uv cache prune -q >/dev/null 2>&1 || true
ok "download caches cleared ($(df -g . | awk 'NR==2 {print $4}') GB free)"
echo
if [[ "$PKG" == mlx_vlm ]]; then echo "Try it: ./studio sam test ~/Desktop/photo.jpg \"black cap\""
else echo "Try it: ./studio generate test \"a quiet marble kitchen in morning light\"  (close other apps first)"; fi
