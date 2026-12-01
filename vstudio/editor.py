"""Gemini edits, studio judges.

1. propose(): Gemini, which has watched every clip, cuts the video twice (a story cut and an energy cut): which
   clip under each shot, the exact in-point and the treatment (normal, slow-mo, speed ramp).
2. score(): studio's own measurements judge every candidate, Gemini's and its own heuristic cut, on things it
   can measure: picture quality inside the chosen window, how much of each clip's best moment is used, repeats and
   back-to-back clips, problem footage, the opening shot, and fit to the line. The best one is rendered.
3. critique(): Gemini watches the finished cut like a client would and proposes at most three fixes. Studio applies
   them, re-scores, and keeps them only if the edit didn't get worse; then the existing re-cut renders it.
"""
import copy
import json
import os
import re
import subprocess
import tempfile

import numpy as np

from .analyze import SAMPLE_FPS

TREATMENTS = ("normal", "slow", "ramp")


# ── studio's judge
def _window(c, start, need):
    """0..1: how good this exact window is, relative to the rest of the clip (measured motion/sharpness/exposure)."""
    a = c.analysis
    if c.kind == "photo" or not a.get("ok") or a.get("n", 0) < 2:
        return 0.6
    s = np.array(a["score"], dtype=float)
    lo, hi = float(s.min()), float(s.max())
    i, k = int(start * SAMPLE_FPS), max(1, int(round(need * SAMPLE_FPS)))
    w = s[i:i + k]
    if not len(w) or hi <= lo:
        return 0.5
    return float((w.mean() - lo) / (hi - lo))


def _best_cover(c, start, need):
    ai = c.analysis.get("ai_window")
    if not ai or c.kind != "video":
        return 0.0
    ov = min(start + need, ai[1]) - max(start, ai[0])
    return max(0.0, ov) / max(0.3, min(need, ai[1] - ai[0]))


def score(shots, ranking=None):
    """0-10, higher is better, with the reasons. Same yardstick for every candidate."""
    if not shots:
        return 0.0, {}
    tot_dur = sum(s.dur for s in shots) or 1.0
    q_sum, why = 0.0, {"repeats": 0, "back_to_back": 0, "reused_footage": 0, "problem_shots": 0, "on_script": 0}
    uses, ranges = {}, {}
    for n, s in enumerate(shots):
        c = s.clip
        need = s.dur / max(0.25, s.slow or 1.0)
        ai = c.analysis.get("ai") or {}
        q = 0.45 * c.quality + 0.35 * _window(c, s.src_in, need) + 0.20 * _best_cover(c, s.src_in, need)
        if ai.get("issues"):
            q -= 0.25
            why["problem_shots"] += 1
        weight = s.dur * (1.6 if n == 0 else 1.0)          # the opening shot is the hook: it counts more
        q_sum += q * weight
        uses[c.id] = uses.get(c.id, 0) + 1
        if uses[c.id] > 1:
            why["repeats"] += 1
        if n and shots[n - 1].clip is c:
            why["back_to_back"] += 1
        for a, b in ranges.get(c.id, []):
            if s.src_in < b and s.src_in + need > a:
                why["reused_footage"] += 1
                break
        ranges.setdefault(c.id, []).append((s.src_in, s.src_in + need))
        if ranking and c.id in (ranking.get(s.line) or [])[:3]:
            why["on_script"] += 1
    base = 10 * q_sum / (tot_dur + shots[0].dur * 0.6)
    n = len(shots)
    pen = (why["repeats"] * 0.35 + why["back_to_back"] * 1.2 + why["reused_footage"] * 0.8) * 10 / max(n, 4) / 2
    bonus = (why["on_script"] / n) * 0.8 if ranking else 0.0
    return round(max(0.0, min(10.0, base - pen + bonus)), 2), why


# ── Gemini proposes
CUT = ("You are an award-winning short-form video editor. You have already watched every clip. Cut a vertical "
       "{kind} by choosing, for EACH shot slot on the timeline, the clip, the exact in-point (seconds into the clip) "
       "and a treatment: \"normal\", \"slow\" (slow motion, for pours, drips, hair, fabric, faces, anything graceful) "
       "or \"ramp\" (speed ramp: fast, then slow on the key action; at most {ramps} in the whole video). "
       "Rules: the first shot must stop the scroll; match each shot to what is being said over it; use each clip's "
       "best moment; never put the same clip twice in a row; don't reuse the same seconds of a clip; avoid clips "
       "with problems unless there is nothing else; vary angle and scale (wide, medium, close-up) shot to shot; "
       "build to a peak near the end. The in-point plus (slot length / speed) must fit inside the clip "
       "(slow is about 1.6x slower; ramp needs about 1.5x the slot length). "
       'Return JSON: {{"cuts": [{{"name": "story", "shots": [{{"slot": 1, "clip": "<id>", "in": <seconds>, '
       '"treatment": "normal"}}, ...]}}, {{"name": "energy", "shots": [...]}}]}}. '
       "The \"story\" cut follows the words closely; the \"energy\" cut chases the strongest visuals and rhythm.")


def _catalogue(clips):
    rows = []
    for c in clips:
        ai = c.analysis.get("ai") or {}
        bw = c.analysis.get("ai_window")
        rows.append(f"{c.id}: {c.kind}, {c.duration:.1f}s, rated {ai.get('quality', round(c.quality * 9 + 1))}/10"
                    + (f", best moment {bw[0]:.1f}-{bw[1]:.1f}s" if bw else "")
                    + (f", problems: {', '.join(ai['issues'])}" if ai.get("issues") else "")
                    + (", HERO" if c.hero else "") + f" — {c.description or 'no description'}")
    return "\n".join(rows)


def propose(root, shots, lines, clips, brand, tempo=None, log=None, previous=()):
    """Gemini's cuts: [(name, [{slot, clip, in, treatment}])]. [] if Gemini can't."""
    from . import gemini
    if not gemini.enabled(root) or not shots:
        return []
    kind = "personal edit (captions + music, not an advert)" if brand.VOICE_STYLE == "edit" else "brand video"
    slots = "\n".join(f"{n + 1}. {s.start:.2f}-{s.end:.2f}s ({s.dur:.2f}s) over: "
                      f"\"{lines[s.line]['text'] if lines and s.line < len(lines) else ''}\"" for n, s in enumerate(shots))
    user = (f"Subject: {brand.SUBJECT}\n" + (f"Music: {tempo:.0f} BPM, cuts already sit on the beat.\n" if tempo else "")
            + f"\nClips:\n{_catalogue(clips)}\n\nShot slots:\n{slots}"
            + ("\n\nOther versions of this video already use, slot by slot: " + " | ".join(",".join(p) for p in previous)
               + ". Make clearly different choices where you can." if previous else ""))
    try:
        txt = gemini.ask(gemini.settings(root), CUT.format(kind=kind, ramps=int(brand.RAMP_MAX) if brand.RAMPS else 0),
                         [{"text": user}], 0.5, json_out=True, timeout=240)
        d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
    except (gemini.GeminiError, AttributeError, ValueError) as e:
        if log:
            log.write(f"gemini cut failed: {e}")
        return []
    out = []
    for cut in d.get("cuts") or []:
        if isinstance(cut, dict) and isinstance(cut.get("shots"), list):
            out.append((str(cut.get("name") or f"cut{len(out) + 1}")[:20], cut["shots"]))
    return out[:3]


def apply_cut(shots, cut, clips, brand):
    """A copy of `shots` cut Gemini's way: clip, in-point and treatment per slot, made safe by studio (in-points
    clamped inside the trims, clips that are too short or unknown left to studio's own pick)."""
    from .plan import finalize
    by_id = {c.id: c for c in clips}
    new = [copy.copy(s) for s in shots]
    used = {}
    ramps = 0
    for item in cut:
        try:
            n = int(item.get("slot")) - 1
        except (TypeError, ValueError):
            continue
        if not 0 <= n < len(new) or item.get("clip") not in by_id:
            continue
        sh, c = new[n], by_id[item["clip"]]
        t = str(item.get("treatment") or "normal").lower()
        want_ramp = t == "ramp" and brand.RAMPS and ramps < int(brand.RAMP_MAX) and c.kind == "video"
        try:
            src = float(item.get("in"))
        except (TypeError, ValueError):
            src = None
        if c.kind == "video" and src is not None:
            src = max(brand.TRIM_HEAD if c.duration > brand.TRIM_HEAD + sh.dur else 0.0, src)
        finalize(sh, c, brand, used, want_ramp=want_ramp, src_in=None if want_ramp else src)
        if sh.ramp:
            ramps += 1
        elif t == "slow" and c.kind == "video":
            usable = c.duration - brand.TRIM_TAIL
            slow = min(2.0, max(sh.slow, 1.6))
            if sh.src_in + sh.dur / slow <= usable:
                sh.slow = slow
        if c.kind == "video":                                  # keep inside the clip whatever it suggested
            need = sh.dur / max(0.25, sh.slow)
            sh.src_in = round(max(0.0, min(sh.src_in, c.duration - brand.TRIM_TAIL - need)), 3)
        sh.push = 1 if n % 2 == 0 else -1
    return new


def choose(candidates, ranking):
    """[(name, shots)] → (name, shots, board) with the best studio score."""
    board = []
    for name, sh in candidates:
        sc, why = score(sh, ranking)
        board.append({"cut": name, "score": sc, "why": why})
    best = max(range(len(candidates)), key=lambda i: board[i]["score"])
    return candidates[best][0], candidates[best][1], sorted(board, key=lambda b: -b["score"])


# ── Gemini watches the finished cut
CRITIC = ("You are a demanding creative director reviewing a finished vertical {kind}. Watch it with its sound. "
          "Score it 1-10 overall and 1-10 for the first 2 seconds (the hook). Then suggest AT MOST 3 shot swaps that "
          "would most improve it, choosing only from the clip catalogue (use a clip's best moment; don't create "
          "back-to-back repeats). Only suggest a swap for a clear, visible problem (weak opener, dull or ugly shot, "
          "shot doesn't match the words, repeated look). Return JSON: "
          '{{"score": <1-10>, "hook": <1-10>, "notes": ["<short note>", ...], '
          '"fixes": [{{"shot": <shot number>, "clip": "<id>", "in": <seconds>, "why": "<short>"}}]}}.')


def critique(root, final, offset, shots, clips, brand, log=None):
    from . import gemini
    if not gemini.enabled(root):
        return None
    px = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False).name
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", final, "-vf", "scale=-2:426,fps=2", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "30", "-c:a", "aac", "-b:a", "32k", "-ac", "1", px],
                       check=True, capture_output=True, timeout=180)
        if os.path.getsize(px) > gemini.MAX_PROXY:
            return None
        import base64
        kind = "personal edit" if brand.VOICE_STYLE == "edit" else "brand video"
        timeline = "\n".join(f"shot {n + 1}: {offset + s.start:.1f}-{offset + s.end:.1f}s · clip {s.clip.id} from {s.src_in:.1f}s"
                             for n, s in enumerate(shots))
        txt = gemini.ask(gemini.settings(root), CRITIC.format(kind=kind),
                         [{"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(open(px, "rb").read()).decode()}},
                          {"text": f"Timeline (video seconds):\n{timeline}\n\nClip catalogue:\n{_catalogue(clips)}"}],
                         0.3, json_out=True, timeout=300)
        d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
    except (OSError, subprocess.SubprocessError, gemini.GeminiError, AttributeError, ValueError) as e:
        if log:
            log.write(f"gemini critique failed: {e}")
        return None
    finally:
        try:
            os.remove(px)
        except OSError:
            pass

    def num(v, lo=1, hi=10):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return None
    return {"score": num(d.get("score")), "hook": num(d.get("hook")),
            "notes": [str(x)[:140] for x in (d.get("notes") or [])][:5],
            "fixes": [f for f in (d.get("fixes") or []) if isinstance(f, dict)][:3]}


def apply_fixes(shots, fixes, clips, brand, ranking):
    """Try Gemini's swaps on a copy; keep each only if studio's score doesn't drop. → (shots, applied notes)"""
    current, cur_score = shots, score(shots, ranking)[0]
    done = []
    for f in fixes:
        try:
            n = int(f.get("shot")) - 1
        except (TypeError, ValueError):
            continue
        if not 0 <= n < len(current):
            continue
        trial = apply_cut(current, [{"slot": n + 1, "clip": f.get("clip"), "in": f.get("in"),
                                     "treatment": "ramp" if current[n].ramp else ("slow" if current[n].slow > 1.2 else "normal")}],
                          clips, brand)
        if trial[n].clip is current[n].clip and abs(trial[n].src_in - current[n].src_in) < 0.2:
            continue
        sc = score(trial, ranking)[0]
        if sc >= cur_score - 0.1:
            current, cur_score = trial, sc
            done.append(f"shot {n + 1}: {f.get('why') or 'swapped'} ({trial[n].clip.name} from {trial[n].src_in:.1f}s)")
    return current, done
