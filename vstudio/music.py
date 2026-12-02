"""Real music: your own track (its best section, cut to the video) or an original score composed for the video.

MUSIC_SOURCE (brand setting, or the New video choice):
    auto    MUSIC if the brand has one, else studio's procedural bed (as before)
    track   your own song (MUSIC): studio plays its best section, starting on a beat, faded in and out
    score   an original track for this video: Gemini writes a brief from the cut (genre, instruments, BPM, where it
            builds and peaks) and Google's Lyria composes it to length. Uses your Gemini key; Google may charge
            per generated song (see their pricing). Falls back to the bed if it can't.
    library a real track from the free Openverse library (Jamendo, Freesound, Wikimedia Commons), only licences that
            allow commercial use without passing a licence on to your video (CC0, CC BY, public domain); CC BY
            credits go into the post caption. Also the fallback when an original score can't be made.
    none    no music at all

The cuts then land on that track's beats, whichever it is. Only use songs you have the rights to: Instagram and
TikTok mute copyrighted music they recognise (add those inside the app when you post).
"""
import base64
import hashlib
import json
from .util import part_path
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
def best_start(path, seconds, cache_dir, peak=None):
    """Where in the song the strongest `seconds` start: loudest, busiest stretch, preferring a lift (a drop or a
    chorus coming in) right at the start AND a second lift landing at the video's peak (`peak` seconds in; by
    default about two thirds through, where scripts and edits build to), starting on a beat. 0 if the song isn't
    much longer than the video."""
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
    pk = int((peak if peak is not None else (0.68 * seconds if seconds >= 8 else 0)) * fps)
    w2 = max(1, int(2 * fps))

    def mean(a, b):
        a, b = max(0, a), min(len(env), b)
        return (cs[b] - cs[a]) / max(1, b - a)
    for i in range(lead, len(env) - k, step):
        inside = (cs[i + k] - cs[i]) / k
        head = (cs[min(len(env), i + int(4 * fps))] - cs[i]) / max(1, int(4 * fps))
        before = (cs[i] - cs[i - lead]) / lead
        lift = max(0.0, head - before)                       # something arrives right where we start
        score = inside + 0.6 * lift - (0.15 * inside if i / fps < 6 else 0.0)   # the intro is rarely the best bit
        if pk:                                                  # the song lifts where the video peaks
            score += 0.5 * max(0.0, mean(i + pk, i + pk + w2) - mean(i + pk - w2, i + pk))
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
    key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}|{seconds:.2f}|{t0:.3f}|v1".encode(), usedforsecurity=False).hexdigest()[:16]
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
    out = os.path.join(cache_dir, "lyria", hashlib.sha1(f"{model}|{text}".encode(), usedforsecurity=False).hexdigest()[:16] + ".mp3")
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


# ── the free library (Openverse: no key needed)
OPENVERSE = "https://api.openverse.org/v1/audio/"
SAFE_LICENCES = "cc0,by,pdm"          # CC BY-SA/NC are left out: SA would bind your video, NC forbids ads
MOOD_WORDS = {"warm": ["acoustic", "warm acoustic guitar", "soft piano"], "bright": ["upbeat", "happy pop", "uplifting"],
              "dark": ["cinematic", "ambient dark", "dramatic"]}


def _openverse(params, timeout=20):
    import urllib.parse
    req = urllib.request.Request(OPENVERSE + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": "studio (brand video tool; openverse audio search)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise MusicError(f"the free music library said {e.code}" + (" (busy: try again in a minute)" if e.code == 429 else "")) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise MusicError(f"couldn't reach the free music library: {getattr(e, 'reason', e)}") from None


def _seconds(r):
    d = r.get("duration_seconds") or r.get("duration") or 0
    try:
        d = float(d)
    except (TypeError, ValueError):
        return 0.0
    return d / 1000.0 if d > 3600 else d                  # the API gives milliseconds


def library_terms(brand):
    words = list(MOOD_WORDS.get(brand.MUSIC_MOOD, MOOD_WORDS["warm"]))
    if brand.VOICE_STYLE == "edit" and brand.values.get("GRADE") == "punch":
        words = ["energetic electronic", "upbeat dance"] + words
    return words


def credit(r):
    lic = (r.get("license") or "").lower()
    if lic in ("cc0", "pdm"):
        return ""
    who = (r.get("creator") or "").strip() or "unknown artist"
    ver = r.get("license_version") or ""
    return f"Music: \"{(r.get('title') or 'untitled').strip()}\" by {who} ({'CC BY ' + ver if lic == 'by' else lic.upper()})"


def find(brand, seconds, cache_dir, seed=0, terms=None, say=None):
    """A real track from the free library, at least as long as the video, downloaded and cached.
    Returns (path, info). Raises MusicError."""
    import random
    seen = []
    for q in (terms or library_terms(brand)):
        d = _openverse({"q": q, "category": "music", "license": SAFE_LICENCES, "length": "short,medium",
                        "filter_dead": "true", "mature": "false", "page_size": 20})
        res = [r for r in d.get("results", []) if r.get("url") and _seconds(r) >= seconds + 2
               and (r.get("license") or "").lower() in ("cc0", "by", "pdm")]
        seen += res
        if len(seen) >= 3:
            break
    if not seen:
        raise MusicError("the free library had nothing long enough for this mood")
    pick = random.Random(seed).choice(seen[:6])
    ext = os.path.splitext(pick["url"].split("?")[0])[1].lower()
    ext = ext if ext in AUDIO else ".mp3"
    os.makedirs(os.path.join(cache_dir, "openverse"), exist_ok=True)
    out = os.path.join(cache_dir, "openverse", re.sub(r"[^\w-]", "", str(pick.get("id") or "track"))[:40] + ext)
    if not os.path.exists(out):
        if say:
            say(f"downloading \"{pick.get('title', 'a track')}\" from the free library")
        req = urllib.request.Request(pick["url"], headers={"User-Agent": "studio (brand video tool)"})
        try:
            tmp = part_path(out)
            with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
                left = 80 * 1024 * 1024
                while left > 0:
                    chunk = r.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            os.replace(tmp, out)
        except (urllib.error.URLError, OSError) as e:
            raise MusicError(f"couldn't download the library track: {getattr(e, 'reason', e)}") from None
    info = {"title": pick.get("title"), "creator": pick.get("creator"), "license": pick.get("license"),
            "license_version": pick.get("license_version"), "license_url": pick.get("license_url"),
            "source": pick.get("source") or pick.get("provider"), "page": pick.get("foreign_landing_url") or pick.get("openverse_url"),
            "credit": credit(pick)}
    return out, info

