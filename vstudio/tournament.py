"""Hook tournament: write more scripts than you need, judge them, keep the best.

Score (0–10) = the model's rubric (hook 40%, specificity 25%, brand fit 20%, claim safety 15%; for personal
edits: hook 40%, feeling 25%, specific to the footage 20%, flow 15%)
minus measured penalties the model can't talk its way out of: banned/cliché words, note-form lines, lines about
things that weren't filmed, a first line over 10 words, and length off the TARGET_SECONDS budget.
Winners must open differently, so the variations you get aren't three takes on one hook.
"""
import json
import os
import re

from .llm import LLMUnavailable
from .util import hkey

WEIGHTS = {"hook": 0.40, "specific": 0.25, "fit": 0.20, "safe": 0.15}
JUDGE = ("You are a ruthless short-form ad editor. Score this voiceover for a 20-second product video. "
         "hook: would the FIRST LINE stop a thumb mid-scroll (tension, surprise, concrete detail)? "
         "specific: concrete sensory/product detail vs generic praise. fit: right for the brand voice described, and "
         "sounds like a real person talking (full spoken sentences), not ad-copy fragments. "
         "safe: 10 if every claim is supported by the stated facts, low if it invents health, origin or quality claims. "
         'Integers 1-10. Return {"hook":n,"specific":n,"fit":n,"safe":n,"why":"one short sentence"}.')
# Personal edits aren't ads: no product, no facts to check, no brand voice. Judged like a creator's own post.
WEIGHTS_EDIT = {"hook": 0.40, "feel": 0.25, "specific": 0.20, "flow": 0.15}
JUDGE_EDIT = ("You judge on-screen captions for someone's own short video edit (TikTok / Reels), not an advert. "
              "hook: would the FIRST caption make a stranger stop scrolling and want to see the rest (intrigue, a "
              "moment, a feeling, a 'POV'), rather than describing the picture? feel: does it carry an emotion or a "
              "point of view, the way people caption their own videos, instead of narrating what's on screen? "
              "specific: grounded in what was actually filmed (a real detail from the footage), not generic. "
              "flow: the captions read as one little story from first to last, each one short. "
              "Low scores for literal descriptions ('The bottle glimmers under the spotlight'), ad copy, "
              "questions to the viewer and hashtags. "
              'Integers 1-10. Return {"hook":n,"feel":n,"specific":n,"flow":n,"why":"one short sentence"}.')


def weights(brand):
    return WEIGHTS_EDIT if brand.VOICE_STYLE == "edit" else WEIGHTS


def penalties(script, brand, clips=None):
    """[(points, reason)] measured without the model."""
    from .scripts import cliche_hits, note_form, words_budget
    out = []
    lines = [l.strip() for l in script.splitlines() if l.strip()]
    for w in cliche_hits(script, brand):
        out.append((1.5, f"uses “{w}”"))
    if brand.VOICE_STYLE not in ("punchy", "edit"):      # short caption lines are the point of an edit
        nf = note_form(script)
        if nf:
            out.append((round(min(2.0, 0.7 * len(nf)), 2), "reads like notes: " + ", ".join(nf)))
    if lines and len(lines[0].split()) > 10:
        out.append((1.0, f"first line is {len(lines[0].split())} words"))
    words, _ = words_budget(brand)
    n = len(re.findall(r"[A-Za-z']+", re.sub(r"\[\[.*?\]\]", "", script)))
    if words and n:
        off = abs(n - words) / words
        if off > 0.2:
            out.append((round(min(2.0, (off - 0.2) * 5), 2), f"{n} words vs ~{words} budget"))
    if clips:
        from .coverage import check
        for i, concept, _ in check(lines, clips):
            out.append((1.0, f"line {i + 1} mentions {concept} (not filmed)"))
    return out


def judge(llm, brand, script, cache_dir, footage=""):
    edit = brand.VOICE_STYLE == "edit"
    key = hkey("judge", 3 if edit else 2, llm.model, script, brand.SUBJECT, brand.FACTS, brand.SCRIPT_PROMPT,
               *([footage] if edit else []))
    path = os.path.join(cache_dir, f"{key}.json")
    if os.path.exists(path):
        return json.load(open(path))
    if edit:
        user = f"What the footage shows:\n{footage or '(not described)'}\n\nCaptions, in order:\n{script}"
        r = llm.chat_json(JUDGE_EDIT, user, temperature=0.1)
    else:
        facts = brand.FACTS.replace("|", "; ") or "none given — any specific claim is unsupported"
        user = (f"Brand / product: {brand.SUBJECT}\nBrand voice: {brand.SCRIPT_PROMPT or 'premium, warm, confident'}\n"
                f"True facts: {facts}\n\nVoiceover:\n{script}")
        r = llm.chat_json(JUDGE, user, temperature=0.1)
    out = {k: max(1, min(10, int(float(r.get(k, 5))))) for k in weights(brand)}
    out["why"] = str(r.get("why", ""))[:160]
    os.makedirs(cache_dir, exist_ok=True)
    json.dump(out, open(path, "w"))
    return out


def _opening(script):
    first = next((l for l in script.splitlines() if l.strip()), "")
    return " ".join(re.findall(r"[a-z']+", first.lower())[:4])


def rank(entries, keep):
    """entries sorted by score; winners must open differently (first four words)."""
    ranked = sorted(entries, key=lambda e: -e["score"])
    picked, seen = [], set()
    for e in ranked:
        if e["opening"] in seen:
            continue
        picked.append(e); seen.add(e["opening"])
        if len(picked) == keep:
            break
    for e in ranked:                                    # not enough distinct openings: fill with the rest
        if len(picked) == keep:
            break
        if e not in picked:
            picked.append(e)
    for e in ranked:
        e["won"] = e in picked
    return picked, ranked


def run(llm, brand, subject, keep, candidates, clips=None, cache_dir=".cache/judge", progress=None):
    """Write `candidates` scripts, score them, return (winners, all entries ranked)."""
    from .scripts import write_scripts
    candidates = max(candidates, keep)
    tick = (lambda i, angle: progress(f"writing {i + 2}/{candidates}")) if progress else None
    pool = write_scripts(llm, brand, subject, candidates, clips, quiet=True, on_each=tick)
    angles = [a.strip() for a in brand.ANGLES.split("|") if a.strip()] or ["curiosity hook"]
    seen, uniq = set(), []                               # the model sometimes repeats itself — judge each once
    for i, s in enumerate(pool):
        k = re.sub(r"\W+", " ", s.lower()).strip()
        if k not in seen:
            seen.add(k); uniq.append((i, s))
    for i, s in enumerate(pool):                         # never return fewer than asked for
        if len(uniq) >= keep:
            break
        if (i, s) not in uniq:
            uniq.append((i, s))
    W = weights(brand)
    footage = ""
    if brand.VOICE_STYLE == "edit" and clips:
        footage = "\n".join(f"- {c.description}" for c in clips if c.description)[:1500]
    entries = []
    for i, s in uniq:
        if progress:
            progress(f"judging {len(entries) + 1}/{len(uniq)}")
        try:
            j = judge(llm, brand, s, cache_dir, footage)
        except (LLMUnavailable, ValueError, TypeError):
            j = {k: 5 for k in W}; j["why"] = "judge unavailable — neutral score"
        base = sum(j[k] * w for k, w in W.items())
        pens = penalties(s, brand, clips)
        score = round(max(0.0, base - sum(p for p, _ in pens)), 2)
        entries.append({"n": i + 1, "angle": angles[i % len(angles)], "script": s, "score": score,
                        "rubric": {k: j[k] for k in W}, "why": j.get("why", ""),
                        "penalties": [r for _, r in pens], "opening": _opening(s)})
    return rank(entries, keep)
