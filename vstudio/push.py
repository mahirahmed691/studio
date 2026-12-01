"""Phone notifications when a render finishes (Web Push), with nothing extra to install.

How it works: the dashboard (installed to the home screen on iPhone, or any browser on Android/desktop) subscribes
with the browser's push service. When a job ends, this Mac sends that service an empty "wake up" message signed
with its own key (VAPID, ES256). The phone's service worker then asks the dashboard what happened
(/api/push/inbox, with the user's own sign-in) and shows it. Because the message itself is empty, no contents pass
through Apple's or Google's servers, and nothing needs encrypting.

    .studio/vapid.json   this Mac's signing key (mode 600, made on first use)
    .studio/push.json    {user: [subscriptions]}  (endpoints only go to the known push services)
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# P-256 (secp256r1)
P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A = P - 3
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)
PUSH_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", ".push.services.mozilla.com", ".push.apple.com",
              ".notify.windows.com")
MAX_SUBS = 8                                                   # per account (phones, laptops)
_lock = threading.Lock()


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    if p[0] == q[0] and (p[1] + q[1]) % P == 0:
        return None
    if p == q:
        lam = (3 * p[0] * p[0] + A) * pow(2 * p[1], -1, P) % P
    else:
        lam = (q[1] - p[1]) * pow(q[0] - p[0], -1, P) % P
    x = (lam * lam - p[0] - q[0]) % P
    return x, (lam * (p[0] - x) - p[1]) % P


def _mul(k, p=G):
    r = None
    while k:
        if k & 1:
            r = _add(r, p)
        p = _add(p, p)
        k >>= 1
    return r


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _sign(d, msg):
    """ECDSA P-256 / SHA-256, as r||s (what JWT ES256 wants)."""
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = _mul(k)[0] % N
        if not r:
            continue
        s = pow(k, -1, N) * (z + r * d) % N
        if s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def keys(root):
    """(private int, public key bytes) for this Mac, made once."""
    p = os.path.join(root, ".studio", "vapid.json")
    with _lock:
        try:
            k = json.load(open(p))
            d = int(k["d"], 16)
        except (OSError, ValueError, KeyError):
            d = secrets.randbelow(N - 1) + 1
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"d": f"{d:064x}"}, f)
            os.replace(p + ".tmp", p)
    x, y = _mul(d)
    return d, b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def public_key(root):
    return b64u(keys(root)[1])


def vapid_header(root, endpoint, contact):
    d, pub = keys(root)
    u = urllib.parse.urlparse(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": contact},
                           separators=(",", ":")).encode())
    sig = b64u(_sign(d, f"{head}.{body}".encode()))
    return f"vapid t={head}.{body}.{sig}, k={b64u(pub)}"


def allowed(endpoint):
    """Only the real push services: this Mac never posts to an address a browser made up."""
    u = urllib.parse.urlparse(endpoint or "")
    h = (u.hostname or "").lower()
    return u.scheme == "https" and any(h == s or (s.startswith(".") and h.endswith(s)) for s in PUSH_HOSTS)


# ── subscriptions
def _subs_path(root):
    return os.path.join(root, ".studio", "push.json")


def _load(root):
    try:
        return json.load(open(_subs_path(root)))
    except (OSError, ValueError):
        return {}


def _save(root, d):
    os.makedirs(os.path.dirname(_subs_path(root)), exist_ok=True)
    tmp = _subs_path(root) + "." + secrets.token_hex(4)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(tmp, _subs_path(root))


def subscribe(root, user, sub, agent=""):
    ep = (sub or {}).get("endpoint", "")
    if not allowed(ep):
        raise ValueError("that isn't a push service this studio knows")
    with _lock:
        d = _load(root)
        mine = [s for s in d.get(user, []) if s["endpoint"] != ep]
        mine.append({"endpoint": ep, "created": time.time(), "agent": (agent or "")[:80]})
        d[user] = mine[-MAX_SUBS:]
        _save(root, d)
    return len(d[user])


def unsubscribe(root, user, endpoint=None):
    with _lock:
        d = _load(root)
        d[user] = [s for s in d.get(user, []) if endpoint and s["endpoint"] != endpoint]
        _save(root, d)


def devices(root, user):
    return len(_load(root).get(user, []))


# ── what the phone shows (fetched by the service worker with the user's own sign-in)
def _inbox_path(root):
    return os.path.join(root, ".studio", "push-inbox.json")


def latest(root, user):
    try:
        notes = json.load(open(_inbox_path(root))).get(user, [])
    except (OSError, ValueError):
        notes = []
    return notes[-1] if notes and time.time() - notes[-1]["at"] < 3600 else None


def notify(root, users, title, body, url="/#/activity", contact="mailto:studio@localhost", tag=None):
    """Remember the note for each user and wake their devices (in the background). Returns how many devices."""
    users = [u for u in dict.fromkeys(users) if u]
    note = {"title": title[:80], "body": body[:160], "url": url, "at": time.time(), "tag": tag or secrets.token_hex(4)}
    with _lock:
        try:
            inbox = json.load(open(_inbox_path(root)))
        except (OSError, ValueError):
            inbox = {}
        for u in users:
            inbox[u] = (inbox.get(u, []) + [note])[-10:]
        os.makedirs(os.path.dirname(_inbox_path(root)), exist_ok=True)
        json.dump(inbox, open(_inbox_path(root), "w"))
    subs = [(u, s["endpoint"]) for u in users for s in _load(root).get(u, [])]
    if subs:
        threading.Thread(target=_send_all, args=(root, subs, contact), daemon=True).start()
    return len(subs)


def _send_all(root, subs, contact):
    gone = []
    for user, ep in subs:
        code = send(root, ep, contact)
        if code in (404, 410):                               # the phone unsubscribed or the app was removed
            gone.append((user, ep))
    if gone:
        with _lock:
            d = _load(root)
            for user, ep in gone:
                d[user] = [s for s in d.get(user, []) if s["endpoint"] != ep]
            _save(root, d)


def send(root, endpoint, contact="mailto:studio@localhost"):
    if not allowed(endpoint):
        return 0
    req = urllib.request.Request(endpoint, data=b"", method="POST", headers={
        "TTL": "86400", "Urgency": "normal", "Authorization": vapid_header(root, endpoint, contact)})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return -1


def job_done(root, job, admins, contact):
    """Who hears about a finished job: whoever started it; jobs from this Mac or the CLI go to the admins."""
    by = (job.get("meta") or {}).get("by") or ""
    users = [by] if by and by != "this mac" else list(admins) + ["this mac"]
    brand = str(job.get("brand") or "").replace("-", " ").title()
    state = job.get("state")
    run = ((job.get("result") or {}).get("out_dir") or "").rstrip("/").split("/")[-1]
    if state == "done":
        n = (job.get("result") or {}).get("ok") or (job.get("meta") or {}).get("count")
        title = f"{brand}: {n} video{'s' if n and n != 1 else ''} ready" if n else f"{brand}: ready"
        url = f"/#/watch/{urllib.parse.quote(job.get('brand') or '')}/{urllib.parse.quote(run)}" if run else "/#/"
        body = "Tap to watch them"
    elif state == "failed":
        title, body, url = f"{brand}: render failed", (job.get("error") or "open Activity for the log")[:140], "/#/activity"
    else:
        return 0
    return notify(root, users, title, body, url, contact, tag=job.get("id"))
