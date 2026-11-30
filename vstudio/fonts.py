"""Find fonts by name ("Playfair Display Bold") or path, including variable fonts.

A resolved font is "path" or "path#Instance" (e.g. PlayfairDisplay[wght].ttf#Bold); tools/captions.py and
tools/cards.py understand the "#Instance" suffix.
"""
import os
import re
import sys

FONT_DIRS = [os.path.expanduser("~/Library/Fonts"), "/Library/Fonts", "/System/Library/Fonts",
             "/System/Library/Fonts/Supplemental", "/usr/share/fonts", os.path.expanduser("~/.local/share/fonts"),
             os.path.expanduser("~/.fonts")]
EXT = (".ttf", ".otf", ".ttc")
WEIGHTS = ["Thin", "ExtraLight", "Light", "Regular", "Medium", "SemiBold", "Bold", "ExtraBold", "Black"]

# Free Google Fonts (OFL) worth having for brand video work, as Homebrew casks
RECOMMENDED = {
    "font-playfair-display": "Playfair Display — high-contrast luxury serif (great for food, beauty and luxury brands)",
    "font-cormorant-garamond": "Cormorant Garamond — refined, delicate serif",
    "font-dm-serif-display": "DM Serif Display — bold, warm display serif",
    "font-montserrat": "Montserrat — clean geometric sans (great for fashion and streetwear)",
    "font-inter": "Inter — neutral, very legible sans",
    "font-bebas-neue": "Bebas Neue — tall condensed caps for loud captions",
}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _all_fonts(extra_dirs=()):
    seen = []
    for d in list(extra_dirs) + FONT_DIRS:
        if not os.path.isdir(d):
            continue
        for dp, _, fn in os.walk(d):
            for f in fn:
                if f.lower().endswith(EXT):
                    seen.append(os.path.join(dp, f))
    return seen


def resolve(spec, extra_dirs=()):
    """'' → ''. A path (optionally with #Instance) that exists → as is. Otherwise a name like
    'Playfair Display Bold' → best matching installed file (+ #Bold for variable fonts). None if not found."""
    if not spec:
        return ""
    path = spec.split("#", 1)[0]
    if os.path.sep in path and os.path.exists(path):
        return spec
    words = spec.replace("-", " ").split()
    weight = next((w for w in WEIGHTS if words and _norm(words[-1]) == _norm(w)), None)
    family = _norm(" ".join(words[:-1] if weight else words))
    italic = "italic" in family
    family = family.replace("italic", "")
    best, best_score = None, -1
    for f in _all_fonts(extra_dirs):
        n = _norm(os.path.splitext(os.path.basename(f))[0])
        if not n.startswith(family) and family not in n:
            continue
        is_var = "wght" in n
        is_italic = "italic" in n
        rest = n.replace(family, "", 1)
        score = 10 + (5 if n.startswith(family) else 0) - (8 if is_italic != italic else 0) - 0.1 * len(rest)
        if any(x in rest for x in ("condensed", "narrow", "compressed")) and not any(
                x in family for x in ("condensed", "narrow", "compressed")):
            score -= 4
        if weight:
            if _norm(weight) in n.replace(family, ""):
                score += 6
            elif is_var:
                score += 4
            elif _norm(n.replace(family, "")) in ("", "regular"):
                score += 1
        else:
            score += 3 if ("regular" in n or n == family) else (2 if is_var else 0)
        if score > best_score:
            best, best_score = f, score
    if not best:
        return None
    if "wght" in _norm(os.path.basename(best)) and weight:
        return f"{best}#{weight}"
    return best


def install_hint():
    casks = " ".join(RECOMMENDED)
    lines = [f"  brew install --cask {casks}", ""]
    lines += [f"  {k:<26} {v}" for k, v in RECOMMENDED.items()]
    return "\n".join(lines)


if __name__ == "__main__":
    print(resolve(" ".join(sys.argv[1:])))
