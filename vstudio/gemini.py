"""Gemini as studio's AI: it watches the footage and writes, judges and reviews (the local model is the fallback).

    ./studio ai setup              paste a Gemini API key (aistudio.google.com → Get API key; free, no card)
    ./studio ai                    status: model, today's calls and tokens
    ./studio ai customers on|off   also use it for customers' renders (off by default, see below)
    ./studio ai off                back to the local model only

What changes with Gemini on:
  - it **watches each clip** (a tiny 360p, 1 frame-a-second copy with the sound, made on this Mac): what's in it, a
    1-10 rating, problems (shaky, blurry, dark, nothing happening) and the best moment, which the editor then prefers
  - scripts, captions, the hook tournament, edit plans and the director's review use it instead of the local model
  - anything that fails (no key, the free tier's per-minute limit, offline) quietly uses the local model instead

Privacy: on Gemini's **free tier Google may use what's sent to improve its products** (the paid tier doesn't).
So customers' renders stay on the local model unless you turn them on here, ideally after moving to paid.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

API = "https://generativelanguage.googleapis.com/v1beta"
BATCH = 5                                                     # clips per "watch" request
MAX_PROXY = 15 * 1024 * 1024                                  # inline request limit is ~20 MB
_lock = threading.Lock()
_usage = {"calls": 0, "tokens": 0, "fallbacks": 0}


class GeminiError(Exception):
    pass


def settings(root):
    from .llm import section
    g = section(root, "gemini")
    return {"key": str(g.get("api_key") or "").strip(), "model": str(g.get("model") or "").strip(),
            "backup": [m for m in str(g.get("backup") or "").split(",") if m.strip()],
            "customers": bool(g.get("customers"))}


BUSY = ("503", "500", "429", "overloaded", "high demand", "UNAVAILABLE")


def ask(cfg, system, parts, temperature=0.7, json_out=False, timeout=180):
    """generate() on the chosen model, then the backups when it's busy or failing."""
    tried = []
    for m in [cfg["model"] or "gemini-flash-latest"] + [b for b in cfg["backup"] if b != cfg["model"]]:
        try:
            return generate(cfg["key"], m, system, parts, temperature, json_out, timeout)
        except GeminiError as e:
            tried.append(f"{m}: {e}")
            if not any(b in str(e) for b in BUSY + ("404",)):
                break                                         # a real error, not "busy": don't hammer the others
    raise GeminiError("; ".join(tried))


def enabled(root):
    """On for this process? (key set, and not switched off for this render, e.g. a customer's job)."""
    return bool(settings(root)["key"]) and os.environ.get("STUDIO_AI", "") != "local"


# ── HTTP
def _call(key, method, path, body=None, timeout=180):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", {}).get("message", "")
            except Exception:                                  # noqa: BLE001
                msg = ""
            if e.code in (429, 500, 503) and attempt == 1:     # per-minute limit / busy: wait once
                wait = int(e.headers.get("Retry-After") or (20 if e.code == 429 else 4))
                time.sleep(min(max(wait, 2), 40))
                continue
            raise GeminiError(f"Gemini said {e.code}{': ' + msg[:160] if msg else ''}") from None
        except (urllib.error.URLError, OSError) as e:
            raise GeminiError(f"couldn't reach Gemini: {getattr(e, 'reason', e)}") from None


def models(key):
    out = _call(key, "GET", "/models?pageSize=200").get("models", [])
    return [m["name"].removeprefix("models/") for m in out if "generateContent" in m.get("supportedGenerationMethods", [])]


def pick(names):
    """The newest general Flash model (not lite/image/audio/live/tts); stable before preview."""
    r = ranked(names)
    return r[0] if r else None


def ranked(names):
    """General Flash models, best first."""
    bad = ("lite", "image", "tts", "audio", "live", "embedding", "thinking-exp", "learnlm", "8b", "robotics", "computer")
    cands = [n for n in names if n.startswith("gemini-") and "flash" in n and not any(b in n for b in bad)]

    def ver(n):
        m = re.match(r"gemini-(\d+(?:\.\d+)?)", n)
        return float(m.group(1)) if m else 0.0
    cands.sort(key=lambda n: (ver(n), "preview" not in n and "exp" not in n, n.endswith("-latest") is False, n), reverse=True)
    return cands


def generate(key, model, system, parts, temperature=0.7, json_out=False, timeout=180):
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"temperature": temperature}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_out:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = _call(key, "POST", f"/models/{model}:generateContent", body, timeout)
    with _lock:
        _usage["calls"] += 1
        _usage["tokens"] += int((r.get("usageMetadata") or {}).get("totalTokenCount") or 0)
    try:
        cand = r["candidates"][0]
        txt = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
    except (KeyError, IndexError):
        reason = (r.get("promptFeedback") or {}).get("blockReason") or (r.get("candidates") or [{}])[0].get("finishReason")
        raise GeminiError(f"Gemini returned nothing ({reason or 'empty'})")
    return txt.strip()


def usage():
    with _lock:
        return dict(_usage)


# ── a drop-in for llm.Ollama: Gemini first, the local model when Gemini can't
class Brain:
    def __init__(self, root, local, say=None):
        cfg = settings(root)
        self.cfg = cfg
        self.root, self.local, self.key = root, local, cfg["key"]
        self.gmodel = cfg["model"] or "gemini-flash-latest"
        self.say = say or (lambda m: None)
        self.base, self.model = "gemini", self.gmodel
        self._warned = False

    def _fallback(self, e):
        with _lock:
            _usage["fallbacks"] += 1
        if not self._warned:
            self._warned = True
            self.say(f"Gemini unavailable ({e}) — using the local model for the rest of this render")

    # availability: Gemini needs no local model, but local vision lookups still work as before
    def up(self):
        return True

    def models(self):
        return self.local.models() + [self.gmodel]

    def has(self, model):
        return True

    def unload(self):
        return self.local.unload()

    def chat(self, system, user, temperature=0.8, timeout=240):
        from .llm import LLMUnavailable
        try:
            return re.sub(r"(?is)<think>.*?</think>", "", ask(self.cfg, system, [{"text": user}], temperature)).strip()
        except GeminiError as e:
            self._fallback(e)
            if not self.local.up():
                raise LLMUnavailable(f"Gemini failed ({e}) and the local model isn't running") from None
            return self.local.chat(system, user, temperature, timeout)

    def chat_json(self, system, user, temperature=0.3):
        from .llm import LLMUnavailable
        try:
            txt = ask(self.cfg, system + "\nRespond with a single JSON object and nothing else.",
                      [{"text": user}], temperature, json_out=True)
            m = re.search(r"\{.*\}", txt, re.S)
            return json.loads(m.group(0) if m else txt)
        except (GeminiError, json.JSONDecodeError) as e:
            self._fallback(e)
            if not self.local.up():
                raise LLMUnavailable(f"Gemini failed ({e}) and the local model isn't running") from None
            return self.local.chat_json(system, user, temperature)

    def describe_image(self, model, jpeg_bytes, prompt, timeout=180):
        try:
            return ask(self.cfg, "", [{"inline_data": {"mime_type": "image/jpeg",
                                                                         "data": base64.b64encode(jpeg_bytes).decode()}},
                                                        {"text": prompt}], 0.2, timeout=timeout)
        except GeminiError as e:
            self._fallback(e)
            return self.local.describe_image(model, jpeg_bytes, prompt, timeout)


# ── watching the footage
WATCH = ("You are a professional short-form video editor reviewing raw footage for a vertical video about: {subject}. "
         "For EACH clip (they're labelled), watch it with its sound and return JSON: "
         '{{"clips": [{{"clip": <number>, "description": "<one line: what is visibly happening, concrete>", '
         '"quality": <1-10 how usable and attractive this footage is>, '
         '"issues": [<any of "shaky", "blurry", "dark", "overexposed", "nothing happens", "accidental", "talking off-topic">], '
         '"best": {{"start": <seconds>, "end": <seconds>}}, "why": "<why that moment is the best>"}}]}}. '
         "The best moment is the most striking 1.5-5 seconds: action, a reveal, peak motion, a great angle, a laugh. "
         "Times are seconds from the clip's own start. Be strict: a 9-10 is scroll-stopping, a 5 is fine filler.")


def _proxy(path, kind, dur):
    """A tiny copy for Gemini to watch: 360p, 1 frame a second, mono sound. None if ffmpeg fails."""
    out = tempfile.NamedTemporaryFile(suffix=".mp4" if kind == "video" else ".jpg", delete=False).name
    if kind == "video":
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-t", str(min(dur, 120)), "-vf", "scale=-2:360,fps=1",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-c:a", "aac", "-b:a", "24k", "-ac", "1", out]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-vf", "scale=-2:480", "-frames:v", "1", out]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return out if os.path.getsize(out) < MAX_PROXY else None
    except (OSError, subprocess.SubprocessError):
        return None


def _cache_key(c, model, subject):
    st = os.stat(c.path)
    return hashlib.sha1(f"{c.path}|{st.st_size}|{st.st_mtime}|{model}|{subject}|watch2".encode(), usedforsecurity=False).hexdigest()[:20]


def watch(root, clips, subject, cache_dir, log, say=None):
    """Gemini watches the clips: sets clip.description, blends its rating into clip.quality and stores the best moment
    in clip.analysis['ai_window'] (the editor prefers it). Cached per clip. Returns how many clips it watched."""
    cfg = settings(root)
    model = cfg["model"] or "gemini-flash-latest"
    os.makedirs(cache_dir, exist_ok=True)
    todo, seen = [], 0
    for c in clips:
        cp = os.path.join(cache_dir, _cache_key(c, model, subject) + ".json")
        if os.path.isfile(cp):
            _apply(c, json.load(open(cp)))
            seen += 1
        else:
            todo.append((c, cp))
    for i in range(0, len(todo), BATCH):
        group = todo[i:i + BATCH]
        if say:
            say(f"Gemini is watching clips {i + 1}-{i + len(group)} of {len(todo)}")
        parts, temps, names = [], [], []
        for n, (c, _) in enumerate(group, 1):
            px = _proxy(c.path, c.kind, c.duration)
            if not px:
                continue
            temps.append(px)
            parts += [{"text": f"Clip {n} ({c.kind}, {c.duration:.1f}s):"},
                      {"inline_data": {"mime_type": "video/mp4" if c.kind == "video" else "image/jpeg",
                                       "data": base64.b64encode(open(px, "rb").read()).decode()}}]
            names.append(n)
        try:
            if not parts:
                continue
            txt = ask(cfg, WATCH.format(subject=subject), parts + [{"text": "Review every clip above."}],
                      0.2, json_out=True, timeout=300)
            got = {int(x.get("clip", 0)): x for x in json.loads(re.search(r"\{.*\}", txt, re.S).group(0)).get("clips", [])}
        except (GeminiError, AttributeError, ValueError, TypeError) as e:
            log.write(f"gemini watch failed: {e}")
            if say:
                say(f"Gemini couldn't watch these clips ({e}) — the local model describes them instead")
            return seen
        finally:
            for t in temps:
                try:
                    os.remove(t)
                except OSError:
                    pass
        for n, (c, cp) in enumerate(group, 1):
            r = got.get(n)
            if not r:
                continue
            r = _clean(r, c.duration)
            json.dump(r, open(cp, "w"))
            _apply(c, r)
            seen += 1
            log.write(f"gemini {c.name}: q={r['quality']} {r['issues']} best={r['best']} — {r['description']}")
    return seen


def _clean(r, dur):
    try:
        q = max(1, min(10, int(round(float(r.get("quality", 5))))))
    except (TypeError, ValueError):
        q = 5
    b = r.get("best") or {}
    try:
        s, e = max(0.0, float(b.get("start", 0))), min(dur, float(b.get("end", dur)))
        best = [round(s, 2), round(e, 2)] if e - s >= 0.5 else None
    except (TypeError, ValueError):
        best = None
    issues = [str(x)[:30] for x in (r.get("issues") or []) if x][:6]
    return {"description": " ".join(str(r.get("description", "")).split())[:200], "quality": q, "issues": issues,
            "best": best, "why": str(r.get("why", ""))[:160]}


def _apply(c, r):
    if r.get("description"):
        c.description = r["description"]
    c.quality = round(0.5 * c.quality + 0.5 * (r["quality"] - 1) / 9, 3)        # its eye and the measured score
    if r.get("best") and c.kind == "video":
        c.analysis["ai_window"] = r["best"]
    c.analysis["ai"] = {"quality": r["quality"], "issues": r.get("issues", []), "why": r.get("why", "")}
