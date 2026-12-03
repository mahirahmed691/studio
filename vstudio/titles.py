"""Hook title + [[LABEL]] markup.

Script lines may end with an on-screen label: "Raw and never heated. [[100% RAW]]". The label is shown
(not spoken) when that line is voiced. The hook title is a 2–4 word card over the opening shot.
"""
import hashlib
import json
import os
import re

from .llm import LLMUnavailable

MARK = re.compile(r"\[\[([^\]]{1,40})\]\]")


def split_markup(script):
    """→ (spoken script without markup, {line_index: label})"""
    spoken, labels = [], {}
    for line in [l for l in script.splitlines() if l.strip()]:
        found = MARK.findall(line)
        clean = " ".join(MARK.sub("", line).split())
        if not clean:
            if found and spoken and (len(spoken) - 1) not in labels:   # a label on its own line → the line before
                labels[len(spoken) - 1] = found[0].strip()
            continue
        if found:
            labels[len(spoken)] = found[0].strip()
        spoken.append(clean)
    return "\n".join(spoken), labels


def hook_title(llm, brand, script, cache_dir):
    if brand.TITLE_MODE == "off":
        return ""
    if brand.TITLE_MODE == "fixed":
        return brand.HOOK_TITLE.strip()
    if brand.VOICE_STYLE == "edit":               # a personal edit has no product: an auto "product" title card would
        return ""                                 # just echo the brief (it once burned in "MY OWN FOOTAGE: A PERSONAL")
    key = hashlib.sha1((script + brand.SUBJECT).encode(), usedforsecurity=False).hexdigest()[:16]
    cp = os.path.join(cache_dir, f"title-{key}.json")
    if os.path.exists(cp):
        return json.load(open(cp))["title"]
    if llm is None or not llm.up():
        return brand.HOOK_TITLE.strip()
    try:
        t = llm.chat("You write the 2-4 word title card that opens a premium product video. Punchy, concrete, "
                     "no emojis, no hashtags, no quotes. Style like: REAL. RAW. LIBYAN. — Output only the title.",
                     f"Product: {brand.SUBJECT}. Voiceover: {script}", temperature=0.7)
    except LLMUnavailable:
        return brand.HOOK_TITLE.strip()
    t = re.sub(r"[\"“”#*]", "", t.splitlines()[0] if t else "").strip().upper()
    t = " ".join(t.split()[:5])
    if len(t) > 32:                                # cut on a word, never mid-word
        t = t[:33].rsplit(" ", 1)[0]
    os.makedirs(cache_dir, exist_ok=True)
    json.dump({"title": t}, open(cp, "w"))
    return t


def label_events(labels, lines, total):
    out = []
    for i, text in sorted(labels.items()):
        if i < len(lines):
            start = lines[i]["start"]
            end = min(total, max(lines[i]["end"] + 0.4, start + 1.6))
            out.append({"text": text, "start": round(start, 3), "dur": round(min(end - start, 2.6), 3)})
    return out
