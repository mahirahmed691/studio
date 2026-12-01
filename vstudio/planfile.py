"""Editable shot plans: `render --plan` saves one per variation; edit it; `render --use-plan` renders it.

What you can change per shot: "clip" (any filename in the clips folder), "src_in" (seconds, or "auto"),
"ramp" (true/false), "slow" (constant slow-mo when not ramping), and you can delete or reorder shots'
clips. Cut times ("start"/"end") follow the voice — change them only if you know why.
"""
import json
import os

from .plan import Shot, finalize
from .util import StudioError

VERSION = 1


SCENE_KEYS = ("SCENES", "SCENE_PROMPT", "SCENE_PLATE", "SCENE_SECONDS", "SCENE_PLACE", "SCENE_PRODUCT")


def scenes_of(brand):
    """The scene settings a render used, so a re-cut from its plan rebuilds the same (cached) scene clips."""
    return {k: brand.values[k] for k in SCENE_KEYS} if brand.values.get("SCENES") == "photos" else None


def save(path, v, script, wav, words, lines, total, shots, music, clips_dir, captions=None, scenes=None):
    d = {
        "_how_to_edit": __doc__.strip(),
        "version": VERSION, "variation": v, "clips_dir": clips_dir, "music": music,
        "script": script, "voice": {"wav": wav, "total": total, "words": words, "lines": lines},
        "shots": [{"start": round(s.start, 3), "end": round(s.end, 3), "line": s.line,
                   "line_text": lines[s.line]["text"] if s.line < len(lines) else "",
                   "clip": s.clip.name, "desc": s.clip.description, "src_in": s.src_in,
                   "slow": s.slow, "ramp": bool(s.ramp), "push": s.push,
                   **({"generated": s.clip.generated} if getattr(s.clip, "generated", "") else {})} for s in shots],
    }
    if scenes:
        d["scenes"] = scenes                        # photos were turned into scenes with these settings
    if captions:
        d["captions"] = captions                    # look, emphasised word indices, position, size (the caption editor)
    json.dump(d, open(path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    return path


def load(path, clips, brand):
    d = json.load(open(path, encoding="utf-8"))
    if d.get("version") != VERSION:
        raise StudioError(f"{os.path.basename(path)}: unsupported plan version")
    by_name = {c.name: c for c in clips}
    lower = {c.name.lower(): c for c in clips}
    shots, used = [], {}
    for i, s in enumerate(d["shots"]):
        c = by_name.get(s["clip"]) or lower.get(str(s["clip"]).lower())
        if c is None:
            near = ", ".join(sorted(by_name)[:8])
            raise StudioError(f"shot {i + 1}: clip '{s['clip']}' isn't in the clips folder (have: {near}…)")
        sh = Shot(float(s["start"]), float(s["end"]), int(s.get("line", 0)))
        if sh.end - sh.start < 0.2:
            raise StudioError(f"shot {i + 1}: shorter than 0.2s")
        src = s.get("src_in", "auto")
        src = None if src in (None, "auto", "") else float(src)
        finalize(sh, c, brand, used, want_ramp=bool(s.get("ramp")), src_in=src)
        if not sh.ramp and s.get("slow") and not s.get("ramp"):
            sh.slow = float(s["slow"])
        sh.push = int(s.get("push", 1 if i % 2 == 0 else -1))
        shots.append(sh)
    for a, b in zip(shots, shots[1:]):
        if abs(a.end - b.start) > 0.002:
            raise StudioError(f"shots must butt together: one ends at {a.end}s, the next starts at {b.start}s")
    v = d["voice"]
    if v.get("wav") and not os.path.exists(v["wav"]):
        raise StudioError(f"the plan's voice file is gone: {v['wav']} — re-run with --plan")
    return d, shots
