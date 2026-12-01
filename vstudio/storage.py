"""Where uploaded footage goes: a cloud-synced folder (Google Drive, iCloud, Dropbox, OneDrive, Box) or this Mac.

Cloud apps on a Mac sync through a normal folder, so studio writes uploads there and the app does the syncing.
Footage sent from a phone, or by your team, ends up in your cloud, not only on this Mac. Set it once:

    ./studio storage setup          (or System → Cloud storage in the dashboard)

Saved in studio.toml:   [storage]  uploads = "/Users/you/Library/CloudStorage/GoogleDrive-you@gmail.com/My Drive/studio-uploads"
Each upload is a folder: "2026-11-30 2215 · sam · 3f9a0c1b2d4e"
"""
import glob
import json
import os
import re
import time

FOLDER = "studio-uploads"
SESSION = re.compile(r"^[a-f0-9]{12}$")


def detect(home=None):
    """Cloud folders synced on this Mac: [{provider, account, path}] (path = where uploads would go)."""
    home = home or os.path.expanduser("~")
    cs = os.path.join(home, "Library", "CloudStorage")
    out = []

    def add(provider, account, base):
        if os.path.isdir(base):
            out.append({"provider": provider, "account": account, "path": os.path.join(base, FOLDER)})

    for d in sorted(glob.glob(os.path.join(cs, "GoogleDrive-*"))):
        acct = os.path.basename(d).split("-", 1)[1]
        mine = next((os.path.join(d, n) for n in ("My Drive", "Mon Drive", "Meine Ablage") if os.path.isdir(os.path.join(d, n))), None)
        add("Google Drive", acct, mine or d)
    add("iCloud Drive", "", os.path.join(home, "Library", "Mobile Documents", "com~apple~CloudDocs"))
    for d in sorted(glob.glob(os.path.join(cs, "Dropbox*"))) or [os.path.join(home, "Dropbox")]:
        add("Dropbox", os.path.basename(d).replace("Dropbox", "").strip("-() ") or "", d)
    for d in sorted(glob.glob(os.path.join(cs, "OneDrive-*"))):
        add("OneDrive", os.path.basename(d).split("-", 1)[1], d)
    for d in sorted(glob.glob(os.path.join(cs, "Box-*"))):
        add("Box", os.path.basename(d).split("-", 1)[1], d)
    return out


def provider_of(path):
    p = path or ""
    for key, name in (("GoogleDrive-", "Google Drive"), ("com~apple~CloudDocs", "iCloud Drive"), ("Dropbox", "Dropbox"),
                      ("OneDrive", "OneDrive"), ("/Box-", "Box")):
        if key in p:
            return name
    return "this Mac"


def _toml_path(root):
    return os.path.join(root, "studio.toml")


def configured(root):
    from .llm import section
    v = section(root, "storage").get("uploads")
    return os.path.expanduser(str(v)) if v else ""


def uploads_dir(root):
    """Where uploads go now: the configured cloud folder, else .studio/uploads on this Mac."""
    c = configured(root)
    return c if c else os.path.join(root, ".studio", "uploads")


def set_uploads(root, path):
    """Point uploads at a folder (created if missing; must be inside your home folder). path='' = back to this Mac."""
    if path:
        path = os.path.abspath(os.path.expanduser(path))
        home = os.path.realpath(os.path.expanduser("~"))
        if not (os.path.realpath(os.path.dirname(path)) + os.sep).startswith(home + os.sep):
            raise ValueError("pick a folder inside your home folder (cloud folders live there)")
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".studio-write-test")
        try:
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
        except OSError as e:
            raise ValueError(f"can't write to {path}: {e.strerror}") from None
    _write_setting(root, "storage", "uploads", path)
    return path


def _write_setting(root, sect, key, value):
    """Set one key in one [section] of studio.toml, keeping everything else (comments included)."""
    p = _toml_path(root)
    lines = open(p, encoding="utf-8").read().splitlines() if os.path.exists(p) else []
    out, in_sect, done, seen = [], False, False, False
    for ln in lines:
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", ln)
        if m:
            if in_sect and not done and value:
                out.append(f"{key} = {json.dumps(value)}")
                done = True
            in_sect = m.group(1).strip() == sect
            seen = seen or in_sect
        elif in_sect and re.match(rf"^\s*{re.escape(key)}\s*=", ln):
            if value and not done:
                out.append(f"{key} = {json.dumps(value)}")
                done = True
            continue                                            # replaced (or removed when value is empty)
        out.append(ln)
    if in_sect and not done and value:
        out.append(f"{key} = {json.dumps(value)}")
        done = True
    if not seen and value:
        out += ["", f"[{sect}]", f"{key} = {json.dumps(value)}"]
    clean = []                                                  # drop a section heading left with nothing under it
    for i, ln in enumerate(out):
        if re.match(r"^\s*\[[^\]]+\]\s*$", ln):
            rest = out[i + 1:]
            nxt = next((x for x in rest if x.strip() and not x.strip().startswith("#")), "")
            if not nxt or re.match(r"^\s*\[[^\]]+\]\s*$", nxt):
                continue
        clean.append(ln)
    text = "\n".join(clean).strip("\n")
    if not text.strip():
        if os.path.exists(p):
            os.remove(p)                                        # nothing left: no studio.toml at all
        return
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    os.replace(tmp, p)


def session_dir(root, session, user="", create=True):
    """The folder for one upload session. Found again by its id, whatever the date/name in front of it."""
    if not SESSION.match(session or ""):
        raise ValueError("bad upload session")
    base = uploads_dir(root)
    cloud = configured(root)
    if cloud and not os.path.isdir(os.path.dirname(cloud)):
        name = provider_of(cloud)                               # e.g. Google Drive isn't running: never write a plain folder there
        raise ValueError(f"{name} isn't available on this Mac right now: open the {name} app, "
                         "or switch storage in System → Cloud storage")
    if os.path.isdir(base):
        for n in os.listdir(base):
            if n.endswith(session) and os.path.isdir(os.path.join(base, n)):
                return os.path.join(base, n)
    if not create:
        raise KeyError(session)
    who = re.sub(r"[^a-z0-9._-]", "", (user or "").lower())[:20]
    name = time.strftime("%Y-%m-%d %H%M") + (f" · {who}" if who else "") + f" · {session}"
    d = os.path.join(base, name)
    os.makedirs(d, exist_ok=True)
    return d


def recent(root, limit=20):
    """Earlier uploads, newest first: [{id, name, files, when}] so footage can be reused without uploading again."""
    base = uploads_dir(root)
    out = []
    if not os.path.isdir(base):
        return out
    for n in os.listdir(base):
        d = os.path.join(base, n)
        sid = n[-12:]
        if not os.path.isdir(d) or not SESSION.match(sid):
            continue
        files = [f for f in os.listdir(d) if not f.startswith(".")]
        if files:
            out.append({"id": sid, "name": n, "files": len(files), "when": os.path.getmtime(d)})
    return sorted(out, key=lambda x: x["when"], reverse=True)[:limit]


def status(root):
    c = configured(root)
    d = uploads_dir(root)
    import shutil
    try:
        free = shutil.disk_usage(d if os.path.isdir(d) else root).free
    except OSError:
        free = 0
    return {"configured": c, "uploads": d, "provider": provider_of(c) if c else "this Mac",
            "reachable": os.path.isdir(d) or not c, "free_gb": round(free / 1e9, 1), "detected": detect()}
