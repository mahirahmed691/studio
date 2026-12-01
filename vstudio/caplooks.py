"""Caption looks: whole caption designs, each made for a kind of content and feel, picked per video.

CAPTION_LOOK in a brand file (or the New video / caption editor choice):
    auto        picked for each video: Gemini reads the script, footage and vibe (rules when Gemini is off)
    brand       the brand file's own CAPTION_* settings, exactly as before (what brands that set CAPTION_MODE get)
    <a look>    one of LOOKS below

A look sets the caption mode, style, case, position, size and spacing, and the font family unless the brand has its
own caption font (then the brand's font and colours stay). Every look can also emphasise the 1-2 words per line that
matter, in the highlight colour.
"""
import json
import os
import re

MAC = "/System/Library/Fonts/Supplemental"
FONTS = {                                                   # first one that exists wins; captions.py falls back too
    "sans": [f"{MAC}/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "heavy": [f"{MAC}/Arial Black.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "serif": [f"{MAC}/Georgia Bold.ttf", f"{MAC}/Georgia.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"],
    "impact": [f"{MAC}/Impact.ttf", f"{MAC}/Arial Black.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "light": ["/System/Library/Fonts/HelveticaNeue.ttc", f"{MAC}/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}

LOOKS = {
    "editorial": {"label": "Editorial", "feel": "soft serif, sentence case, low and quiet",
                  "for": "food, honey, luxury, beauty, craft, calm brand stories",
                  "font": "serif", "MODE": "clean", "STYLE": "shadow", "CASE": "as-is", "POSITION": "low", "SCALE": 1.0,
                  "TRACKING": 0.0, "emphasis": 1},
    "pop":       {"label": "Pop", "feel": "big bold words, the key word in colour, pops in",
                  "for": "product drops, offers, fitness, fashion, energetic ads",
                  "font": "heavy", "MODE": "bold", "STYLE": "outline", "CASE": "upper", "POSITION": "midlow", "SCALE": 1.0,
                  "TRACKING": 0.0, "emphasis": 1},
    "karaoke":   {"label": "Karaoke", "feel": "the whole line, each word lights up as it's said",
                  "for": "voiceovers, talking to camera, explainers, founder stories",
                  "font": "heavy", "MODE": "karaoke", "STYLE": "outline", "CASE": "as-is", "POSITION": "low", "SCALE": 1.0,
                  "TRACKING": 0.0, "emphasis": 0},
    "boxed":     {"label": "Boxed", "feel": "clean text on a solid box, easy to read anywhere",
                  "for": "tips, how-tos, facts, prices, busy or bright footage",
                  "font": "sans", "MODE": "clean", "STYLE": "box", "CASE": "as-is", "POSITION": "midlow", "SCALE": 0.95,
                  "TRACKING": 0.0, "emphasis": 1},
    "cinematic": {"label": "Cinematic", "feel": "small, thin, wide-spaced capitals, like film subtitles",
                  "for": "moody, premium, travel, fashion films, cinematic edits",
                  "font": "light", "MODE": "min", "STYLE": "shadow", "CASE": "upper", "POSITION": "low", "SCALE": 0.78,
                  "TRACKING": 0.16, "emphasis": 0},
    "story":     {"label": "Story", "feel": "words appear one by one as they're said, personal",
                  "for": "vlogs, personal edits, day-in-the-life, nostalgic or chill moments",
                  "font": "sans", "MODE": "reveal", "STYLE": "shadow", "CASE": "as-is", "POSITION": "midlow", "SCALE": 1.0,
                  "TRACKING": 0.0, "emphasis": 1},
    "impact":    {"label": "Impact", "feel": "one or two huge words at a time, centre screen",
                  "for": "hype edits, sport, gym, fast montages, big claims",
                  "font": "impact", "MODE": "max", "STYLE": "outline", "CASE": "upper", "POSITION": "mid", "SCALE": 1.0,
                  "TRACKING": 0.02, "emphasis": 1},
    "behind":    {"label": "Behind", "feel": "huge words tucked behind the person or product, magazine-cover style",
                  "for": "fashion, product hero shots, one clear subject on camera, bold edits",
                  "font": "heavy", "MODE": "max", "STYLE": "shadow", "CASE": "upper", "POSITION": "high", "SCALE": 1.3,
                  "TRACKING": 0.0, "emphasis": 1, "behind": 1, "needs": "subject"},
}

STOP = set("a an the and or but so of to in on at for with from by is are was were be been it its this that these those "
           "i i'm i've we we're our us you you're your my me they them their he she his her as if then than just very "
           "really all some more most no not do does did have has had get got can will would could should there here "
           "what when where who how why which into out up down over off about like".split())


def font_for(family):
    for p in FONTS.get(family, []):
        if os.path.exists(p):
            return p
    return ""


def has_own_font(brand):
    from .config import DEFAULTS
    return brand.CAPTION_FONT not in ("", DEFAULTS["CAPTION_FONT"]) or brand.CAPTION_FONT_HEAVY not in ("", DEFAULTS["CAPTION_FONT_HEAVY"])


def apply(brand, look, position=None, scale=None):
    """Set the brand's caption values for this video from a look (brand's own font kept). Returns what changed."""
    L = LOOKS.get(look)
    if not L:
        return {}
    ch = {"CAPTION_MODE": L["MODE"], "CAPTION_STYLE": L["STYLE"], "CAPTION_CASE": L["CASE"],
          "CAPTION_POSITION": position or L["POSITION"], "CAPTION_SCALE": round(float(scale) if scale else L["SCALE"], 3),
          "CAPTION_TRACKING": L["TRACKING"], "CAPTION_BEHIND": int(L.get("behind", 0))}
    if not has_own_font(brand):
        f = font_for(L["font"])
        if f:
            ch["CAPTION_FONT"] = ch["CAPTION_FONT_HEAVY"] = f
    brand.values.update(ch)
    brand.caption_pos_auto = not position                 # the look's position is a starting point; finish may move it
    return ch


# ── picking a look and the words to emphasise
def content_kind(brand):
    s = f"{brand.SUBJECT} {brand.values.get('GRADE', '')} {brand.values.get('MUSIC_MOOD', '')}".lower()
    if brand.VOICE_STYLE == "edit":
        g = brand.values.get("GRADE", "")
        if g == "punch" or float(brand.values.get("BEAT_FX") or 0) >= 0.6:
            return "hype edit"
        if brand.values.get("LOOK") == "film" or brand.values.get("MUSIC_MOOD") == "dark":
            return "cinematic edit"
        if g == "film":
            return "nostalgic edit"
        return "chill personal edit"
    for words, kind in ((("honey", "food", "cake", "dessert", "coffee", "bake", "kitchen", "restaurant", "chocolate"), "food brand"),
                        (("fashion", "wear", "clothing", "cap", "hoodie", "abaya", "menswear", "style"), "fashion brand"),
                        (("beauty", "skin", "hair", "cosmetic", "nail", "lash"), "beauty brand"),
                        (("gym", "fitness", "coach", "training", "sport"), "fitness brand"),
                        (("tip", "how to", "guide", "learn", "course"), "tips / explainer")):
        if any(w in s for w in words):
            return kind
    return "brand video"


RULES = {"food brand": "editorial", "beauty brand": "editorial", "fashion brand": "behind", "fitness brand": "pop",
         "tips / explainer": "boxed", "hype edit": "impact", "cinematic edit": "cinematic", "nostalgic edit": "story",
         "chill personal edit": "story", "brand video": "pop"}


def available(root=None, brand=None):
    """Looks this machine can render as designed: "behind" needs the subject model (vstudio/subject.py)."""
    from . import subject
    ok = root is not None and subject.ready(root, brand)
    return {k: v for k, v in LOOKS.items() if v.get("needs") != "subject" or ok}


def rule_look(brand, voiced, root=None):
    kind = content_kind(brand)
    look = RULES.get(kind, "pop")
    if look not in available(root, brand):
        look = "cinematic" if kind == "fashion brand" else "pop"
    if voiced and look in ("pop", "impact") and brand.VOICE_STYLE in ("natural", "story"):
        look = "karaoke"                                     # a person talking: let the words follow the voice
    return look, kind


def rule_emphasis(lines, per_line=1):
    """Per line, the word that carries it: a number, a name-like word, or the longest content word."""
    out = []
    for ln in lines:
        ws = [re.sub(r"[^\w'£$%-]", "", w) for w in ln.split()]
        cands = [w for w in ws if w and w.lower() not in STOP and len(w) >= 4]
        nums = [w for w in ws if re.search(r"\d", w)]
        pick = (nums or sorted(cands, key=lambda w: (-len(w))))[:per_line]
        out.append(pick)
    return out


PICK = ("You design captions for short vertical videos. Choose the ONE caption look that best fits this video's "
        "content and feel, from this list:\n{looks}\n\nThen for each script line pick the 0-2 words that carry it "
        "(numbers, the product, the surprising word), copied exactly from the line, or none. Return JSON: "
        '{{"look": "<name>", "why": "<short>", "emphasis": [["word"], ["word", "word"], []]}} with one list per line.')


def decide(root, brand, lines, voiced, footage="", choice="auto", log=None):
    """→ {"look", "kind", "why", "emphasis": [[words per line]], "by"}. choice: auto / a look name."""
    look, kind = rule_look(brand, voiced, root)
    looks = available(root, brand)
    res = {"look": choice if choice in LOOKS else look, "kind": kind, "why": kind, "by": "rules",
           "emphasis": rule_emphasis(lines)}
    from . import gemini
    if not gemini.enabled(root) or not lines:
        return res
    cat = "\n".join(f"- {k}: {v['feel']} (best for {v['for']})" for k, v in looks.items())
    user = (f"Kind of video: {kind}. Subject: {brand.SUBJECT}. "
            + ("It has a voiceover reading these lines." if voiced else "No voiceover: the captions are the only words.")
            + (f"\nFootage: {footage}" if footage else "") + "\nScript lines:\n"
            + "\n".join(f"{i + 1}. {l}" for i, l in enumerate(lines))
            + (f"\nThe look is already chosen: {choice}. Only pick the emphasis words." if choice in LOOKS else ""))
    try:
        txt = gemini.ask(gemini.settings(root), PICK.format(looks=cat), [{"text": user}], 0.3, json_out=True, timeout=120)
        d = json.loads(re.search(r"\{.*\}", txt, re.S).group(0))
    except (gemini.GeminiError, AttributeError, ValueError) as e:
        if log:
            log.write(f"caption look pick failed: {e}")
        return res
    if choice not in LOOKS and d.get("look") in looks:
        res.update(look=d["look"], why=str(d.get("why") or "")[:160], by="gemini")
    em = d.get("emphasis")
    if isinstance(em, list) and len(em) == len(lines):
        res["emphasis"] = [[w for w in (x if isinstance(x, list) else [x]) if isinstance(w, str) and w.strip() and w in ln][:2]
                           for x, ln in zip(em, lines)]
        res["by"] = "gemini"
    return res


def emphasis_indices(words, lines, emphasis):
    """Word timing indices to emphasise: each chosen word, matched inside its own line's time span."""
    out = []
    for ln, picks in zip(lines, emphasis):
        if not picks:
            continue
        want = {re.sub(r"[^\w'£$%-]", "", p).lower() for p in picks}
        for i, w in enumerate(words):
            if ln["start"] - 0.05 <= w["start"] <= ln["end"] + 0.05 and re.sub(r"[^\w'£$%-]", "", w["text"]).lower() in want:
                out.append(i)
    return sorted(set(out))
