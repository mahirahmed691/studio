"""Security for the public dashboard: response headers, a Content Security Policy, and per-visitor rate limits.

Headers on every response
  HSTS (only when the request arrived over HTTPS through the tunnel), nosniff, no framing, a strict referrer policy,
  a Permissions-Policy that switches off camera/location/payment/USB, and cross-origin isolation for windows.

Content Security Policy
  The pages use inline scripts and onclick handlers, so 'unsafe-inline' stays; what the policy buys is everything
  else: scripts, frames and connections only to studio itself and the two services it really uses (Google Drive's
  picker/upload, Cloudflare Turnstile on the sign-in page), no plugins, no <base> hijack, no being framed, forms only
  post to studio. Rolled out safely: a small core is always enforced; the full policy runs report-only by default
  and every violation lands in .studio/logs/server.jsonl ("csp violation"). Once that's quiet:
      studio.toml  [security]  csp = "enforce"        (or "off" to drop the full policy)

Rate limits (token buckets, per visitor IP as Cloudflare reports it; people on this Mac are never limited)
  auth     sign-in, sign-up, password reset, invites      10 / min
  upload   file and music uploads                         40 / min
  write    every other POST/PUT                          120 / min
  read     GET /api/…                                    600 / min  (the dashboard polls every 2.5 s: ~25 / min a tab)
  Files, thumbnails and video ranges aren't limited: a single video seek can be dozens of requests.
"""
import os
import threading
import time

CORE = "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'"
FULL = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline' https://apis.google.com https://challenges.cloudflare.com",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",
    "media-src 'self' blob:",
    "font-src 'self' data:",
    "connect-src 'self' https://www.googleapis.com https://content.googleapis.com",
    "frame-src https://docs.google.com https://drive.google.com https://accounts.google.com https://challenges.cloudflare.com",
    "worker-src 'self'", "manifest-src 'self'",
    CORE,
])


def csp_mode(root):
    m = os.environ.get("STUDIO_CSP", "")
    if not m:
        try:
            import tomllib
            with open(os.path.join(root, "studio.toml"), "rb") as f:
                m = str((tomllib.load(f).get("security") or {}).get("csp", ""))
        except (OSError, ValueError, ImportError):
            m = ""
    return m if m in ("enforce", "report", "off") else "report"


def is_https(headers):
    return headers.get("X-Forwarded-Proto") == "https" or '"https"' in (headers.get("CF-Visitor") or "")


def headers(req_headers, mode="report", html=False):
    out = [("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
           ("Referrer-Policy", "strict-origin-when-cross-origin"),
           ("Permissions-Policy", "camera=(), geolocation=(), payment=(), usb=(), interest-cohort=()"),
           ("Cross-Origin-Opener-Policy", "same-origin-allow-popups"),
           ("Cross-Origin-Resource-Policy", "same-origin")]
    if is_https(req_headers):
        out.append(("Strict-Transport-Security", "max-age=31536000"))
    if html:
        if mode == "enforce":
            out.append(("Content-Security-Policy", FULL))
        else:
            out.append(("Content-Security-Policy", CORE))
            if mode == "report":
                out.append(("Content-Security-Policy-Report-Only", FULL + "; report-uri /api/csp-report"))
    return out


# ───────────────────────────────────────────── rate limits
LIMITS = {"auth": (10, 60), "upload": (40, 60), "write": (120, 60), "read": (600, 60)}   # (tokens, per seconds)
AUTH = {("api", "login"), ("api", "signup"), ("api", "setup"), ("api", "reset"), ("api", "invite"), ("api", "invites")}


def classify(method, parts):
    """Which bucket a request draws from, or None for unlimited (pages, files, health)."""
    if not parts or parts[0] != "api":
        return None
    if tuple(parts[:2]) in AUTH:
        return "auth"
    if parts[1:2] == ["csp-report"]:
        return "write"
    if method == "PUT" or parts[1:2] in (["upload"], ["uploads"], ["music"]) and method != "GET":
        return "upload"
    return "write" if method in ("POST", "PUT", "DELETE") else "read"


class RateLimiter:
    def __init__(self, limits=None, clock=time.monotonic):
        self.limits, self.clock = dict(limits or LIMITS), clock
        self.b = {}
        self.lock = threading.Lock()

    def take(self, key, cls):
        """(allowed, retry_after_seconds)."""
        cap, per = self.limits[cls]
        rate = cap / per
        now = self.clock()
        with self.lock:
            tokens, last = self.b.get((key, cls), (cap, now))
            tokens = min(cap, tokens + (now - last) * rate)
            if tokens >= 1:
                self.b[(key, cls)] = (tokens - 1, now)
                ok, wait = True, 0
            else:
                self.b[(key, cls)] = (tokens, now)
                ok, wait = False, max(1, int((1 - tokens) / rate + 0.999))
            if len(self.b) > 20000:                               # forget idle visitors
                cut = now - 600
                self.b = {k: v for k, v in self.b.items() if v[1] > cut}
        return ok, wait
