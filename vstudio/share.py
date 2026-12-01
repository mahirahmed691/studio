"""Client share links: one video, watchable without an account, with comments pinned to moments.

    .studio/shares.json                          {sha256(token): {brand, run, variation, file, by, created, expires}}
    .studio/comments/<brand>__<run>__<v>.json    [{id, t, text, name, via, at, resolved}]

A link opens one video only (never the library, other runs or any other file). Only the hash of its token
is stored, it expires (30 days by default), and you can revoke it. Clients can leave comments with a name;
your team sees them on the video's page, and clicking one jumps to that moment.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time

LOCK = threading.Lock()
MAX_TEXT, MAX_NAME, MAX_PER_DAY = 1000, 40, 80


def _dir(root):
    return os.path.join(root, ".studio")


def _load(p):
    try:
        with open(p) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{secrets.token_hex(4)}"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def _shares_path(root):
    return os.path.join(_dir(root), "shares.json")


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create(root, by, brand, run, variation, file, days=30, title=""):
    token = secrets.token_urlsafe(18)
    now = time.time()
    with LOCK:
        s = _load(_shares_path(root)) or {}
        s = {h: x for h, x in s.items() if x.get("expires", 0) > now}
        s[_h(token)] = {"brand": brand, "run": run, "variation": variation, "file": file, "by": by, "created": now,
                        "expires": now + max(1, min(int(days or 30), 365)) * 86400, "title": str(title or "")[:80]}
        _save(_shares_path(root), s)
    return token


def get(root, token):
    """The share behind a token, or None (unknown, expired or revoked)."""
    if not token or len(token) > 100 or not re.fullmatch(r"[\w-]+", token):
        return None
    x = (_load(_shares_path(root)) or {}).get(_h(token))
    return x if x and x.get("expires", 0) > time.time() else None


def listing(root, brand, run):
    now = time.time()
    return sorted(({"id": h[:12], **{k: x[k] for k in ("variation", "by", "created", "expires", "title") if k in x}}
                   for h, x in (_load(_shares_path(root)) or {}).items()
                   if x.get("brand") == brand and x.get("run") == run and x.get("expires", 0) > now),
                  key=lambda x: x["created"], reverse=True)


def brand_of(root, sid):
    """The brand a share id belongs to (so only people who can see that brand can turn it off)."""
    s = _load(_shares_path(root)) or {}
    hits = [x for h, x in s.items() if h.startswith(sid or "-")]
    if len(hits) != 1:
        raise KeyError(sid)
    return hits[0]["brand"]


def revoke(root, sid):
    with LOCK:
        s = _load(_shares_path(root)) or {}
        hits = [h for h in s if h.startswith(sid or "-")]
        if len(hits) != 1:
            raise KeyError(sid)
        del s[hits[0]]
        _save(_shares_path(root), s)


# ── comments
def _cpath(root, brand, run, variation):
    for part in (brand, run, variation):
        if not re.fullmatch(r"[\w.-]+", part or ""):
            raise KeyError("bad video")
    return os.path.join(_dir(root), "comments", f"{brand}__{run}__{variation}.json")


def comments(root, brand, run, variation):
    return _load(_cpath(root, brand, run, variation)) or []


def add(root, brand, run, variation, t, text, name, via):
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    name = " ".join(str(name or "").split())[:MAX_NAME] or ("client" if via == "client" else "team")
    if not text:
        raise ValueError("write a comment first")
    try:
        t = max(0.0, min(float(t or 0), 24 * 3600))
    except (TypeError, ValueError):
        t = 0.0
    p = _cpath(root, brand, run, variation)
    with LOCK:
        cs = _load(p) or []
        if via == "client" and sum(1 for c in cs if c.get("via") == "client" and c.get("at", 0) > time.time() - 86400) >= MAX_PER_DAY:
            raise ValueError("that's a lot of comments today: try again tomorrow")
        c = {"id": secrets.token_hex(4), "t": round(t, 2), "text": text, "name": name, "via": via, "at": time.time(), "resolved": False}
        cs.append(c)
        _save(p, cs)
    return c


def set_resolved(root, brand, run, variation, cid, done=True):
    p = _cpath(root, brand, run, variation)
    with LOCK:
        cs = _load(p) or []
        for c in cs:
            if c.get("id") == cid:
                c["resolved"] = bool(done)
                _save(p, cs)
                return c
    raise KeyError(cid)


def open_counts(root, brand, run):
    """{variation: unresolved comments} for a run (for the library and run page)."""
    out = {}
    d = os.path.join(_dir(root), "comments")
    if os.path.isdir(d):
        pre = f"{brand}__{run}__"
        for f in os.listdir(d):
            if f.startswith(pre) and f.endswith(".json"):
                n = sum(1 for c in (_load(os.path.join(d, f)) or []) if not c.get("resolved"))
                if n:
                    out[f[len(pre):-5]] = n
    return out
