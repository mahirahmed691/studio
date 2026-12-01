"""Taste: studio's judge learns, per brand, which kind of edit you actually keep.

What counts as a vote (read from the library, nothing extra to do):
  made final        +2    the strongest "yes": you turned that draft video into a final
  picked (★)        +1    you picked it in the run page
  not picked       −0.5   another video in the same run was picked over it
  deleted          −1.5   you deleted that video (from the Trash too: votes are kept after the Trash empties)
  how it did       −1…+1.5  once you log results for posts (Results), views and engagement against the brand's
                            typical post: what your audience rewards counts on top of what you picked

Each video carries a description of its edit (editor.features: pace, opener, motion, energy arc, slow-mo, variety,
on-script, photos, which cut won). A small ridge regression per brand, blended with one across all your brands
while a brand has few votes, turns votes into weights. When choosing between cuts, the judge adds
bonus = weights · (this cut − the brand's usual), scaled by confidence and capped at ±1 point of 10, so taste
steers between good cuts but never rescues a bad one. The caption looks and music you keep are counted too.
"""
import json
import os
import time

from .editor import FEATURES

LABELS = {"final": 2.0, "picked": 1.0, "unpicked": -0.5, "deleted": -1.5}
PHRASES = {   # weight > 0 → first, < 0 → second
    "pace": ("faster cutting", "slower, longer shots"), "hook": ("a strong first shot", "a quieter opening"),
    "hook_motion": ("openers with movement", "calm openers"), "motion": ("high-energy footage", "calmer footage"),
    "arc": ("building to a peak", "an even energy"), "slow": ("more slow motion", "less slow motion"),
    "ramp": ("speed ramps", "no speed ramps"), "variety": ("lots of different clips", "staying with fewer clips"),
    "on_script": ("shots that match the words", "visuals over matching the words"),
    "photos": ("photos and scenes", "video over photos"), "quality": ("only the cleanest shots", "rawer footage"),
    "story": ("Gemini's story cuts", "cuts other than Gemini's story cut"),
    "energy": ("Gemini's energy cuts", "cuts other than Gemini's energy cut"),
}
MIN_VOTES = 4
CAP = 1.0


def _p(root, brand=""):
    d = os.path.join(root, ".studio", "taste")
    return os.path.join(d, f"{brand}.json") if brand else d


def _read(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        json.dump(d, f, indent=1)
    os.replace(p + ".tmp", p)


# ───────────────────────────────────────────────────────── votes
def collect(root, brand):
    """Votes for one brand from the library, the Trash and finished 'final' jobs, merged into the stored ones
    (so a vote survives the Trash emptying). → {key: {"f": features, "label", "look", "music", "at"}}"""
    from . import cleanup, trash
    store = _read(_p(root, brand), {}) or {}
    ex = store.get("examples", {})
    picks = _read(os.path.join(root, ".studio", "picks.json"), {}) or {}
    finals = {}
    for _, j in cleanup._jobs(root):
        if j.get("kind") == "final" and j.get("state") == "done":
            src = (j.get("meta") or {}).get("from") or ""
            if src.startswith(brand + "/"):
                finals.setdefault(src, set()).update((j.get("meta") or {}).get("variations") or [])

    def put(key, v, label):
        t = v.get("taste") or {}
        if not t.get("features"):
            return
        old = ex.get(key)
        if old and abs(old["label"]) > abs(label) and label != LABELS["deleted"]:
            return                                          # a stronger vote already counted (final beats picked)
        ex[key] = {"f": t["features"], "label": label, "look": t.get("look", ""), "music": t.get("music", ""),
                   "at": (old or {}).get("at") or time.time()}

    for _, b, run, rd in cleanup._runs(root):
        if b != brand:
            continue
        m = _read(os.path.join(rd, "manifest.json"), {}) or {}
        vs = [v for v in m.get("variations") or [] if v.get("file")]
        picked = set(picks.get(f"{b}/{run}", []))
        done = finals.get(f"{b}/{run}", set())
        for v in vs:
            name = v.get("variation")
            key = f"{run}/{name}"
            if name in done:
                put(key, v, LABELS["final"])
            elif name in picked:
                put(key, v, LABELS["picked"])
            elif picked and len(vs) > 1:
                put(key, v, LABELS["unpicked"])
    for it in trash.items(root):
        if it.get("kind") == "variation" and it.get("brand") == brand and (it.get("entry") or {}).get("file"):
            put(f"{it.get('run')}/{it.get('variation')}", it["entry"], LABELS["deleted"])
    _performance(root, brand, ex)
    return ex


def _performance(root, brand, ex):
    """Posted results → perf on each example: log-views plus engagement against the brand's typical post."""
    import math
    from . import results
    best = {}
    for e in results.load(root, brand):
        key = f"{e.get('run')}/{e.get('variation')}"
        s = math.log1p(e.get("views", 0)) + 0.15 * math.log1p(results.engagement(e))
        best[key] = max(best.get(key, s), s)                # the best platform it was posted on
    if len(best) < 3:
        return
    vals = sorted(best.values())
    med = sum(vals) / len(vals)                             # the typical post (on a log scale, so one hit doesn't skew it)
    spread = max(0.5, (vals[-1] - vals[0]) / 2)
    for key, s in best.items():
        if key in ex:
            ex[key]["perf"] = round(max(-1.0, min(1.5, (s - med) / spread * 1.2)), 3)


# ───────────────────────────────────────────────────────── learning
def _fit(examples, lam=1.5):
    """Ridge regression on centred features → (weights, means). Small and dependency-light (numpy)."""
    import numpy as np
    X = np.array([[float(e["f"].get(k, 0.0)) for k in FEATURES] for e in examples])
    y = np.array([float(e["label"]) + float(e.get("perf", 0.0)) for e in examples])
    mu = X.mean(axis=0)
    Xc = X - mu
    w = np.linalg.solve(Xc.T @ Xc + lam * np.eye(len(FEATURES)), Xc.T @ (y - y.mean()))
    return w, mu


def learn(root, brand):
    """Update the brand's taste from its votes; returns the stored taste dict (also used by explain())."""
    ex = collect(root, brand)
    votes = [e for e in ex.values() if e.get("f")]
    out = {"brand": brand, "examples": ex, "votes": len(votes), "updated": time.time()}
    if len(votes) >= 2:
        labels = {round(e["label"] + e.get("perf", 0.0), 1) for e in votes}
        if len(labels) > 1:
            w, mu = _fit(votes)
            out["weights"] = {k: round(float(x), 4) for k, x in zip(FEATURES, w)}
            out["means"] = {k: round(float(x), 4) for k, x in zip(FEATURES, mu)}
    looks, music = {}, {}
    for e in votes:
        y = e["label"] + e.get("perf", 0.0)
        if e.get("look"):
            looks[e["look"]] = round(looks.get(e["look"], 0) + y, 2)
        if e.get("music"):
            music[e["music"]] = round(music.get(e["music"], 0) + y, 2)
    out["looks"], out["music"] = looks, music
    _write(_p(root, brand), out)
    return out


def load(root, brand):
    """The taste to steer with: this brand's, blended with all brands' while this one has few votes. None if no data."""
    own = learn(root, brand)
    allw, alln = {}, 0
    d = _p(root)
    if os.path.isdir(d):
        for f in os.listdir(d):
            t = _read(os.path.join(d, f), {}) or {}
            if t.get("weights") and t.get("brand") != brand:
                n = t.get("votes", 0)
                for k, v in t["weights"].items():
                    allw[k] = allw.get(k, 0.0) + v * n
                alln += n
    if not own.get("weights") and not alln:
        return None
    n = own.get("votes", 0)
    mix = n / (n + 6.0)                                     # own taste takes over as votes come in
    w = {k: mix * (own.get("weights") or {}).get(k, 0.0) + (1 - mix) * (allw.get(k, 0.0) / alln if alln else 0.0)
         for k in FEATURES}
    total = n + alln
    return {"weights": w, "means": own.get("means") or {}, "confidence": round(total / (total + 8.0), 3),
            "votes": n, "looks": own.get("looks", {}), "music": own.get("music", {})}


def bonus(t, f):
    """Points (±CAP) to add to the 0-10 score for a cut with features f."""
    if not t or not t.get("weights") or t.get("votes", 0) + (1 if t.get("means") else 0) < 1:
        return 0.0
    mu = t.get("means") or {}
    s = sum(t["weights"].get(k, 0.0) * (float(f.get(k, 0.0)) - float(mu.get(k, 0.5))) for k in FEATURES)
    return max(-CAP, min(CAP, s * 2.0 * t.get("confidence", 0.0)))


def best_look(t, available):
    """A caption look this brand's owner clearly keeps (net votes ≥ 2 and ahead of the rest), else ''."""
    if not t:
        return ""
    ranked = sorted(((v, k) for k, v in (t.get("looks") or {}).items() if k in available), reverse=True)
    if ranked and ranked[0][0] >= 2 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 1):
        return ranked[0][1]
    return ""


def explain(root, brand):
    """In words: what studio has learned about this brand, for the dashboard and ./studio taste."""
    t = learn(root, brand)
    out = {"brand": brand, "votes": t.get("votes", 0), "likes": [], "looks": t.get("looks", {}), "music": t.get("music", {}),
           "posted": sum(1 for e in (t.get("examples") or {}).values() if "perf" in e)}
    if t.get("votes", 0) < MIN_VOTES or not t.get("weights"):
        out["note"] = (f"{t.get('votes', 0)} vote(s) so far: pick (★), finalise or delete videos and studio learns "
                       f"what you keep (from about {MIN_VOTES})")
        return out
    ranked = sorted(t["weights"].items(), key=lambda kv: -abs(kv[1]))
    for k, w in ranked[:4]:
        if abs(w) < 0.15:
            continue
        out["likes"].append({"feature": k, "weight": round(w, 2), "text": PHRASES[k][0 if w > 0 else 1]})
    look = best_look(t, set((t.get("looks") or {}).keys()))
    if look:
        out["look"] = look
    return out


def reset(root, brand):
    try:
        os.remove(_p(root, brand))
    except OSError:
        pass
