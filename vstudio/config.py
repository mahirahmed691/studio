"""Brand config: brands/<brand>.env (KEY="value" lines; later lines win) on top of DEFAULTS.

Every key is typed by its default and validated, so a typo fails fast instead of silently
rendering the wrong thing.
"""
import os
import re
from dataclasses import dataclass, field

MAC_FONTS = "/System/Library/Fonts/Supplemental"

DEFAULTS = {
    # content
    "SUBJECT": "", "VOICE_STYLE": "natural", "SCRIPT_PROMPT": "", "CAPTION_PROMPT": "", "FACTS": "", "BANNED_WORDS": "",
    "SPELLING": "British",
    "ANGLES": "curiosity hook|origin story|sensory close-up|problem and solution|bold claim|behind the scenes",
    # voice
    "VOICE_ENGINE": "kokoro", "KOKORO_VOICE": "bm_george", "VOICE_SPEED": 0.92, "LINE_PAUSE": 0.45,
    "VOICE_FX": "cinematic", "ALIGN_MODEL": "small", "VOICE_NAME": "",
    # edit
    "EDIT_STYLE": "cinematic", "FPS": 24, "TRIM_HEAD": 0.3, "TRIM_TAIL": 0.2, "PUSH": 0.05, "HERO_SLOWMO": 1.6,
    "PHOTO_SECONDS": 3.0, "MAX_SHOT": 3.2, "MIN_SHOT": 0.9, "MIN_CLIP_SECONDS": 0.8,
    "MATCH_SHOTS": 1, "VISION_MODEL": "qwen3-vl:4b-instruct", "DROP_WEAKEST": 0.15,
    "RAMPS": 1, "RAMP_SLOW": 3.0, "RAMP_SLOW_HFR": 5.0, "RAMP_MAX": 3, "RAMP_HOLD": 0.45, "SMOOTH_SLOWMO": 1,
    "BEAT_SYNC": 1, "BEAT_TOLERANCE": 0.22,
    "STABILIZE": "auto", "STAB_THRESHOLD": 3.0, "STAB_SMOOTHING": 30,
    "SFX_AUTO": 1, "SFX_VOLUME": 0.6, "RAMP_WHOOSH": 1,
    "SFX_KIT": 1, "SFX_KIT_LEVEL": 1.0, "ROOM_TONE": 1, "MUSIC_AUTO": 1, "MUSIC_MOOD": "warm", "MUSIC_SOURCE": "auto", "MUSIC_START": "auto",
    "GLOW": 0.35, "LIGHT_LEAKS": 1, "BEAT_PUNCH": 1, "PUNCH_MAX": 4, "COLOR_MATCH": 1,
    # look
    "GRADE": "none", "LUT": "", "GRAIN": 5, "GRAIN_SIZE": 1.6, "VIGNETTE": 1, "LETTERBOX": "", "FADE_IN": 0.4, "FADE_OUT": 0.6,
    # sound
    "MUSIC": "", "MUSIC_VOLUME": 0.35, "DUCK": 1, "SFX_INTRO": "", "SFX_CTA": "", "LOUDNESS": -14.0, "DEAD_AIR": 0.6,
    # captions
    "CAPTION_MODE": "bold", "CAPTION_FONT": f"{MAC_FONTS}/Arial Bold.ttf", "CAPTION_FONT_HEAVY": f"{MAC_FONTS}/Arial Black.ttf",
    "CAPTION_COLOR": "#FFFFFF", "CAPTION_HIGHLIGHT": "#F5A623", "CAPTION_POSITION": "", "CAPTION_AUTOPLACE": 1, "CAPTION_CASE": "",
    "CAPTION_SCALE": 1.0, "CAPTION_STYLE": "", "CAPTION_TRACKING": 0.0, "CAPTION_GRADIENT": "",
    "CAPTION_LOOK": "auto", "CAPTION_EMPHASIS": 1, "CAPTION_BEHIND": 0, "SUBJECT_LAYER": "auto",
    "TITLE_FONT": "", "TAGLINE_TRACKING": 0.25,
    "TITLE_MODE": "auto", "HOOK_TITLE": "", "TITLE_SECONDS": 2.0, "LABELS": 1,
    "DIRECTOR": 1, "DIRECTOR_MIN_QUALITY": 3,
    "TARGET_SECONDS": 0.0,
    # branding
    "LOGO": "", "WATERMARK": 1, "CTA_TEXT": "", "CTA_SECONDS": 2.5, "CTA_FONT": f"{MAC_FONTS}/Arial Bold.ttf",
    "INTRO": "off", "INTRO_CLIP": "", "INTRO_SECONDS": 1.6, "INTRO_BG": "#000000", "INTRO_TAGLINE": "",
    "OUTRO": "off", "OUTRO_CLIP": "", "OUTRO_SECONDS": 3.0, "OUTRO_BG": "blur", "OUTRO_ASSETS": "", "OUTRO_LINES": "",
    "ACCENT": "",
    # formats: one render, every aspect ratio
    "SFX": "balanced", "HOOK_CANDIDATES": 8,
    "CAPTION_LANG": "en", "ARABIC_FONT": "", "ARABIC_GLOSSARY": "",
    "FORMATS": "9:16", "SAFE_ZONES": 1, "CROP_FOCUS": 0.5,
    # vfx: depth camera, depth of field, relight, lens, transitions, AI slow-mo
    "VFX": "auto", "LOOK": "none", "CAMERA_3D": 1.0, "DOF": 0.6, "DOF_FALLOFF": 0.3, "RACK_FOCUS": 1, "RELIGHT": 0.5, "LENS": 0.5,
    "FLARE": 0.4, "TRANSITIONS": "auto", "TRANSITION_MAX": 3, "INTERPOLATE": "auto",
    # edit: match cuts
    "MATCH_CUTS": 1, "MATCH_SHIFT": 1.5,
    # picture: film look engine, detail, denoise, beat hits, title glint
    "GRADE_STRENGTH": 1.0, "DETAIL": 0.5, "DENOISE": "auto", "BEAT_FX": 0.35, "TITLE_GLINT": 1,
    # publishing: ready-to-post packs
    "PACKS": "final", "POST_DIR": "", "PLATFORMS": "tiktok,reels,shorts", "HASHTAGS": "",
    # scenes: photos composited into generated backgrounds
    "SCENES": "off", "SCENE_PROMPT": "", "SCENE_PLATE": "", "SCENE_SECONDS": 5.0, "SCENE_PLACE": "ground",
    "SCENE_PRODUCT": "",
    # footage smarts: subject-aware 9:16 crop, the clips' own sound and speech, story order by capture time
    "SMART_CROP": "on", "NAT_SOUND": "off", "NAT_MAX": 2, "STORY_ORDER": "off",
}

# keys only the old MoneyPrinterTurbo path used — accepted, ignored
LEGACY = {"ASPECT", "CLIP_DURATION", "CONCAT_MODE", "FONT", "FONT_SIZE", "TEXT_COLOR", "BGM_VOLUME"}

CHOICES = {
    "VOICE_ENGINE": {"kokoro", "none"},
    "VOICE_FX": {"cinematic", "clean", "none"},
    "EDIT_STYLE": {"cinematic", "clean"},
    "GRADE": {"warm", "cool", "film", "mono", "punch", "none", "golden", "luxe", "print", "noir", "natural"},
    "DENOISE": {"auto", "on", "off"},
    "VOICE_STYLE": {"natural", "story", "punchy", "edit"},
    "CAPTION_MODE": {"off", "min", "clean", "karaoke", "bold", "max", "reveal", "mpt"},
    "CAPTION_LOOK": {"auto", "brand", "editorial", "pop", "karaoke", "boxed", "cinematic", "story", "impact", "behind"},
    "CAPTION_POSITION": {"", "low", "midlow", "mid", "high"},
    "CAPTION_CASE": {"", "upper", "as-is"},
    "INTRO": {"off", "logo", "clip"},
    "OUTRO": {"off", "card", "clip"},
    "STABILIZE": {"auto", "on", "off"},
    "CAPTION_STYLE": {"", "outline", "shadow", "glow", "box"},
    "TITLE_MODE": {"auto", "fixed", "off"},
    "MUSIC_MOOD": {"warm", "bright", "dark"},
    "MUSIC_SOURCE": {"auto", "track", "score", "library", "none"},
    "MUSIC_START": {"auto", "start"},
    "SFX": {"off", "subtle", "balanced", "full"},
    "CAPTION_LANG": {"en", "en+ar", "ar"},
    "VFX": {"auto", "on", "off"},
    "LOOK": {"none", "golden", "clean-luxe", "noir", "film"},
    "TRANSITIONS": {"auto", "whip", "zoom", "off"},
    "INTERPOLATE": {"auto", "rife", "ffmpeg"},
    "PACKS": {"final", "always", "off"},
    "SUBJECT_LAYER": {"auto", "off"},
    "SCENES": {"off", "photos"},
    "SCENE_PLACE": {"ground", "float"},
    "SMART_CROP": {"on", "off"},
    "NAT_SOUND": {"off", "auto"},
    "STORY_ORDER": {"off", "time"},
}
PATH_KEYS = {"LOGO", "LUT", "MUSIC", "SFX_INTRO", "SFX_CTA", "INTRO_CLIP", "OUTRO_CLIP", "SCENE_PLATE"}
FONT_KEYS = ("CAPTION_FONT", "CAPTION_FONT_HEAVY", "CTA_FONT", "TITLE_FONT", "ARABIC_FONT")

LINE = re.compile(r'^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*)$')


class ConfigError(Exception):
    pass


def parse_env(text):
    """Minimal .env parser: KEY="quoted # ok", KEY='x', KEY=bare # comment. Later keys win."""
    out = {}
    for n, raw in enumerate(text.splitlines(), 1):
        m = LINE.match(raw)
        if not m:
            continue
        key, rest = m.group(1), m.group(2).strip()
        if rest[:1] in ('"', "'"):
            q = rest[0]
            end = rest.find(q, 1)
            while end > 0 and rest[end - 1] == "\\":
                end = rest.find(q, end + 1)
            if end < 0:
                raise ConfigError(f"line {n}: unterminated quote for {key}")
            val = rest[1:end].replace('\\' + q, q)
        else:
            val = rest.split(" #", 1)[0].split("\t#", 1)[0].strip()
        out[key] = val
    return out


@dataclass
class Brand:
    name: str
    root: str
    values: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def __getattr__(self, k):
        try:
            return self.values[k]
        except KeyError:
            raise AttributeError(k)

    def path(self, key):
        """Resolve a path setting relative to brands/; '' if unset."""
        v = self.values.get(key, "")
        if not v:
            return ""
        return v if os.path.isabs(v) else os.path.join(self.root, "brands", v)


def coerce(key, raw):
    d = DEFAULTS[key]
    if isinstance(d, bool) or (isinstance(d, int) and not isinstance(d, float)):
        try:
            return int(float(raw)) if raw != "" else d
        except ValueError:
            raise ConfigError(f"{key} must be a whole number (got {raw!r})")
    if isinstance(d, float):
        try:
            return float(raw) if raw != "" else d
        except ValueError:
            raise ConfigError(f"{key} must be a number (got {raw!r})")
    return raw


def load_brand(root, name, overrides=None):
    path = os.path.join(root, "brands", f"{name}.env")
    if not os.path.exists(path):
        have = sorted(f[:-4] for f in os.listdir(os.path.join(root, "brands")) if f.endswith(".env"))
        raise ConfigError(f"no brand '{name}' (have: {', '.join(have) or 'none'})")
    raw = parse_env(open(path, encoding="utf-8").read())
    b = Brand(name=name, root=root, values=dict(DEFAULTS))
    for k, v in raw.items():
        if k in LEGACY:
            continue
        if k not in DEFAULTS:
            b.warnings.append(f"unknown setting {k} in brands/{name}.env (typo?)")
            continue
        if k in FONT_KEYS and v == "":
            continue                                  # blank font = keep default
        b.values[k] = coerce(k, v)
    if "CAPTION_MODE" in raw and "CAPTION_LOOK" not in raw:   # a brand tuned by hand keeps its own captions
        b.values["CAPTION_LOOK"] = "brand"
    look = (overrides or {}).get("LOOK") or raw.get("LOOK") or "none"
    if look != "none":                                # a LOOK fills in whatever the brand file leaves unset
        from .vfx import LOOKS
        for k, v in LOOKS.get(look, {}).items():
            if k not in raw:
                b.values[k] = coerce(k, v)
    for k, v in (overrides or {}).items():
        if v is not None:
            b.values[k] = coerce(k, str(v))
    for k, allowed in CHOICES.items():
        if k == "GRADE" and b.values[k] not in allowed:
            from .extras import looks as _extra_looks
            allowed = allowed | set(_extra_looks(root))
        if b.values[k] not in allowed:
            opts = " | ".join(sorted(a if a else '""' for a in allowed))
            raise ConfigError(f"{k}={b.values[k]!r} — must be one of: {opts}")
    if b.values["CAPTION_MODE"] == "mpt":            # old setting: our captions are the replacement
        b.values["CAPTION_MODE"] = "clean"
        b.warnings.append("CAPTION_MODE=mpt is retired in studio — using 'clean'")
    from .formats import parse as _fmt
    try:
        _fmt(b.values["FORMATS"])
    except ValueError as e:
        raise ConfigError(f"FORMATS: {e}")
    if not b.values["SUBJECT"]:
        raise ConfigError(f"SUBJECT is empty in brands/{name}.env")
    if not b.values["ACCENT"]:
        b.values["ACCENT"] = b.values["CAPTION_HIGHLIGHT"]
    for k in PATH_KEYS:
        p = b.path(k)
        if p and not os.path.exists(p):
            b.warnings.append(f"{k} not found: {p} — skipped")
            b.values[k] = ""
    from .fonts import resolve                         # fonts: a path, or a name like "Playfair Display SemiBold"
    font_dirs = [os.path.join(root, "brands", "assets", "fonts")]
    for k in FONT_KEYS:
        v = b.values[k]
        if not v:
            continue
        if not os.path.isabs(v.split("#")[0]) and os.path.exists(os.path.join(root, "brands", v.split("#")[0])):
            v = os.path.join(root, "brands", v)
        r = resolve(v, font_dirs)
        if r is None:
            if v != DEFAULTS.get(k):
                b.warnings.append(f"{k} '{v}' isn't installed — using the default (see: ./studio fonts --install)")
            b.values[k] = "" if v == DEFAULTS.get(k) else resolve(DEFAULTS.get(k, ""), font_dirs) or ""
        else:
            b.values[k] = r
    if not b.values["TITLE_FONT"]:
        b.values["TITLE_FONT"] = b.values["CAPTION_FONT_HEAVY"] or b.values["CAPTION_FONT"]
    if b.values["INTRO"] == "logo" and not b.values["LOGO"]:
        b.warnings.append("INTRO=logo needs LOGO — intro off"); b.values["INTRO"] = "off"
    if b.values["INTRO"] == "clip" and not b.values["INTRO_CLIP"]:
        b.warnings.append("INTRO=clip needs INTRO_CLIP — intro off"); b.values["INTRO"] = "off"
    if b.values["OUTRO"] == "clip" and not b.values["OUTRO_CLIP"]:
        b.warnings.append("OUTRO=clip needs OUTRO_CLIP — outro off"); b.values["OUTRO"] = "off"
    return b


# ── editing brand files (dashboard): keep the file hand-editable — comments, order and layout survive
def _quote(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def help_text(path):
    """{KEY: comment} from 'KEY="v"   # comment' lines, for form hints."""
    out = {}
    if not os.path.exists(path):
        return out
    for raw in open(path, encoding="utf-8").read().splitlines():
        m = LINE.match(raw)
        if m and "#" in raw:
            rest = m.group(2)
            q = rest[:1]
            tail = rest[rest.find(q, 1) + 1:] if q in ('"', "'") and rest.find(q, 1) > 0 else rest
            if "#" in tail:
                out[m.group(1)] = tail.split("#", 1)[1].strip()
    return out


def write_values(path, updates):
    """Set KEY=value in a brand file in place (keeps trailing comments); new keys go in a dashboard block."""
    lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
    todo = dict(updates)
    for i, raw in enumerate(lines):
        m = LINE.match(raw)
        if not m or m.group(1) not in todo:
            continue
        k, rest = m.group(1), m.group(2)
        q = rest[:1]
        end = rest.find(q, 1) if q in ('"', "'") else -1
        tail = rest[end + 1:] if end > 0 else (" #" + rest.split(" #", 1)[1] if " #" in rest else "")
        comment = tail[tail.find("#"):] if "#" in tail else ""
        val = f"{k}={_quote(todo.pop(k))}"
        lines[i] = (val.ljust(24) + " " + comment) if comment else val   # always a space before the comment
    if todo:
        lines += ["", "# ── set from the dashboard"] + [f"{k}={_quote(v)}" for k, v in todo.items()]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
