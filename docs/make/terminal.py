"""Draws README terminal cards in the dashboard's terminal skin: black, off-white mono, a yellow prompt and a blinking
block cursor. Simple shell highlighting: comments, prompt, command, sub-command, flags, values, strings.
python3 docs/make/terminal.py   →  docs/images/term-*.svg"""
import html
import os
import re

BG, BAR, LINE = "#0a0a0a", "#101010", "#232323"
INK, MUTE, FAINT, YELLOW = "#ecece6", "#8c8c86", "#5a5a55", "#ffd60a"
FONT = '"JetBrains Mono","SF Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace'
CH, LH, PADX, TOP = 8.4, 22, 22, 58          # approx. char width at 14px, line height, padding, first baseline

CARDS = {
    "dev": ("~/studio · dev", [
        "# what CI runs: lint (real-bug rules), shell syntax, the full suite",
        "$ make check",
        "# unit tests only, about a minute",
        "$ make test-fast",
        "# let ruff fix what it safely can",
        "$ make fix",
        "",
        "# release: add '## x.y.z' to CHANGELOG.md first",
        "$ make release V=1.28.0",
        "> bump · lint · test · tag · push   (CI publishes the zip + notes)",
        "",
        "# what a render decided, and how long each stage took",
        "$ jq '.stage_seconds' output/<brand>/<run>/manifest.json",
        "$ ",
    ]),
}


def tokens(line):
    """[(text, colour, bold)] for one line."""
    if not line.strip():
        return []
    if line.startswith("#"):
        return [(line, FAINT, False)]
    if line.startswith(">"):
        return [("→ ", YELLOW, True), (line[1:].strip(), MUTE, False)]
    out = []
    if line.startswith("$"):
        out.append(("$ ", YELLOW, True))
        line = line[1:].lstrip()
    parts = re.findall(r"'[^']*'|\"[^\"]*\"|\s+|[^\s]+", line)
    first = True
    for p in parts:
        if p.isspace():
            out.append((p, INK, False))
        elif p[0] in "'\"":
            out.append((p, YELLOW, False))
        elif first:
            out.append((p, INK, True)); first = False
        elif p.startswith("-"):
            out.append((p, MUTE, False))
        elif "=" in p:
            k, v = p.split("=", 1)
            out += [(k, INK, False), ("=", FAINT, False), (v, YELLOW, False)]
        elif p.startswith("<") or "/" in p or p.endswith(".json"):
            out.append((p, MUTE, False))
        else:
            out.append((p, INK, False))
    return out


def svg(title, lines, width=820):
    h = TOP + LH * (len(lines) - 1) + 30
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {h}" width="{width}" height="{h}" font-family=\'{FONT}\' '
         'font-size="14">',
         f'<rect x=".5" y=".5" width="{width - 1}" height="{h - 1}" rx="6" fill="{BG}" stroke="{LINE}"/>',
         f'<path d="M.5 30V6.5a6 6 0 0 1 6-6h{width - 13}a6 6 0 0 1 6 6V30z" fill="{BAR}"/>',
         f'<line x1="0" y1="30.5" x2="{width}" y2="30.5" stroke="{LINE}"/>',
         f'<rect x="0" y="30" width="2" height="{h - 36}" fill="{YELLOW}"/>']
    for i, c in enumerate(("#3a3a3a", "#2c2c2c", "#202020")):
        o.append(f'<circle cx="{18 + i * 16}" cy="15.5" r="5" fill="{c}"/>')
    o.append(f'<text x="{width / 2}" y="20" text-anchor="middle" fill="{MUTE}" font-size="12">'
             f'<tspan fill="{YELLOW}">&gt;_</tspan> {html.escape(title)}</text>')
    last = len(lines) - 1
    for i, line in enumerate(lines):
        y = TOP + i * LH
        toks = tokens(line)
        if toks:
            bold = ' font-weight="700"'
            spans = "".join(f'<tspan fill="{c}"{bold if b else ""}>{html.escape(t)}</tspan>' for t, c, b in toks)
            o.append(f'<text x="{PADX}" y="{y}" xml:space="preserve">{spans}</text>')
        if i == last:                                       # the blinking block cursor, as on the dashboard
            x = PADX + CH * len(line.rstrip() + " ")
            o.append(f'<rect x="{x:.1f}" y="{y - 13}" width="8.5" height="17" fill="{YELLOW}">'
                     '<animate attributeName="opacity" values="1;1;0;0" keyTimes="0;.5;.5;1" dur="1.1s" '
                     'repeatCount="indefinite"/></rect>')
    o.append("</svg>")
    return "\n".join(o) + "\n"


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    for name, (title, lines) in CARDS.items():
        out = os.path.normpath(os.path.join(here, "..", "images", f"term-{name}.svg"))
        open(out, "w").write(svg(title, lines))
        print(out)
