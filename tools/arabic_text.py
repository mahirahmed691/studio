"""Arabic text for Pillow, with or without libraqm.

With raqm (Pillow built with it + fribidi installed — `brew install fribidi` on macOS) the font engine
does real shaping and bidi, so we pass the logical text and direction="rtl".

Without it, Pillow's basic engine draws characters left-to-right with no joining, which turns Arabic into
disconnected letters in the wrong order. `visual()` fixes that: it picks each letter's contextual form
(isolated / final / initial / medial, from Unicode Presentation Forms-B), forms lam-alef ligatures,
and reorders runs for a right-to-left line (numbers and Latin words keep their own order).
"""
import os

from PIL import Image, ImageFont, features

# base letter: (isolated, final, initial, medial); two forms = joins to the previous letter only
FORMS = {
    0x0621: (0xFE80,), 0x0622: (0xFE81, 0xFE82), 0x0623: (0xFE83, 0xFE84), 0x0624: (0xFE85, 0xFE86),
    0x0625: (0xFE87, 0xFE88), 0x0626: (0xFE89, 0xFE8A, 0xFE8B, 0xFE8C), 0x0627: (0xFE8D, 0xFE8E),
    0x0628: (0xFE8F, 0xFE90, 0xFE91, 0xFE92), 0x0629: (0xFE93, 0xFE94), 0x062A: (0xFE95, 0xFE96, 0xFE97, 0xFE98),
    0x062B: (0xFE99, 0xFE9A, 0xFE9B, 0xFE9C), 0x062C: (0xFE9D, 0xFE9E, 0xFE9F, 0xFEA0),
    0x062D: (0xFEA1, 0xFEA2, 0xFEA3, 0xFEA4), 0x062E: (0xFEA5, 0xFEA6, 0xFEA7, 0xFEA8), 0x062F: (0xFEA9, 0xFEAA),
    0x0630: (0xFEAB, 0xFEAC), 0x0631: (0xFEAD, 0xFEAE), 0x0632: (0xFEAF, 0xFEB0),
    0x0633: (0xFEB1, 0xFEB2, 0xFEB3, 0xFEB4), 0x0634: (0xFEB5, 0xFEB6, 0xFEB7, 0xFEB8),
    0x0635: (0xFEB9, 0xFEBA, 0xFEBB, 0xFEBC), 0x0636: (0xFEBD, 0xFEBE, 0xFEBF, 0xFEC0),
    0x0637: (0xFEC1, 0xFEC2, 0xFEC3, 0xFEC4), 0x0638: (0xFEC5, 0xFEC6, 0xFEC7, 0xFEC8),
    0x0639: (0xFEC9, 0xFECA, 0xFECB, 0xFECC), 0x063A: (0xFECD, 0xFECE, 0xFECF, 0xFED0),
    0x0641: (0xFED1, 0xFED2, 0xFED3, 0xFED4), 0x0642: (0xFED5, 0xFED6, 0xFED7, 0xFED8),
    0x0643: (0xFED9, 0xFEDA, 0xFEDB, 0xFEDC), 0x0644: (0xFEDD, 0xFEDE, 0xFEDF, 0xFEE0),
    0x0645: (0xFEE1, 0xFEE2, 0xFEE3, 0xFEE4), 0x0646: (0xFEE5, 0xFEE6, 0xFEE7, 0xFEE8),
    0x0647: (0xFEE9, 0xFEEA, 0xFEEB, 0xFEEC), 0x0648: (0xFEED, 0xFEEE), 0x0649: (0xFEEF, 0xFEF0),
    0x064A: (0xFEF1, 0xFEF2, 0xFEF3, 0xFEF4),
    0x0640: (0x0640, 0x0640, 0x0640, 0x0640),                       # tatweel joins both sides
}
LAM_ALEF = {0x0622: (0xFEF5, 0xFEF6), 0x0623: (0xFEF7, 0xFEF8), 0x0625: (0xFEF9, 0xFEFA), 0x0627: (0xFEFB, 0xFEFC)}
MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "«": "»", "»": "«", "<": ">", ">": "<"}


def is_mark(c):
    o = ord(c)
    return 0x064B <= o <= 0x065F or o == 0x0670 or 0x06D6 <= o <= 0x06ED


def is_arabic(c):
    o = ord(c)
    return 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF


def has_arabic(s):
    return any(is_arabic(c) for c in s or "")


def shape(text):
    """Logical-order text → contextual presentation forms (still logical order). Harakat are dropped."""
    chars = [c for c in text if not is_mark(c)]
    out, i, n = [], 0, len(chars)
    dual = lambda c: c is not None and len(FORMS.get(ord(c), ())) == 4
    joins = lambda c: c is not None and len(FORMS.get(ord(c), ())) >= 2
    while i < n:
        c = chars[i]
        o = ord(c)
        if o not in FORMS:
            out.append(c); i += 1; continue
        prev = chars[i - 1] if i > 0 else None
        nxt = chars[i + 1] if i + 1 < n else None
        jp = dual(prev) and joins(c)
        if o == 0x0644 and nxt is not None and ord(nxt) in LAM_ALEF:          # lam + alef → one glyph
            out.append(chr(LAM_ALEF[ord(nxt)][1 if jp else 0])); i += 2; continue
        f = FORMS[o]
        jn = len(f) == 4 and joins(nxt)
        form = (3 if jn else 1) if jp else (2 if jn else 0)
        out.append(chr(f[form] if form < len(f) else f[0])); i += 1
    return "".join(out)


def _dir(c):
    if c.isdigit():                                      # Western and Arabic-Indic digits read left-to-right
        return "L"
    if is_arabic(c):
        return "R"
    if c.isalnum():                                      # Latin words and digits (incl. Arabic-Indic) run LTR
        return "L"
    return "N"


def visual(text):
    """Shape + reorder a right-to-left line for engines that draw left-to-right."""
    s = shape(text)
    runs = []                                            # [(dir, chars)]
    for c in s:
        d = _dir(c)
        if runs and runs[-1][0] == d:
            runs[-1][1].append(c)
        else:
            runs.append((d, [c]))
    # neutrals between two LTR runs belong to them (e.g. "12.5" or "Elbadri Honey"); otherwise RTL
    resolved = []
    for k, (d, cs) in enumerate(runs):
        if d == "N":
            before = runs[k - 1][0] if k else "R"
            after = runs[k + 1][0] if k + 1 < len(runs) else "R"
            d = "L" if before == after == "L" else "R"
        if resolved and resolved[-1][0] == d:
            resolved[-1][1].extend(cs)
        else:
            resolved.append((d, list(cs)))
    out = []
    for d, cs in reversed(resolved):
        out.append("".join(MIRROR.get(c, c) for c in reversed(cs)) if d == "R" else "".join(cs))
    return "".join(out)


def raqm_ok():
    if os.environ.get("STUDIO_ARABIC_SHAPER") == "builtin":
        return False
    try:
        return bool(features.check("raqm"))
    except Exception:
        return False


CANDIDATES = (
    "/System/Library/Fonts/GeezaPro.ttc", "/System/Library/Fonts/Supplemental/GeezaPro.ttc",
    os.path.expanduser("~/Library/Fonts/Amiri-Bold.ttf"), os.path.expanduser("~/Library/Fonts/Amiri-Regular.ttf"),
    "/Library/Fonts/Amiri-Bold.ttf",
    "/System/Library/Fonts/Supplemental/DecoTypeNaskh.ttc", "/System/Library/Fonts/Supplemental/Baghdad.ttc",
    "/System/Library/Fonts/Supplemental/Damascus.ttc", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def covers(font, raqm):
    """True if the font really draws Arabic (not tofu). Built-in shaping also needs the presentation forms."""
    probe = ("ب", "ح") if raqm else ("ﺑ", "ﺣ")
    try:
        a, b = (font.getmask(p) for p in probe)
        return a.size != (0, 0) and (a.size != b.size or bytes(a) != bytes(b))
    except Exception:
        return False


def load(spec, size):
    """(font, raqm?) — the brand's Arabic font if it covers Arabic, else the first system font that does."""
    raqm = raqm_ok()
    engine = ImageFont.Layout.RAQM if raqm else ImageFont.Layout.BASIC
    for s in ((spec,) if spec else ()) + CANDIDATES:
        path, _, idx = s.partition("#")
        if not os.path.exists(path):
            continue
        try:
            f = ImageFont.truetype(path, size, index=int(idx) if idx.isdigit() else 0, layout_engine=engine)
        except Exception:
            continue
        if covers(f, raqm):
            f.spec = s
            return f, raqm
    raise RuntimeError("no font with Arabic glyphs found — set ARABIC_FONT (e.g. Amiri: brew install --cask font-amiri)")


class Text:
    """Measure/draw one Arabic line the same way regardless of engine."""

    def __init__(self, font, raqm):
        self.font, self.raqm = font, raqm
        self._d = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).Draw(Image.new("RGBA", (8, 8)))

    def prep(self, t):
        return (t, {"direction": "rtl", "language": "ar"}) if self.raqm else (visual(t), {})

    def length(self, t):
        s, kw = self.prep(t)
        return self._d.textlength(s, font=self.font, **kw)

    def draw(self, draw, xy, t, **kw):
        s, k = self.prep(t)
        draw.text(xy, s, font=self.font, **k, **kw)

    def wrap(self, t, maxw):
        """Greedy wrap on spaces (logical order), so each line can be laid out on its own."""
        lines, cur = [], []
        for w in t.split():
            if cur and self.length(" ".join(cur + [w])) > maxw:
                lines.append(" ".join(cur)); cur = []
            cur.append(w)
        if cur:
            lines.append(" ".join(cur))
        return lines
