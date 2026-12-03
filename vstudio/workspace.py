"""Who can see what, once strangers can sign up.

Team accounts (you, people you invited) see the studio as it always was. A customer (public sign-up) sees only the
brands they made, the renders of those brands, their own uploads and their own jobs, and can't reach anything else
on this Mac:

  - brands they create are recorded as theirs in .studio/owners.json; customer brands are hidden from other
    customers and from non-admin team accounts (admins see everything)
  - their uploads live in .studio/customers/<name>/uploads/, never in your cloud folder, with a size cap
  - renders only use their own uploads (no folder paths), at most MAX_VIDEOS videos, one job at a time
  - brand settings that point at files (logo, music, fonts, clips…) may only point at their own brand's assets
    or the Mac's system fonts; model and output-folder settings are yours alone
"""
import json
import os
import re
import secrets
import threading
import time

MAX_VIDEOS = 3
UPLOAD_GB = 5.0                                   # per customer, all their uploads together
SESSION = re.compile(r"^[a-f0-9]{12}$")
# settings that hold a file path; customers may point them at their own assets (or system fonts) only
PATH_KEYS = {"LOGO", "LUT", "MUSIC", "SFX_INTRO", "SFX_CTA", "CAPTION_FONT", "CAPTION_FONT_HEAVY", "TITLE_FONT",
             "CTA_FONT", "ARABIC_FONT", "INTRO_CLIP", "OUTRO_CLIP", "OUTRO_ASSETS"}
FONT_KEYS = {"CAPTION_FONT", "CAPTION_FONT_HEAVY", "TITLE_FONT", "CTA_FONT", "ARABIC_FONT"}
FONT_DIRS = ("/System/Library/Fonts", "/Library/Fonts")
# settings only the owner of this Mac may change (models load into its memory; POST_DIR writes anywhere)
LOCKED_KEYS = {"POST_DIR", "VISION_MODEL", "ALIGN_MODEL", "VOICE_ENGINE", "SCENES", "SCENE_PLATE"}   # scenes: video model
_lock = threading.Lock()


def is_customer(user):
    return bool(user) and user.get("role") == "customer"


# ── brand ownership
def _owners_path(root):
    return os.path.join(root, ".studio", "owners.json")


def owners(root):
    try:
        with open(_owners_path(root)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def set_owner(root, brand, user):
    with _lock:
        o = owners(root)
        if user:
            o[brand] = user
        else:
            o.pop(brand, None)
        os.makedirs(os.path.dirname(_owners_path(root)), exist_ok=True)
        tmp = _owners_path(root) + "." + secrets.token_hex(4)
        with open(tmp, "w") as f:
            json.dump(o, f, indent=1)
        os.replace(tmp, _owners_path(root))


def can_see(root, user, brand, _o=None):
    """Customers: only their own brands. Team: everything except customers' brands (admins: everything)."""
    if not user:
        return False
    if user.get("admin") or user.get("local"):
        return True
    owner = (owners(root) if _o is None else _o).get(brand)
    if is_customer(user):
        return owner == user["name"]
    return owner is None


def visible(root, user, brands):
    o = owners(root)
    return [b for b in brands if can_see(root, user, b, o)]


def check(root, user, brand):
    """KeyError (a 404, so nobody learns which brands exist) unless this user may see this brand."""
    if not can_see(root, user, brand):
        raise KeyError(brand)


# ── uploads
def home(root, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", name or ""):
        raise ValueError("bad account name")
    return os.path.join(root, ".studio", "customers", name)


def uploads_dir(root, name):
    return os.path.join(home(root, name), "uploads")


def used_bytes(root, name):
    d = uploads_dir(root, name)
    return sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(d) for f in fs) if os.path.isdir(d) else 0


def session_dir(root, name, session, create=True):
    """A customer's upload folder for one session id, only ever inside their own uploads."""
    if not SESSION.match(session or ""):
        raise ValueError("bad upload session")
    base = uploads_dir(root, name)
    if os.path.isdir(base):
        for n in os.listdir(base):
            if n.endswith(session) and os.path.isdir(os.path.join(base, n)):
                return os.path.join(base, n)
    if not create:
        raise KeyError(session)
    d = os.path.join(base, time.strftime("%Y-%m-%d %H%M") + f" · {session}")
    os.makedirs(d, exist_ok=True)
    return d


def recent(root, name, limit=20):
    base = uploads_dir(root, name)
    out = []
    if os.path.isdir(base):
        for n in os.listdir(base):
            d = os.path.join(base, n)
            files = [f for f in os.listdir(d) if not f.startswith(".")] if os.path.isdir(d) else []
            if files and SESSION.match(n[-12:]):
                out.append({"id": n[-12:], "name": n, "files": len(files), "when": os.path.getmtime(d)})
    return sorted(out, key=lambda x: x["when"], reverse=True)[:limit]


def room_for(root, name, nbytes, cap_gb=UPLOAD_GB):
    if used_bytes(root, name) + nbytes > cap_gb * 1e9:
        raise ValueError(f"that's over your {cap_gb:g} GB of uploads: delete older footage first "
                         "(or reuse an earlier upload)")


# ── brand settings a customer may write
def _inside(path, base):
    rp, rb = os.path.realpath(path), os.path.realpath(base)
    return rp == rb or rp.startswith(rb + os.sep)


def check_values(root, name, brand, values):
    """ValueError if a customer's brand settings would reach outside their own things."""
    assets = os.path.join(root, "brands", "assets")
    for k, v in values.items():
        if k in LOCKED_KEYS:
            raise ValueError(f"{k} can only be changed by the studio's owner")
        if k not in PATH_KEYS or v in (None, ""):
            continue
        for part in str(v).split(","):                          # OUTRO_ASSETS can be a list
            part = part.strip()
            if not part:
                continue
            if k in FONT_KEYS and os.path.isabs(part) and any(_inside(part, d) for d in FONT_DIRS):
                continue
            ok = not os.path.isabs(part) and ".." not in part.replace("\\", "/").split("/")
            cands = [os.path.join(root, "brands", part), os.path.join(root, part)]
            if not (ok and all(_inside(c, assets) for c in cands[:1])
                    and os.path.basename(part).startswith(f"{brand}-")):
                raise ValueError(f"{k}: use a file from your brand's assets (assets/{brand}-…)"
                                 + (" or a system font" if k in FONT_KEYS else ""))


def asset_ok(root, user, rel_parts):
    """/assets/… for a customer: only brands/assets/<their brand>-… files."""
    if not is_customer(user):
        return True
    if len(rel_parts) != 2 or rel_parts[0] != "assets":
        return False
    o = owners(root)
    return any(rel_parts[1].startswith(f"{b}-") for b, who in o.items() if who == user["name"])


# ── footage chosen from a customer's Google Drive (ids only: the files stay in their Drive)
def _drive_dir(root, name):
    return os.path.join(home(root, name), "drive")


def drive_session(root, name, sid):
    if not SESSION.match(sid or ""):
        return None
    try:
        return json.load(open(os.path.join(_drive_dir(root, name), f"{sid}.json")))
    except (OSError, ValueError):
        return None


def save_drive_session(root, name, sid, files):
    if not SESSION.match(sid or ""):
        raise ValueError("bad footage session")
    os.makedirs(_drive_dir(root, name), exist_ok=True)
    cur = drive_session(root, name, sid) or {"files": [], "created": time.time()}
    have = {f["id"] for f in cur["files"]}
    cur["files"] += [f for f in files if f["id"] not in have]
    with open(os.path.join(_drive_dir(root, name), f"{sid}.json"), "w") as f:
        json.dump(cur, f)
    return cur


# ── "Just an edit": each account's own space for personal videos (no brand setup)
TEMPLATE = os.path.join(os.path.dirname(__file__), "templates", "edit.env")
# a vibe sets the look, music mood and how hard the edit hits, for one render
VIBES = {
    "chill":     {"set": {"GRADE": "natural", "MUSIC_MOOD": "warm", "BEAT_FX": "0.12"}, "sfx": "subtle", "caption_look": "story"},
    "hype":      {"set": {"GRADE": "punch", "MUSIC_MOOD": "bright", "BEAT_FX": "0.7"}, "sfx": "full", "caption_look": "impact"},
    "cinematic": {"set": {"MUSIC_MOOD": "dark", "BEAT_FX": "0.25"}, "look": "film", "sfx": "balanced", "caption_look": "cinematic"},
    "nostalgic": {"set": {"GRADE": "film", "MUSIC_MOOD": "warm", "BEAT_FX": "0.08", "GRAIN": "7"}, "sfx": "subtle", "caption_look": "story"},
}


def is_edit_brand(brand):
    return brand == "my-edits" or str(brand or "").startswith("edits-")


def sync_template(path, template=None):
    """An edits file made from an older template gets the settings added since (never changes ones it has, so
    anything the person set stays). Returns the keys added."""
    import re
    try:
        have = open(path, encoding="utf-8").read()
        tpl = open(template or TEMPLATE, encoding="utf-8").read().splitlines()
    except OSError:
        return []
    keys = set(re.findall(r"(?m)^([A-Z][A-Z0-9_]*)=", have))
    add = [ln for ln in tpl if (m := re.match(r"^([A-Z][A-Z0-9_]*)=", ln)) and m.group(1) not in keys]
    if add:
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if have.endswith("\n") else "\n") + "\n".join(add) + "\n")
    return [ln.split("=", 1)[0] for ln in add]


def edit_brand(root, user):
    """The account's edits space (made on first use from the template). Customers each get their own."""
    if is_customer(user):
        name = f"edits-{user['name']}"[:41]
    else:
        name = "my-edits"
    p = os.path.join(root, "brands", f"{name}.env")
    if not os.path.isfile(p):
        import shutil
        os.makedirs(os.path.dirname(p), exist_ok=True)
        shutil.copy(TEMPLATE, p)
    else:
        sync_template(p)
    if is_customer(user) and owners(root).get(name) != user["name"]:
        set_owner(root, name, user["name"])
    return name


def set_drive_music(root, name, sid, f):
    """The song they chose from their Drive for this footage selection (one per selection)."""
    cur = drive_session(root, name, sid) or {"files": [], "created": time.time()}
    cur["music"] = f
    os.makedirs(_drive_dir(root, name), exist_ok=True)
    with open(os.path.join(_drive_dir(root, name), f"{sid}.json"), "w") as fh:
        json.dump(cur, fh)
    return cur

