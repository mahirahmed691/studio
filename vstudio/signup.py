"""Public sign-up: anyone with the link can make a customer account, after a bot check and an emailed code.

    ./studio signup setup        Turnstile keys + the email account codes are sent from (asked for, saved in studio.toml)
    ./studio signup test you@x   send a test email
    ./studio signup on | off     open / close sign-up (off by default; existing accounts keep working)

Flow: /signup → username, email, password + Cloudflare Turnstile → a 6-digit code is emailed (15 min, 5 tries)
→ the code makes the account (a customer: own workspace, paywall) and signs them in. The password is hashed
before it's held, so a pending sign-up never stores it as text. "Forgot password" works the same way.

Nobody learns whether an email has an account: sign-up and reset answer the same either way (an existing email
gets a "you already have an account" mail instead of a code).
"""
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import ssl
import threading
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage

from . import auth

CODE_MINUTES, CODE_TRIES = 15, 5
PER_IP_HOUR, PER_EMAIL_HOUR = 6, 3
TURNSTILE_VERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_lock = threading.Lock()
_hits = {}                                                     # rate limits: key -> [timestamps]


class SignupError(ValueError):
    pass


def settings(root):
    from .llm import section
    s = section(root, "signup")
    return {"open": bool(s.get("open")), "turnstile_site": str(s.get("turnstile_site") or ""),
            "turnstile_secret": str(s.get("turnstile_secret") or ""), "smtp_host": str(s.get("smtp_host") or ""),
            "smtp_port": int(s.get("smtp_port") or 587), "smtp_user": str(s.get("smtp_user") or ""),
            "smtp_password": str(s.get("smtp_password") or ""), "smtp_from": str(s.get("smtp_from") or s.get("smtp_user") or ""),
            "upload_gb": float(s.get("upload_gb") or 0) or None}


def ready(cfg):
    """What's missing before sign-up can open ([] when nothing)."""
    miss = []
    if not (cfg["turnstile_site"] and cfg["turnstile_secret"]):
        miss.append("Turnstile keys")
    if not (cfg["smtp_host"] and cfg["smtp_user"] and cfg["smtp_password"]):
        miss.append("an email account to send codes from")
    return miss


def is_open(root):
    cfg = settings(root)
    return cfg["open"] and not ready(cfg)


# ── outside services
def turnstile_ok(cfg, token, ip=""):
    if not token or len(token) > 4096:
        return False
    data = urllib.parse.urlencode({"secret": cfg["turnstile_secret"], "response": token, "remoteip": ip}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(TURNSTILE_VERIFY, data=data), timeout=10) as r:
            return bool(json.loads(r.read()).get("success"))
    except (OSError, ValueError):
        return False


def send_mail(cfg, to, subject, body):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = cfg["smtp_from"], to, subject
    m.set_content(body)
    ctx = ssl.create_default_context()
    host, port = cfg["smtp_host"], cfg["smtp_port"]
    step = f"connecting to {host}:{port}"
    try:
        s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)
        with s:
            if port != 465:
                step = "starting encryption (STARTTLS)"
                s.starttls(context=ctx)
            step = f"signing in as {cfg['smtp_user']}"
            if not cfg["smtp_password"]:
                raise smtplib.SMTPAuthenticationError(535, b"no password saved")
            s.login(cfg["smtp_user"], cfg["smtp_password"])
            step = "sending"
            s.send_message(m)
    except smtplib.SMTPAuthenticationError as e:
        raise MailError(f"{step}: wrong login ({e.smtp_code}). For Gmail use an app password "
                        "(myaccount.google.com/apppasswords), not your normal password") from None
    except (smtplib.SMTPException, OSError) as e:
        hint = (" Something on this network is blocking it: turn off any VPN / antivirus email scanning, "
                "or try port 465 (./studio signup setup)." if "connecting" in step or "encryption" in step else "")
        raise MailError(f"{step}: {type(e).__name__}: {e}.{hint}") from None


class MailError(OSError):
    pass


# ── pending codes (.studio/pending.json, mode 600: only hashes)
def _path(root):
    return os.path.join(root, ".studio", "pending.json")


def _load(root):
    try:
        with open(_path(root)) as f:
            return {k: v for k, v in json.load(f).items() if v.get("expires", 0) > time.time()}
    except (OSError, ValueError):
        return {}


def _save(root, d):
    os.makedirs(os.path.dirname(_path(root)), exist_ok=True)
    tmp = _path(root) + "." + secrets.token_hex(4)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(tmp, _path(root))


def _key(purpose, email):
    return hashlib.sha256(f"{purpose}:{email}".encode()).hexdigest()


def _code_hash(code, salt):
    return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def _limit(*keys):
    now = time.time()
    with _lock:
        for k, cap in keys:
            ts = [t for t in _hits.get(k, []) if now - t < 3600]
            if len(ts) >= cap:
                raise SignupError("too many tries from here: wait an hour and try again")
            _hits[k] = ts + [now]


def _email(e):
    e = (e or "").strip().lower()
    if not auth.EMAIL.match(e):
        raise SignupError("that email address doesn't look right")
    return e


def _gate(root, ip, turnstile, email):
    cfg = settings(root)
    if not cfg["open"] or ready(cfg):
        raise SignupError("sign-up isn't open right now")
    _limit((f"ip:{ip}", PER_IP_HOUR), (f"email:{email}", PER_EMAIL_HOUR))
    if not turnstile_ok(cfg, turnstile, ip):
        raise SignupError("the bot check didn't pass: reload the page and try again")
    return cfg


def _new_code(root, purpose, email, extra):
    code = f"{secrets.randbelow(10 ** 6):06d}"
    salt = secrets.token_hex(8)
    with _lock:
        d = _load(root)
        d[_key(purpose, email)] = {"purpose": purpose, "email": email, "salt": salt, "code": _code_hash(code, salt),
                                   "tries": 0, "expires": time.time() + CODE_MINUTES * 60, **extra}
        _save(root, d)
    return code


def _take(root, purpose, email, code):
    """The pending entry if the code is right (and it's then used up). Wrong codes count; 5 and it's gone."""
    k = _key(purpose, email)
    with _lock:
        d = _load(root)
        p = d.get(k)
        if not p:
            raise SignupError("that code has expired: ask for a new one")
        if not hmac.compare_digest(p["code"], _code_hash(str(code or "").strip(), p["salt"])):
            p["tries"] += 1
            if p["tries"] >= CODE_TRIES:
                del d[k]
                _save(root, d)
                raise SignupError("too many wrong codes: ask for a new one")
            _save(root, d)
            raise SignupError("that code isn't right")
        del d[k]
        _save(root, d)
        return p


def _site(base):
    return (base or "").rstrip("/")


# ── sign-up
def start(root, A, name, email, password, ip, turnstile, base=""):
    email = _email(email)
    cfg = _gate(root, ip, turnstile, email)
    name = A.check_new(name)
    auth.check_password(password or "", name)
    if A.by_email(email):                                      # same answer as a new email; they get told by mail
        send_mail(cfg, email, "studio: you already have an account",
                  "Someone (hopefully you) tried to sign up to studio with this email, but it already has an account.\n\n"
                  f"Sign in: {_site(base)}/login\nForgot your password? {_site(base)}/reset\n\n"
                  "If this wasn't you, you can ignore this email.\n")
        return {"sent": True}
    code = _new_code(root, "signup", email, {"name": name, "fields": A.password_fields(password)})
    send_mail(cfg, email, f"studio: your code is {code}",
              f"Your studio sign-up code is\n\n    {code}\n\nIt works for {CODE_MINUTES} minutes. "
              "If you didn't ask for this, ignore this email: no account is made without the code.\n")
    return {"sent": True}


def finish(root, A, email, code, ip="", agent=""):
    email = _email(email)
    _limit((f"verify:{ip}", 30))
    p = _take(root, "signup", email, code)
    A.add(p["name"], None, role="customer", email=email, fields=p["fields"])
    log(root, f"sign-up: {p['name']} <{email}> from {ip or '?'}")
    return A.session_for(p["name"], ip, agent)


# ── forgotten password
def reset_start(root, A, email, ip, turnstile, base=""):
    email = _email(email)
    cfg = _gate(root, ip, turnstile, email)
    name = A.by_email(email)
    if name:
        code = _new_code(root, "reset", email, {"name": name})
        send_mail(cfg, email, f"studio: your reset code is {code}",
                  f"Your studio password reset code is\n\n    {code}\n\nIt works for {CODE_MINUTES} minutes. "
                  "If you didn't ask for this, ignore this email: your password stays the same.\n")
    return {"sent": True}


def reset_finish(root, A, email, code, password, ip="", agent=""):
    email = _email(email)
    _limit((f"verify:{ip}", 30))
    auth.check_password(password or "", A.by_email(email) or "")   # before the code is used up
    p = _take(root, "reset", email, code)
    A.set_password(p["name"], password)                        # signs every device out
    log(root, f"password reset: {p['name']} from {ip or '?'}")
    return A.session_for(p["name"], ip, agent)


def log(root, line):
    """One line in .studio/accounts.log (and on the dashboard's console, so serve.log has it too)."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        os.makedirs(os.path.join(root, ".studio"), exist_ok=True)
        with open(os.path.join(root, ".studio", "accounts.log"), "a", encoding="utf-8") as f:
            f.write(f"{stamp}  {line}\n")
    except OSError:
        pass
    print(f"  accounts   {line}", flush=True)
