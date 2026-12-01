"""Customers' own Google Drive: their footage and finished videos live there, not on this Mac.

    ./studio google setup      the Google Cloud login studio uses (asked for, saved in studio.toml)
    ./studio google            status: set up?, how many customers connected

The flow, for a customer:
  1. Connect Google Drive (Google's own sign-in). studio asks only for `drive.file`: it can see the files the
     customer picks for it, and the files studio itself makes, nothing else in their Drive.
  2. Footage: pick clips already in Drive (Google Picker), or upload from the phone straight into
     "studio/uploads" in their Drive. Neither passes through this Mac.
  3. When the render starts, this Mac downloads just those clips, renders, uploads the finished videos to
     "studio/<Brand> <date>" in their Drive, swaps each full-size file here for its light 720p preview (so the
     library, Watch and client links still work) and deletes the clips. Make final / re-cuts fetch the clips again.

    .studio/google/<name>.json    refresh token + their studio folder (mode 600)
"""
import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.file openid email"
FOLDER = "application/vnd.google-apps.folder"
MAX_JOB_BYTES = 6e9                                          # footage for one render
MEDIA = re.compile(r"^(video|image)/")
_lock = threading.Lock()
_states = {}                                                 # OAuth state -> (user, expires)
_tokens = {}                                                 # user -> (access token, expires)


class DriveError(ValueError):
    pass


def settings(root):
    from .llm import section
    g = section(root, "google")
    return {"client_id": _clean_id(g.get("client_id")), "client_secret": str(g.get("client_secret") or "").strip(),
            "api_key": str(g.get("api_key") or ""), "app_id": str(g.get("app_id") or "")}


def _clean_id(v):
    """The bare OAuth client ID: Google's console sometimes copies it with https:// or a slash on it."""
    v = str(v or "").strip().strip("'\"")
    v = re.sub(r"^https?://", "", v).strip("/")
    return v


def ready(cfg):
    return bool(cfg["client_id"] and cfg["client_secret"] and cfg["api_key"])


# ── HTTP (one place, so tests can stand in for Google)
def _req(method, url, token=None, data=None, headers=None, raw=False, timeout=60):
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    if isinstance(data, dict):
        if h.get("Content-Type") == "application/x-www-form-urlencoded":
            data = urllib.parse.urlencode(data).encode()
        else:
            data, h["Content-Type"] = json.dumps(data).encode(), "application/json; charset=UTF-8"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error")
            msg = msg.get("message") if isinstance(msg, dict) else (msg or "")
        except Exception:                                    # noqa: BLE001
            msg = ""
        raise DriveError(f"Google Drive said {e.code}{': ' + msg if msg else ''}") from None
    except (urllib.error.URLError, OSError) as e:
        raise DriveError(f"couldn't reach Google: {getattr(e, 'reason', e)}") from None
    if raw:
        return r
    with r:
        body = r.read()
        return json.loads(body) if body else {}


# ── stored connection
def _path(root, user):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,31}", user or ""):
        raise DriveError("bad account name")
    return os.path.join(root, ".studio", "google", f"{user}.json")


def connection(root, user):
    try:
        return json.load(open(_path(root, user)))
    except (OSError, ValueError):
        return None


def _save(root, user, d):
    p = _path(root, user)
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    tmp = p + "." + secrets.token_hex(4)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def connected(root, user):
    c = connection(root, user)
    return {"connected": bool(c and c.get("refresh")), "email": (c or {}).get("email", ""),
            "folder": (c or {}).get("folder_url", "")}


# ── OAuth
def auth_url(root, user, base):
    cfg = settings(root)
    if not ready(cfg):
        raise DriveError("Google Drive isn't set up on this studio yet")
    state = secrets.token_urlsafe(24)
    with _lock:
        now = time.time()
        for k in [k for k, (_, exp) in _states.items() if exp < now]:
            del _states[k]
        _states[state] = (user, now + 600)
    q = {"client_id": cfg["client_id"], "redirect_uri": f"{base}/api/google/callback", "response_type": "code",
         "scope": SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
         "state": state}
    return AUTH + "?" + urllib.parse.urlencode(q)


def finish(root, user, code, state, base):
    with _lock:
        who = _states.pop(state or "", (None, 0))
    if who[0] != user or who[1] < time.time():
        raise DriveError("that Google sign-in didn't match this account: try Connect again")
    cfg = settings(root)
    t = _req("POST", TOKEN, data={"code": code, "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                                  "redirect_uri": f"{base}/api/google/callback", "grant_type": "authorization_code"},
             headers={"Content-Type": "application/x-www-form-urlencoded"})
    if "drive.file" not in t.get("scope", "drive.file"):
        raise DriveError("Drive access wasn't allowed: tick the Drive box on Google's screen")
    email = ""
    if t.get("id_token"):                                     # straight from Google over TLS: just read it
        try:
            import base64
            part = t["id_token"].split(".")[1]
            email = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email", "")
        except Exception:                                      # noqa: BLE001
            pass
    old = connection(root, user) or {}
    refresh = t.get("refresh_token") or old.get("refresh")
    if not refresh:
        raise DriveError("Google didn't give studio lasting access: disconnect studio in your Google account and try again")
    _save(root, user, {"refresh": refresh, "email": email, "connected": time.time(),
                       "folder": old.get("folder") if old.get("email") == email else None})
    with _lock:
        _tokens[user] = (t["access_token"], time.time() + int(t.get("expires_in", 3600)) - 60)
    ensure_folders(root, user)
    from .signup import log
    log(root, f"{user}: connected Google Drive ({email or 'unknown email'})")
    return email


def token(root, user):
    """A current access token for this customer's Drive (refreshed when needed)."""
    with _lock:
        t = _tokens.get(user)
    if t and t[1] > time.time():
        return t[0]
    c = connection(root, user)
    if not c or not c.get("refresh"):
        raise DriveError("connect Google Drive first")
    cfg = settings(root)
    try:
        r = _req("POST", TOKEN, data={"refresh_token": c["refresh"], "client_id": cfg["client_id"],
                                      "client_secret": cfg["client_secret"], "grant_type": "refresh_token"},
                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    except DriveError as e:
        if "400" in str(e) or "401" in str(e):                # revoked from their Google account
            disconnect(root, user, revoke=False)
            raise DriveError("Google Drive was disconnected: connect it again") from None
        raise
    with _lock:
        _tokens[user] = (r["access_token"], time.time() + int(r.get("expires_in", 3600)) - 60)
    return r["access_token"]


def disconnect(root, user, revoke=True):
    c = connection(root, user)
    if c and revoke and c.get("refresh"):
        try:
            _req("POST", REVOKE, data={"token": c["refresh"]}, headers={"Content-Type": "application/x-www-form-urlencoded"})
        except DriveError:
            pass
    with _lock:
        _tokens.pop(user, None)
    try:
        os.remove(_path(root, user))
    except OSError:
        pass


# ── folders: studio/, studio/uploads/, studio/<Brand> <date>/
def _folder(tok, name, parent=None):
    meta = {"name": name, "mimeType": FOLDER}
    if parent:
        meta["parents"] = [parent]
    return _req("POST", f"{API}/files?fields=id,webViewLink", tok, meta)


def _alive(tok, fid):
    try:
        f = _req("GET", f"{API}/files/{fid}?fields=id,trashed", tok)
        return not f.get("trashed")
    except DriveError:
        return False


def ensure_folders(root, user):
    """(studio folder id, uploads folder id), made in their Drive if missing (or trashed)."""
    c = connection(root, user) or {}
    tok = token(root, user)
    if not (c.get("folder") and _alive(tok, c["folder"])):
        f = _folder(tok, "studio")
        c.update(folder=f["id"], folder_url=f.get("webViewLink", ""), uploads=None)
    if not (c.get("uploads") and _alive(tok, c["uploads"])):
        c["uploads"] = _folder(tok, "uploads", c["folder"])["id"]
    _save(root, user, c)
    return c["folder"], c["uploads"]


# ── footage the customer chose (picked in Drive, or uploaded from their phone into Drive)
def describe(root, user, ids, audio=False):
    """Check each file id is a video/photo (or, audio=True, a song) this customer's Drive lets studio read."""
    tok = token(root, user)
    out = []
    for fid in ids[:60]:
        if not re.fullmatch(r"[\w-]{10,200}", fid or ""):
            raise DriveError("bad file id")
        f = _req("GET", f"{API}/files/{fid}?fields=id,name,size,mimeType,trashed", tok)
        if f.get("trashed"):
            continue
        if not (re.match(r"^audio/", f.get("mimeType", "")) if audio else MEDIA.match(f.get("mimeType", ""))):
            raise DriveError(f"{f.get('name', fid)}: not {'a song or audio file' if audio else 'a video or photo'}")
        out.append({"id": f["id"], "name": f["name"], "size": int(f.get("size") or 0), "mime": f["mimeType"]})
    if sum(x["size"] for x in out) > MAX_JOB_BYTES:
        raise DriveError(f"that's over {MAX_JOB_BYTES / 1e9:.0f} GB of footage for one video: pick fewer clips")
    return out


def _safe(name):
    n = re.sub(r"[^\w .()+-]", "_", os.path.basename(name or "")).strip(" .")[:120] or "clip"
    return n


def local_names(files):
    """The file names the clips get on this Mac (same every time, so saved edit plans keep pointing at them)."""
    out, seen = [], set()
    for f in files:
        name = _safe(f["name"])
        base, ext = os.path.splitext(name)
        k = 1
        while name.lower() in seen:
            name = f"{base}-{k}{ext}"
            k += 1
        seen.add(name.lower())
        out.append(name)
    return out


def fetch(root, user, files, dest, say=None):
    """Download the chosen clips into dest (this Mac, only for the render). Returns dest."""
    tok = token(root, user)
    os.makedirs(dest, exist_ok=True)
    for i, (f, name) in enumerate(zip(files, local_names(files)), 1):
        out = os.path.join(dest, name)
        if os.path.isfile(out) and os.path.getsize(out) == f.get("size", -1):
            continue
        if say:
            say(f"fetching footage {i}/{len(files)} from Google Drive: {name}")
        tmp = out + ".part"
        with _req("GET", f"{API}/files/{f['id']}?alt=media", tok, raw=True, timeout=120) as r, open(tmp, "wb") as w:
            shutil.copyfileobj(r, w, 1 << 20)
        os.replace(tmp, out)
    return dest


def upload(tok, path, parent, name=None):
    """Resumable upload of one file from this Mac into a Drive folder. Returns {id, webViewLink}."""
    name = name or os.path.basename(path)
    size = os.path.getsize(path)
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    start = urllib.request.Request(f"{UPLOAD}?uploadType=resumable&fields=id,webViewLink", method="POST",
                                   data=json.dumps({"name": name, "parents": [parent]}).encode(),
                                   headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                                            "X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)})
    try:
        with urllib.request.urlopen(start, timeout=60) as r:
            loc = r.headers["Location"]
    except (urllib.error.URLError, OSError) as e:
        raise DriveError(f"couldn't start the upload to Drive: {getattr(e, 'reason', e)}") from None
    with open(path, "rb") as f:
        put = urllib.request.Request(loc, data=f, method="PUT", headers={"Content-Type": mime, "Content-Length": str(size)})
        try:
            with urllib.request.urlopen(put, timeout=600) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, OSError) as e:
            raise DriveError(f"upload to Drive failed: {getattr(e, 'reason', e)}") from None


def stream(root, user, fid):
    """An open response for one of the customer's Drive files (for Share: streamed through, never saved)."""
    return _req("GET", f"{API}/files/{fid}?alt=media", token(root, user), raw=True, timeout=120)


# ── after a render: deliver to Drive, keep only light previews here
def deliver(root, user, run_dir, brand, run, say=None):
    """Upload the finished videos to studio/<Brand> <date>/ in their Drive, then swap each full-size file here for
    its 720p preview. Writes <run>/.drive.json. Safe to run again (skips what's already delivered)."""
    from . import preview
    tok = token(root, user)
    folder, _ = ensure_folders(root, user)
    rec_p = os.path.join(run_dir, ".drive.json")
    rec = json.load(open(rec_p)) if os.path.isfile(rec_p) else {}
    if not rec.get("folder") or not _alive(tok, rec["folder"]):
        stamp = re.sub(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2}).*", r"\1-\2-\3 \4.\5", run)
        f = _folder(tok, f"{brand.replace('-', ' ').title()} {stamp}", folder)
        rec.update(folder=f["id"], folder_url=f.get("webViewLink", ""), files=rec.get("files") or {})
    files = rec.setdefault("files", {})
    names = sorted(n for n in os.listdir(run_dir) if os.path.splitext(n)[1].lower() in (".mp4", ".mov")
                   and not n.startswith("."))
    for n in names:
        if n in files and files[n].get("light"):
            continue
        p = os.path.join(run_dir, n)
        if n not in files:
            if say:
                say(f"sending {n} to Google Drive")
            up = upload(tok, p, rec["folder"])
            files[n] = {"id": up["id"], "url": up.get("webViewLink", ""), "bytes": os.path.getsize(p)}
            json.dump(rec, open(rec_p, "w"))
        lite = preview.make(run_dir, n)                         # the light copy that stays on this Mac
        if lite and lite != p and os.path.isfile(lite):
            os.replace(lite, p)
            try:
                os.remove(preview.path(run_dir, n) + ".skip")
            except OSError:
                pass
        files[n]["light"] = True
        json.dump(rec, open(rec_p, "w"))
    rec["delivered"] = time.time()
    json.dump(rec, open(rec_p, "w"))
    return rec


def record(run_dir):
    p = os.path.join(run_dir, ".drive.json")
    try:
        return json.load(open(p))
    except (OSError, ValueError):
        return None
