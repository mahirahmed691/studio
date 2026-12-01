#!/usr/bin/env python3
"""SAM 3 worker: find every instance of a concept ("black cap") in a photo and write its masks.

Runs in .venv-sam (mlx-vlm + MLX, Apple Silicon), started by vstudio/productcut.py, so the 1 GB model is only in
memory while it works. Writes into --out-dir:
  cand-<i>.png        one 8-bit mask per instance, at the photo's size
  candidates.json     [{"i", "score", "box": [x0, y0, x1, y1]}] best first, plus the image size
--box x0,y0,x1,y1 adds a box hint (a tap on the product becomes one).
"""
import argparse
import json
import os
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--model", default="mlx-community/sam3-8bit")
    ap.add_argument("--box", default="")
    ap.add_argument("--threshold", type=float, default=0.25)
    ap.add_argument("--max-side", type=int, default=1280)
    a = ap.parse_args()

    import numpy as np
    from PIL import Image, ImageOps
    from mlx_vlm.models.sam3.generate import Sam3Predictor
    from mlx_vlm.models.sam3.processing_sam3 import Sam3Processor
    from mlx_vlm.utils import get_model_path, load_model

    img = ImageOps.exif_transpose(Image.open(a.image)).convert("RGB")
    W, H = img.size
    s = min(1.0, a.max_side / max(W, H))
    small = img.resize((max(1, int(W * s)), max(1, int(H * s))), Image.LANCZOS) if s < 1 else img

    from pathlib import Path
    path = Path(a.model) if os.path.isdir(a.model) else get_model_path(a.model)
    model = load_model(path)
    processor = Sam3Processor.from_pretrained(str(path))
    pred = Sam3Predictor(model, processor, score_threshold=a.threshold)
    kw = {}
    if a.box:
        x0, y0, x1, y1 = (float(v) * s for v in a.box.split(","))
        kw["boxes"] = np.array([[x0, y0, x1, y1]], np.float32)
    r = pred.predict(small, text_prompt=a.prompt, **kw)

    os.makedirs(a.out_dir, exist_ok=True)
    scores = np.asarray(getattr(r, "scores", []) if not isinstance(r, dict) else r.get("scores", []), np.float32).reshape(-1)
    boxes = np.asarray(getattr(r, "boxes", []) if not isinstance(r, dict) else r.get("boxes", []), np.float32).reshape(-1, 4)
    masks = np.asarray(getattr(r, "masks", []) if not isinstance(r, dict) else r.get("masks", []))
    if masks.ndim == 4:
        masks = masks[:, 0]
    out = []
    for i in np.argsort(-scores):
        m = masks[i].astype(np.float32)
        if m.max() > 1.0:
            m = m / 255.0
        mi = Image.fromarray((np.clip(m, 0, 1) * 255).astype(np.uint8)).resize((W, H), Image.BILINEAR)
        mi.save(os.path.join(a.out_dir, f"cand-{len(out)}.png"))
        b = (boxes[i] / s).tolist() if len(boxes) > i else [0, 0, W, H]
        out.append({"i": len(out), "score": round(float(scores[i]), 4), "box": [round(v, 1) for v in b]})
    json.dump({"w": W, "h": H, "prompt": a.prompt, "candidates": out}, open(os.path.join(a.out_dir, "candidates.json"), "w"))
    print(f"{len(out)} instance(s) of {a.prompt!r}")


if __name__ == "__main__":
    sys.exit(main())
