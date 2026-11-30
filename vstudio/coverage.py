"""What the footage can show, and which script lines ask for something it can't.

Deterministic on purpose: fast, explainable, no model needed. Concepts are matched against the vision
descriptions (and file names) of the clips you actually have.
"""
import re

CONCEPTS = {
    "toast": ("toast", "bread", "crumpet", "pancake", "waffle"),
    "tea": ("tea", "cup", "mug", "coffee"),
    "spoon": ("spoon",),
    "dipper": ("dipper", "stick"),
    "honeycomb": ("comb", "honeycomb", "wax"),
    "bees": ("bee", "bees", "hive", "beekeeper", "apiary"),
    "nature": ("field", "flower", "flowers", "meadow", "garden", "thyme", "tree", "mountain", "hills", "desert", "sahara"),
    "label": ("label", "logo", "brand name", "packaging"),
    "lid": ("lid", "cap", "seal", "open"),
    "hands": ("hand", "hands", "fingers"),
    "jar": ("jar", "bottle", "jars"),
    "pour": ("pour", "pours", "pouring", "poured", "drip", "drips", "dripping", "drizzle", "drizzling", "flow", "ribbon"),
    "table": ("table", "board", "wood", "wooden", "kitchen", "counter"),
    "people": ("family", "grandmother", "mother", "father", "kids", "children", "people", "face", "smile"),
    "gift": ("gift", "box", "bow", "wrapped", "present"),
    "knife": ("knife", "cut", "slice"),
}
# words in scripts that point at a concept (the script side is looser than the footage side)
SCRIPT_HINTS = {
    "toast": ("toast", "bread", "breakfast", "pancake", "crumpet"),
    "tea": ("tea", "cup", "mug", "coffee"),
    "spoon": ("spoon", "spoonful"),
    "honeycomb": ("comb", "honeycomb"),
    "bees": ("bee", "bees", "hive", "beekeeper", "beekeepers"),
    "nature": ("field", "fields", "flower", "flowers", "meadow", "mountain", "mountains", "desert", "sahara", "wild thyme"),
    "people": ("family", "grandmother", "grandma", "mother", "kids", "children"),
    "gift": ("gift", "gifting", "present"),
    "knife": ("knife",),
}


def _has(text, words):
    return any(re.search(rf"\b{re.escape(w)}", text) for w in words)


def footage_concepts(clips):
    text = " ".join(f"{c.description} {c.name}".lower() for c in clips)
    return {k for k, words in CONCEPTS.items() if _has(text, words)}


def check(lines, clips):
    """[(line_index, concept, line_text)] for lines that name something no clip shows."""
    if not any(c.description for c in clips):
        return []                                  # no descriptions → nothing to judge against
    have = footage_concepts(clips)
    gaps = []
    for i, l in enumerate(lines):
        t = (l["text"] if isinstance(l, dict) else l).lower()
        for concept, words in SCRIPT_HINTS.items():
            if concept not in have and _has(t, words):
                gaps.append((i, concept, l["text"] if isinstance(l, dict) else l))
    return gaps


def footage_brief(clips, limit=14):
    """A short list of what's been filmed, for the script writer."""
    seen, out = set(), []
    for c in sorted(clips, key=lambda c: -c.quality):
        d = re.sub(r"\s+", " ", c.description.strip().rstrip("."))
        key = re.sub(r"[^a-z ]", "", d.lower())[:60]
        if d and key not in seen:
            seen.add(key); out.append(d)
        if len(out) >= limit:
            break
    have = sorted(footage_concepts(clips))
    missing = sorted(k for k in SCRIPT_HINTS if k not in have)
    return out, have, missing
