"""Real music: your own track (its best section, cut to the video) or an original score composed for the video.

MUSIC_SOURCE (brand setting, or the New video choice):
    auto    MUSIC if the brand has one, else studio's procedural bed (as before)
    track   your own song (MUSIC): studio plays its best section, starting on a beat, faded in and out
    score   an original track for this video: Gemini writes a brief from the cut (genre, instruments, BPM, where it
            builds and peaks) and Google's Lyria composes it to length. Uses your Gemini key; Google may charge
            per generated song (see their pricing). Falls back to the bed if it can't.
    none    no music at all

The cuts then land on that track's beats, whichever it is. Only use songs you have the rights to: Instagram and
TikTok mute copyrighted music they recognise (add those inside the app when you post).
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.request

import numpy as np

AUDIO = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")
LYRIA_CLIP, LYRIA_SONG = "lyria-3-clip-preview", "lyria-3.5"


class MusicError(Exception):
    pass


def duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return float(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


# ── your own track: its best section
def best_start(path, seconds, cache_dir):
    """Where in the song the strongest `seconds` start: loudest, busiest stretch, preferring a lift (a drop or a
    chorus coming in) and starting on a beat. 0 if the song isn't much longer than the video."""
    from .beats import HOP, SR, _onset_envelope, detect
    total = duration(path)
    if total < seconds + 6:
        return 0.0
    env = _onset_envelope(path, max_seconds=int(min(total, 420)))
    if env is None or not len(env):
        return 0.0
    fps = SR / HOP
    env = np.asarray(env, dtype=float)
    k = max(1, int(seconds * fps))
    lead = max(1, int(3 * fps))
    if len(env) <= k + lead:
        return 0.0
    cs = np.concatenate([[0.0], np.cumsum(env)])
    best, best_t = -1e9, 0.0
    step = max(1, int(0.5 * fps))
    for i in range(lead, len(env) - k, step):
        inside = (cs[i + k] - cs[i]) / k
        head = (cs[min(len(env), i + int(4 * fps))] - cs[i]) / max(1, int(4 * fps))
        before = (cs[i] - cs[i - lead]) / lead
        lift = max(0.0, head - before)                       # something arrives right where we start
        score = inside + 0.6 * lift - (0.15 * inside if i / fps < 6 else 0.0)   # the intro is rarely the best bit
        if score > best:
            best, best_t = score, i / fps
    beats = detect(path, os.path.join(cache_dir, "beats")).get("beats") or []
    if beats:
        best_t = min(beats, key=lambda b: abs(b - best_t))
    return round(max(0.0, min(best_t, total - seconds)), 3)


def fit(path, seconds, cache_dir, start="auto"):
    """The track cut to the video: from its best section (or the start), faded in/out. Cached. Returns (path, start)."""
    os.makedirs(os.path.join(cache_dir, "music"), exist_ok=True)
    st = os.stat(path)
    t0 = best_start(path, seconds, cache_dir) if start == "auto" else (0.0 if start in ("start", None, "") else float(start))
    if t0 <= 0 and duration(path) < seconds + 6:
        return path, 0.0                                     # short song: play it from the top (finish loops it)
    key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}|{seconds:.2f}|{t0:.3f}|v1".encode()).hexdigest()[:16]
    out = os.path.join(cache_dir, "music", f"fit-{key}.m4a")
    if not os.path.exists(out):
        fade_in = 0.25 if t0 > 0 else 0.0
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t0:.3f}", "-i", path, "-t", f"{seconds + 0.5:.3f}",
                        "-af", (f"afade=t=in:d={fade_in}," if fade_in else "") + f"afade=t=out:st={max(0.0, seconds - 1.6):.3f}:d=1.6",
                        "-c:a", "aac", "-b:a", "256k", out + ".tmp.m4a"], check=True, capture_output=True, timeout=120)
        os.replace(out + ".tmp.m4a", out)
    return out, t0


# ── an original score: Gemini writes the brief, Lyria composes it
BRIEF = ("You are a music supervisor scoring a {seconds:.0f}-second vertical {kind}. Write ONE prompt for an AI music "
         "composer. Include: genre and feel, 2-4 lead instruments, BPM, key, and the arc with timestamps (where it "
         "builds, where it peaks: usually the last third, and a clean ending at exactly {seconds:.0f} seconds). "
         "{vocals} It sits under {under}, so keep the mids clear. Fit the footage and words below. "
         "Reply with the prompt only, under 90 words.")


def brief(root, brand, lines, footage, seconds, log=None):
    """A composing prompt for this video (Gemini writes it; a plain one from the mood if it can't)."""
    from . import gemini
    edit = brand.VOICE_STYLE == "edit"
    voiced = brand.VOICE_ENGINE != "none"
    vocals = ("Instrumental only, no vocals." if voiced or not edit else
              "Instrumental, or wordless vocal textures at most; no lyrics.")
    mood = {"warm": "warm, organic, uplifting", "bright": "bright, upbeat, confident", "dark": "dark, cinematic, moody"}.get(
        brand.MUSIC_MOOD, "warm")
    plain = (f"A {seconds:.0f}-second {mood} instrumental for a short video about {brand.SUBJECT}. "
             f"{'Builds steadily and peaks near the end, ' if seconds > 12 else ''}clean ending. {vocals}")
    if not gemini.enabled(root):
        return plain, "rules"
    kind = "personal video edit" if edit else "brand video"
    user = (f"Subject: {brand.SUBJECT}. Mood: {mood}.\nFootage: {footage or 'n/a'}\nWords on screen"
            + (" (spoken as a voiceover)" if voiced else "") + ":\n" + "\n".join(f"- {l}" for l in lines))
    try:
        txt = gemini.ask(gemini.settings(root), BRIEF.format(seconds=seconds, kind=kind, vocals=vocals,
                                                              under="a voiceover" if voiced else "on-screen captions"),
                         [{"text": user}], 0.7, timeout=90)
        txt = " ".join(txt.split()).strip().strip('"')[:700]
        if "no vocals" not in txt.lower() and "instrumental" not in txt.lower():
            txt += " " + vocals
        return txt, "gemini"
    except gemini.GeminiError as e:
        if log:
            log.write(f"music brief failed: {e}")
        return plain, "rules"


def compose(root, prompt, seconds, cache_dir, timeout=300):
    """Lyria composes it. Cached by prompt and length. Returns the audio file's path. Raises MusicError."""
    from . import gemini
    cfg = gemini.settings(root)
    if not cfg["key"]:
        raise MusicError("set up Gemini first: ./studio ai setup")
    model = LYRIA_CLIP if seconds <= 30 else LYRIA_SONG
    text = prompt if model == LYRIA_CLIP else f"Exactly {seconds:.0f} seconds long. {prompt}"
    os.makedirs(os.path.join(cache_dir, "lyria"), exist_ok=True)
    out = os.path.join(cache_dir, "lyria", hashlib.sha1(f"{model}|{text}".encode()).hexdigest()[:16] + ".mp3")
    if os.path.exists(out):
        return out
    body = json.dumps({"model": model, "input": text, "response_format": {"type": "audio"}}).encode()
    req = urllib.request.Request(gemini.API + "/interactions", data=body, method="POST",
                                 headers={"x-goog-api-key": cfg["key"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:                                      # noqa: BLE001
            msg = ""
        hint = " (music generation may need a paid Gemini plan)" if e.code in (403, 429) else ""
        raise MusicError(f"Lyria said {e.code}{': ' + msg[:140] if msg else ''}{hint}") from None
    except (urllib.error.URLError, OSError) as e:
        raise MusicError(f"couldn't reach Lyria: {getattr(e, 'reason', e)}") from None
    audio = [c.get("data") for s in d.get("steps", []) if s.get("type") == "model_output"
             for c in s.get("content", []) if c.get("type") == "audio" and c.get("data")]
    if not audio:
        raise MusicError("Lyria returned no audio")
    with open(out + ".tmp", "wb") as f:
        f.write(base64.b64decode(audio[0]))
    os.replace(out + ".tmp", out)
    return out


def score(root, brand, lines, footage, seconds, cache_dir, log=None, say=None):
    """An original track for this video, fitted to its length. Returns (path, brief, by) or raises MusicError."""
    p, by = brief(root, brand, lines, footage, seconds, log)
    if say:
        say(f"composing an original score ({seconds:.0f}s): {p[:90]}…")
    raw = compose(root, p, seconds, cache_dir)
    fitted, _ = fit(raw, seconds, cache_dir, start=0)
    if log:
        log.write(f"score ({by}): {p}")
    return fitted, p, by


# ── your uploaded tracks (team: kept on this Mac)
def library(root, owner="team"):
    d = os.path.join(root, ".studio", "music", re.sub(r"[^a-z0-9._-]", "", owner) or "team")
    os.makedirs(d, exist_ok=True)
    return d


def tracks(root, owner="team"):
    d = library(root, owner)
    return sorted(({"name": f, "seconds": round(duration(os.path.join(d, f)), 1)} for f in os.listdir(d)
                   if os.path.splitext(f)[1].lower() in AUDIO), key=lambda x: x["name"].lower())
