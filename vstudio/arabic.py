"""Arabic captions: translate each spoken line with the local model, cached, with a brand glossary.

CAPTION_LANG = en | en+ar | ar
ARABIC_GLOSSARY = "YourBrand=اسم علامتك|thyme honey=عسل الزعتر"   (fixed renderings the model must use)
Hand fixes: edit `arabic-vN.txt` next to the render (one line per spoken line) and re-render with
--use-plan; a translation saved there wins over the model.
"""
import json
import os
import re

from .util import hkey

SYSTEM = ("You translate short spoken lines from a premium brand video into natural Modern Standard Arabic "
          "for on-screen captions. Keep each line short, warm and elegant — subtitle style, not literal. "
          "Never add claims that are not in the English. Keep numbers as digits. Use the glossary exactly.")
ARABIC = re.compile(r"[؀-ۿ]")


def glossary(brand):
    out = {}
    for pair in (brand.ARABIC_GLOSSARY or "").split("|"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def _valid(lines, ar):
    return isinstance(ar, list) and len(ar) == len(lines) and all(isinstance(t, str) and ARABIC.search(t) for t in ar)


def translate(llm, brand, lines, cache_dir):
    """[english line] → [arabic line] (same length). Raises if the model can't produce a valid set."""
    g = glossary(brand)
    key = hkey("ar", 2, llm.model, json.dumps(lines), json.dumps(g, sort_keys=True))
    path = os.path.join(cache_dir, f"{key}.json")
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    gl = "\n".join(f"- {k} → {v}" for k, v in g.items()) or "- (none)"
    user = (f"Brand: {brand.SUBJECT}\nGlossary:\n{gl}\n\nTranslate these {len(lines)} lines, one Arabic line each, "
            f"same order:\n" + "\n".join(f"{i + 1}. {l}" for i, l in enumerate(lines)) +
            '\n\nReturn {"lines": ["...", ...]} with exactly ' + str(len(lines)) + " items.")
    last = None
    for attempt in range(2):
        out = llm.chat_json(SYSTEM, user, temperature=0.2 + 0.2 * attempt)
        ar = [re.sub(r"^\s*\d+[.)]\s*", "", str(t)).strip() for t in (out.get("lines") or [])]
        if _valid(lines, ar):
            os.makedirs(cache_dir, exist_ok=True)
            json.dump(ar, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            return ar
        last = ar
    raise ValueError(f"model returned {len(last or [])} Arabic line(s) for {len(lines)}")


def spans(lines, arabic):
    """Pair voice line spans with their Arabic text → [{start,end,text}]."""
    return [{"start": l["start"], "end": l["end"], "text": t} for l, t in zip(lines, arabic) if t]


def save_text(path, arabic):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(arabic) + "\n")


def load_text(path, n):
    """Hand-edited arabic-vN.txt, if it still has one line per spoken line."""
    if not os.path.exists(path):
        return None
    rows = [l.strip() for l in open(path, encoding="utf-8").read().splitlines() if l.strip()]
    return rows if len(rows) == n else None
