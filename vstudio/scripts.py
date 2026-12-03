"""Hook scripts in the brand's voice (one angle per variation) and post captions."""
import os
import re

from .llm import LLMUnavailable, clean_script
from .util import StudioError

CLICHES = ("savor", "savour", "indulge", "nectar", "liquid gold", "liquid sunshine", "golden magic", "magic",
           "ancient", "elevate", "unleash", "look no further", "game changer", "experience the", "taste the difference",
           "secret", "journey", "symphony", "divine", "heavenly")

RULES = ("Output ONLY the words to be spoken, one line per shot (each line becomes a shot). "
         "No titles, labels, stage directions, emojis or hashtags. Minimum 45 words. "
         "Never open with 'Sip', 'Introducing' or 'Look no further'. Never end with 'Try it now'.")

# How the voiceover should sound. "natural" is the default: ad-copy shorthand ("Rich, floral, smooth.") reads
# as AI-written and makes TTS sound robotic; people talking in full sentences doesn't.
STYLES = {
    "natural": ("Write it the way a real person talks to camera, like the founder telling a friend about it, not "
                "like ad copy. Full sentences that run on naturally with connecting words (and, so, because, but, "
                "which), contractions (it's, don't, we've), and 'I' or 'we' talking to 'you'. Vary the rhythm: most "
                "sentences 7-16 words, the odd very short one for emphasis. A line can hold one or two sentences. "
                "No lists of adjectives, no slogan fragments, no lines starting 'This is'."),
    "story":   ("Tell it as a tiny true story in the first person: a specific moment or problem, what happened, "
                "and why it matters to the viewer. Spoken, warm and plain, with full sentences, contractions and "
                "connecting words, never ad-copy fragments or lists of adjectives. A line can hold one or two sentences."),
    "punchy":  "One short punchy sentence per line.",
    "edit":    ("These are on-screen captions for a personal video edit (a vlog or montage of someone's own day, trip, "
                "night out or moment), not an advert. Write them the way people caption their own TikToks and Reels: "
                "first person, casual, a point of view or a feeling, a little story that pays off by the last line. "
                "The FIRST line is the hook that makes a stranger stop scrolling: 3-7 words, intrigue or a moment "
                "(e.g. 'pov: the day finally went right', 'nobody told me it'd look like this'), never a description "
                "of the picture. Never narrate what's on screen ('the bottle glimmers under the spotlight' is wrong); "
                "use what was filmed as the real detail behind a feeling. Short lines, 3-9 words each. Lowercase is "
                "fine. No selling, no products, no brand names, no calls to action, no questions to the viewer, "
                "no hashtags, no emojis."),
}
PRONOUNS = re.compile(r"\b(i|i'm|i've|we|we're|we've|our|us|my|you|you're|you'll|your|yours)\b", re.I)


def note_form(script):
    """Reasons a voiceover reads like notes instead of speech, measured (no model). Empty list = sounds spoken."""
    lines = [re.sub(r"\[\[.*?\]\]", "", ln).strip() for ln in script.splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return []
    out = []
    body = lines[:-1] if len(lines) > 2 else lines                   # a short call to action at the end is fine
    short = [ln for ln in body if len(ln.split()) <= 3]
    if len(short) >= 2:
        out.append(f"{len(short)} fragment lines")
    lists = [ln for ln in lines if re.match(r"^\s*[\w'-]+(?:\s[\w'-]+)?,\s*[\w'-]+(?:\s[\w'-]+)?[,.]", ln)]
    if lists:
        out.append(f"adjective list (“{lists[0][:40]}”)")
    if any(re.match(r"^\s*this is\b", ln, re.I) for ln in lines):
        out.append("a “This is…” line")
    text = " ".join(lines)
    if not PRONOUNS.search(text):
        out.append("nobody talking (no I/we/you)")
    sentences = [x for x in re.split(r"[.!?]+", text) if x.strip()]
    avg = sum(len(x.split()) for x in sentences) / max(1, len(sentences))
    if avg < 6:
        out.append(f"sentences average {avg:.1f} words")
    return out


REWRITE = ("Rewrite this voiceover so it sounds like one real person talking to camera, the founder telling a friend, "
           "not ad copy or notes. Keep every fact, the hook idea, the call to action, the order, about {words} words "
           "and {lines} lines (one line per shot). Turn fragments and adjective lists into full sentences with "
           "connecting words (and, so, because, but), use contractions and 'I'/'we' talking to 'you'. Keep any "
           "[[label]] exactly as written. Output only the lines.")


def naturalise(llm, brand, script):
    """One rewrite pass when the script reads like notes. Keeps the original unless the rewrite is measurably better."""
    if brand.VOICE_STYLE in ("punchy", "edit"):
        return script
    before = note_form(script)
    if not before:
        return script
    lines = [ln for ln in script.splitlines() if ln.strip()]
    budget, _ = words_budget(brand)
    words = budget or len(script.split())                         # notes usually run short; aim for the time budget
    try:
        new = clean_script(llm.chat(REWRITE.format(words=words, lines=len(lines)) + _voice_rules(brand),
                                    script, temperature=0.5))
    except LLMUnavailable:
        return script
    n = len(new.split())
    if not new or not 0.75 * words <= n <= 1.3 * words or len(note_form(new)) >= len(before):
        return script
    if cliche_hits(new, brand) and not cliche_hits(script, brand):
        return script
    return new


def load_scripts(src, count):
    if os.path.isdir(src):
        files = sorted(os.path.join(src, f) for f in os.listdir(src) if f.endswith(".txt"))
        if not files:
            raise StudioError(f"no .txt scripts in {src}")
        return [open(files[i % len(files)], encoding="utf-8").read().strip() for i in range(count)]
    return [open(src, encoding="utf-8").read().strip()] * count


LABEL_RULE = (" You may end ONE line with an on-screen label in double square brackets, max 3 words, "
              "e.g. 'Never heated, never filtered. [[100% RAW]]'. The label is shown, not spoken.")


def caption_beats(brand):
    """How many captions a captions-only edit gets: a few that land, not one per shot."""
    t = brand.TARGET_SECONDS or 20
    return 2 if t <= 12 else 3 if t <= 24 else 4


def captions_only_edit(brand):
    return brand.VOICE_STYLE == "edit" and brand.VOICE_ENGINE == "none"


def words_budget(brand):
    """Word count that fits TARGET_SECONDS (total length incl. intro/outro) at the brand's voice pace."""
    if captions_only_edit(brand):                     # a captions-only edit: a few short captions, not a read
        n = caption_beats(brand)
        return n * 6, n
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
            style = STYLES.get(brand.VOICE_STYLE, STYLES["natural"])
            if brand.VOICE_STYLE == "edit":                  # a personal edit: captions about the footage, not an ad
                if captions_only_edit(brand):
                    budget = (f" Exactly {n_lines} lines: the hook, then {n_lines - 1} more that build to a small payoff."
                              " They're spread across the whole video, so each one has to land on its own.")
                rules = (RULES.replace(" Minimum 45 words.", "")
                         .replace("Output ONLY the words to be spoken, one line per shot (each line becomes a shot). ",
                                  "Output ONLY the caption text, one caption per line. ")
                         + budget + f" Use {brand.SPELLING} English spelling. Never use these words: {', '.join(CLICHES)}."
                         + " Stay true to the footage: don't invent places, names, people or events that weren't filmed.")
                who = "You write captions for people's own short videos."
            else:
                rules += _voice_rules(brand)
                who = "You write short-form video voiceovers."
            s = clean_script(llm.chat(f"{who} {rules} {style} {brand.SCRIPT_PROMPT}",
                                      f"Subject: {subject}. Creative angle for this version: {angle}.{footage}",
                                      temperature=0.8 + 0.1 * (i // len(angles) % 3)))   # later rounds: bolder
            if s:
                s = naturalise(llm, brand, s)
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
