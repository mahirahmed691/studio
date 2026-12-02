"""`studio deploy`: stage → canary → prod for the always-on dashboard, with health gates and automatic rollback.

  ./studio deploy                    the newest commit on your branch, all the way to prod (asks nothing)
  ./studio deploy <ref>              a tag, branch or commit
  ./studio deploy --soak 20          watch the canary for 20 minutes (default 10)
  ./studio deploy --percent 10       also send 10% of visitors to the canary (default: only admins who opt in)
  ./studio deploy --status           what's live, what's on canary, the last releases
  ./studio deploy --rollback         back to the version before the last deploy (health-checked)
  ./studio deploy --abort            drop the canary and stop staging

  1 stage    the new version is checked out beside the live one (.studio/releases/<sha>), its smoke tests run, and it
             starts as a second dashboard on port 7870 in staging mode: same accounts, brands and videos, but it never
             renders, tidies, backs up or opens a tunnel. Checks: /healthz reports the new version, /readyz, the app
             page, the API.
  2 canary   the live dashboard forwards requests from canary visitors to staging: admins who opt in at /canary?on=1
             (a button in System), plus --percent of everyone (sticky per browser). Renders a canary visitor starts
             still run on the live worker, so the render engine is covered by the smoke tests, the UI and API by the
             canary. studio watches the canary's 5xx rate and readiness for --soak minutes; >2% errors (over at
             least 20 requests) or a failed readiness check aborts the release.
  3 prod     the live checkout moves to the new commit (git reset --keep: your local edits survive or it refuses), the
             service restarts once no render is running, then must answer /readyz with the new version within 90 s
             and stay under 2% errors for 2 minutes. Anything else → automatic rollback to the previous commit,
             restart, verify, and a push alert to the admins.

Every step is logged to .studio/logs/deploy.jsonl and summarised in .studio/releases.json.
"""
import http.client
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time

from . import obs, ui

STAGING_PORT = 7870
STATE = (".studio", "release.json")
HISTORY = (".studio", "releases.json")
ERROR_RATE, MIN_REQUESTS = 0.02, 20
COOKIE = "studio_channel"


# ───────────────────────────────────────────── shared state (read by the live dashboard on every request)
def state_path(root):
    return os.path.join(root, *STATE)


_cache = {"t": 0.0, "v": {}}


def canary(root, ttl=2.0):
    """{port, sha, version, percent} while a canary is live, else {} (cached for ttl seconds)."""
    if time.time() - _cache["t"] > ttl:
        try:
            with open(state_path(root)) as f:
                _cache["v"] = (json.load(f) or {}).get("canary") or {}
        except (OSError, ValueError):
            _cache["v"] = {}
        _cache["t"] = time.time()
    return _cache["v"]


def _write_state(root, **kw):
    p = state_path(root)
    try:
        with open(p) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.update(kw)
    st = {k: v for k, v in st.items() if v is not None}
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w") as f:
        json.dump(st, f, indent=1)
    os.replace(p + ".tmp", p)
    _cache["t"] = 0.0
    return st


def channel_for(headers, cookie_value, can):
    """'canary' or 'stable' for this request, and a cookie to set when a visitor is newly sorted into a group."""
    if not can:
        return "stable", None
    if cookie_value in ("canary", "stable"):
        return cookie_value, None
    pct = float(can.get("percent") or 0)
    if pct <= 0:
        return "stable", None
    pick = "canary" if random.random() * 100 < pct else "stable"
    return pick, f"{COOKIE}={pick}; Path=/; Max-Age=86400; SameSite=Lax; HttpOnly"


HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade"}


def proxy(handler, port, method):
    """Forward this request to the canary dashboard and stream its answer back. Returns False if it's unreachable."""
    n = int(handler.headers.get("Content-Length") or 0)
    hdrs = {k: v for k, v in handler.headers.items() if k.lower() not in HOP and k.lower() != "host"}
    hdrs["Host"] = handler.headers.get("Host", "127.0.0.1")
    hdrs["X-Studio-Channel"] = "canary"
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
        c.putrequest(method, handler.path, skip_host=True, skip_accept_encoding=True)
        for k, v in hdrs.items():
            c.putheader(k, v)
        c.endheaders()
        left = n
        while left > 0:                                       # uploads stream through in 1 MB pieces
            chunk = handler.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            c.send(chunk)
            left -= len(chunk)
        r = c.getresponse()
    except OSError:
        return False
    handler.send_response(r.status, r.reason)
    for k, v in r.getheaders():
        if k.lower() not in HOP and k.lower() not in ("x-request-id", "x-frame-options", "x-content-type-options",
                                                      "referrer-policy", "permissions-policy", "strict-transport-security",
                                                      "cross-origin-opener-policy", "cross-origin-resource-policy",
                                                      "content-security-policy", "content-security-policy-report-only"):
            handler.send_header(k, v)
    handler.send_header("X-Studio-Channel", "canary")
    handler.end_headers()                                     # the live dashboard adds its own security headers + id
    while True:
        b = r.read(1 << 16)
        if not b:
            break
        try:
            handler.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            break
    c.close()
    return True


# ───────────────────────────────────────────── helpers
def _git(root, *a, check=True):
    p = subprocess.run(["git", "-C", root, *a], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(a)}: {(p.stderr or p.stdout).strip()}")
    return p.stdout.strip()


def _get_json(port, path, timeout=5):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("GET", path, headers={"Host": "127.0.0.1"})
        r = c.getresponse()
        body = r.read()
        try:
            return r.status, json.loads(body)
        except ValueError:
            return r.status, body.decode("utf-8", "replace")
    except OSError as e:
        return 0, str(e)


def error_rate(port):
    """(requests, 5xx) seen by the dashboard on this port, from its /metrics."""
    code, text = _get_json(port, "/metrics")
    if code != 200 or not isinstance(text, str):
        return None
    total = bad = 0
    for line in text.splitlines():
        if line.startswith("studio_http_requests_total{"):
            v = float(line.rsplit(" ", 1)[1])
            if 'route="/healthz"' in line or 'route="/readyz"' in line or 'route="/metrics"' in line:
                continue
            total += v
            if 'code="5' in line:
                bad += v
    return int(total), int(bad)


def _version_at(path):
    try:
        with open(os.path.join(path, "vstudio", "__init__.py")) as f:
            for line in f:
                if line.startswith("__version__"):
                    return line.split("=")[1].strip().strip('"\'')
    except OSError:
        pass
    return "?"


def wait_ready(port, version=None, timeout=90):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        code, body = _get_json(port, "/readyz")
        last = (code, body)
        if code == 200 and (not version or (isinstance(body, dict) and body.get("version") == version)):
            return True, body
        time.sleep(1.5)
    return False, last


def _busy(root):
    for d in os.listdir(os.path.join(root, ".studio", "jobs")) if os.path.isdir(os.path.join(root, ".studio", "jobs")) else []:
        try:
            with open(os.path.join(root, ".studio", "jobs", d, "job.json")) as f:
                if json.load(f).get("state") == "running":
                    return True
        except (OSError, ValueError):
            pass
    return False


class Deploy:
    def __init__(self, root, port=7860, staging_port=STAGING_PORT, notify=None, restart=None, say=None):
        self.root, self.port, self.sport = root, port, staging_port
        self.log = obs.JsonLog(root, "deploy")
        self.notify = notify or (lambda t, b: None)
        self.restart = restart
        self.say = say or (lambda k, m: ui.step(k, m))

    # stage ────────────────────────────────────
    def stage(self, ref=None, tests=True):
        root = self.root
        branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        _git(root, "fetch", "--tags", "--quiet", check=False)
        ref = ref or f"origin/{branch}"
        sha = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
        live = _git(root, "rev-parse", "HEAD")
        wt = os.path.join(root, ".studio", "releases", sha[:12])
        if not os.path.isdir(wt):
            os.makedirs(os.path.dirname(wt), exist_ok=True)
            _git(root, "worktree", "add", "--detach", "--force", wt, sha)
        ver = _version_at(wt)
        self.say("stage", f"{sha[:8]} · v{ver} (live: {live[:8]} · v{_version_at(root)})")
        self.log.write("info", "stage", sha=sha, version=ver, live=live)
        if tests:
            from .update import SMOKE
            env = dict(os.environ, PYTHONPATH=wt, STUDIO_PLAIN="1")
            env.pop("STUDIO_ROOT", None)
            p = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "-q", *SMOKE, "tests.test_obs", "tests.test_security"],
                               cwd=wt, env=env, capture_output=True, text=True, timeout=900)
            if p.returncode != 0:
                raise DeployError("stage", "the new version's tests failed", (p.stderr or p.stdout).strip().splitlines()[-4:])
            self.say("tests", "passed")
        self.stop_staging()
        os.makedirs(os.path.join(root, ".studio", "logs"), exist_ok=True)
        env = dict(os.environ, PYTHONPATH=wt, STUDIO_ROOT=root, STUDIO_STAGING="1", STUDIO_PLAIN="1", PYTHONUNBUFFERED="1")
        out = open(os.path.join(root, ".studio", "logs", "staging.out"), "w")
        proc = subprocess.Popen([sys.executable, "-m", "vstudio", "serve", "--no-open", "--port", str(self.sport)],
                                cwd=wt, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        _write_state(root, staging={"pid": proc.pid, "port": self.sport, "sha": sha, "version": ver, "path": wt, "at": time.time()})
        ok, body = wait_ready(self.sport, ver, timeout=60)
        if not ok:
            self.stop_staging()
            raise DeployError("stage", "staging didn't come up ready", [str(body)[:300]])
        for path, want in (("/", "text/html"), ("/api/state", "json"), ("/healthz", "json")):
            code, b = _get_json(self.sport, path)
            if code != 200:
                self.stop_staging()
                raise DeployError("stage", f"staging {path} answered {code}", [str(b)[:200]])
        self.say("staging", f"ready on 127.0.0.1:{self.sport} · v{ver}")
        return {"sha": sha, "version": ver, "path": wt, "live": live}

    def stop_staging(self):
        st = _read(self.root).get("staging") or {}
        pid = st.get("pid")
        if pid:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        _write_state(self.root, staging=None, canary=None)

    # canary ───────────────────────────────────
    def canary(self, rel, percent=0.0, soak_min=10.0, poll=15.0):
        _write_state(self.root, canary={"port": self.sport, "sha": rel["sha"], "version": rel["version"],
                                        "percent": percent, "since": time.time()})
        who = "admins who opt in at /canary?on=1" + (f" + {percent:g}% of visitors" if percent else "")
        self.say("canary", f"live for {who} · watching {soak_min:g} min")
        self.log.write("info", "canary start", sha=rel["sha"], percent=percent, soak_min=soak_min)
        end = time.time() + soak_min * 60
        base = error_rate(self.sport) or (0, 0)
        seen = (0, 0)
        while time.time() < end:
            time.sleep(poll)
            code, _ = _get_json(self.sport, "/readyz")
            if code != 200:
                raise DeployError("canary", f"the canary stopped being ready (HTTP {code})")
            er = error_rate(self.sport)
            if er:
                seen = (er[0] - base[0], er[1] - base[1])
                if seen[0] >= MIN_REQUESTS and seen[1] / seen[0] > ERROR_RATE:
                    raise DeployError("canary", f"{seen[1]} of {seen[0]} canary requests failed ({seen[1] / seen[0]:.1%})")
        self.say("canary", f"healthy · {seen[0]} request(s), {seen[1]} error(s)" + (" — little traffic, so this was mostly a health soak" if seen[0] < MIN_REQUESTS else ""))
        self.log.write("info", "canary passed", requests=seen[0], errors=seen[1])
        return seen

    # promote ──────────────────────────────────
    def promote(self, rel, watch_min=2.0, wait_render_min=30):
        root = self.root
        prev = _git(root, "rev-parse", "HEAD")
        end = time.time() + wait_render_min * 60
        while _busy(root) and time.time() < end:
            self.say("prod", "a render is running: waiting for it to finish before restarting…")
            time.sleep(20)
        if _busy(root):
            raise DeployError("prod", "a render is still running after the wait; nothing changed (run again later)")
        before = _read(root).get("previous")                  # the undo point if this release has to be undone
        _git(root, "reset", "--keep", rel["sha"])
        _reinstall(root)
        self.log.write("info", "promote", sha=rel["sha"], previous=prev)
        _write_state(root, previous=prev, live={"sha": rel["sha"], "version": rel["version"], "at": time.time()})
        try:
            self._restart_and_verify(rel["version"], watch_min)
        except DeployError as e:
            self.log.write("error", "promote failed; rolling back", error=str(e), detail=e.detail)
            self.say("prod", f"✖ {e} — rolling back to {prev[:8]}")
            self._rollback_to(prev)
            _write_state(root, previous=before)               # nothing new went live: the old undo point stands
            self.stop_staging()
            self.notify("🔴 studio deploy rolled back", f"v{rel['version']} failed on prod ({e}); back on {prev[:8]}.")
            raise DeployError("prod", f"rolled back: {e}", e.detail)
        self.stop_staging()
        self._prune()
        self.say("prod", f"live · v{rel['version']} ({rel['sha'][:8]}) · undo: ./studio deploy --rollback")
        return prev

    def _restart_and_verify(self, version, watch_min):
        if not self.restart:
            raise DeployError("prod", "no service to restart: run the dashboard as a service (./studio serve --tunnel --install)")
        try:
            self.restart()
        except DeployError:
            raise
        except Exception as e:                                # noqa: BLE001 — any failure here means roll back
            raise DeployError("prod", f"restart failed: {type(e).__name__}: {e}")
        ok, body = wait_ready(self.port, version, timeout=90)
        if not ok:
            raise DeployError("prod", "the live dashboard didn't come back ready on the new version", [str(body)[:300]])
        base = error_rate(self.port) or (0, 0)
        end = time.time() + watch_min * 60
        while time.time() < end:
            time.sleep(10)
            if _get_json(self.port, "/readyz")[0] != 200:
                raise DeployError("prod", "the live dashboard stopped being ready")
            er = error_rate(self.port)
            if er:
                t, b = er[0] - base[0], er[1] - base[1]
                if t >= MIN_REQUESTS and b / t > ERROR_RATE:
                    raise DeployError("prod", f"{b} of {t} requests failed after the switch")

    def _rollback_to(self, sha):
        _git(self.root, "reset", "--keep", sha)
        _reinstall(self.root)
        _write_state(self.root, live={"sha": sha, "version": _version_at(self.root), "at": time.time()})
        if self.restart:
            try:
                self.restart()
            except Exception as e:                            # noqa: BLE001
                self.log.write("error", "rollback restart failed", error=str(e))
            ok, _ = wait_ready(self.port, None, timeout=90)
            self.say("rollback", "back and ready" if ok else "rolled back, but it isn't answering yet: check ./studio watchdog --once")

    def rollback(self):
        prev = _read(self.root).get("previous")
        if not prev:
            raise DeployError("rollback", "no previous release recorded")
        cur = _git(self.root, "rev-parse", "HEAD")
        self._rollback_to(prev)
        _write_state(self.root, previous=cur)
        self.log.write("warn", "manual rollback", to=prev, from_=cur)
        return prev

    def _prune(self, keep=3):
        d = os.path.join(self.root, ".studio", "releases")
        if not os.path.isdir(d):
            return
        dirs = sorted((os.path.join(d, x) for x in os.listdir(d)), key=os.path.getmtime)
        for x in dirs[:-keep]:
            _git(self.root, "worktree", "remove", "--force", x, check=False)
            shutil.rmtree(x, ignore_errors=True)
        _git(self.root, "worktree", "prune", check=False)


class DeployError(Exception):
    def __init__(self, stage, msg, detail=None):
        super().__init__(msg)
        self.stage, self.detail = stage, list(detail or [])


def _read(root):
    try:
        with open(state_path(root)) as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _reinstall(root):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", root], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def history(root, entry=None):
    p = os.path.join(root, *HISTORY)
    try:
        with open(p) as f:
            h = json.load(f)
    except (OSError, ValueError):
        h = []
    if entry:
        h = (h + [entry])[-30:]
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump(h, f, indent=1)
    return h


def status(root):
    st = _read(root)
    return {"live": st.get("live") or {"sha": _git(root, "rev-parse", "HEAD", check=False), "version": _version_at(root)},
            "previous": st.get("previous"), "staging": st.get("staging"), "canary": st.get("canary"),
            "history": history(root)[-8:]}
