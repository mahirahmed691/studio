"""Observability for the dashboard: metrics, structured logs, render traces, health, and an uptime watchdog.

  metrics    a small, dependency-free registry (counters, gauges, histograms) exposed at /metrics in Prometheus'
             text format. Labels are kept low-cardinality: HTTP routes are templated (/api/runs/:brand/:run).
  logs       .studio/logs/server.jsonl: one JSON object per request or event, with a request id that is also sent
             back as X-Request-Id (Cloudflare's CF-Ray is reused when present, so a tunnel hop and studio agree).
             Rotates at 5 MB, keeps 5.
  traces     each finished render job gets trace.json in Chrome's trace-event format, built from its stage events:
             open it in https://ui.perfetto.dev or chrome://tracing to see where the time went.
  health     /healthz: the process answers. /readyz: it can do work (disk, ffmpeg, writable root, worker alive).
  watchdog   `studio watchdog`: checks /readyz locally and the public address through the tunnel; after two failed
             checks in a row it pushes an alert to the admins' phones, restarts the dashboard service once, and sends
             an all-clear when it's back.
"""
import json
import os
import re
import shutil
import threading
import time
import uuid

START = time.time()
_lock = threading.Lock()


# ───────────────────────────────────────────── metrics
class Registry:
    BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
    RENDER_BUCKETS = (10, 30, 60, 120, 300, 600, 1200, 2400, 3600)

    def __init__(self):
        self.counters, self.gauges, self.hists, self.help = {}, {}, {}, {}
        self.collectors = []                                  # fn() → [(name, labels, value, help)] gauges at scrape time

    @staticmethod
    def _key(name, labels):
        return name, tuple(sorted((labels or {}).items()))

    def describe(self, name, text, kind):
        self.help[name] = (text, kind)

    def inc(self, name, labels=None, by=1.0):
        k = self._key(name, labels)
        with _lock:
            self.counters[k] = self.counters.get(k, 0.0) + by

    def set(self, name, value, labels=None):
        with _lock:
            self.gauges[self._key(name, labels)] = float(value)

    def observe(self, name, value, labels=None, buckets=None):
        k = self._key(name, labels)
        with _lock:
            h = self.hists.get(k)
            if not h:
                b = buckets or self.BUCKETS
                h = self.hists[k] = {"b": b, "c": [0] * len(b), "sum": 0.0, "n": 0}
            for i, edge in enumerate(h["b"]):
                if value <= edge:
                    h["c"][i] += 1
            h["sum"] += value
            h["n"] += 1

    @staticmethod
    def _lbl(labels, extra=None):
        items = list(labels) + list((extra or {}).items())
        if not items:
            return ""
        esc = lambda v: str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")   # noqa: E731
        return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in items) + "}"

    def render(self):
        """Prometheus text exposition format 0.0.4."""
        gauges = dict(self.gauges)
        for fn in self.collectors:
            try:
                for name, labels, value, text in fn():
                    gauges[self._key(name, labels)] = float(value)
                    self.help.setdefault(name, (text, "gauge"))
            except Exception:                                 # noqa: BLE001 — a broken collector never breaks a scrape
                pass
        out, seen = [], set()

        def head(name, kind):
            if name not in seen:
                seen.add(name)
                text, k = self.help.get(name, (name.replace("_", " "), kind))
                out.append(f"# HELP {name} {text}")
                out.append(f"# TYPE {name} {k}")
        with _lock:
            for (name, labels), v in sorted(self.counters.items()):
                head(name, "counter"); out.append(f"{name}{self._lbl(labels)} {v:g}")
            for (name, labels), v in sorted(gauges.items()):
                head(name, "gauge"); out.append(f"{name}{self._lbl(labels)} {v:g}")
            for (name, labels), h in sorted(self.hists.items()):
                head(name, "histogram")
                for edge, c in zip(h["b"], h["c"]):
                    out.append(f"{name}_bucket{self._lbl(labels, {'le': f'{edge:g}'})} {c}")
                out.append(f"{name}_bucket{self._lbl(labels, {'le': '+Inf'})} {h['n']}")
                out.append(f"{name}_sum{self._lbl(labels)} {h['sum']:.6f}")
                out.append(f"{name}_count{self._lbl(labels)} {h['n']}")
        return "\n".join(out) + "\n"


M = Registry()
M.describe("studio_http_requests_total", "HTTP requests by method, route template and status", "counter")
M.describe("studio_http_request_duration_seconds", "HTTP request latency by route template", "histogram")
M.describe("studio_renders_total", "Render jobs finished, by kind and outcome", "counter")
M.describe("studio_render_duration_seconds", "Wall time of finished render jobs", "histogram")
M.describe("studio_render_stage_seconds_total", "Time spent in each render stage", "counter")
M.describe("studio_rate_limited_total", "Requests refused by the rate limiter, by route class", "counter")
M.describe("studio_errors_total", "Unhandled errors, by where they happened", "counter")
M.describe("studio_jobs_requeued_total", "Jobs put back in the queue after a restart or a stall", "counter")

_ID = re.compile(r"^[0-9a-f]{12}$|^\d{8}-\d{6}(-draft)?$|^[0-9a-f-]{32,36}$")


def route_template(parts):
    """/api/runs/honey/20261202-010101 → /api/runs/:brand/:id. Keeps metric labels bounded whatever the URL."""
    if not parts:
        return "/"
    p0 = parts[0]
    if p0 in ("files", "thumb", "clip", "preview", "drivefile", "compare", "jobframe", "assets"):
        return f"/{p0}/…"
    if p0 != "api":
        return "/" + p0 if p0 in ("login", "signup", "privacy", "terms", "share", "manifest.webmanifest", "sw.js",
                                  "healthz", "readyz", "metrics", "favicon.ico", "icon.png", "logout") else "/:page"
    out = ["api"]
    for i, x in enumerate(parts[1:], 1):
        if i == 2 and parts[1] in ("brands", "runs", "plan", "compare", "presets"):
            out.append(":brand")
        elif _ID.match(x) or (i >= 3 and parts[1] in ("runs", "plan", "compare")):
            out.append(":id")
        elif x.isdigit():
            out.append(":n")
        elif len(out) >= 4:
            out.append("…")
            break
        else:
            out.append(x if re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", x) else ":x")
    return "/" + "/".join(out)


# ───────────────────────────────────────────── structured logs
class JsonLog:
    MAX, KEEP = 5_000_000, 5

    def __init__(self, root, name="server"):
        self.dir = os.path.join(root, ".studio", "logs")
        self.path = os.path.join(self.dir, f"{name}.jsonl")
        os.makedirs(self.dir, exist_ok=True)

    def _rotate(self):
        try:
            if os.path.getsize(self.path) < self.MAX:
                return
        except OSError:
            return
        for i in range(self.KEEP - 1, 0, -1):
            a, b = f"{self.path}.{i}", f"{self.path}.{i + 1}"
            if os.path.exists(a):
                os.replace(a, b)
        os.replace(self.path, f"{self.path}.1")

    def write(self, level="info", msg="", **kw):
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z",
               "level": level, "msg": msg, **{k: v for k, v in kw.items() if v is not None}}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with _lock:
            try:
                self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass
        return rec

    def tail(self, n=200, level=None):
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()[-n * 4:]
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if level and r.get("level") != level:
                continue
            out.append(r)
        return out[-n:]


def request_id(headers):
    """Reuse Cloudflare's ray id or a caller's X-Request-Id (sanitised); otherwise a fresh one."""
    for h in ("X-Request-Id", "CF-Ray"):
        v = (headers.get(h) or "").strip()
        if v and re.fullmatch(r"[A-Za-z0-9._-]{6,64}", v):
            return v
    return uuid.uuid4().hex[:16]


# ───────────────────────────────────────────── render traces
def trace(job, events):
    """Chrome trace-event JSON for one job: a span per stage per video, plus the whole job."""
    t0 = job.get("started") or (events[0]["t"] if events else time.time())
    open_, spans = {}, []
    for e in events:
        if "t" not in e or e.get("state") == "frame":
            continue
        k = (e.get("v") or 0, e.get("stage"))
        if e.get("state") == "start":
            open_[k] = e["t"]
        elif e.get("state") == "done" and k in open_:
            s = open_.pop(k)
            spans.append({"name": e["stage"], "cat": "stage", "ph": "X", "ts": int((s - t0) * 1e6),
                          "dur": max(1, int((e["t"] - s) * 1e6)), "pid": 1, "tid": k[0] or 0,
                          "args": {"video": k[0] or None}})
    end = job.get("ended") or (events[-1]["t"] if events else t0)
    spans.insert(0, {"name": job.get("title") or job.get("kind", "job"), "cat": "job", "ph": "X", "ts": 0,
                     "dur": max(1, int((end - t0) * 1e6)), "pid": 1, "tid": 0,
                     "args": {"id": job.get("id"), "state": job.get("state"), "brand": job.get("brand")}})
    names = [{"name": "thread_name", "ph": "M", "pid": 1, "tid": tid, "args": {"name": "job" if not tid else f"video {tid}"}}
             for tid in sorted({s["tid"] for s in spans})]
    return {"traceEvents": names + spans, "displayTimeUnit": "ms",
            "otherData": {"service": "studio", "job": job.get("id"), "version": _version()}}


def record_job(job, events, logger=None):
    """Metrics + log line + trace file for a finished job. Never raises."""
    try:
        kind, state = job.get("kind") or "render", job.get("state") or "unknown"
        M.inc("studio_renders_total", {"kind": kind, "outcome": state})
        if job.get("started") and job.get("ended"):
            M.observe("studio_render_duration_seconds", job["ended"] - job["started"], {"kind": kind},
                      buckets=Registry.RENDER_BUCKETS)
        tr = trace(job, events)
        for s in tr["traceEvents"]:
            if s.get("cat") == "stage":
                M.inc("studio_render_stage_seconds_total", {"stage": s["name"]}, s["dur"] / 1e6)
        if logger:
            logger.write("info" if state == "done" else "warn", "job finished", job=job.get("id"), kind=kind,
                         brand=job.get("brand"), state=state, seconds=round((job.get("ended") or 0) - (job.get("started") or 0), 1),
                         error=job.get("error"), attempt=job.get("attempt"))
        return tr
    except Exception:                                         # noqa: BLE001
        return None


# ───────────────────────────────────────────── health
def _version():
    try:
        from . import __version__
        return __version__
    except Exception:                                         # noqa: BLE001
        return "?"


def readiness(root, worker_alive=True, min_free_gb=0.5):
    """(ok, checks): can this dashboard do its job right now?"""
    checks = {}
    try:
        free = shutil.disk_usage(root).free / 1e9
        checks["disk"] = {"ok": free >= min_free_gb, "free_gb": round(free, 2)}
    except OSError as e:
        checks["disk"] = {"ok": False, "error": str(e)}
    checks["ffmpeg"] = {"ok": bool(shutil.which("ffmpeg"))}
    probe = os.path.join(root, ".studio", f".ready-{os.getpid()}")
    try:
        os.makedirs(os.path.dirname(probe), exist_ok=True)
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        checks["writable"] = {"ok": True}
    except OSError as e:
        checks["writable"] = {"ok": False, "error": str(e)}
    checks["worker"] = {"ok": bool(worker_alive)}
    return all(c["ok"] for c in checks.values()), checks


def liveness():
    return {"ok": True, "version": _version(), "uptime_s": int(time.time() - START), "pid": os.getpid()}


# ───────────────────────────────────────────── memory (for the job worker's guard)
def mem_available_gb():
    """Memory the OS could hand a new process right now, in GB (macOS vm_stat or Linux /proc/meminfo); None if unknown."""
    try:
        with open("/proc/meminfo") as f:
            for ln in f:
                if ln.startswith("MemAvailable:"):
                    return int(ln.split()[1]) / 1e6
    except OSError:
        pass
    try:
        import subprocess
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3).stdout
        page = int(re.search(r"page size of (\d+)", out).group(1))
        pages = sum(int(re.search(rf"{k}:\s+(\d+)", out).group(1))
                    for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable") if re.search(rf"{k}:\s+(\d+)", out))
        return pages * page / 1e9
    except Exception:                                         # noqa: BLE001
        return None


# ───────────────────────────────────────────── watchdog
def _get(url, timeout=8):
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "studio-watchdog"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(4096)
    except Exception as e:                                    # noqa: BLE001
        code = getattr(e, "code", None)
        return (code or 0), str(e).encode()[:200]


class Watchdog:
    """Two failed checks in a row = down. On the way down: push to admins, restart the service once. On the way
    back: push an all-clear with how long it was out. State lives in .studio/watchdog.json for the dashboard."""
    FAILS = 2

    def __init__(self, root, port=7860, public=None, interval=60, restart=None, notify=None, log=None):
        self.root, self.port, self.public, self.interval = root, port, public, interval
        self.restart, self.notify, self.log = restart, notify, log or JsonLog(root, "watchdog")
        self.state_path = os.path.join(root, ".studio", "watchdog.json")
        self.st = {"local": {"up": True, "fails": 0, "since": time.time(), "restarted": False},
                   "public": {"up": True, "fails": 0, "since": time.time(), "restarted": False}}

    def check(self):
        targets = {"local": f"http://127.0.0.1:{self.port}/readyz"}
        if self.public:
            targets["public"] = f"https://{self.public}/healthz"
        for name, url in targets.items():
            code, body = _get(url)
            ok = code == 200
            s = self.st[name]
            s.update(last=time.time(), code=code)
            if ok:
                if not s["up"]:
                    out = time.time() - s["since"]
                    self._alert(f"✅ studio is back ({name})", f"{url} answers again after {int(out // 60)} min {int(out % 60)} s.")
                    self.log.write("info", "recovered", target=name, down_s=round(out))
                    s.update(up=True, since=time.time(), restarted=False)
                s["fails"] = 0
                continue
            s["fails"] += 1
            self.log.write("warn", "check failed", target=name, code=code, detail=body[:160].decode("utf-8", "replace"), fails=s["fails"])
            if s["up"] and s["fails"] >= self.FAILS:
                s.update(up=False, since=time.time())
                what = "the dashboard isn't answering on this Mac" if name == "local" else \
                    f"{self.public} isn't reachable (tunnel or Cloudflare)"
                self._alert(f"🔴 studio is down ({name})", f"{what}. Code {code or 'no answer'}. Trying a restart.")
                if self.restart and not s["restarted"]:
                    s["restarted"] = True
                    try:
                        self.restart()
                        self.log.write("warn", "restarted service", target=name)
                    except Exception as e:                    # noqa: BLE001
                        self.log.write("error", "restart failed", target=name, error=str(e))
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w") as f:
                json.dump({"checked": time.time(), **self.st}, f)
        except OSError:
            pass
        return self.st

    def _alert(self, title, body):
        if self.notify:
            try:
                self.notify(title, body)
            except Exception as e:                            # noqa: BLE001
                self.log.write("error", "alert failed", error=str(e))

    def run(self, once=False):
        while True:
            self.check()
            if once:
                return self.st
            time.sleep(self.interval)
