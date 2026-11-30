#!/usr/bin/env python3
"""Animated text track for make-video/studio: a hook title card and on-screen labels.

Renders only the frames that change (animation), holds static states with a duration, and writes an
ffmpeg concat list (graphics.txt) of transparent PNGs that make-video overlays on the main video.

  graphics.py --spec spec.json --out-dir dir

spec = {"w":1080,"h":1920,"fps":24,"duration":21.4,
        "font":"…ttf","font_heavy":"…ttf#Bold","color":"#FFFFFF","accent":"#E8C27A","gradient":"#FFF1C2,#D9952A",
        "title":{"text":"REAL. RAW. LIBYAN.","start":0.0,"dur":2.0},
        "labels":[{"text":"100% RAW","start":6.2,"dur":2.2}]}
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from captions import hex_rgba, load_font  # noqa: E402

POP = [0.55, 0.85, 1.07, 1.03, 1.0]          # spring scale for labels, one value per frame


def ease_out(p):
    return 1 - (1 - max(0.0, min(1.0, p))) ** 3



def _unit(S):
    """Type unit: frame height for portrait/square, scaled up for landscape."""
    return S["h"] if S["h"] >= S["w"] else S["h"] * 1.45

class Title:
    """Words rise 40px, sharpen from a blur and fade in, staggered; the last word takes the accent gradient."""

    STAGGER, RISE = 0.16, 0.45

    def __init__(self, spec, S):
        self.s, self.S = spec, S
        self.W, self.H = S["w"], S["h"]
        self.font = load_font(S.get("font_heavy") or S.get("font"), int(_unit(S) / 11.5))
        self.words = spec["text"].split()
        self.color = hex_rgba(S.get("color", "#FFFFFF"))
        g = S.get("gradient") or ""
        self.grad = [hex_rgba(c.strip()) for c in g.split(",")] if g else [hex_rgba(S.get("accent", "#E8C27A"))] * 2
        d = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        self.space = d.textlength(" ", font=self.font)
        self.widths = [d.textlength(w, font=self.font) for w in self.words]
        # wrap into lines that fit 84% of the width
        self.lines, cur, curw = [], [], 0.0
        for i, w in enumerate(self.widths):
            if cur and curw + self.space + w > self.W * 0.84:
                self.lines.append((cur, curw)); cur, curw = [], 0.0
            curw = w if not cur else curw + self.space + w
            cur.append(i)
        if cur:
            self.lines.append((cur, curw))
        asc, desc = self.font.getmetrics()
        self.lh = int((asc + desc) * 1.05)

    def state(self, t):
        """Quantised animation state at title-local time t (None = invisible)."""
        dur = self.s["dur"]
        if t < 0 or t >= dur:
            return None
        out_p = ease_out((t - (dur - 0.3)) / 0.3) if t > dur - 0.3 else 0.0
        ps = tuple(round(ease_out((t - i * self.STAGGER) / self.RISE), 2) for i in range(len(self.words)))
        # a light sweep across the letters once they've all landed (TITLE_GLINT)
        settle = (len(self.words) - 1) * self.STAGGER + self.RISE + 0.05
        g = (t - settle) / 0.6 if self.S.get("glint", 1) else -1
        g = round(g, 2) if 0 < g < 1 and out_p == 0 else 0.0
        return ("title", ps, round(out_p, 2), g)

    def draw(self, img, st):
        _, ps, out_p, glint = st
        y0 = int(self.H * self.S.get("title_y", 0.42) - self.lh * len(self.lines) / 2)
        letters = Image.new("L", img.size, 0)
        for li, (idxs, lw) in enumerate(self.lines):
            x = (self.W - lw) / 2
            y = y0 + li * self.lh
            for i in idxs:
                p = ps[i] * (1 - out_p)
                if p > 0.01:
                    word = self.words[i]
                    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    dy = int((1 - ps[i]) * 40 - out_p * 20)
                    mask = Image.new("L", img.size, 0)
                    ImageDraw.Draw(mask).text((x, y + dy), word, font=self.font, fill=255)
                    last = i == len(self.words) - 1
                    if last:
                        box = mask.getbbox() or (0, 0, 1, 1)
                        h = max(1, box[3] - box[1])
                        col = np.linspace(np.array(self.grad[0], float), np.array(self.grad[-1], float), h)
                        grad = Image.fromarray(np.repeat(col[:, None, :], max(1, box[2] - box[0]), axis=1).astype(np.uint8), "RGBA")
                        layer.paste(grad, (box[0], box[1]))
                    else:
                        layer.paste(self.color, (0, 0, *img.size))
                    alpha = mask.point(lambda v, p=p: int(v * p))
                    blur = (1 - ps[i]) * 10
                    if blur > 0.3:
                        alpha = alpha.filter(ImageFilter.GaussianBlur(blur))
                    layer.putalpha(alpha)
                    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(14)).point(lambda v: int(v * 0.6)))
                    img.alpha_composite(shadow)
                    img.alpha_composite(layer)
                    letters = ImageChops.lighter(letters, alpha)
                x += self.widths[i] + self.space
        if glint > 0:
            self._glint(img, letters, glint)

    def _glint(self, img, letters, g):
        """A slanted soft band of light travelling left → right, only where the letters are."""
        W, H = img.size
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        cx = -0.25 * W + g * 1.5 * W
        d = (xx - cx) + (yy - H * 0.42) * 0.45                     # slant
        band = np.exp(-(d / (W * 0.045)) ** 2) * np.sin(np.pi * g) ** 0.6
        a = (np.asarray(letters, np.float32) / 255.0) * band * 0.85
        hl = Image.new("RGBA", img.size, (255, 248, 230, 0))
        hl.putalpha(Image.fromarray((a * 255).astype(np.uint8), "L"))
        img.alpha_composite(hl)


class Label:
    """A pill in the accent colour that springs in near the top, holds, and fades."""

    def __init__(self, spec, S):
        self.s, self.S = spec, S
        self.W, self.H = S["w"], S["h"]
        self.font = load_font(S.get("font_heavy") or S.get("font"), int(_unit(S) / 30))
        self.text = spec["text"].upper()
        self.bg = hex_rgba(S.get("accent", "#E8C27A"))

    def state(self, t):
        dur = self.s["dur"]
        if t < 0 or t >= dur:
            return None
        n = int(t * self.S["fps"])
        scale = POP[n] if n < len(POP) else 1.0
        fade = max(0.0, min(1.0, (dur - t) / 0.25))
        return ("label", self.text, scale, round(fade, 2))

    def draw(self, img, st):
        _, text, scale, fade = st
        size = int(self.font.size * scale)
        f = load_font(getattr(self.font, "spec", ""), max(8, size))
        d = ImageDraw.Draw(img)
        l, t, r, b = d.textbbox((0, 0), text, font=f)
        pw, ph = int(size * 0.9), int(size * 0.5)
        w, h = (r - l) + 2 * pw, (b - t) + 2 * ph
        x, y = (self.W - w) // 2, int(self.H * self.S.get("label_y", 0.17) - h / 2)
        pill = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dp = ImageDraw.Draw(pill)
        dp.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=self.bg[:3] + (int(235 * fade),))
        dp.text((x + pw - l, y + ph - t), text, font=f, fill=(20, 14, 6, int(255 * fade)))
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sh.putalpha(pill.getchannel("A").filter(ImageFilter.GaussianBlur(12)).point(lambda v: int(v * 0.45)))
        img.alpha_composite(sh)
        img.alpha_composite(pill)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    S = json.load(open(a.spec))
    os.makedirs(a.out_dir, exist_ok=True)
    fps, W, H, dur = S["fps"], S["w"], S["h"], S["duration"]
    items = []
    if S.get("title") and S["title"].get("text"):
        items.append((S["title"]["start"], Title(S["title"], S)))
    for lab in S.get("labels", []):
        if lab.get("text"):
            items.append((lab["start"], Label(lab, S)))

    blank = os.path.join(a.out_dir, "blank.png")
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
    cache, entries = {(): blank}, []
    n_frames = int(round(dur * fps))
    prev_key, run = None, 0
    for n in range(n_frames + 1):
        t = n / fps
        key = tuple(st for st in ((it.state(t - start), it) for start, it in items) if st[0] is not None)
        k = tuple((type(it).__name__, id(it), s) for s, it in key)
        if n == n_frames or (prev_key is not None and k != prev_key):
            entries.append((cache[prev_key], run / fps))
            run = 0
        if n == n_frames:
            break
        if k not in cache:
            img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            for s, it in key:
                it.draw(img, s)
            p = os.path.join(a.out_dir, f"g{len(cache):05d}.png")
            img.save(p, compress_level=1)
            cache[k] = p
        prev_key, run = k, run + 1
    with open(os.path.join(a.out_dir, "graphics.txt"), "w") as f:
        f.write("ffconcat version 1.0\n")
        for p, d in entries:
            if d > 0:
                f.write(f"file '{p}'\nduration {d:.6f}\n")
        f.write(f"file '{blank}'\n")
    print(f"{len(cache) - 1} graphics frames rendered, {len(entries)} segments")


if __name__ == "__main__":
    main()
