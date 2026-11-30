"""Hook scripts in the brand's voice (one angle per variation) and post captions."""
import os

from .llm import LLMUnavailable, clean_script
from .util import StudioError

CLICHES = ("savor", "savour", "indulge", "nectar", "liquid gold", "liquid sunshine", "golden magic", "magic",
           "ancient", "elevate", "unleash", "look no further", "game changer", "experience the", "taste the difference",
           "secret", "journey", "symphony", "divine", "heavenly")

RULES = ("Output ONLY the words to be spoken, one short sentence per line (each line becomes a shot). "
         "No titles, labels, stage directions, emojis or hashtags. Minimum 45 words. "
         "Never open with 'Sip', 'Introducing' or 'Look no further'. Never end with 'Try it now'.")


def load_scripts(src, count):
    if os.path.isdir(src):
        files = sorted(os.path.join(src, f) for f in os.listdir(src) if f.endswith(".txt"))
        if not files:
            raise StudioError(f"no .txt scripts in {src}")
        return [open(files[i % len(files)], encoding="utf-8").read().strip() for i in range(count)]
    return [open(src, encoding="utf-8").read().strip()] * count


LABEL_RULE = (" You may end ONE line with an on-screen label in double square brackets, max 3 words, "
              "e.g. 'Never heated, never filtered. [[100% RAW]]'. The label is shown, not spoken.")


def words_budget(brand):
    """Word count that fits TARGET_SECONDS (total length incl. intro/outro) at the brand's voice pace."""
    if not brand.TARGET_SECONDS:
        return None, None
    main = brand.TARGET_SECONDS - (brand.INTRO_SECONDS if brand.INTRO != "off" else 0) \
        - (brand.OUTRO_SECONDS if brand.OUTRO != "off" else 0)
    main = max(8.0, main)
    wps = 2.45 * brand.VOICE_SPEED                    # Kokoro pace incl. its natural micro-pauses
    lines = max(3, round(main / 3.6))
    words = int((main - 0.8 - brand.LINE_PAUSE * (lines - 1)) * wps)
    return max(18, words), lines


def write_scripts(llm, brand, subject, count, clips=None, quiet=False, on_each=None):
    if not llm.up():
        raise StudioError(f"Ollama isn't answering at {llm.base} — open the Ollama app or run: ollama serve")
    angles = [a.strip() for a in brand.ANGLES.split("|") if a.strip()] or ["curiosity hook"]
    words, n_lines = words_budget(brand)
    budget = (f" Length: about {words} words over {n_lines} lines (it must fit {brand.TARGET_SECONDS:.0f} seconds)."
              if words else "")
    footage = ""
    if clips and any(c.description for c in clips):
        from .coverage import footage_brief
        shots, have, missing = footage_brief(clips)
        footage = ("\nThe footage that will play under the voiceover shows:\n- " + "\n- ".join(shots) +
                   "\nWrite lines these shots can illustrate." +
                   (" Do not mention " + ", ".join(missing) + " — none of that was filmed." if missing else ""))
    from .results import proven_openings
    proven = proven_openings(brand.root, brand.name)
    if proven:                                           # results loop: learn from what actually performed
        footage += ("\nOpening lines that performed best for this brand on social (learn the pattern — "
                    "concrete, surprising — never copy them):\n- " + "\n- ".join(proven))
    out = []
    for i in range(count):
        angle = angles[i % len(angles)]
        from . import ui
        if not quiet:
            ui.step(f"script v{i + 1}", f"angle: {angle}")
        try:
            rules = (RULES.replace(" Minimum 45 words.", "") if words else RULES) + budget + (LABEL_RULE if brand.LABELS else "")
            rules += _voice_rules(brand)
            s = clean_script(llm.chat(f"You write short-form video voiceovers. {rules} {brand.SCRIPT_PROMPT}",
                                      f"Subject: {subject}. Creative angle for this version: {angle}.{footage}",
                                      temperature=0.8 + 0.1 * (i // len(angles) % 3)))   # later rounds: bolder
        except LLMUnavailable as e:
            raise StudioError(str(e))
        if not s:
            raise StudioError("the LLM returned an empty script")
        out.append(s)
        if on_each:
            on_each(i, angle)
    return out


def post_caption(llm, brand, subject, script):
    try:
        return llm.chat("You write TikTok/Instagram captions. Output only the caption: 1-2 short lines, then 4-6 "
                        f"relevant hashtags on one line. {brand.CAPTION_PROMPT}",
                        f"Video subject: {subject}. Voiceover: {script}").strip()
    except LLMUnavailable:
        return ""


def _voice_rules(brand):
    banned = list(CLICHES) + [w.strip() for w in brand.BANNED_WORDS.split("|") if w.strip()]
    r = (f" Use {brand.SPELLING} English spelling. Open with a concrete, surprising first line under 10 words — a fact "
         f"or a tension, not an adjective. Never use these words or phrases: {', '.join(banned)}.")
    facts = [f.strip() for f in brand.FACTS.split("|") if f.strip()]
    if facts:
        r += (" Every claim must come from these true facts about the product — do not invent origin, process, "
              "health or quality claims beyond them: " + "; ".join(facts) + ".")
    else:
        r += " Do not invent specific origin places, processes or health claims."
    return r


def cliche_hits(script, brand):
    banned = list(CLICHES) + [w.strip().lower() for w in brand.BANNED_WORDS.split("|") if w.strip()]
    low = script.lower()
    return [w for w in banned if w in low]
