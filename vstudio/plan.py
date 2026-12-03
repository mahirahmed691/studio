"""Shot plan: cut the voiceover into shots on line/word boundaries, then put the right clip on each.

Cuts land between script lines (in the pauses) and, for long lines, on a word start, so every
cut feels motivated by the voice. Clip choice: vision descriptions + LLM ranking per line,
falling back to quality order. Heroes open the video.
"""
from dataclasses import dataclass

from . import ramp as R
from .analyze import best_window, peak_motion
from .llm import LLMUnavailable


@dataclass
class Shot:
    start: float          # timeline seconds
    end: float
    line: int
    clip: object = None
    src_in: float = 0.0   # source seconds
    slow: float = 1.0
    push: int = 1         # +1 push in, -1 pull out
    ramp: dict = None     # {K, a, w, r, L_in} when this shot speed-ramps
    want_ramp: bool = False
    sfx: list = None      # [(tag, output seconds from shot start)]
    crop: tuple = None    # framing: (start, end) crop position 0..1 across the slack; None = centred

    @property
    def dur(self):
        return self.end - self.start


def segments(lines, words, total, max_shot=3.2, min_shot=0.9):
    """lines: [{text,start,end}] in timeline seconds. Returns shots covering [0,total] exactly."""
    if not lines:
        n = max(1, round(total / max_shot))
        return [Shot(total * i / n, total * (i + 1) / n, 0) for i in range(n)]
    bounds = [0.0]
    for a, b in zip(lines, lines[1:]):
        bounds.append((a["end"] + b["start"]) / 2)          # cut in the pause
    bounds.append(total)
    shots = []
    for i in range(len(lines)):
        s, e = bounds[i], bounds[i + 1]
        n = max(1, int(-(-(e - s) // max_shot)))             # ceil
        cuts = [s]
        for k in range(1, n):                                 # split long lines on the nearest word start
            target = s + (e - s) * k / n
            ws = [w["start"] for w in words if s + min_shot < w["start"] < e - min_shot]
            cuts.append(min(ws, key=lambda t: abs(t - target)) if ws else target)
        cuts = sorted(set(round(c, 3) for c in cuts)) + [e]
        for a, b in zip(cuts, cuts[1:]):
            shots.append(Shot(a, b, i))
    merged = []                                               # merge slivers into the previous shot
    for sh in shots:
        if merged and sh.dur < min_shot * 0.6:
            merged[-1].end = sh.end
        else:
            merged.append(sh)
    if len(merged) > 1 and merged[0].dur < min_shot * 0.6:
        merged[1].start = 0.0; merged.pop(0)
    return merged


def rank_lines(llm, lines, clips, variation, log):
    """Ask the LLM to rank clips per line. Returns {line_index: [clip_id, ...]} or {}."""
    described = [c for c in clips if c.description]
    if not described or llm is None:
        return {}
    catalogue = "\n".join(f"{c.id}: {c.description} (quality {c.quality:.2f}{', HERO' if c.hero else ''})" for c in described)
    script = "\n".join(f"{i + 1}. {l['text']}" for i, l in enumerate(lines))
    twist = "" if variation == 1 else (f"\nThis is alternative cut #{variation}: where several clips fit a line, "
                                      f"put a different good clip first than the obvious choice.")
    system = ("You are a film editor cutting a short product video. For each numbered voiceover line, rank the "
              "3 clips whose visuals best illustrate it (most fitting first). Prefer higher quality. "
              "Avoid using the same clip as first choice for two lines. Hero clips suit the opening line.")
    user = (f"Clips:\n{catalogue}\n\nVoiceover lines:\n{script}{twist}\n\n"
            'Return JSON like {"1": ["c4", "c9", "c2"], "2": [...]} using only the clip ids above.')
    try:
        d = llm.chat_json(system, user, temperature=0.2 if variation == 1 else 0.6)
    except LLMUnavailable as e:
        log.write(f"shot ranking failed: {e}")
        return {}
    ids = {c.id for c in clips}
    out = {}
    for k, v in d.items():
        try:
            i = int(str(k).strip().rstrip(".")) - 1
        except ValueError:
            continue
        if isinstance(v, str):
            v = [v]
        out[i] = [x for x in (v or []) if isinstance(x, str) and x in ids]
    log.write(f"shot ranking v{variation}: {out}")
    return out


def assign(shots, clips, ranking, brand, variation, previous=(), lines=None):
    """previous: clip-id lists from earlier variations — alternative cuts avoid repeating them shot for shot."""
    by_id = {c.id: c for c in clips}
    heroes = sorted([c for c in clips if c.hero], key=lambda c: c.name.lower())
    by_quality = sorted(clips, key=lambda c: -c.quality)
    if variation > 1 and len(by_quality) > 3:               # alternative cuts start from a rotated pool
        r = (variation - 1) % len(by_quality)
        by_quality = by_quality[r:] + by_quality[:r]
    uses, used_ranges = {}, {}
    for n, sh in enumerate(shots):
        pool = []
        if n < len(heroes):
            pool.append(heroes[n])                           # heroes open the video, in name order
        pool += [by_id[i] for i in ranking.get(sh.line, []) if i in by_id]
        pool += by_quality
        best, best_cost = None, 1e9
        for rank_pos, c in enumerate(pool):
            slow = brand.HERO_SLOWMO if c.hero else 1.0
            need = sh.dur / slow
            usable = c.duration - (brand.TRIM_HEAD + brand.TRIM_TAIL if c.kind == "video" else 0)
            if c.kind == "video" and usable < need * 0.5:
                continue                                      # far too short even when stretched
            prev_same = n > 0 and shots[n - 1].clip is c
            echo = sum(1 for p in previous if n < len(p) and p[n] == c.id and not (c.hero and n == 0))
            cost = (rank_pos * 1.0 + uses.get(c.id, 0) * 25.0 + (40 if prev_same else 0)
                    + echo * 4.0 + (1 - c.quality) * 2)
            if cost < best_cost:
                best, best_cost = c, cost
        c = best or by_quality[0]
        finalize(sh, c, brand, used_ranges, want_ramp=False)
        sh.push = 1 if n % 2 == 0 else -1
        uses[c.id] = uses.get(c.id, 0) + 1
    if brand.RAMPS:
        for i in choose_ramps(shots, lines or [], int(brand.RAMP_MAX)):
            sh = shots[i]
            finalize(sh, sh.clip, brand, {}, want_ramp=True)
    return shots


def finalize(sh, c, brand, used_ranges=None, want_ramp=False, src_in=None):
    """Set clip, in-point, constant slow-mo or a speed ramp for one shot.
    src_in=None → choose the best window automatically."""
    used_ranges = {} if used_ranges is None else used_ranges
    sh.clip, sh.ramp, sh.want_ramp = c, None, want_ramp
    if c.kind == "photo":
        sh.slow, sh.src_in = 1.0, 0.0
        return sh
    usable = max(0.1, c.duration - brand.TRIM_HEAD - brand.TRIM_TAIL)
    if want_ramp:
        k = brand.RAMP_SLOW_HFR if c.fps >= 100 else brand.RAMP_SLOW
        params = R.solve(sh.dur, k, brand.RAMP_HOLD)
        if params and params["L_in"] <= usable:
            start = src_in if src_in is not None else best_window(c, params["L_in"], brand.TRIM_HEAD, brand.TRIM_TAIL,
                                                                    avoid=used_ranges.get(c.id, ()))
            sh.src_in, sh.slow = round(start, 3), 1.0
            sh.ramp = R.place(params, peak_motion(c, start, params["L_in"]))
            used_ranges.setdefault(c.id, []).append((start, start + params["L_in"]))
            return sh
    slow = brand.HERO_SLOWMO if c.hero else 1.0
    need = sh.dur / slow
    if usable < need:                                     # stretch a short clip with gentle slow-mo (≤2x)
        slow = min(2.0, sh.dur / usable)
        need = sh.dur / slow
    start = src_in if src_in is not None else best_window(c, min(need, c.duration), brand.TRIM_HEAD, brand.TRIM_TAIL,
                                                          avoid=used_ranges.get(c.id, ()))
    sh.src_in, sh.slow = round(start, 3), round(slow, 3)
    used_ranges.setdefault(c.id, []).append((start, start + need))
    return sh


SLOW_WORDS = ("slow", "pour", "drip", "drizzl", "ribbon", "fold", "thick", "watch", "look", "golden", "flow", "stretch")


def choose_ramps(shots, lines, max_ramps):
    """Pick which shots speed-ramp: lines that talk about slowness/pouring first, then action clips, then heroes;
    never two ramps within two shots of each other, so the effect stays special."""
    scored = []
    for i, sh in enumerate(shots):
        if sh.dur < 1.5 or sh.clip.kind != "video":
            continue
        text = (lines[sh.line]["text"].lower() if sh.line < len(lines) else "")
        score = 3.0 * sum(1 for w in SLOW_WORDS if w in text)
        score += 2.0 if R.wants_ramp(sh.clip) else 0.0
        score += 1.0 if sh.clip.hero else 0.0
        score += 0.5 * min(sh.dur, 3.0) / 3.0                    # longer shots carry a ramp better
        if score >= 2.0:
            scored.append((score, i))
    chosen = []
    for score, i in sorted(scored, key=lambda x: (-x[0], x[1])):
        if len(chosen) >= max_ramps:
            break
        if all(abs(i - j) > 2 for j in chosen):
            chosen.append(i)
    return sorted(chosen)
