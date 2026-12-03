#!/usr/bin/env python3
"""Word-synced caption track for make-video.sh.

Takes word timings (JSON list of {"text", "start", "end"}) and renders a transparent
caption track as PNG states plus an ffmpeg concat list, which make-video.sh overlays.

Modes (quietest to loudest):
  min      one sentence at a time, small, lower third, no highlight
  clean    3-4 word phrases, medium bold, outline + shadow
  karaoke  full line shown, the spoken word lights up
  bold     2-3 words, large, UPPERCASE, active word in highlight colour
  max      1-2 words, huge and heavy, centre screen, highlight + pop-in
  reveal   a phrase builds word by word as it's spoken (story / vlog feel)

Styles: outline (bold social), shadow (soft, editorial), glow (luxe), box (text on a solid box).
--emphasis: word indices to show in the highlight colour whatever the mode (the words that matter).

  captions.py --timings t.json --out-dir dir --mode bold --w 1080 --h 1920 --fps 24 \
              --duration 21.4 --font F.ttf --font-heavy H.ttf --color #FFFFFF --highlight #F5A623
"""
import argparse
import json
import os
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

MODES = {
    #          words  size(h/)  heavy  upper  highlight  pop    pos     line_words
    "min":     dict(chunk=7, size=42, heavy=False, upper=False, hl=False, pop=False, pos="low"),
    "clean":   dict(chunk=4, size=30, heavy=False, upper=False, hl=False, pop=False, pos="low"),
    "karaoke": dict(chunk=6, size=30, heavy=True,  upper=False, hl=True,  pop=False, pos="low", dim=True),
    "bold":    dict(chunk=3, size=21, heavy=True,  upper=True,  hl=True,  pop=True,  pos="midlow"),
    "max":     dict(chunk=2, size=13, heavy=True,  upper=True,  hl=True,  pop=True,  pos="mid"),
    "reveal":  dict(chunk=5, size=28, heavy=False, upper=False, hl=False, pop=False, pos="midlow", reveal=True),
}
POS_Y = {"low": 0.78, "midlow": 0.66, "mid": 0.50, "high": 0.22}
# platform safe zones (mirrors vstudio/formats.py SAFE): where each position sits, clear of app UI
SAFE = {
    "9:16": {"low": 0.70, "midlow": 0.62, "mid": 0.50, "high": 0.24},
    "4:5":  {"low": 0.80, "midlow": 0.68, "mid": 0.50, "high": 0.18},
    "1:1":  {"low": 0.82, "midlow": 0.70, "mid": 0.50, "high": 0.16},
    "16:9": {"low": 0.83, "midlow": 0.72, "mid": 0.50, "high": 0.15},
}


def hex_rgba(h, a=255):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) + (a,)


WEIGHT_AXIS = {"thin": 100, "extralight": 200, "light": 300, "regular": 400, "medium": 500,
               "semibold": 600, "bold": 700, "extrabold": 800, "black": 900}


def load_font(spec, size, fallbacks=("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                                     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
    """spec = 'path' or 'path#Instance' (variable fonts, e.g. PlayfairDisplay[wght].ttf#SemiBold)."""
    for s in (spec,) + tuple(fallbacks):
        if not s:
            continue
        path, _, inst = s.partition("#")
        if not os.path.exists(path):
            continue
        try:
            f = ImageFont.truetype(path, size)
        except Exception:
            continue
        if inst:
            try:
                f.set_variation_by_name(inst)
            except Exception:
                try:
                    axes = f.get_variation_axes()
                    f.set_variation_by_axes([WEIGHT_AXIS.get(inst.lower().replace(" ", ""), 400)] +
                                            [a.get("default", 0) for a in axes[1:]])
                except Exception:
                    pass
        f.spec = s
        return f
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# words a phrase shouldn't END on ("with a | deep"), and words that make a good START of the next one
WEAK_END = set("a an the my your our their his her its this that these those to of in on at for with from by into "
               "and but or so as than very more most no not is are was were be".split())
GOOD_START = set("and but so because with which that when while then until or to for from like".split())


def _bare(w):
    return re.sub(r"[^\w']", "", w["text"]).lower()


def _split_phrase(seg, n):
    """Split one spoken phrase into the fewest chunks of <= n words, choosing break points that read naturally:
    even sizes (5 words -> 3+2, not 4+1), never ending a chunk on 'a'/'the'/'with'..., ideally starting one on
    'and'/'with'/'because'... Small dynamic program over the break positions."""
    L = len(seg)
    if L <= n:
        return [seg]
    k = -(-L // n)
    ideal = L / k
    INF = float("inf")

    def cost(i, j, last):
        size = j - i
        c = (size - ideal) ** 2
        if not last:
            c += 3.0 if _bare(seg[j - 1]) in WEAK_END else 0.0
            c -= 0.6 if _bare(seg[j]) in GOOD_START else 0.0
            c += 2.0 if size == 1 else 0.0
            c -= 0.01 * size                            # ties: front-heavy (3+2, not 2+3)
        return c

    options = []
    for groups in (k, k + 1):                          # one extra chunk is allowed if it avoids an ugly break
        dp = [{0: (0.0, None)}] + [{} for _ in range(groups)]       # dp[g][j] = (cost, i): g chunks cover seg[:j]
        for g in range(groups):
            last = g == groups - 1
            for i, (c0, _) in dp[g].items():
                for j in range(i + 1, min(L, i + n) + 1):
                    if (j == L) != last:
                        continue
                    c = c0 + cost(i, j, last)
                    if c < dp[g + 1].get(j, (INF,))[0]:
                        dp[g + 1][j] = (c, i)
        if L in dp[groups]:
            cuts, j = [], L
            for g in range(groups, 0, -1):
                i = dp[g][j][1]
                cuts.append(seg[i:j]); j = i
            options.append((dp[groups][L][0] + (1.5 if groups > k else 0.0), cuts[::-1]))
    return min(options, key=lambda o: o[0])[1]


def chunk_words(words, n):
    """Group words into on-screen phrases: at most n words, break on sentence ends and long pauses."""
    segments, cur = [], []
    for i, w in enumerate(words):                       # 1. split at sentence ends / pauses
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end_sentence = re.search(r"[.!?,;]$", w["text"]) or (re.search(r":$", w["text"]) and len(cur) > 2)  # "pov:" stays with its line
        pause = nxt is not None and nxt["start"] - w["end"] > 0.35
        if end_sentence or pause or nxt is None:
            segments.append(cur)
            cur = []
    chunks = []
    for seg in segments:                                # 2. balanced groups that break where a person would pause
        chunks += _split_phrase(seg, n)
    return chunks


MIN_GAP = 0.18          # shorter blank gaps between phrases are bridged: no flicker


def read_time(ch):
    """How long a phrase needs on screen to be read: a base plus time per character."""
    return 0.32 + 0.045 * sum(len(w["text"]) for w in ch)


def paced(chunks, n):
    """[(chunk, start, end)]: each phrase stays up long enough to read (borrowing the silence after it, never
    overlapping the next), a phrase spoken too fast to read joins the next one when they still fit on screen
    together, and tiny gaps between phrases are bridged so the captions don't blink."""
    out = []
    i = 0
    while i < len(chunks):
        ch = list(chunks[i])
        while (i + 1 < len(chunks) and ch[-1]["end"] - ch[0]["start"] < read_time(ch) * 0.6
               and len(ch) + len(chunks[i + 1]) <= n + 1
               and chunks[i + 1][0]["start"] - ch[-1]["end"] < 0.25
               and not re.search(r"[.!?]$", ch[-1]["text"])):
            i += 1
            ch += chunks[i]
        out.append([ch, ch[0]["start"], ch[-1]["end"]])
        i += 1
    for k, item in enumerate(out):
        nxt = out[k + 1][1] if k + 1 < len(out) else None
        want = item[1] + read_time(item[0])
        if item[2] < want:
            item[2] = want if nxt is None else min(want, nxt)
        if nxt is not None and 0 < nxt - item[2] < MIN_GAP:
            item[2] = nxt
    return [tuple(x) for x in out]


class Renderer:
    """Draws one caption state. Styles: outline (bold social), shadow (soft, editorial), glow (luxe)."""

    def __init__(self, a, cfg):
        self.a, self.cfg = a, cfg
        self.W, self.H = a.w, a.h
        unit = self.H if self.H >= self.W else self.H * 1.45   # landscape: keep type legible
        size = int(unit / cfg["size"] * a.scale)
        self.font = load_font(a.font_heavy if cfg["heavy"] else a.font, size)
        self.size = size
        self.color = hex_rgba(a.color)
        self.hl = hex_rgba(a.highlight)
        self.grad = [hex_rgba(c.strip()) for c in a.gradient.split(",")] if a.gradient else None
        self.dim = hex_rgba(a.color, 150)
        self.style = a.style or ("shadow" if a.mode in ("min", "reveal") else "outline")
        self.stroke = max(2, size // 14) if self.style == "outline" else 0
        self.box = hex_rgba(getattr(a, "box_color", "") or "#000000", int(255 * getattr(a, "box_alpha", 0.72)))
        self.track = a.tracking * size
        pos = a.position or cfg["pos"]
        self.y = a.y or SAFE.get(getattr(a, "safe", ""), POS_Y).get(pos, POS_Y.get(pos, 0.78))
        self._d = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        self.ar = None
        if getattr(a, "arabic", ""):
            import arabic_text
            ar_size = int(size * (0.92 if a.lang == "ar" else 0.70))
            f, raqm = arabic_text.load(a.arabic_font, ar_size)
            self.ar, self.ar_size = arabic_text.Text(f, raqm), ar_size

    def fmt(self, t):
        t = t.strip()
        return t.upper() if (self.cfg["upper"] or self.a.case == "upper") and self.a.case != "as-is" else t

    def width(self, t):
        return self._d.textlength(t, font=self.font) + self.track * max(0, len(t) - 1)

    def layout(self, texts):
        space = self._d.textlength(" ", font=self.font) + self.track
        maxw = self.W * 0.86
        lines, cur, curw = [], [], 0.0
        for i, t in enumerate(texts):
            w = self.width(t)
            if cur and curw + space + w > maxw:
                lines.append((cur, curw)); cur, curw = [], 0.0
            curw = w if not cur else curw + space + w
            cur.append(i)
        if cur:
            lines.append((cur, curw))
        return lines, space

    def _text(self, draw, xy, t, **kw):
        """Text with optional letter-spacing (keeps the font's own kerning between pairs)."""
        if not self.track:
            draw.text(xy, t, font=self.font, **kw)
            return
        x, y = xy
        for i, ch in enumerate(t):
            cx = x + self._d.textlength(t[:i], font=self.font) + self.track * i
            draw.text((cx, y), ch, font=self.font, **kw)

    def _gradient_word(self, img, xy, t, colors):
        mask = Image.new("L", img.size, 0)
        self._text(ImageDraw.Draw(mask), xy, t, fill=255)
        box = mask.getbbox()
        if not box:
            return
        h = max(1, box[3] - box[1])
        grad = Image.new("RGBA", (1, h))
        for yy in range(h):
            f = yy / max(1, h - 1)
            grad.putpixel((0, yy), tuple(int(colors[0][k] + (colors[-1][k] - colors[0][k]) * f) for k in range(4)))
        grad = grad.resize((box[2] - box[0], h))
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        layer.paste(grad, (box[0], box[1]))
        img.paste(layer, (0, 0), mask)

    def render(self, texts, active, scale=1.0, ar="", emph=(), visible=None):
        """emph: positions (in texts) to show in the highlight colour; visible: draw only the first n words
        (the layout stays where the whole phrase will be, so a building phrase doesn't jump)."""
        img = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        if not texts and not ar:
            return img
        emph = set(emph or ())
        shown = len(texts) if visible is None else visible
        text_layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        shadow = Image.new("L", (self.W, self.H), 0)
        glow = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        d, ds, dg = ImageDraw.Draw(text_layer), ImageDraw.Draw(shadow), ImageDraw.Draw(glow)
        lines, space = self.layout(texts) if texts else ([], 0)
        asc, desc = self.font.getmetrics()
        lh = int((asc + desc) * 1.12)
        ar_lines, ar_lh, gap = [], 0, 0
        if ar and self.ar:
            ar_lines = self.ar.wrap(ar, self.W * 0.86)
            a_asc, a_desc = self.ar.font.getmetrics()
            ar_lh = int((a_asc + a_desc) * 1.08)
            gap = int(lh * 0.18) if lines else 0
        block = lh * len(lines) + gap + ar_lh * len(ar_lines)
        y = int(self.H * self.y - block / 2)
        gradient_words = []
        if self.style == "box":                             # a solid rounded box behind each line
            pad_x, pad_y = int(self.size * 0.38), int(self.size * 0.16)
            yy = y
            for idxs, lw in lines:
                vis = [i for i in idxs if i < shown]
                if vis:
                    wv = sum(self.width(texts[i]) for i in vis) + space * (len(vis) - 1)
                    x0 = (self.W - lw) / 2
                    d.rounded_rectangle([x0 - pad_x, yy - pad_y, x0 + wv + pad_x, yy + lh - pad_y * 0.4],
                                        radius=int(self.size * 0.22), fill=self.box)
                yy += lh
        for idxs, lw in lines:
            x = (self.W - lw) / 2
            for i in idxs:
                t = texts[i]
                if i >= shown:                              # not spoken yet (reveal): keep its place, draw nothing
                    x += self.width(t) + space
                    continue
                is_hl = (self.cfg["hl"] and i == active) or i in emph
                fill = self.hl if is_hl else (self.dim if self.cfg.get("dim") and active is not None else self.color)
                off = max(2, self.size // 22)
                if self.style != "box":
                    self._text(ds, (x + off * 0.6, y + off), t, fill=200)
                if self.style == "glow":
                    self._text(dg, (x, y), t, fill=(self.hl if is_hl else self.color)[:3] + (170,))
                if is_hl and self.grad:
                    gradient_words.append(((x, y), t))
                    if self.stroke:
                        self._text(d, (x, y), t, fill=(0, 0, 0, 0), stroke_width=self.stroke, stroke_fill=(0, 0, 0, 235))
                else:
                    kw = {"stroke_width": self.stroke, "stroke_fill": (0, 0, 0, 235)} if self.stroke else {}
                    self._text(d, (x, y), t, fill=fill, **kw)
                x += self.width(t) + space
            y += lh
        y += gap
        for t in ar_lines:                                  # Arabic line under the English (or on its own)
            x = (self.W - self.ar.length(t)) / 2
            off = max(2, self.ar_size // 22)
            self.ar.draw(ds, (x + off * 0.6, y + off), t, fill=200)
            if self.style == "glow":
                self.ar.draw(dg, (x, y), t, fill=self.color[:3] + (150,))
            kw = {"stroke_width": max(2, self.ar_size // 16), "stroke_fill": (0, 0, 0, 220)} if self.stroke else {}
            self.ar.draw(d, (x, y), t, fill=self.color[:3] + (240,), **kw)
            y += ar_lh
        for xy, t in gradient_words:
            self._gradient_word(text_layer, xy, t, self.grad)
        # shadow: a tight contact shadow + a wide soft one (editorial look); outline style keeps it subtle
        tight = shadow.filter(ImageFilter.GaussianBlur(max(1, self.size // 18)))
        wide = shadow.filter(ImageFilter.GaussianBlur(max(2, self.size // 5)))
        a_t, a_w = (0.55, 0.0) if self.style == "outline" else (0.65, 0.55)
        alpha = Image.fromarray(np.clip(np.asarray(tight, np.float32) * a_t + np.asarray(wide, np.float32) * a_w, 0, 255).astype(np.uint8))
        img = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        img.putalpha(alpha)
        if self.style == "glow":
            img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(max(3, self.size // 4))))
        img = Image.alpha_composite(img, text_layer)
        if scale != 1.0:   # pop-in: scale around the caption's centre
            cx, cy = self.W / 2, self.H * self.y
            scaled = img.resize((int(self.W * scale), int(self.H * scale)), Image.LANCZOS)
            out = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
            out.alpha_composite(scaled, (int(cx - cx * scale), int(cy - cy * scale)))
            img = out
        return img


def arabic_spans(a, r):
    """Arabic lines → [(start, end, text)]. In Arabic-only mode a long line is split into readable
    two-row pieces, timed by word share of the spoken line."""
    spans = []
    for ln in json.load(open(a.arabic)):
        t, s0, e0 = (ln.get("text") or "").strip(), float(ln["start"]), float(ln["end"])
        if not t or e0 <= s0:
            continue
        rows = r.ar.wrap(t, r.W * 0.86)
        if a.lang == "ar" and len(rows) > 2:
            pieces = [" ".join(rows[i:i + 2]) for i in range(0, len(rows), 2)]
            n = sum(len(p.split()) for p in pieces)
            at = s0
            for p in pieces:
                d = (e0 - s0) * len(p.split()) / n
                spans.append((at, at + d, p)); at += d
        else:
            spans.append((s0, e0, t))
    return spans


def merge_arabic(states, spans, duration):
    """Interleave English caption states with Arabic line spans into one non-overlapping timeline."""
    cuts = sorted({0.0, duration} | {x for st in states for x in st[:2]} | {x for sp in spans for x in sp[:2]})
    out = []
    for s, e in zip(cuts, cuts[1:]):
        if e - s < 1e-4:
            continue
        mid = (s + e) / 2
        en = next((st for st in states if st[0] <= mid < st[1]), None)
        ar = next((sp[2] for sp in spans if sp[0] <= mid < sp[1]), "")
        if not en and not ar:
            continue
        row = ([s, e, en[2], en[3], en[4], en[5] if len(en) > 5 else (), en[6] if len(en) > 6 else None, ar] if en
               else [s, e, [], None, 1.0, (), None, ar])                # the Arabic line is always last
        if out and out[-1][2:] == row[2:] and abs(out[-1][1] - s) < 1e-4:
            out[-1][1] = e                                   # same picture continues
        else:
            out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timings", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--mode", default="bold", choices=list(MODES))
    ap.add_argument("--w", type=int, default=1080)
    ap.add_argument("--h", type=int, default=1920)
    ap.add_argument("--fps", type=float, default=24)
    ap.add_argument("--duration", type=float, required=True)
    ap.add_argument("--font", default="")
    ap.add_argument("--font-heavy", default="")
    ap.add_argument("--color", default="#FFFFFF")
    ap.add_argument("--highlight", default="#F5A623")
    ap.add_argument("--position", default="", choices=["", "low", "midlow", "mid", "high"])
    ap.add_argument("--safe", default="", help="platform safe zone: 9:16, 4:5, 1:1, 16:9 (empty = classic positions)")
    ap.add_argument("--y", type=float, default=0.0, help="caption centre as a fraction of height (safe-zone override)")
    ap.add_argument("--case", default="", choices=["", "upper", "as-is"])
    ap.add_argument("--scale", type=float, default=1.0, help="size multiplier, e.g. 0.85 or 1.2")
    ap.add_argument("--style", default="", choices=["", "outline", "shadow", "glow", "box"])
    ap.add_argument("--box-color", default="#000000", help="box style: the box colour")
    ap.add_argument("--box-alpha", type=float, default=0.72, help="box style: 0 clear … 1 solid")
    ap.add_argument("--emphasis", default="", help="JSON list of word indices to show in the highlight colour")
    ap.add_argument("--tracking", type=float, default=0.0, help="letter-spacing as a fraction of the font size")
    ap.add_argument("--gradient", default="", help="highlight gradient top,bottom e.g. #FFF1B8,#C98A1B")
    ap.add_argument("--arabic", default="", help="JSON [{start,end,text}] Arabic lines, synced to the spoken lines")
    ap.add_argument("--lang", default="en", choices=["en", "en+ar", "ar"])
    ap.add_argument("--arabic-font", default="")
    a = ap.parse_args()
    if a.lang == "en":
        a.arabic = ""

    allw = json.load(open(a.timings))
    for i, w in enumerate(allw):
        w["i"] = i                                         # position in the timings file (emphasis refers to it)
    words = [w for w in allw if w.get("text", "").strip()]
    emph_all = set(json.load(open(a.emphasis))) if a.emphasis and os.path.exists(a.emphasis) else set()
    os.makedirs(a.out_dir, exist_ok=True)
    cfg = MODES[a.mode]
    r = Renderer(a, cfg)
    frame = 1.0 / a.fps
    q = lambda t: round(t / frame) * frame          # snap to frame grid → no drift

    states = []   # (start, end, texts, active, scale, emph, visible)
    for ch, c_start, c_end in paced(chunk_words(words, cfg["chunk"]), cfg["chunk"]):
        texts = [r.fmt(w["text"]) for w in ch]
        emph = tuple(k for k, w in enumerate(ch) if w["i"] in emph_all)
        if cfg.get("reveal"):                           # the phrase builds word by word
            for k, w in enumerate(ch):
                s = c_start if k == 0 else w["start"]
                e = ch[k + 1]["start"] if k + 1 < len(ch) else c_end
                states.append([s, e, texts, None, 1.0, emph, k + 1])
            continue
        if cfg["hl"]:
            for k, w in enumerate(ch):
                s = c_start if k == 0 else w["start"]
                e = ch[k + 1]["start"] if k + 1 < len(ch) else c_end
                states.append([s, e, texts, k, 1.0, emph, None])
        else:
            states.append([c_start, c_end, texts, None, 1.0, emph, None])
        if cfg["pop"]:   # first two frames of each phrase: 0.88 → 1.06, then settle at 1.0
            first = next(i for i in range(len(states) - 1, -1, -1) if states[i][0] == c_start)
            s0 = states[first]
            pop = [[s0[0], s0[0] + frame, texts, s0[3], 0.88, emph, None],
                   [s0[0] + frame, s0[0] + 2 * frame, texts, s0[3], 1.06, emph, None]]
            s0[0] = s0[0] + 2 * frame
            states[first:first] = pop

    # bridge tiny gaps so captions don't flicker between phrases
    for i in range(len(states) - 1):
        if 0 < states[i + 1][0] - states[i][1] < 0.25:
            states[i][1] = states[i + 1][0]

    if a.arabic:
        states = merge_arabic(states if a.lang == "en+ar" else [], arabic_spans(a, r), a.duration)
    else:
        states = [st + [""] for st in states]

    blank = os.path.join(a.out_dir, "blank.png")
    Image.new("RGBA", (a.w, a.h), (0, 0, 0, 0)).save(blank)
    cache, entries, t = {}, [], 0.0
    for n, (s, e, texts, active, scale, emph, visible, ar) in enumerate(states):
        s, e = q(max(s, t)), q(min(e, a.duration))
        if e <= s:
            continue
        if s > t:
            entries.append((blank, s - t))
        key = (tuple(texts), active, scale, ar, tuple(emph), visible)
        if key not in cache:
            p = os.path.join(a.out_dir, f"c{len(cache):04d}.png")
            r.render(texts, active, scale, ar, emph, visible).save(p)
            cache[key] = p
        entries.append((cache[key], e - s))
        t = e
    if a.duration > t:
        entries.append((blank, a.duration - t))

    with open(os.path.join(a.out_dir, "captions.txt"), "w") as f:
        f.write("ffconcat version 1.0\n")
        for p, d in entries:
            f.write(f"file '{p}'\nduration {d:.4f}\n")
        f.write(f"file '{blank}'\n")          # concat demuxer needs the last file repeated
    print(f"{len(states)} caption states, {len(cache)} images")


if __name__ == "__main__":
    main()
