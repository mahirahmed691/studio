"""Draws docs/images/pipeline.svg (the README's "How it works" diagram).  python3 docs/make/pipeline.py"""
import os

COLS = [
    ("IN", "#8a8a96", ["Phone clips", "Product photos", "Brand kit", "A script, or none"]),
    ("UNDERSTAND", "#c9a24a", ["Scan & score every clip", "Gemini watches the footage", "SAM 3 cuts out the product",
                               "Scenes: relit, shadow, reflection"]),
    ("EDIT", "#e0b85a", ["Voiceover (Kokoro)", "Shots matched to each line", "Cuts on pauses & beats", "Edit tournament + taste"]),
    ("FINISH", "#d98a4a", ["Film grade & effects", "Captions placed off the product", "Music lifts at the peak",
                           "CTA · mastered to −14 LUFS"]),
    ("OUT", "#b07aa0", ["9:16 · 4:5 · 1:1 · 16:9", "Review page", "Your phone", "Posted"]),
]
W, H, CW, GAP, X0, Y0, BOX = 980, 420, 168, 26, 18, 70, 232


def wrap(text, n=19):
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > n:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur]


def svg():
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Inter,Helvetica,Arial,sans-serif">',
         '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0e0e12"/>'
         '<stop offset="1" stop-color="#17141a"/></linearGradient>',
         '<marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
         '<path d="M0 0L10 5L0 10z" fill="#c9a24a"/></marker>',
         '<marker id="ar2" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
         '<path d="M0 0L10 5L0 10z" fill="#b07aa0"/></marker></defs>',
         f'<rect width="{W}" height="{H}" rx="18" fill="url(#bg)"/>',
         f'<text x="{W / 2}" y="40" text-anchor="middle" fill="#f2eee6" font-size="20" font-weight="700">How a video gets made</text>']
    for i, (name, c, items) in enumerate(COLS):
        x = X0 + i * (CW + GAP)
        o += [f'<rect x="{x}" y="{Y0}" width="{CW}" height="{BOX}" rx="14" fill="#1b1b21" stroke="{c}" stroke-opacity=".55"/>',
              f'<rect x="{x}" y="{Y0}" width="{CW}" height="34" rx="14" fill="{c}" fill-opacity=".16"/>',
              f'<text x="{x + CW / 2}" y="{Y0 + 22}" text-anchor="middle" fill="{c}" font-size="12.5" font-weight="800" '
              f'letter-spacing="1.6">{name}</text>']
        for k, item in enumerate(items):
            yy = Y0 + 62 + k * 46
            o.append(f'<circle cx="{x + 15}" cy="{yy - 4}" r="3" fill="{c}"/>')
            for j, ln in enumerate(wrap(item)):
                o.append(f'<text x="{x + 25}" y="{yy + j * 16}" fill="#dcd8d0" font-size="13">{ln.replace("&", "&amp;")}</text>')
        if i < len(COLS) - 1:
            o.append(f'<line x1="{x + CW + 3}" y1="{Y0 + 116}" x2="{x + CW + GAP - 3}" y2="{Y0 + 116}" stroke="#c9a24a" '
                     'stroke-width="2" marker-end="url(#ar)"/>')
    xo, xe, yb = X0 + 4 * (CW + GAP) + CW / 2, X0 + 2 * (CW + GAP) + CW / 2, Y0 + BOX
    o += [f'<path d="M{xo} {yb + 4} C{xo} {yb + 58} {xe} {yb + 58} {xe} {yb + 8}" fill="none" stroke="#b07aa0" '
          'stroke-width="2" stroke-dasharray="5 5" marker-end="url(#ar2)"/>',
          f'<text x="{(xo + xe) / 2}" y="{yb + 84}" text-anchor="middle" fill="#cfa6c3" font-size="13" font-weight="600">'
          'learns from what you keep, delete and post · per brand</text>', '</svg>']
    return "\n".join(o)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(__file__), "..", "images", "pipeline.svg")
    open(out, "w").write(svg() + "\n")
    print(os.path.normpath(out))
