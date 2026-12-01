"""AI director: watch the cut, list what a picky editor would, fix what can be fixed, re-cut once.

Two layers of review per shot:
  1. measured (always): too dark / blown out, soft focus vs the rest of the cut, the same-looking shot twice in a row
  2. looked at (vision model, if installed): is the product visible, does on-screen text cover it, overall 1–5 grade
Fixes: swap a weak shot for the next best clip for that line; move captions if they keep covering the product.
"""
import json
import re
import subprocess

import numpy as np

from .llm import LLMUnavailable, frame_jpeg
from .plan import finalize

FW, FH = 180, 320


def _gray(path, t):
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path,
                          "-frames:v", "1", "-vf", f"scale={FW}:{FH},format=gray", "-f", "rawvideo", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True).stdout
    if len(raw) < FW * FH:
        return None
    return np.frombuffer(raw[:FW * FH], np.uint8).reshape(FH, FW).astype(np.float32)


def _sharp(f):
    lap = -4 * f[1:-1, 1:-1] + f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:]
    return float(lap.var())


def _dhash(f):
    from PIL import Image
    a = np.asarray(Image.fromarray(f.astype(np.uint8)).resize((9, 8)), np.int16)
    return (a[:, 1:] > a[:, :-1]).flatten()


PROMPT = ("You are a strict commercial video editor reviewing ONE frame of a vertical product video for {subject}. "
          'Reply with JSON only: {{"product_visible": true/false, "text_covers_product": true/false, '
          '"grade": 1-5, "problem": "few words or none"}}. grade 5 = ad-quality, 1 = unusable.')


def _parse(txt):
    m = re.search(r"\{.*\}", txt or "", re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            return {"product_visible": bool(d.get("product_visible", True)),
                    "text_covers_product": bool(d.get("text_covers_product", False)),
                    "grade": int(d.get("grade", 3)), "problem": str(d.get("problem", ""))[:80]}
        except (ValueError, TypeError):
            pass
    low = (txt or "").lower()                       # small models sometimes answer in prose
    g = re.search(r"grade\D{0,4}([1-5])", low)
    return {"product_visible": "not visible" not in low, "text_covers_product": "covers" in low and "not cover" not in low,
            "grade": int(g.group(1)) if g else 3, "problem": ""}


def review(main, final, shots, offset, brand, llm, vision_model, log):
    """main = cut before finishing (picture only); final = finished video (offset = intro length)."""
    notes, per = [], []
    frames = [_gray(main, (s.start + s.end) / 2) for s in shots]
    sharp = [(_sharp(f) if f is not None else 0.0) for f in frames]
    med = float(np.median([x for x in sharp if x > 0])) if any(sharp) else 0.0
    for i, (s, f) in enumerate(zip(shots, frames)):
        issues = []
        if f is not None:
            m = float(f.mean())
            if m < 42:
                issues.append("too dark")
            elif m > 215:
                issues.append("blown out")
            if med and sharp[i] < 0.45 * med and not getattr(s.clip, "generated", ""):   # scenes: soft background on purpose
                issues.append("soft focus")
            if i > 0 and frames[i - 1] is not None and int((_dhash(f) != _dhash(frames[i - 1])).sum()) <= 6:
                issues.append("looks like the previous shot")
        look = None
        if vision_model:
            try:
                look = _parse(llm.describe_image(vision_model, frame_jpeg(final, offset + (s.start + s.end) / 2, "video"),
                                                 PROMPT.format(subject=brand.SUBJECT)))
            except LLMUnavailable as e:
                log.write(f"director vision failed: {e}")
            if look:
                if look["grade"] < brand.DIRECTOR_MIN_QUALITY:
                    issues.append(f"weak shot (grade {look['grade']}/5{': ' + look['problem'] if look['problem'] and look['problem'] != 'none' else ''})")
                if look["text_covers_product"]:
                    issues.append("text covers the product")
        per.append({"shot": i + 1, "clip": s.clip.name, "issues": issues, "look": look})
        if issues:
            notes.append(f"shot {i + 1} ({s.clip.name}, {s.start:.1f}s): {', '.join(issues)}")
    log.write("director: " + json.dumps(per))
    return per, notes


MEASURED = ("too dark", "blown out", "soft focus", "looks like the previous shot")
OPINION = ("weak shot",)


def fix(shots, per, clips, ranking, brand):
    """Swap weak shots; move captions if text keeps landing on the product. Returns list of fixes.

    Measured problems (dark, blown out, soft, repeated) are always fixed if any other clip can take the slot.
    The vision model's opinion ("weak shot") is trusted less: it never overrides a hero clip, and it only
    swaps to a fresh clip (no repeats) that's at least as good technically."""
    fixes = []
    bad_clips = {p["clip"] for p in per if any(x.startswith(MEASURED + OPINION) for x in p["issues"])}
    used = {s.clip.id for s in shots}
    by_quality = sorted(clips, key=lambda c: -c.quality)
    for p, sh in zip(per, shots):
        measured = any(x.startswith(MEASURED) for x in p["issues"])
        opinion = any(x.startswith(OPINION) for x in p["issues"])
        if not (measured or opinion):
            continue
        if not measured and sh.clip.hero:
            continue                                            # your hero choice beats a model's opinion
        i = p["shot"] - 1
        neighbours = {shots[j].clip.id for j in (i - 1, i + 1) if 0 <= j < len(shots)}
        pool = [c for c in [next((c for c in clips if c.id == cid), None) for cid in ranking.get(sh.line, [])] if c]
        pool += by_quality
        ok = lambda c: c.name not in bad_clips and c.id not in neighbours and c is not sh.clip
        alt = next((c for c in pool if ok(c) and c.id not in used and c.quality >= sh.clip.quality - 0.05), None)
        if alt is None and measured:                            # a real defect: accept a repeat if that's all there is
            alt = next((c for c in pool if ok(c) and c.id not in used), None) or next((c for c in pool if ok(c)), None)
        if alt:
            old = sh.clip.name
            finalize(sh, alt, brand, {}, want_ramp=bool(sh.ramp))
            used.add(alt.id)
            fixes.append(f"shot {p['shot']}: {old} → {alt.name}")
        elif opinion and not measured:
            fixes.append(f"shot {p['shot']}: kept {sh.clip.name} — no fresher clip that's as good")
    covered = sum(1 for p in per if "text covers the product" in p["issues"])
    if covered >= max(2, round(0.3 * len(per))):
        cur = brand.CAPTION_POSITION or "low"
        new = "high" if cur in ("low", "midlow", "") else "low"
        brand.values["CAPTION_POSITION"] = new
        fixes.append(f"captions moved {cur} → {new} (they covered the product in {covered} shots)")
    return fixes
