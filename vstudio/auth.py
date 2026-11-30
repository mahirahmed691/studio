"""Accounts for the dashboard, for when it's opened beyond this Mac (./studio serve --lan).

    .studio/users.json      {name: {scrypt hash + salt, admin, created, last_login}}   mode 600
    .studio/sessions.json   {sha256(token): {user, created, expires, ip, agent}}      mode 600

Passwords are stored as scrypt hashes, never as text. A session token lives only in the browser's
HttpOnly cookie, and only its SHA-256 is stored here, so a copy of this folder can't be used to log in.
Five wrong passwords in 15 minutes lock that address out for 15 minutes (by address, not by account, so
nobody can lock you out of your own account from another device). There's no public
sign-up: accounts are made with `./studio users add`, by an admin in the dashboard, with a one-time invite
link (the person picks their own username and password; 48 h by default), or once, from this Mac, when no
account exists yet.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
MIN_PASSWORD = 10
SESSION_DAYS = 30
MAX_FAILS, WINDOW, LOCKOUT = 5, 15 * 60, 15 * 60
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}                       # ~16 MB, ~50 ms: slow for guessing, fine for logging in
COOKIE = "studio_session"


class AuthError(ValueError):
    pass


class Locked(AuthError):
    pass


def _hash(password, salt, n, r, p):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def check_password(password, name=""):
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"passwords need at least {MIN_PASSWORD} characters")
    if name and name.lower() in password.lower():
        raise AuthError("the password can't contain the username")
    if len(set(password)) < 4:
        raise AuthError("that password is too easy to guess")


class Auth:
    def __init__(self, root):
        self.dir = os.path.join(root, ".studio")
        self.users_path = os.path.join(self.dir, "users.json")
        self.sessions_path = os.path.join(self.dir, "sessions.json")
        self.invites_path = os.path.join(self.dir, "invites.json")
        self.lock = threading.Lock()
        self.fails = {}                                         # key ("user:x" / "ip:y") -> [timestamps]
        self.locked_until = {}

    # storage
    def _load(self, path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save(self, path, data):
        os.makedirs(self.dir, exist_ok=True)
        tmp = f"{path}.{secrets.token_hex(4)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)

    # users
    def users(self):
        return self._load(self.users_path)

    def has_users(self):
        return bool(self.users())

    def public(self):
        return [{"name": n, "admin": bool(u.get("admin")), "created": u.get("created"), "last_login": u.get("last_login")}
                for n, u in sorted(self.users().items())]

    def add(self, name, password, admin=False):
        name = (name or "").strip().lower()
        if not NAME.match(name):
            raise AuthError("usernames are 2-32 characters: lowercase letters, numbers, . _ -")
        check_password(password, name)
        with self.lock:
            us = self.users()
            if name in us:
                raise AuthError(f"{name} already exists")
            salt = secrets.token_bytes(16)
            us[name] = {"hash": _hash(password, salt, **SCRYPT).hex(), "salt": salt.hex(), **SCRYPT,
                        "admin": bool(admin) or not us, "created": time.time(), "last_login": None}   # first account is admin
            self._save(self.users_path, us)
        return us[name]["admin"]

    def remove(self, name):
        with self.lock:
            us = self.users()
            if name not in us:
                raise KeyError(name)
            if us[name].get("admin") and sum(1 for u in us.values() if u.get("admin")) == 1:
                raise AuthError("that's the only admin: make someone else admin first")
            del us[name]
            self._save(self.users_path, us)
        self.logout_all(name)

    def set_password(self, name, password):
        check_password(password, name)
        with self.lock:
            us = self.users()
            if name not in us:
                raise KeyError(name)
            salt = secrets.token_bytes(16)
            us[name].update(hash=_hash(password, salt, **SCRYPT).hex(), salt=salt.hex(), **SCRYPT)
            self._save(self.users_path, us)
        self.logout_all(name)                                   # a new password signs every device out

    def set_admin(self, name, admin):
        with self.lock:
            us = self.users()
            if name not in us:
                raise KeyError(name)
            if not admin and us[name].get("admin") and sum(1 for u in us.values() if u.get("admin")) == 1:
                raise AuthError("that's the only admin")
            us[name]["admin"] = bool(admin)
            self._save(self.users_path, us)

    def verify(self, name, password):
        u = self.users().get(name)
        if not u:
            _hash(password, b"\0" * 16, **SCRYPT)               # same work either way: no "user exists" timing tell
            return False
        h = _hash(password, bytes.fromhex(u["salt"]), u.get("n", SCRYPT["n"]), u.get("r", 8), u.get("p", 1))
        return hmac.compare_digest(h.hex(), u["hash"])

    # brute force
    def _check_lock(self, *keys):
        now = time.time()
        for k in keys:
            if self.locked_until.get(k, 0) > now:
                raise Locked(f"too many wrong passwords — try again in {int((self.locked_until[k] - now) // 60) + 1} min")

    def _fail(self, *keys):
        now = time.time()
        for k in keys:
            ts = [t for t in self.fails.get(k, []) if now - t < WINDOW] + [now]
            self.fails[k] = ts
            if len(ts) >= MAX_FAILS:
                self.locked_until[k] = now + LOCKOUT
                self.fails[k] = []

    # invites: one-time links that let someone choose their own username and password
    def invite(self, by, admin=False, hours=48, note=""):
        """A new invite. Returns the token (shown once, as a link). Only its hash is stored."""
        token = secrets.token_urlsafe(24)
        now = time.time()
        hours = max(1, min(int(hours or 48), 24 * 14))
        with self.lock:
            inv = {h: i for h, i in self._load(self.invites_path).items() if i.get("expires", 0) > now}
            inv[hashlib.sha256(token.encode()).hexdigest()] = {"by": by, "admin": bool(admin), "created": now,
                                                              "expires": now + hours * 3600, "note": str(note or "")[:80]}
            self._save(self.invites_path, inv)
        return token

    def invites(self):
        now = time.time()
        return sorted(({"id": h[:12], "by": i.get("by"), "admin": bool(i.get("admin")), "note": i.get("note", ""),
                        "created": i.get("created"), "expires": i.get("expires")}
                       for h, i in self._load(self.invites_path).items() if i.get("expires", 0) > now),
                      key=lambda i: i["created"], reverse=True)

    def revoke(self, iid):
        with self.lock:
            inv = self._load(self.invites_path)
            hits = [h for h in inv if h.startswith(iid or "-")]
            if len(hits) != 1:
                raise KeyError(iid)
            del inv[hits[0]]
            self._save(self.invites_path, inv)

    def check_invite(self, token, ip=""):
        """The invite behind a link {by, admin, expires}, or None. Bad tokens count as failed sign-ins."""
        if not token or len(token) > 100:
            return None
        with self.lock:
            self._check_lock(f"ip:{ip}")
        i = self._load(self.invites_path).get(hashlib.sha256(token.encode()).hexdigest())
        if not i or i.get("expires", 0) < time.time():
            with self.lock:
                self._fail(f"ip:{ip}")
            return None
        return {"by": i.get("by"), "admin": bool(i.get("admin")), "expires": i["expires"], "note": i.get("note", "")}

    def join(self, token, name, password, ip="", agent=""):
        """Use an invite: make the account, burn the invite, sign them in. Returns a session token."""
        inv = self.check_invite(token, ip)
        if not inv:
            raise AuthError("this invite link has expired or was already used: ask for a new one")
        h = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:                                         # burn it first: two tabs can't both use it
            all_inv = self._load(self.invites_path)
            if h not in all_inv:
                raise AuthError("this invite link was just used")
            del all_inv[h]
            self._save(self.invites_path, all_inv)
        try:
            self.add(name, password, admin=inv["admin"])
        except AuthError:
            with self.lock:                                     # a taken name or weak password: give the invite back
                all_inv = self._load(self.invites_path)
                all_inv[h] = {"by": inv["by"], "admin": inv["admin"], "created": time.time(), "expires": inv["expires"], "note": inv["note"]}
                self._save(self.invites_path, all_inv)
            raise
        return self.login(name, password, ip, agent)

    # sessions
    def login(self, name, password, ip="", agent=""):
        name = (name or "").strip().lower()
        keys = (f"user:{name}@{ip}", f"ip:{ip}")              # by address, so a stranger can't lock you out of your own account
        with self.lock:
            self._check_lock(*keys)
        if not self.verify(name, password or ""):
            with self.lock:
                self._fail(*keys)
            raise AuthError("wrong username or password")
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self.lock:
            for k in keys:
                self.fails.pop(k, None)
            ss = {h: s for h, s in self._load(self.sessions_path).items() if s.get("expires", 0) > now}
            ss[hashlib.sha256(token.encode()).hexdigest()] = {"user": name, "created": now, "expires": now + SESSION_DAYS * 86400,
                                                              "ip": ip, "agent": (agent or "")[:120]}
            self._save(self.sessions_path, ss)
            us = self.users()
            if name in us:
                us[name]["last_login"] = now
                self._save(self.users_path, us)
        return token

    def session(self, token):
        """The signed-in user {name, admin} for a cookie token, or None."""
        if not token or len(token) > 100:
            return None
        s = self._load(self.sessions_path).get(hashlib.sha256(token.encode()).hexdigest())
        if not s or s.get("expires", 0) < time.time():
            return None
        u = self.users().get(s["user"])
        return {"name": s["user"], "admin": bool(u.get("admin"))} if u else None

    def logout(self, token):
        if not token:
            return
        with self.lock:
            ss = self._load(self.sessions_path)
            if ss.pop(hashlib.sha256(token.encode()).hexdigest(), None) is not None:
                self._save(self.sessions_path, ss)

    def logout_all(self, name):
        with self.lock:
            ss = self._load(self.sessions_path)
            keep = {h: s for h, s in ss.items() if s.get("user") != name}
            if len(keep) != len(ss):
                self._save(self.sessions_path, keep)
