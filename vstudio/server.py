"""`studio serve`: the local dashboard (http://127.0.0.1:7860).

Standard library only. Binds to localhost; rejects other Host headers (DNS rebinding) and any write
without the X-Studio header (a cross-site page can't set it without a CORS preflight we never answer).
Renders run one at a time as child processes, so the dashboard and a render can't take each other down;
jobs, logs and progress live in .studio/jobs/ and survive a restart (a running job is marked interrupted).
"""
import json
import mimetypes
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html import escape as html_escape
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__, auth, billing, config, deploy, extras, obs, results, security, share, signup, storage, trash, workspace
from .util import Log, StudioError, file_key, hkey

MEDIA = {".mp4", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif"}
VIDEO = {".mp4", ".mov", ".m4v"}
SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")
def _build_id():
    """Changes whenever the dashboard code changes — tells an old running dashboard from this one."""
    import hashlib
    h = hashlib.sha1(usedforsecurity=False)
    here = os.path.dirname(__file__)
    for f in ("server.py", os.path.join("web", "index.html")):
        try:
            with open(os.path.join(here, f), "rb") as fh:
                h.update(fh.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


BUILD = _build_id()
CONFIG_ERRORS = []
WEIGHTS = {"voice": 10, "plan": 10, "edit": 30, "finish": 25, "director": 10, "formats": 15}
GROUPS = [
    ("Story", ["SUBJECT", "VOICE_STYLE", "SCRIPT_PROMPT", "CAPTION_PROMPT", "FACTS", "BANNED_WORDS", "ANGLES", "SPELLING",
               "TARGET_SECONDS", "HOOK_CANDIDATES"]),
    ("Voice", ["VOICE_ENGINE", "KOKORO_VOICE", "VOICE_SPEED", "LINE_PAUSE", "VOICE_FX", "DEAD_AIR"]),
    ("Captions & text", ["CAPTION_MODE", "CAPTION_LANG", "CAPTION_FONT", "CAPTION_FONT_HEAVY", "CAPTION_COLOR",
                         "CAPTION_HIGHLIGHT", "CAPTION_GRADIENT", "CAPTION_STYLE", "CAPTION_POSITION", "CAPTION_CASE",
                         "CAPTION_SCALE", "CAPTION_TRACKING", "TITLE_MODE", "TITLE_FONT", "HOOK_TITLE", "LABELS",
                         "ARABIC_FONT", "ARABIC_GLOSSARY"]),
    ("Edit", ["EDIT_STYLE", "FPS", "MAX_SHOT", "MIN_SHOT", "MATCH_SHOTS", "MATCH_CUTS", "MATCH_SHIFT", "VISION_MODEL", "RAMPS", "SMOOTH_SLOWMO",
              "BEAT_SYNC", "STABILIZE", "PUSH", "HERO_SLOWMO", "DIRECTOR", "SMART_CROP", "STORY_ORDER"]),
    ("Look", ["GRADE", "GRADE_STRENGTH", "LUT", "DETAIL", "DENOISE", "BEAT_FX", "TITLE_GLINT", "GLOW", "LIGHT_LEAKS", "BEAT_PUNCH", "COLOR_MATCH", "GRAIN", "GRAIN_SIZE", "VIGNETTE", "LETTERBOX"]),
    ("Sound", ["SFX", "MUSIC_AUTO", "MUSIC_MOOD", "MUSIC", "MUSIC_VOLUME", "SFX_VOLUME", "SFX_KIT_LEVEL",
               "ROOM_TONE", "LOUDNESS", "NAT_SOUND", "NAT_MAX"]),
    ("Effects (VFX)", ["VFX", "LOOK", "CAMERA_3D", "DOF", "DOF_FALLOFF", "RACK_FOCUS", "RELIGHT", "LENS", "FLARE", "TRANSITIONS",
                       "TRANSITION_MAX", "INTERPOLATE"]),
    ("Publishing", ["PACKS", "PLATFORMS", "HASHTAGS", "POST_DIR"]),
    ("Brand & formats", ["LOGO", "WATERMARK", "INTRO", "INTRO_TAGLINE", "OUTRO", "OUTRO_LINES", "OUTRO_ASSETS",
                         "CTA_TEXT", "ACCENT", "FORMATS", "SAFE_ZONES", "CROP_FOCUS"]),
]


def _now():
    return time.time()


def _read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"      # unique: two threads may save the same file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def _simple(name):
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name and not name.startswith(".")


def hkey_path(p):
    import hashlib
    st = os.stat(p)
    return hashlib.sha1(f"{os.path.realpath(p)}|{st.st_size}|{int(st.st_mtime)}".encode(), usedforsecurity=False).hexdigest()[:16]


def library_roots(root, extra=()):
    """Where finished runs live: this install's output/ first, then studio.toml [library] extra, then --library."""
    roots = [os.path.join(root, "output")]
    try:
        import tomllib
        st = os.path.join(root, "studio.toml")
        if os.path.exists(st):
            with open(st, "rb") as f:
                roots += list(tomllib.load(f).get("library", {}).get("extra", []))
    except Exception as e:                                     # noqa: BLE001 — a bad toml shouldn't stop the dashboard
        CONFIG_ERRORS.append(f"studio.toml couldn't be read ({e}) — extra library folders ignored")
    roots += list(extra or ())
    out = []
    for r in roots:
        r = os.path.abspath(os.path.expanduser(str(r)))
        if r not in out:
            out.append(r)
    return out


def _usable(path):
    """Same bar as the scanner for photos (≥480px); videos are checked when the render scans them."""
    if os.path.splitext(path)[1].lower() in VIDEO:
        return True
    try:
        from PIL import Image
        with Image.open(path) as im:
            return min(im.size) >= 480
    except Exception:
        return os.path.splitext(path)[1].lower() == ".heic"      # Pillow can't open HEIC; the scanner converts it


_who = threading.local()                                   # the signed-in user of the request this thread serves


class Paywall(Exception):
    def __init__(self, info):
        super().__init__(billing.paywall_message(info))
        self.info = info


# ───────────────────────────────────────────────────────── jobs
class Jobs:
    """A single-worker render queue. One render at a time keeps the Mac responsive and ffmpeg fast.

    Reliability: a job interrupted by a crash or restart goes back in the queue (once); a render that writes nothing
    for STALL_MIN minutes is stopped and retried (once); a render waits for memory before it starts and runs in a
    lighter mode (no RIFE, no subject layer) when the Mac is short of it."""
    MAX_ATTEMPTS = 2
    STALL_MIN = float(os.environ.get("STUDIO_STALL_MIN", "20"))
    MEM_WAIT_GB, MEM_LOW_GB, MEM_WAIT_S = 1.0, 2.0, 180

    def __init__(self, root, worker=True):
        self.root = root
        self.dir = os.path.join(root, ".studio", "jobs")
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.proc = None
        self.on_done = None
        self.before = None                                    # before(job, log): e.g. fetch footage from Google Drive
        self.log = obs.JsonLog(root, "staging" if not worker else "server")
        self.thread = None
        if not worker:                                        # staging: jobs it accepts are run by the live worker
            return
        self._lockf = open(os.path.join(self.dir, ".worker.lock"), "w")
        try:                                              # exactly one render worker per install
            import fcntl
            fcntl.flock(self._lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            raise RuntimeError("another studio dashboard is already running renders for this folder")
        for j in self.all():                              # a restart interrupts whatever was running: try it again, once
            if j["state"] == "running":
                if j.get("attempt", 1) < self.MAX_ATTEMPTS:
                    j.update(state="queued", attempt=j.get("attempt", 1) + 1, note="started again after a restart")
                    obs.M.inc("studio_jobs_requeued_total", {"why": "restart"})
                    self.log.write("warn", "job requeued", job=j["id"], why="restart", attempt=j["attempt"])
                else:
                    j.update(state="interrupted", ended=_now(), error="interrupted twice by a restart: start it again when ready")
                self.save(j)
        self.thread = threading.Thread(target=self._worker, daemon=True, name="render-worker")
        self.thread.start()

    def path(self, jid, name="job.json"):
        return os.path.join(self.dir, jid, name)

    def save(self, j):
        with self.lock:
            _write_json(self.path(j["id"]), j)

    def get(self, jid):
        if not re.fullmatch(r"[a-f0-9]{12}", jid or ""):
            return None
        return _read_json(self.path(jid))

    def all(self):
        out = []
        for jid in os.listdir(self.dir):
            j = _read_json(self.path(jid))
            if j:
                out.append(j)
        return sorted(out, key=lambda j: j["created"], reverse=True)

    def submit(self, kind, brand, argv, title, meta=None, prepare=None):
        """Queue a job. `prepare(job_dir, job)` writes its inputs and may edit argv — before the worker can see it."""
        jid = uuid.uuid4().hex[:12]
        u = getattr(_who, "user", None) or {}
        meta = dict(meta or {}, by=u.get("name", ""), customer=workspace.is_customer(u))
        j = {"id": jid, "kind": kind, "brand": brand, "argv": list(argv), "title": title, "state": "preparing",
             "created": _now(), "meta": meta}
        os.makedirs(os.path.join(self.dir, jid), exist_ok=True)
        if prepare:
            prepare(os.path.join(self.dir, jid), j)
        j["state"] = "queued"
        self.save(j)
        self.wake.set()
        return j

    def cancel(self, jid):
        j = self.get(jid)
        if not j:
            return None
        if j["state"] == "queued":
            j.update(state="cancelled", ended=_now())
            self.save(j)
        elif j["state"] == "running" and self.proc and self.proc.poll() is None:
            j["cancel"] = True
            self.save(j)
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                self.proc.terminate()
        return self.get(jid)

    def _next(self):
        q = [j for j in self.all() if j["state"] == "queued"]          # your own renders go before customers'
        return sorted(q, key=lambda j: (bool((j.get("meta") or {}).get("customer")), j["created"]))[0] if q else None

    def busy_for(self, name):
        return [j for j in self.all() if j["state"] in ("preparing", "queued", "running")
                and (j.get("meta") or {}).get("by") == name]

    def _worker(self):
        while True:                                       # this thread must outlive any single bad job
            try:
                j = self._next()
                if not j:
                    self.wake.wait(2.0)
                    self.wake.clear()
                    continue
                self._run(j)
            except Exception as e:                        # noqa: BLE001
                try:
                    j = self.get(j["id"]) if j else None
                    if j and j["state"] in ("queued", "running"):
                        j.update(state="failed", ended=_now(), error=f"dashboard error: {type(e).__name__}: {e}")
                        self.save(j)
                except Exception:                         # noqa: BLE001
                    pass
                time.sleep(1)

    def _run(self, j):
        jid = j["id"]
        res = self.path(jid, "result.json")
        env = dict(os.environ, STUDIO_PLAIN="1", STUDIO_NO_NOTIFY="1", PYTHONUNBUFFERED="1",
                   STUDIO_RESULT_FILE=res, STUDIO_PROGRESS_FILE=self.path(jid, "progress.jsonl"),
                   PYTHONPATH=self.root, STUDIO_ROOT=self.root)
        from . import gemini
        if (j.get("meta") or {}).get("customer") and not gemini.settings(self.root)["customers"]:
            env["STUDIO_AI"] = "local"                    # customers' footage stays off the free tier
        mem = self._wait_for_memory(j)
        if mem is not None and mem < self.MEM_LOW_GB:
            env["STUDIO_LOWMEM"] = "1"                    # the render skips RIFE and the subject layer
        j.update(state="running", started=_now(), mem_gb=round(mem, 2) if mem is not None else None)
        self.save(j)
        with open(self.path(jid, "output.log"), "w", encoding="utf-8") as out:
            if self.before:
                try:
                    self.before(j, lambda m: (out.write(m + "\n"), out.flush()))
                except Exception as e:                        # noqa: BLE001 — the job fails, the queue goes on
                    out.write(f"✖ {e}\n")
                    out.flush()
                    j.update(state="failed", ended=_now(), code=-1, error=str(e)[:300])
                    self.save(j)
                    if self.on_done:
                        try:
                            self.on_done(j)
                        except Exception:                     # noqa: BLE001
                            pass
                    return
            try:
                self.proc = subprocess.Popen([sys.executable, "-m", "vstudio", *j["argv"]], cwd=self.root, env=env,
                                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                             start_new_session=True)
                code = self._wait(jid, out)
            except OSError as e:
                out.write(f"could not start: {e}\n")
                code = -1
        self.proc = None
        j = self.get(jid) or j
        r = _read_json(res, {}) or {}
        j.update(ended=_now(), code=code, result=r)
        j["state"] = "cancelled" if j.get("cancel") else ("done" if code == 0 or r.get("ok") else "failed")
        if j.get("stalled") and not j.get("cancel"):
            j["error"] = f"stalled: no progress for {self.STALL_MIN:g} min, stopped"
            if j.get("attempt", 1) < self.MAX_ATTEMPTS:           # one more go: renders resume from their caches
                self.save(j)
                self._observe(j)
                retry = {k: v for k, v in j.items() if k in ("kind", "brand", "argv", "title", "meta")}
                n = self.submit(retry["kind"], retry["brand"], retry["argv"], retry["title"], retry.get("meta"))
                n.update(attempt=j.get("attempt", 1) + 1, note=f"retry of {jid} (it stalled)")
                self.save(n)
                obs.M.inc("studio_jobs_requeued_total", {"why": "stall"})
                self.log.write("warn", "job requeued", job=jid, retry=n["id"], why="stall")
                return
        if j["state"] == "failed":
            lines = [l.strip() for l in self.tail(jid, 40).splitlines() if l.strip()]
            key = [l for l in lines if l.startswith(("✖", "Traceback", "⚠")) or "Error" in l]
            j["error"] = (key or lines or [f"exit {code}"])[-1][:300]
        self.save(j)
        self._observe(j)
        try:
            from .util import notify
            notify(f"studio · {j['brand']}", f"{j['title']} — {j['state']}")
        except Exception:
            pass
        if self.on_done:
            try:
                self.on_done(j)                                 # phone notifications
            except Exception:                                    # noqa: BLE001 — never take the queue down
                pass

    def _wait(self, jid, out):
        """Wait for the render; stop it if neither its log nor its progress has moved for STALL_MIN minutes."""
        watch = [self.path(jid, "output.log"), self.path(jid, "progress.jsonl")]
        poll = max(0.2, min(10.0, self.STALL_MIN * 60 / 6))
        while True:
            try:
                return self.proc.wait(timeout=poll)
            except subprocess.TimeoutExpired:
                pass
            last = max([os.path.getmtime(p) for p in watch if os.path.exists(p)] or [time.time()])
            if time.time() - last > self.STALL_MIN * 60:
                j = self.get(jid) or {}
                j["stalled"] = True
                self.save(j)
                out.write(f"\n✖ no progress for {self.STALL_MIN:g} min: stopping this render\n")
                out.flush()
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                    return self.proc.wait(timeout=20)
                except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                    return self.proc.wait()

    def _wait_for_memory(self, j):
        """Hold a job back (up to MEM_WAIT_S) while the Mac has less than MEM_WAIT_GB to spare; returns what's free."""
        mem = obs.mem_available_gb()
        if mem is None or mem >= self.MEM_WAIT_GB:
            return mem
        self.log.write("warn", "waiting for memory", job=j["id"], free_gb=round(mem, 2))
        end = time.time() + self.MEM_WAIT_S
        while time.time() < end:
            time.sleep(10)
            mem = obs.mem_available_gb()
            if mem is None or mem >= self.MEM_WAIT_GB:
                break
        return mem

    def worker_alive(self):
        return STAGING or bool(self.thread and self.thread.is_alive())

    def events(self, jid):
        out, p = [], self.path(jid, "progress.jsonl")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        return out

    def _observe(self, j):
        """Metrics, a log line and trace.json (Chrome trace format) for a finished job."""
        tr = obs.record_job(j, self.events(j["id"]), self.log)
        if tr:
            try:
                _write_json(self.path(j["id"], "trace.json"), tr)
            except OSError:
                pass

    def tail(self, jid, n=60):
        p = self.path(jid, "output.log")
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])

    def progress(self, j):
        """0–100 plus the current stage, from the render's stage events."""
        ev = []
        p = self.path(j["id"], "progress.jsonl")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        ev.append(json.loads(line))
                    except ValueError:
                        pass
        frames = [e["frame"] for e in ev if e.get("state") == "frame" and isinstance(e.get("frame"), str)]
        ev = [e for e in ev if e.get("state") != "frame"]            # pictures don't move the percentage
        if j["state"] == "done":
            return {"pct": 100, "stage": "done", "v": None, "count": None, "frames": frames[-16:]}
        if not ev:
            return {"pct": 0 if j["state"] == "queued" else 2, "stage": "starting", "v": 0, "count": 0}
        count = max(1, ev[-1].get("count") or 1)
        done_w = {}
        for e in ev:
            if e.get("state") == "done" and e["stage"] in WEIGHTS and e.get("v"):
                done_w[(e["v"], e["stage"])] = WEIGHTS[e["stage"]]
        setup = 12 if any(e["stage"] == "variation" for e in ev) else 6
        per = (100 - 12) / count / 100
        pct = setup + sum(w * per for w in done_w.values())
        cur = ev[-1]
        return {"pct": round(min(99, pct), 1), "stage": cur["stage"] if cur.get("state") == "start" else cur["stage"] + " ✓",
                "v": cur.get("v"), "count": count, "events": ev[-30:], "frames": frames[-16:]}


# ───────────────────────────────────────────────────────── data
class Studio:
    def __init__(self, root, inbox=None, libraries=()):
        self.root = root
        self.inbox = os.path.abspath(os.path.expanduser(inbox or "~/Movies/studio-inbox"))
        self.jobs = Jobs(root, worker=not STAGING)
        self.jobs.on_done = self._job_done
        self.jobs.before = self._job_before
        self.uploads = os.path.join(root, ".studio", "uploads")         # default; see storage.uploads_dir()
        self.libraries = library_roots(root, libraries)
        if STAGING:                                            # housekeeping belongs to the live dashboard
            return
        try:
            trash.purge(root, trash.KEEP_DAYS)                 # the trash empties itself after a month
        except OSError:
            pass
        threading.Thread(target=self._daily_cleanup, daemon=True).start()

    def _daily_cleanup(self):
        """Failed renders to the Trash, temp files and cache over its cap deleted, and the daily backup (when a backup
        folder is set): a minute after start, then daily."""
        from . import cleanup
        time.sleep(60)
        while True:
            try:
                if not any(j.get("state") == "running" for j in self.jobs.all()):
                    cleanup.apply(self.root, cleanup.AUTO)
                    trash.purge(self.root, trash.KEEP_DAYS)
                from . import backup
                if backup.due(self.root):
                    backup.run(self.root)
                rt = _read_json(os.path.join(self.root, ".studio", "restore-test.json"), {}) or {}
                if backup.latest(self.root) and time.time() - float(rt.get("at") or 0) > 7 * 86400:
                    res = backup.verify(self.root)               # weekly: prove the newest backup restores
                    self.jobs.log.write("info" if res["ok"] else "error", "restore test", ok=res["ok"], detail=res["detail"])
                    if not res["ok"]:
                        from . import push
                        admins = [n for n, u in auth.Auth(self.root).users().items() if u.get("admin")] + [LOCAL_OWNER["name"]]
                        push.notify(self.root, admins, "⚠️ studio backup won't restore", "; ".join(res["detail"])[-150:], url="/#/system")
            except Exception:                                  # noqa: BLE001 — housekeeping never takes the dashboard down
                obs.M.inc("studio_errors_total", {"where": "maintenance"})
            time.sleep(24 * 3600)

    def _job_before(self, j, say):
        d = (j.get("meta") or {}).get("drive")
        if d:                                                 # a customer's footage: from their Drive, just for this render
            from . import gdrive
            gdrive.fetch(self.root, d["user"], d["files"], d["clips"], say)
            if d.get("music"):
                gdrive.fetch(self.root, d["user"], [d["music"]["file"]], d["music"]["dir"], say)

    def _job_after_drive(self, j):
        """A customer's render finished: finished videos to their Drive (not drafts: those are light already), keep
        light previews here, delete the footage. Runs on its own thread so uploads don't hold up the queue."""
        from . import gdrive
        d = (j.get("meta") or {}).get("drive")
        out = (j.get("result") or {}).get("out_dir")
        try:
            if j.get("state") == "done" and out and os.path.isdir(out):
                _write_json(os.path.join(out, ".drive-src.json"), {"user": d["user"], "files": d["files"], "clips": d["clips"]})
                if not (out.endswith("-draft") or (_read_json(os.path.join(out, "manifest.json"), {}) or {}).get("draft")):
                    run = os.path.basename(out)
                    gdrive.deliver(self.root, d["user"], out, j.get("brand", ""), run)
        except Exception as e:                                # noqa: BLE001 — kept here; they can retry from the run page
            from .signup import log
            log(self.root, f"{d['user']}: couldn't deliver to Drive ({e}) — kept on this Mac until it can")
        finally:
            if not any(x.get("state") in ("queued", "running", "preparing") and (x.get("meta") or {}).get("drive", {}).get("clips") == d["clips"]
                       for x in self.jobs.all() if x.get("id") != j.get("id")):
                shutil.rmtree(d["clips"], ignore_errors=True)  # the footage never stays on this Mac
                if d.get("music"):
                    shutil.rmtree(d["music"]["dir"], ignore_errors=True)

    def _job_done(self, j):
        if (j.get("meta") or {}).get("drive"):
            threading.Thread(target=self._job_after_drive, args=(j,), daemon=True).start()
        from . import push
        from .tunnel import configured
        A = auth.Auth(self.root)
        admins = [n for n, u in A.users().items() if u.get("admin")] + [LOCAL_OWNER["name"]]   # + this Mac's own browser
        host = configured(self.root)["hostname"]
        out = (j.get("result") or {}).get("out_dir")
        if j.get("state") == "done" and out and os.path.isdir(out) and not (j.get("meta") or {}).get("drive"):   # light copies for Watch
            from . import preview
            m, _ = self._manifest(out)
            preview.queue_run(out, [v.get("file") for v in (m or {}).get("variations", [])])
        push.job_done(self.root, j, admins, f"https://{host}" if host else "mailto:studio@localhost")

    def feed(self, pairs):
        out = []
        for brand, run in pairs:
            try:
                d, _ = self.locate(brand, run)
            except KeyError:
                continue
            m, _ = self._manifest(d)
            if not m:
                continue
            picked = self.picks().get(f"{brand}/{run}", [])
            for v in m.get("variations", []):
                if not v.get("file") or not os.path.isfile(os.path.join(d, v["file"])):
                    continue
                out.append({"brand": brand, "run": run, "v": v.get("variation"), "file": v["file"],
                            "cover": v.get("cover") if v.get("cover") and os.path.isfile(os.path.join(d, v["cover"])) else None,
                            "hook": v.get("hook_score"), "line": (v.get("script") or "").strip().split("\n")[0],
                            "picked": v.get("variation") in picked, "draft": bool(m.get("draft")) or run.endswith("-draft")})
        return out

    def locate(self, brand, run):
        """(run dir, library root) for brand/run — first library that has it. Names can't climb out."""
        if not _simple(brand) or not _simple(run):
            raise KeyError(f"{brand}/{run}")
        for lib in self.libraries:
            d = os.path.join(lib, brand, run)
            if os.path.isdir(d) and os.path.realpath(d).startswith(os.path.realpath(lib) + os.sep):
                return d, lib
        raise KeyError(f"{brand}/{run}")

    # brands
    def brand_names(self):
        d = os.path.join(self.root, "brands")
        return sorted(f[:-4] for f in os.listdir(d) if f.endswith(".env"))

    def brand(self, name):
        if name not in self.brand_names():
            raise KeyError(name)
        p = os.path.join(self.root, "brands", f"{name}.env")
        raw = config.parse_env(open(p, encoding="utf-8").read())
        hints = config.help_text(p)
        try:
            b = config.load_brand(self.root, name)
            values, warnings, error = b.values, b.warnings, None
        except config.ConfigError as e:
            values, warnings, error = dict(config.DEFAULTS), [], str(e)
        grouped, seen = [], set()
        for title, keys in GROUPS + [("Everything else", [k for k in config.DEFAULTS])]:
            fields = []
            for k in keys:
                if k in seen or k not in config.DEFAULTS:
                    continue
                seen.add(k)
                d = config.DEFAULTS[k]
                kind = ("choice" if k in config.CHOICES else "bool" if isinstance(d, int) and not isinstance(d, float)
                        and str(d) in ("0", "1") and k not in ("FPS", "HOOK_CANDIDATES", "GRAIN", "PUNCH_MAX", "RAMP_MAX",
                                                               "STAB_SMOOTHING", "DIRECTOR_MIN_QUALITY")
                        else "number" if isinstance(d, (int, float)) else "color" if k.endswith(("COLOR", "HIGHLIGHT"))
                        or k == "ACCENT" else "long" if k in ("SCRIPT_PROMPT", "CAPTION_PROMPT", "FACTS", "ANGLES",
                                                              "ARABIC_GLOSSARY", "OUTRO_LINES") else "text")
                fields.append({"key": k, "value": raw.get(k, ""), "effective": values.get(k), "default": d,
                               "set": k in raw, "kind": kind, "hint": hints.get(k, ""),
                               "choices": sorted(config.CHOICES[k] | (set(extras.looks(self.root)) if k == "GRADE" else set()))
                               if k in config.CHOICES else None})
            if fields:
                grouped.append({"title": title, "fields": fields})
        logo = values.get("LOGO") or ""
        return {"name": name, "groups": grouped, "warnings": warnings, "error": error, "logo": logo,
                "git": self.git_status(f"brands/{name}.env")}

    def save_brand(self, name, updates):
        if name not in self.brand_names():
            raise KeyError(name)
        bad = [k for k in updates if k not in config.DEFAULTS]
        if bad:
            raise ValueError(f"unknown setting(s): {', '.join(bad)}")
        src = os.path.join(self.root, "brands", f"{name}.env")
        with tempfile.TemporaryDirectory() as t:                  # validate on a copy first
            os.makedirs(os.path.join(t, "brands"))
            shutil.copy(src, os.path.join(t, "brands", f"{name}.env"))
            config.write_values(os.path.join(t, "brands", f"{name}.env"), updates)
            config.load_brand(t, name)                           # raises ConfigError → 400
        shutil.copy(src, src + ".bak")
        config.write_values(src, updates)
        return self.brand(name)

    def git_status(self, rel):
        try:
            p = subprocess.run(["git", "-C", self.root, "status", "--porcelain", "--", rel], capture_output=True,
                               text=True, timeout=5)
            if p.returncode != 0:
                return {"tracked": False}
            last = subprocess.run(["git", "-C", self.root, "log", "-1", "--format=%h %ar · %s", "--", rel],
                                  capture_output=True, text=True, timeout=5).stdout.strip()
            return {"tracked": True, "dirty": bool(p.stdout.strip()), "last": last}
        except (OSError, subprocess.TimeoutExpired):
            return {"tracked": False}

    def commit_brand(self, name, message):
        rel = f"brands/{name}.env"
        msg = (message or f"{name}: brand settings from the dashboard").strip()[:200]
        subprocess.run(["git", "-C", self.root, "add", "--", rel], check=True, capture_output=True)
        p = subprocess.run(["git", "-C", self.root, "commit", "-m", msg, "--", rel], capture_output=True, text=True)
        if p.returncode != 0:
            raise ValueError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout) else "commit failed")
        return self.git_status(rel)

    # runs
    def runs(self):
        out, seen = [], set()
        for lib in self.libraries:
            if not os.path.isdir(lib):
                continue
            for brand in sorted(os.listdir(lib)):
                bd = os.path.join(lib, brand)
                if not os.path.isdir(bd) or not _simple(brand):
                    continue
                for run in os.listdir(bd):
                    if (brand, run) in seen or not _simple(run) or not os.path.isdir(os.path.join(bd, run)):
                        continue
                    try:                                       # one odd folder must never blank the whole library
                        r = self._summary(lib, brand, run)
                    except Exception:                          # noqa: BLE001
                        r = None
                    if r:
                        seen.add((brand, run))
                        out.append(r)
        return sorted(out, key=lambda r: r["time"], reverse=True)

    def _manifest(self, d):
        """The run's manifest, or one made up from the video files for runs made before manifests existed."""
        m = _read_json(os.path.join(d, "manifest.json"))
        if m and isinstance(m.get("variations"), list):
            return m, os.path.getmtime(os.path.join(d, "manifest.json"))
        vids = sorted(f for f in os.listdir(d) if os.path.splitext(f)[1].lower() in VIDEO and not f.startswith("."))
        if not vids:
            return None, 0
        vs = []
        for i, f in enumerate(vids, 1):
            txt = os.path.splitext(os.path.join(d, f))[0] + ".txt"
            script = open(txt, encoding="utf-8", errors="replace").read() if os.path.exists(txt) else ""
            vs.append({"variation": f"v{i}", "file": f, "script": script, "legacy": True})
        return {"variations": vs, "legacy": True}, max(os.path.getmtime(os.path.join(d, f)) for f in vids)

    def _summary(self, lib, brand, run):
        d = os.path.join(lib, brand, run)
        m, mtime = self._manifest(d)
        if not m:
            return None
        vs = m.get("variations", [])
        ok = [v for v in vs if v.get("file") and os.path.exists(os.path.join(d, v["file"]))]
        if not ok:
            return None                                        # failed runs live in Activity, not the gallery
        scores = [v["hook_score"] for v in vs if isinstance(v.get("hook_score"), (int, float))]
        fmts = sorted({f.get("fmt") for v in vs for f in (v.get("formats") or []) if f.get("fmt")}) or ["9:16"]
        cover = next((v.get("cover") for v in ok if v.get("cover") and os.path.exists(os.path.join(d, v["cover"]))), None)
        q = lambda x: "/".join(quote(p) for p in x)
        return {"brand": brand, "run": run, "time": mtime, "draft": bool(m.get("draft")) or run.endswith("-draft"),
                "variations": len(vs), "ok": len(ok), "legacy": bool(m.get("legacy")),
                "cover": f"/files/{q([brand, run, cover])}" if cover else f"/thumb/{q([brand, run, ok[0]['file']])}",
                "best_hook": max(scores) if scores else None, "formats": fmts,
                "ready": sum(1 for v in ok if v.get("ready")),
                "lang": (m.get("settings") or {}).get("CAPTION_LANG", "en") if isinstance(m.get("settings"), dict) else "en",
                "first": (ok[0].get("script") or "").strip().split("\n")[0],
                "per_video": round(m["elapsed_seconds"] / len(ok), 1) if m.get("elapsed_seconds") else None,
                "library": "studio" if lib == self.libraries[0] else lib,
                "picked": self.picks().get(f"{brand}/{run}", [])}

    def thumb(self, brand, run, name):
        """First-frame poster for runs without a cover (cached in .studio/thumbs)."""
        d, _ = self.locate(brand, run)
        src = os.path.join(d, name)
        if not os.path.realpath(src).startswith(os.path.realpath(d) + os.sep) or not os.path.isfile(src):
            raise KeyError(name)
        out = os.path.join(self.root, ".studio", "thumbs", hkey_path(src) + ".jpg")
        if not os.path.exists(out):
            os.makedirs(os.path.dirname(out), exist_ok=True)
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", "1", "-i", src, "-frames:v", "1",
                            "-vf", "scale=360:-2", out], capture_output=True, timeout=60)
            if not os.path.exists(out):
                raise KeyError("thumbnail")
        return out

    # before / after: the raw clip next to the finished frame, same moment, same crop
    def compare_shots(self, brand, run, variation):
        """The shots of a video that can be compared: [{i, start, end, line, clip, hero}] (needs its plan file)."""
        d, _ = self.locate(brand, run)
        if not re.fullmatch(r"v\d+", variation or ""):
            raise KeyError(variation)
        plan = _read_json(os.path.join(d, f"plan-{variation}.json")) or {}
        shots = plan.get("shots") or []
        out = []
        for i, sh in enumerate(shots):
            try:
                st, en = float(sh["start"]), float(sh["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if en - st < 0.2:
                continue
            out.append({"i": i, "start": st, "end": en, "line": str(sh.get("line_text", ""))[:80], "clip": sh.get("clip", ""),
                        "hero": str(sh.get("ramp")) == "True" or float(sh.get("slow") or 1) < 1})
        return out, plan, d

    def compare(self, brand, run, variation, i, side):
        """A JPEG of shot i, before (the raw clip) or after (the finished video). Cached."""
        if side not in ("before", "after"):
            raise KeyError(side)
        shots, plan, d = self.compare_shots(brand, run, variation)
        sh = next((x for x in shots if x["i"] == int(i)), None)
        if not sh:
            raise KeyError(f"shot {i}")
        m, _ = self._manifest(d)
        v = next((x for x in m.get("variations", []) if x.get("variation") == variation and x.get("file")), None)
        if not v:
            raise KeyError(variation)
        final = os.path.join(d, v["file"])
        raw_plan = plan["shots"][sh["i"]]
        mid = (sh["start"] + sh["end"]) / 2
        timing = v.get("timing") if isinstance(v.get("timing"), dict) else {}
        info = probe_size(final)
        W, H = info if info else (540, 960)
        w = 540
        h = int(round(w * H / W / 2) * 2)
        if side == "after":
            src, t = final, float(timing.get("intro") or 0) + mid
            vf = f"scale={w}:{h}"
        else:
            clips = plan.get("clips_dir") or ""
            src = os.path.join(clips, raw_plan.get("clip", ""))
            if not clips or not os.path.isfile(src):
                raise KeyError("the original clip isn't on this Mac any more (moved or deleted)")
            t = float(raw_plan.get("src_in") or 0) + (mid - sh["start"]) * float(raw_plan.get("slow") or 1)
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        import hashlib
        key = hashlib.sha1(f"{os.path.realpath(src)}|{os.path.getmtime(src)}|{t:.3f}|{vf}".encode(), usedforsecurity=False).hexdigest()[:16]
        out = os.path.join(self.root, ".studio", "compare", key + ".jpg")
        if not os.path.exists(out):
            os.makedirs(os.path.dirname(out), exist_ok=True)
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", src,
                            "-frames:v", "1", "-vf", vf, "-q:v", "3", out], capture_output=True, timeout=60)
            if not os.path.exists(out):
                raise KeyError("couldn't read that frame")
        return out

    def run(self, brand, run):
        d, _ = self.locate(brand, run)
        m, _ = self._manifest(d)
        if not m:
            raise KeyError(f"{brand}/{run}")
        m["variations"] = [v for v in m["variations"] if not v.get("file") or os.path.exists(os.path.join(d, v["file"]))]
        for v in m.get("variations", []):
            n = str(v.get("variation", "v1")).lstrip("v")
            v["plan"] = os.path.exists(os.path.join(d, f"plan-v{n}.json"))
            ar = os.path.join(d, f"arabic-v{n}.txt")
            if os.path.exists(ar) and not v.get("arabic"):
                v["arabic"] = [l for l in open(ar, encoding="utf-8").read().splitlines() if l.strip()]
        m["review"] = os.path.exists(os.path.join(d, "review.html"))
        m["tournament"] = _read_json(os.path.join(d, "tournament.json"))
        m["results"] = [e for e in results.load(self.root, brand) if e.get("run") == run]
        m["picked"] = self.picks().get(f"{brand}/{run}", [])
        m["open_comments"] = share.open_counts(self.root, brand, run)
        dr = _read_json(os.path.join(d, ".drive.json"))
        if dr:
            m["drive"] = {"folder": dr.get("folder_url", ""), "delivered": dr.get("delivered"),
                          "files": {n: x.get("url", "") for n, x in (dr.get("files") or {}).items()}}
        elif os.path.isfile(os.path.join(d, ".drive-src.json")) and not m.get("draft"):
            m["drive"] = {"pending": True}
        return m

    # delete = move to trash (undo-able)
    def _busy(self, brand, run):
        for j in self.jobs.all():
            if j.get("state") in ("running", "queued") and j.get("brand") == brand and run in json.dumps(j):
                return j
        return None

    def delete(self, brand, run, variation=None):
        d, _ = self.locate(brand, run)
        j = self._busy(brand, run)
        if j:
            raise ValueError(f"“{j.get('title', 'a job')}” is using this run — wait for it or stop it in Activity")
        mp = os.path.join(d, "manifest.json")
        if variation and os.path.isfile(mp):
            m, _ = self._manifest(d)
            left = [v for v in m.get("variations", []) if v.get("variation") != variation
                    and v.get("file") and os.path.exists(os.path.join(d, v["file"]))]
            if left:                                           # the last video goes → the whole run goes
                item = trash.trash_variation(self.root, d, brand, run, variation, mp)
                self.set_pick(brand, run, variation, False)
                return item
        item = trash.trash_run(self.root, d, brand, run)
        p = self.picks()
        if p.pop(f"{brand}/{run}", None) is not None:
            _write_json(os.path.join(self.root, ".studio", "picks.json"), p)
        return item

    def picks(self):
        return _read_json(os.path.join(self.root, ".studio", "picks.json"), {}) or {}

    def set_pick(self, brand, run, variation, on):
        p = self.picks()
        k = f"{brand}/{run}"
        cur = set(p.get(k, []))
        (cur.add if on else cur.discard)(variation)
        p[k] = sorted(cur)
        _write_json(os.path.join(self.root, ".studio", "picks.json"), p)
        return p[k]

    def plan(self, brand, run, v):
        d, _ = self.locate(brand, run)
        p = os.path.join(d, f"plan-v{int(v)}.json")
        plan = _read_json(p)
        if not plan:
            raise KeyError("plan")
        clips_dir = plan.get("clips_dir") or ""
        clips = []
        src = _read_json(os.path.join(d, ".drive-src.json"))
        if src:                                               # in their Drive: the names they'll have once fetched
            from . import gdrive
            return {"plan": plan, "clips": sorted(gdrive.local_names(src["files"])), "clips_dir": src["clips"],
                    "clips_ok": True, "drive": True}
        if os.path.isdir(clips_dir):
            clips = sorted(f for f in os.listdir(clips_dir) if os.path.splitext(f)[1].lower() in MEDIA
                           and not f.startswith(".") and _usable(os.path.join(clips_dir, f)))
        return {"plan": plan, "clips": clips, "clips_dir": clips_dir, "clips_ok": os.path.isdir(clips_dir)}

    def rerender_plan(self, brand, run, v, shots, draft=True):
        info = self.plan(brand, run, v)
        plan = info["plan"]
        if len(shots) != len(plan["shots"]):
            raise ValueError("shot count changed — cut times follow the voice, so keep one entry per shot")
        clipset = set(info["clips"])
        for i, (old, new) in enumerate(zip(plan["shots"], shots)):
            if new.get("clip") not in clipset:
                raise ValueError(f"shot {i + 1}: '{new.get('clip')}' isn't in the clips folder")
            old["clip"] = new["clip"]
            src = new.get("src_in", "auto")
            old["src_in"] = "auto" if src in (None, "", "auto") else max(0.0, float(src))
            old["ramp"] = bool(new.get("ramp"))
            old["slow"] = max(1.0, min(4.0, float(new.get("slow") or 1.0)))
        d, _ = self.locate(brand, run)
        stamp = time.strftime("%H%M%S")
        out = os.path.join(d, f"plan-v{int(v)}-edit-{stamp}.json")
        _write_json(out, plan)
        argv = ["render", brand, info["clips_dir"], "--use-plan", out, "--no-open"] + (["--draft"] if draft else [])
        meta = {"from": f"{brand}/{run}", "variation": f"v{v}"}
        if info.get("drive"):
            os.makedirs(info["clips_dir"], exist_ok=True)
            meta["drive"] = _read_json(os.path.join(d, ".drive-src.json"))
        return self.jobs.submit("re-render", brand, argv, f"{brand} · re-cut v{v} of {run}", meta)

    def recaption(self, brand, run, v, req):
        """A new version of one video with different captions: look, position, size, wording, emphasis. Renders from
        the saved plan, so every shot comes from the cache and only the captions and finishing are redone."""
        from . import caplooks
        info = self.plan(brand, run, v)
        p = info["plan"]
        d, _ = self.locate(brand, run)
        look = req.get("look")
        if look not in caplooks.LOOKS:
            raise ValueError("pick a caption look")
        words, lines = p["voice"]["words"], p["voice"]["lines"]
        texts = req.get("lines")
        if isinstance(texts, list) and len(texts) == len(lines):        # edited wording, timed to its line
            new_words = []
            for ln, txt in zip(lines, texts):
                txt = " ".join(str(txt or "").split())[:300]
                old = [w for w in words if ln["start"] - 0.05 <= w["start"] <= ln["end"] + 0.05]
                toks = txt.split()
                if toks and len(toks) == len(old):
                    new_words += [dict(w, text=t) for w, t in zip(old, toks)]
                elif toks:
                    span = max(0.3, ln["end"] - ln["start"])
                    weights = [len(t) + 2 for t in toks]
                    t0 = ln["start"]
                    for t, wgt in zip(toks, weights):
                        dd = span * wgt / sum(weights)
                        new_words.append({"text": t, "start": round(t0, 3), "end": round(t0 + dd * 0.9, 3)})
                        t0 += dd
                ln["text"] = txt
            words = new_words
            p["voice"]["words"], p["voice"]["lines"] = words, lines
        pos = req.get("position") if req.get("position") in ("low", "midlow", "mid", "high") else None
        try:
            scale = max(0.6, min(1.5, float(req.get("scale")))) if req.get("scale") else None
        except (TypeError, ValueError):
            scale = None
        emph = req.get("emphasis")
        emph = emph if isinstance(emph, list) and len(emph) == len(lines) else [[] for _ in lines]
        idx = caplooks.emphasis_indices(words, lines, [[str(w) for w in (x or [])][:3] for x in emph])
        p["captions"] = {"look": look, "position": pos, "scale": scale, "emphasis": idx,
                         "words": [words[i]["text"] for i in idx], "by": "you", "why": "edited in the caption editor"}
        stamp = time.strftime("%H%M%S")
        out = os.path.join(d, f"plan-v{int(v)}-captions-{stamp}.json")
        _write_json(out, p)
        argv = ["render", brand, info["clips_dir"], "--use-plan", out, "--no-open", "--no-direct"]
        m, _ = self._manifest(d)
        if (m or {}).get("draft") or run.endswith("-draft"):
            argv.append("--draft")
        meta = {"from": f"{brand}/{run}", "variation": f"v{v}", "captions": look}
        if info.get("drive"):
            os.makedirs(info["clips_dir"], exist_ok=True)
            meta["drive"] = _read_json(os.path.join(d, ".drive-src.json"))
        return self.jobs.submit("re-caption", brand, argv, f"{brand} · new captions on v{v} ({caplooks.LOOKS[look]['label']})", meta)

    def make_final(self, brand, run, variations=None, hq=False):
        """Re-render a draft at full quality from its saved plans: same scripts, voice, shots and settings."""
        d, _ = self.locate(brand, run)
        m, _ = self._manifest(d)
        if not m or m.get("legacy"):
            raise ValueError("this run has no saved plans to finish from")
        vs = [v for v in m["variations"] if v.get("file")]
        if variations:
            vs = [v for v in vs if v["variation"] in set(variations)]
        plans = [(v["variation"], os.path.join(d, f"plan-{v['variation']}.json")) for v in vs]
        plans = [(n, p) for n, p in plans if os.path.exists(p)]
        if not plans:
            raise ValueError("no saved plans for those videos — re-render them with ./studio render")
        clips_dir = (_read_json(plans[0][1]) or {}).get("clips_dir") or ""
        src = _read_json(os.path.join(d, ".drive-src.json"))
        if src:                                               # footage lives in their Drive: fetched again for this render
            clips_dir = src["clips"]
            os.makedirs(clips_dir, exist_ok=True)
        elif not os.path.isdir(clips_dir):
            raise ValueError(f"the clips folder is gone: {clips_dir}")
        st = m.get("settings") or {}
        argv = ["render", brand, clips_dir, "--use-plan", "", "--no-open", "--no-direct"]   # the approved cut, as is
        if hq:
            argv.append("--hq")
        extra = [f for f in str(st.get("FORMATS", "9:16")).replace(" ", "").split(",") if f and f != "9:16"]
        if extra:
            argv += ["--formats", ",".join(extra)]
        for flag, key in (("--lang", "CAPTION_LANG"), ("--sfx", "SFX"), ("-c", "CAPTION_MODE"), ("--look", "LOOK"),
                          ("--vfx", "VFX")):
            if st.get(key) not in (None, ""):
                argv += [flag, str(st[key])]
        if st.get("INTRO") == "off":
            argv.append("--no-intro")
        if st.get("OUTRO") == "off":
            argv.append("--no-outro")
        names = ", ".join(n for n, _ in plans)
        meta = {"from": f"{brand}/{run}", "variations": [n for n, _ in plans]}
        if src:
            meta["drive"] = src
        def prepare(jd, job):
            pd = os.path.join(jd, "plans")
            os.makedirs(pd, exist_ok=True)
            for i, (_, p) in enumerate(plans, 1):                 # renumbered: the render reads plan-v1…vN
                shutil.copy(p, os.path.join(pd, f"plan-v{i}.json"))
            job["argv"][4] = pd
        return self.jobs.submit("final", brand, argv, f"{brand} · {'best-quality ' if hq else ''}final of {names} ({run})", meta, prepare)

    # renders
    # ── scenes page: a photo → a moving scene, with the cut-out checked first
    def _scene_photo(self, req):
        if not re.fullmatch(r"[a-f0-9]{12}", str(req.get("upload") or "")):
            raise ValueError("upload the photo first")
        d = storage.session_dir(self.root, req["upload"], create=False)
        name = os.path.basename(str(req.get("name") or ""))
        p = os.path.join(d, name)
        if not name or os.path.splitext(name)[1].lower() not in (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp") \
                or not os.path.isfile(p):
            raise ValueError("pick a photo (jpg, png or heic)")
        return p

    @staticmethod
    def _scene_point(req):
        pt = req.get("point")
        if isinstance(pt, (list, tuple)) and len(pt) == 2:
            x, y = float(pt[0]), float(pt[1])
            if 0 <= x <= 1 and 0 <= y <= 1:
                return (round(x, 4), round(y, 4))
        return None

    def scene_cut(self, req):
        """Show what would be cut out of the photo (and let a tap fix it), before spending minutes on a scene."""
        from . import productcut
        photo = self._scene_photo(req)
        product = re.sub(r"\s+", " ", str(req.get("product") or "")).strip()[:60]
        pt = self._scene_point(req)
        cache = os.path.join(self.root, ".cache")
        log = Log(os.path.join(self.root, ".studio", "scene-cut.log"))
        key = hkey(file_key(photo), product.lower(), list(pt or []), productcut.sam_ready(self.root), 2)
        out = os.path.join(self.root, ".studio", "scenecut", key + ".jpg")
        meta = out[:-4] + ".json"
        if not os.path.exists(out):
            try:
                rgb, a, info = productcut.matte(self.root, photo, product, pt, cache, log)
            except StudioError as e:
                return {"ok": False, "error": str(e).splitlines()[0]}
            productcut.preview(rgb, a, out)
            json.dump(info, open(meta, "w"))
        info = _read_json(meta) or {}
        return {"ok": True, "preview": f"/scenecut/{key}.jpg", "by": info.get("by", ""), "note": info.get("note", ""),
                "sam3": productcut.sam_ready(self.root)}

    def start_scene(self, req):
        photo = self._scene_photo(req)
        brand = str(req.get("brand") or "")
        if brand and brand not in self.brand_names():
            raise ValueError("pick a brand (or none)")
        os.makedirs(os.path.join(self.root, ".studio", "scenes"), exist_ok=True)
        sid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        out = os.path.join(self.root, ".studio", "scenes", f"scene-{sid}.mp4")
        clean = lambda k, n: re.sub(r"\s+", " ", str(req.get(k) or "")).strip()[:n]   # noqa: E731
        argv = ["scene", photo, "-o", out, "--product", clean("product", 60)]
        if clean("prompt", 200):
            argv += ["-p", clean("prompt", 200)]
        if brand:
            argv += ["--brand", brand]
        if req.get("place") in ("ground", "float"):
            argv += ["--place", req["place"]]
        if req.get("backdrop"):
            argv.append("--backdrop")
        pt = self._scene_point(req)
        if pt:
            argv += ["--pick", f"{pt[0]},{pt[1]}"]
        return self.jobs.submit("scene", brand or "scenes", argv, f"Scene · {os.path.basename(photo)}", {"scene": out})

    def scene_to_upload(self, name):
        """A finished scene → a fresh upload session, so New video opens with it in the clips."""
        if not re.fullmatch(r"scene-[\w-]{4,60}\.mp4", name or ""):
            raise KeyError(name)
        src = os.path.join(self.root, ".studio", "scenes", name)
        if not os.path.isfile(src):
            raise KeyError(name)
        sid = uuid.uuid4().hex[:12]
        d = storage.session_dir(self.root, sid)
        shutil.copyfile(src, os.path.join(d, name))
        return {"session": sid}

    # ── presets: New video choices, one tap
    def presets(self):
        return (_read_json(os.path.join(self.root, ".studio", "presets.json")) or {}).get("presets", [])

    def _write_presets(self, ps):
        p = os.path.join(self.root, ".studio", "presets.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as f:
            json.dump({"presets": ps}, f, indent=1)
        os.replace(p + ".tmp", p)

    def save_preset(self, name, form):
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
        if not name:
            raise ValueError("give the preset a name")
        if not isinstance(form, dict):
            raise ValueError("nothing to save")
        keep = {k: v for k, v in form.items() if isinstance(k, str) and len(k) < 30
                and isinstance(v, (str, int, float, bool, list)) and len(json.dumps(v)) < 400}
        ps = [p for p in self.presets() if p.get("name") != name] + [{"name": name, "form": keep}]
        self._write_presets(ps[-20:])
        return {"presets": ps[-20:]}

    def delete_preset(self, name):
        self._write_presets([p for p in self.presets() if p.get("name") != name])
        return {"presets": self.presets()}

    def scenes_list(self):
        d = os.path.join(self.root, ".studio", "scenes")
        out = []
        if os.path.isdir(d):
            for f in sorted(os.listdir(d), reverse=True):
                if f.endswith(".mp4") and not f.endswith(".part.mp4"):
                    m = _read_json(os.path.join(d, f[:-4] + ".json")) or {}
                    out.append({"file": f, "url": f"/scenefile/{f}", **{k: m.get(k, "") for k in
                                ("photo", "prompt", "product", "generator", "cut", "brand", "created")}})
        return out[:60]

    def start_render(self, req):
        edit = req.get("mode") == "edit"
        if edit:                                              # "Just an edit": the account's own space, no brand
            req["brand"] = workspace.edit_brand(self.root, getattr(_who, "user", None) or LOCAL_OWNER)
        brand = req.get("brand")
        if brand not in self.brand_names():
            raise ValueError("pick a brand")
        clips = req.get("clips") or ""
        u = getattr(_who, "user", None)
        cust = workspace.is_customer(u)
        drive = None
        if cust:
            from . import gdrive
            sess = workspace.drive_session(self.root, u["name"], req.get("drive") or "")
            if not sess or not sess.get("files"):
                raise ValueError("choose your footage from Google Drive first")
            clips = os.path.join(workspace.home(self.root, u["name"]), "work", req["drive"])
            os.makedirs(clips, exist_ok=True)
            drive = {"user": u["name"], "files": sess["files"], "clips": clips}
        elif req.get("upload"):
            if not re.fullmatch(r"[a-f0-9]{12}", req["upload"]):
                raise ValueError("bad upload id")
            clips = (workspace.session_dir(self.root, u["name"], req["upload"], create=False) if cust
                     else storage.session_dir(self.root, req["upload"], create=False))
        clips = os.path.abspath(os.path.expanduser(clips))
        if not os.path.isdir(clips):
            raise ValueError(f"clips folder not found: {clips}")
        n = max(1, min(workspace.MAX_VIDEOS if cust else 10, int(req.get("count") or 3)))
        argv = ["render", brand, clips, "-n", str(n), "--no-open"]
        if req.get("draft") or req.get("quality") == "draft":
            argv.append("--draft")
        elif req.get("quality") == "best":
            argv.append("--hq")                                 # slower, most careful final encode
        fmts = [f for f in (req.get("formats") or []) if f in ("4:5", "1:1", "16:9")]
        if fmts:
            argv += ["--formats", ",".join(fmts)]
        if edit:
            vibe = workspace.VIBES.get(req.get("vibe") or "chill", workspace.VIBES["chill"])
            for k, v in vibe["set"].items():
                argv += ["--set", f"{k}={v}"]
            secs = req.get("length")
            if secs in (15, 20, 30, 45, 60, "15", "20", "30", "45", "60"):
                argv += ["--set", f"TARGET_SECONDS={int(secs)}"]
            argv += ["--voice-engine", "kokoro" if req.get("voiceover") else "none", "--no-intro", "--no-outro"]
            for key in ("look", "sfx", "caption_look"):      # the vibe's defaults, unless they picked their own
                if not req.get(key) and vibe.get(key):
                    req[key] = vibe[key]
        for flag, key, ok in (("--look", "look", ("none", "golden", "clean-luxe", "noir", "film")),
                              ("--vfx", "vfx", ("auto", "on", "off")), ("--lang", "lang", ("en", "en+ar", "ar")), ("--sfx", "sfx", ("off", "subtle", "balanced", "full")),
                              ("-c", "captions", tuple(config.CHOICES["CAPTION_MODE"]))):
            if req.get(key) in ok:
                argv += [flag, req[key]]
        mus = req.get("music") if isinstance(req.get("music"), dict) else {}
        msrc = mus.get("source") if mus.get("source") in ("auto", "track", "score", "library", "none") else None
        if msrc == "score":
            from . import gemini
            if cust and not gemini.settings(self.root)["customers"]:
                raise ValueError("original scores aren't available on your account yet: pick your own track or Auto")
            argv += ["--set", "MUSIC_SOURCE=score"]
        elif msrc in ("none", "library"):
            argv += ["--set", f"MUSIC_SOURCE={msrc}"]
        elif msrc == "track":
            if cust:
                sess = workspace.drive_session(self.root, u["name"], req.get("drive") or "") or {}
                if not sess.get("music"):
                    raise ValueError("choose your song from Google Drive first")
                from . import gdrive
                mdir = os.path.join(os.path.dirname(clips), "music-" + os.path.basename(clips))
                track = os.path.join(mdir, gdrive.local_names([sess["music"]])[0])
                drive["music"] = {"file": sess["music"], "dir": mdir}
            else:
                from . import music as musiclib
                name = os.path.basename(str(mus.get("track") or ""))
                track = os.path.join(musiclib.library(self.root), name)
                if not name or not os.path.isfile(track):
                    raise ValueError("pick one of your tracks (or upload one)")
            argv += ["--set", f"MUSIC={track}", "--set", "MUSIC_SOURCE=track"]
            if mus.get("start") == "start":
                argv += ["--set", "MUSIC_START=start"]
        from . import caplooks
        if req.get("caption_look") in caplooks.LOOKS or req.get("caption_look") in ("auto", "brand"):
            argv += ["--caption-look", req["caption_look"]]
        if req.get("candidates") is not None and str(req["candidates"]).strip() != "":
            argv += ["--candidates", str(max(0, min(4 if cust else 16, int(req["candidates"]))))]
        for k in ("no_intro", "no_outro", "no_direct", "no_vision"):
            if req.get(k):
                argv.append("--" + k.replace("_", "-"))
        if req.get("scenes") and not cust:                     # the video model runs on this Mac: team only
            argv.append("--scenes")
            sp = re.sub(r"\s+", " ", str(req.get("scene_prompt") or "")).strip()[:200]
            if sp:
                argv += ["--scene-prompt", sp]
            spr = re.sub(r"\s+", " ", str(req.get("scene_product") or "")).strip()[:60]
            if spr:
                argv += ["--scene-product", spr]
        script = (req.get("script") or "").strip()
        meta = {"clips": clips, "count": n}
        if drive:
            meta["drive"] = drive
        def prepare(jd, job):
            if not script:
                return
            parts = [p.strip() for p in re.split(r"^\s*---+\s*$", script, flags=re.M) if p.strip()]
            sd = os.path.join(jd, "scripts")
            os.makedirs(sd, exist_ok=True)
            for i, p in enumerate(parts, 1):
                with open(os.path.join(sd, f"script-{i}.txt"), "w", encoding="utf-8") as f:
                    f.write(p + "\n")
            job["argv"] += ["-t", sd]
            job["argv"][4] = str(min(max(n, len(parts)), workspace.MAX_VIDEOS if cust else 10))
        name = (f"{(req.get('vibe') or 'chill').title()} edit" if edit else brand)
        return self.jobs.submit("render", brand, argv, f"{name} · {n} video{'s' if n > 1 else ''}"
                                + (" · draft" if req.get("draft") else ""), meta, prepare)

    def upload(self, session, name, stream, length, user=""):
        """Save one uploaded file into this session's folder: in your cloud folder if one is set up (it syncs from
        there), else on this Mac."""
        name = SAFE_NAME.sub("_", os.path.basename(unquote(name))).strip(" .") or "clip"
        if os.path.splitext(name)[1].lower() not in MEDIA:
            raise ValueError(f"{name}: not a video or photo")
        u = getattr(_who, "user", None)
        if workspace.is_customer(u):
            cap = signup.settings(self.root)["upload_gb"] or workspace.UPLOAD_GB
            workspace.room_for(self.root, u["name"], length, cap)
            d = workspace.session_dir(self.root, u["name"], session)
        else:
            d = storage.session_dir(self.root, session, user)
        if shutil.disk_usage(d).free - length < 2e9:
            raise ValueError("not enough free disk for this upload (keeping 2 GB spare)")
        tmp = os.path.join(d, "." + name + ".part")
        left = length
        with open(tmp, "wb") as f:
            while left > 0:
                chunk = stream.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(tmp)
            raise ValueError("upload interrupted")
        os.replace(tmp, os.path.join(d, name))
        return {"session": session, "name": name, "files": sorted(x for x in os.listdir(d) if not x.startswith("."))}

    # system
    def system(self, deep=False):
        from .llm import Ollama
        du = shutil.disk_usage(self.root)
        llm = Ollama(self.root)
        up = llm.up()
        models = sorted(llm.models()) if up else []
        if up:
            llm.resolve()
        sys_ = {"version": __version__, "root": self.root,
                "disk": {"free_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1)},
                "ffmpeg": bool(shutil.which("ffmpeg")), "voice": os.path.exists(os.path.join(self.root, ".venv-tts", "bin", "python")),
                "ollama": {"up": up, "base": llm.base, "model": llm.model, "models": models,
                           "has_model": llm.has(llm.model) if up else False}}
        try:
            p = subprocess.run(["git", "-C", self.root, "log", "-1", "--format=%h · %s · %ar"], capture_output=True,
                               text=True, timeout=5)
            sys_["git"] = p.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            sys_["git"] = ""
        st = _read_json(os.path.join(self.inbox, "status.json"))
        plist = os.path.expanduser("~/Library/LaunchAgents")
        agents = sorted(f for f in os.listdir(plist) if f.startswith("com.studio.watch.")) if os.path.isdir(plist) else []
        log = os.path.join(self.inbox, "watch.log")
        tail = ""
        if os.path.exists(log):
            with open(log, encoding="utf-8", errors="replace") as f:
                tail = "".join(f.readlines()[-12:])
        sys_["watch"] = {"inbox": self.inbox, "status": st, "installed": agents, "log": tail}
        if deep:
            try:
                sys.path.insert(0, os.path.join(self.root, "tools"))
                import arabic_text
                f, raqm = arabic_text.load("", 30)
                sys_["arabic"] = {"font": os.path.basename(f.spec), "shaping": "raqm" if raqm else "built-in"}
            except Exception as e:                                  # noqa: BLE001 — report, don't fail
                sys_["arabic"] = {"error": str(e)}
        from . import vfx
        sys_["vfx"] = vfx.status(self.root)
        cache = os.path.join(self.root, ".cache")
        sys_["cache_gb"] = round(sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(cache) for f in fs) / 1e9, 2) \
            if deep and os.path.isdir(cache) else None
        sys_["ops"] = self.ops()
        return sys_

    def ops(self):
        """The live service at a glance: readiness, watchdog, traffic and errors, memory, backups."""
        ok, checks = obs.readiness(self.root, self.jobs.worker_alive())
        wd = _read_json(os.path.join(self.root, ".studio", "watchdog.json"), {}) or {}
        reqs = errs = 0
        for (name, labels), v in list(obs.M.counters.items()):
            if name == "studio_http_requests_total":
                reqs += v
                if dict(labels).get("code", "").startswith("5"):
                    errs += v
        recent = [{"ts": r.get("ts"), "msg": r.get("error") or r.get("msg"), "rid": r.get("rid"), "route": r.get("route")}
                  for r in self.jobs.log.tail(400) if r.get("level") == "error"][-5:]
        bk = _read_json(os.path.join(self.root, ".studio", "backup.json"), {}) or {}
        rt = _read_json(os.path.join(self.root, ".studio", "restore-test.json"), {}) or {}
        mem = obs.mem_available_gb()
        try:
            rel = deploy.status(self.root)
        except Exception:                                      # noqa: BLE001 — not a git clone, say
            rel = {}
        return {"release": rel, "staging": STAGING,
                "ready": ok, "checks": checks, "uptime_s": int(time.time() - obs.START), "requests": int(reqs), "errors_5xx": int(errs),
                "watchdog": {k: wd[k] for k in ("local", "public") if isinstance(wd.get(k), dict) and wd[k].get("last")}, "watchdog_checked": wd.get("checked"),
                "recent_errors": recent, "memory_gb": round(mem, 2) if mem is not None else None,
                "backup_last": bk.get("last"), "restore_test": rt, "log": self.jobs.log.path}

    def run_cli(self, *args, timeout=120):
        env = dict(os.environ, STUDIO_PLAIN="1", PYTHONPATH=self.root, STUDIO_ROOT=self.root)
        p = subprocess.run([sys.executable, "-m", "vstudio", *args], cwd=self.root, env=env, capture_output=True,
                           text=True, timeout=timeout)
        return {"code": p.returncode, "output": (p.stdout + p.stderr)[-6000:]}


# ───────────────────────────────────────────────────────── http
STAGING = os.environ.get("STUDIO_STAGING") == "1"           # a release candidate (studio deploy): serves, never renders or tidies
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
LOCAL_OWNER = {"name": "this mac", "admin": True, "local": True}


def _brand_product(root, name):
    try:
        b = config.load_brand(root, name)
        return b.SCENE_PRODUCT
    except Exception:                                        # noqa: BLE001
        return ""


class Handler(BaseHTTPRequestHandler):
    studio: Studio = None
    server_version = "studio"
    lan = False                  # bound beyond this Mac: any Host header, and a login on every request
    require_login = False        # also set by --login for a localhost-only dashboard
    auth = None                  # auth.Auth: accounts + sessions
    csp = "report"               # security.csp_mode(): enforce · report · off
    limiter = security.RateLimiter()

    def log_message(self, fmt, *a):                           # quiet: requests go to .studio/logs/server.jsonl
        if os.environ.get("STUDIO_HTTP_LOG"):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % a))

    def send_response(self, code, message=None):
        self._code, self._html = code, False
        super().send_response(code, message)

    def send_header(self, key, value):
        if key.lower() == "content-type" and str(value).startswith("text/html"):
            self._html = True
        super().send_header(key, value)

    def end_headers(self):                                    # every response: its request id + the security headers
        if getattr(self, "_rid", None):
            self.send_header("X-Request-Id", self._rid)
        if getattr(self, "_set_channel", None):                 # sorted into canary/stable just now: stay there
            self.send_header("Set-Cookie", self._set_channel)
            self._set_channel = None
        for k, v in self._security_headers():
            self.send_header(k, v)
        super().end_headers()

    def _security_headers(self):
        return security.headers(self.headers, self.csp, html=getattr(self, "_html", False))

    # helpers
    def _host_ok(self):
        if self.lan:                                             # reached by IP / name / Tailscale: the login protects it
            return True
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    FORWARD = ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP", "Tailscale-User-Login")

    def _forwarded(self):
        return any(self.headers.get(h) for h in self.FORWARD)

    def _local(self):
        """A person at this Mac: loopback, a localhost Host, and not relayed by a tunnel."""
        host = (self.headers.get("Host") or "").split(":")[0]
        return self.client_address[0] in LOOPBACK and host in ("127.0.0.1", "localhost", "[::1]") and not self._forwarded()

    def _ip(self):
        """The visitor's address. A tunnel (cloudflared, Tailscale Funnel) connects from this Mac and passes the
        real address in a header; only trust that header from a local peer, never from the network."""
        peer = self.client_address[0]
        if peer in LOOPBACK:
            fwd = self.headers.get("CF-Connecting-IP") or (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip() \
                or self.headers.get("X-Real-IP")
            if fwd and len(fwd) <= 64:
                return fwd
        return peer

    def _token(self):
        try:
            c = SimpleCookie(self.headers.get("Cookie") or "")
        except Exception:                                       # noqa: BLE001 — a malformed cookie is just no cookie
            return None
        return c[auth.COOKIE].value if auth.COOKIE in c else None

    def _cookie(self, token, max_age):
        secure = "; Secure" if security.is_https(self.headers) else ""
        return {"Set-Cookie": f"{auth.COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}"}

    def _send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text/", "application/json")) else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"error": msg})

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _guard_write(self):
        if self.headers.get("X-Studio") != "1":
            self._err(403, "missing X-Studio header")
            return False
        return True

    # routing
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    QUIET = ("/api/state", "/api/jobs/:id", "/jobframe/…", "/thumb/…", "/files/…", "/clip/…", "/preview/…")

    def _dispatch(self, method):
        self._t0, self._code, self._rid, self.user = time.time(), None, obs.request_id(self.headers), None
        u = urlparse(self.path)
        parts = [unquote(p) for p in u.path.strip("/").split("/") if p]
        route = obs.route_template(parts)
        try:
            if method == "GET" and self._ops(parts):
                return
            if parts == ["canary"] and method == "GET":
                return self._canary_switch()
            if not STAGING and self.studio and route not in ("/healthz", "/readyz", "/metrics"):
                can = deploy.canary(self.studio.root)
                if can:
                    try:
                        c = SimpleCookie(self.headers.get("Cookie") or "")
                        mine = c[deploy.COOKIE].value if deploy.COOKIE in c else None
                    except Exception:                          # noqa: BLE001
                        mine = None
                    ch, self._set_channel = deploy.channel_for(self.headers, mine, can)
                    if ch == "canary":
                        obs.M.inc("studio_canary_requests_total", {"method": method})
                        if deploy.proxy(self, can["port"], method):
                            return
                        self._set_channel = None              # canary unreachable: this one is served by stable
            self._dispatch_app(method)
        finally:
            dt, code = time.time() - self._t0, self._code or 0
            obs.M.inc("studio_http_requests_total", {"method": method, "route": route, "code": str(code)})
            obs.M.observe("studio_http_request_duration_seconds", dt, {"route": route})
            if route not in ("/healthz", "/readyz", "/metrics") and (code >= 400 or method != "GET" or route not in self.QUIET):
                who = (getattr(self, "user", None) or {}).get("name")
                self.studio and self.studio.jobs.log.write(
                    "error" if code >= 500 else "warn" if code >= 400 else "info", "request", rid=self._rid, method=method,
                    route=route, code=code, ms=round(dt * 1000, 1), user=who, ip=self._ip())

    def _canary_switch(self):
        """/canary?on=1 puts an admin's browser on the release candidate; /canary?on=0 back on stable."""
        u = (self.auth.session(self._token()) if self.auth else None) or (LOCAL_OWNER if self._local() else None)
        if not u or not u.get("admin"):
            return self._err(403, "only an admin can try the canary")
        on = (parse_qs(urlparse(self.path).query).get("on") or ["1"])[-1] == "1"
        can = deploy.canary(self.studio.root) if self.studio else {}
        v = "canary" if on and can else "stable"
        return self._send(303, b"", "text/plain", {"Location": "/#/system",
                          "Set-Cookie": f"{deploy.COOKIE}={v}; Path=/; Max-Age=86400; SameSite=Lax; HttpOnly"})

    def _ops(self, parts):
        """/healthz, /readyz and /metrics: no login, no host check, and nothing private in them."""
        if parts == ["healthz"]:
            self._send(200, obs.liveness())
            return True
        if parts == ["readyz"]:
            S = self.studio
            ok, checks = obs.readiness(S.root, S.jobs.worker_alive()) if S else (False, {"studio": {"ok": False}})
            self._send(200 if ok else 503, {"ok": ok, "checks": checks, "version": __version__})
            return True
        if parts == ["metrics"]:
            tok = metrics_token(self.studio.root) if self.studio else ""
            given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            import hmac
            if not (self._local() or (tok and given and hmac.compare_digest(tok, given))):
                self._err(404, "not found")                    # don't advertise it to the internet
                return True
            self._send(200, obs.M.render(), "text/plain; version=0.0.4")
            return True
        return False

    def _dispatch_app(self, method):
        if not self._host_ok():
            return self._err(421, "studio only answers on localhost")
        u = urlparse(self.path)
        parts = [unquote(p) for p in u.path.strip("/").split("/") if p]
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        if method == "POST" and parts == ["api", "stripe", "webhook"]:   # from Stripe: checked by its signature instead
            return self._stripe_webhook()
        cls = security.classify(method, parts)
        if cls and not self._local():                           # per visitor; people at this Mac are never limited
            ok, wait = self.limiter.take(self._ip(), cls)
            if not ok:
                obs.M.inc("studio_rate_limited_total", {"class": cls})
                return self._send(429, {"error": f"too many requests — try again in {wait} s"}, headers={"Retry-After": str(wait)})
        if method == "POST" and parts == ["api", "csp-report"]:          # the browser's report: logged, nothing else
            n = min(int(self.headers.get("Content-Length") or 0), 16_000)
            try:
                rep_ = json.loads(self.rfile.read(n) or b"{}").get("csp-report") or {}
            except ValueError:
                rep_ = {}
            if self.studio:
                self.studio.jobs.log.write("warn", "csp violation", rid=self._rid, directive=rep_.get("violated-directive"),
                                           blocked=str(rep_.get("blocked-uri", ""))[:200], page=str(rep_.get("document-uri", ""))[:200])
            return self._send(204)
        if method != "GET" and not self._guard_write():
            return
        try:
            self.user = self.auth.session(self._token()) if self.auth else None
            if not (self.require_login or self.lan) and not self.user:
                self.user = LOCAL_OWNER                           # localhost-only dashboard: you are the owner
            _who.user = self.user
            if self._auth_route(method, parts):
                return
            if self.user is None:                               # signed out: pages go to the login, the rest is refused
                if method == "GET" and (not parts or parts[0] not in ("api", "files", "thumb", "clip", "assets", "preview", "drivefile")):
                    return self._send(303, b"", "text/plain", {"Location": "/login?next=" + quote(self.path, safe="")})
                return self._err(401, "sign in first")
            if parts[:2] in (["api", "update"], ["api", "users"], ["api", "invites"]) and not self.user.get("admin"):
                return self._err(403, "only an admin can do that")
            self._scope(method, parts, q)
            return self._route(method, parts, q)
        except Paywall as e:
            return self._send(402, {"error": str(e), "paywall": True, "billing": e.info})
        except PermissionError as e:
            return self._err(403, str(e) or "that isn't available on your account")
        except (signup.SignupError, auth.AuthError, billing.BillingError) as e:
            return self._err(400, str(e))
        except KeyError as e:
            return self._err(404, f"not found: {e}")
        except (ValueError, config.ConfigError) as e:
            return self._err(400, str(e))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:                                   # noqa: BLE001 — never kill the server
            import traceback
            obs.M.inc("studio_errors_total", {"where": "request"})
            if self.studio:
                self.studio.jobs.log.write("error", "unhandled", rid=self._rid, error=f"{type(e).__name__}: {e}",
                                           trace=traceback.format_exc()[-2000:])
            return self._err(500, f"{type(e).__name__}: {e} (request {self._rid})")

    def _see(self, brand):
        workspace.check(self.studio.root, self.user, brand)
        return brand

    def _scope(self, method, parts, q):
        """Brand-level access for every account, and the short list of things a customer can reach at all."""
        u, root = self.user, self.studio.root
        p0, a = (parts[0] if parts else ""), parts[1:]
        if p0 in ("files", "thumb", "compare", "clip", "preview", "drivefile") and a:
            self._see(a[0])
        if p0 == "api" and len(a) >= 2 and a[0] in ("brands", "runs", "plan", "compare") and a[1] != "new":
            self._see(a[1])
        if p0 == "api" and a[:1] == ["jobs"] and len(a) >= 2 or p0 == "jobframe" and a:
            j = self.studio.jobs.get(a[1] if p0 == "api" else a[0])
            if j and not workspace.can_see(root, u, j.get("brand")):
                raise KeyError(a[0])
        if not workspace.is_customer(u):
            return
        if not parts:
            return
        if p0 == "assets":
            if not workspace.asset_ok(root, u, a):
                raise KeyError("/".join(a))
            return
        if p0 in ("files", "thumb", "compare", "clip", "jobframe", "preview", "drivefile"):
            return
        allowed = {
            "GET": [["state"], ["feed"], ["music"], ["brands", "*"], ["runs", "*", "*"], ["plan", "*", "*", "*"], ["jobs", "*"], ["extras"],
                    ["uploads"], ["trash"], ["results"], ["compare", "*", "*", "*"]],
            "POST": [["render"], ["jobs", "*", "cancel"], ["jobs", "*", "retry"], ["brands", "new"], ["brands", "*"],
                     ["plan", "*", "*", "*"], ["final"], ["pick"], ["delete"], ["trash", "*", "restore"], ["results"],
                     ["recaption"]],
            "PUT": []}
        ok = p0 == "api" and any(len(pat) == len(a) and all(x == "*" or x == y for x, y in zip(pat, a))
                                 for pat in allowed.get(method, []))
        if not ok:
            raise PermissionError("that isn't available on your account")

    def _job_out(self, j):
        """A job as a customer may see it: no paths on this Mac, no Drive ids."""
        if not workspace.is_customer(self.user) or not isinstance(j, dict):
            return j
        j = dict(j)
        j.pop("argv", None)
        j["meta"] = {k: v for k, v in (j.get("meta") or {}).items() if k not in ("clips", "drive")}
        return j

    def _pay(self):
        """Raise Paywall unless this account may start another render; returns a function to count it once started."""
        u = self.user
        if not workspace.is_customer(u):
            return lambda: None
        rec = self.auth.get(u["name"]) or {}
        a = billing.access(self.studio.root, u, rec)
        if not a["ok"]:
            raise Paywall(a)
        if self.studio.jobs.busy_for(u["name"]):
            raise ValueError("you already have a render going: wait for it to finish (or stop it in Activity)")
        return lambda: self.auth.count_render(u["name"])

    def _base(self):
        """This dashboard's public address, for links in emails and Stripe's return pages."""
        from .tunnel import configured
        h = configured(self.studio.root)["hostname"]
        if h:
            return f"https://{h}"
        proto = "https" if (self.headers.get("X-Forwarded-Proto") == "https") else "http"
        return f"{proto}://{self.headers.get('Host', '127.0.0.1')}"

    def _google(self, method, a, me, S):
        from . import gdrive
        q = {k: v[-1] for k, v in parse_qs(urlparse(self.path).query).items()}
        if not workspace.is_customer(me):
            if a == ["google"] and method == "GET":
                self._send(200, {"ready": gdrive.ready(gdrive.settings(S.root)), "connected": False, "team": True})
                return True
            self._err(400, "Google Drive is for customer accounts: your own footage stays on this Mac")
            return True
        name, cfg = me["name"], gdrive.settings(S.root)
        if a == ["google"] and method == "GET":
            self._send(200, gdrive.connected(S.root, name) | {"ready": gdrive.ready(cfg),
                       "picker": {"key": cfg["api_key"], "app": cfg["app_id"], "client": cfg["client_id"]}})
        elif a == ["google", "connect"] and method == "GET":
            self._send(302, b"", "text/plain", {"Location": gdrive.auth_url(S.root, name, self._base())})
        elif a == ["google", "callback"] and method == "GET":
            if q.get("error"):
                self._send(302, b"", "text/plain", {"Location": "/#/new?drive=cancelled"})
                return True
            try:
                gdrive.finish(S.root, name, q.get("code", ""), q.get("state", ""), self._base())
                where = "/#/new?drive=ok"
            except gdrive.DriveError as e:
                where = "/#/new?drive=" + quote(str(e)[:160])
            self._send(302, b"", "text/plain", {"Location": where})
        elif a == ["google", "disconnect"] and method == "POST":
            gdrive.disconnect(S.root, name)
            signup.log(S.root, f"{name}: disconnected Google Drive")
            self._send(200, {"ok": True})
        elif a == ["google", "token"] and method == "GET":     # for the Picker and uploads straight into their Drive
            _, up = gdrive.ensure_folders(S.root, name)
            self._send(200, {"token": gdrive.token(S.root, name), "uploads": up}, headers={"Cache-Control": "no-store"})
        elif a == ["google", "footage"] and method == "POST":  # the clips they chose (ids: the files stay in Drive)
            b = self._body()
            sid = b.get("session") or uuid.uuid4().hex[:12]
            files = gdrive.describe(S.root, name, [str(x) for x in (b.get("ids") or [])])
            sess = workspace.save_drive_session(S.root, name, sid, files)
            if sum(f["size"] for f in sess["files"]) > gdrive.MAX_JOB_BYTES:
                raise ValueError("that's too much footage for one video: start a new selection with fewer clips")
            self._send(200, {"session": sid, "files": [{"name": f["name"], "size": f["size"]} for f in sess["files"]]})
        elif a == ["google", "music"] and method == "POST":    # a song from their Drive for this selection
            b = self._body()
            sid = b.get("session") or uuid.uuid4().hex[:12]
            f = gdrive.describe(S.root, name, [str(b.get("id") or "")], audio=True)
            if not f:
                raise ValueError("that song isn't available")
            if f[0]["size"] > 80e6:
                raise ValueError("that file is too big for a song (80 MB max)")
            workspace.set_drive_music(S.root, name, sid, f[0])
            self._send(200, {"session": sid, "music": {"name": f[0]["name"]}})
        elif a == ["google", "deliver"] and method == "POST":  # try again after a failed delivery
            b = self._body()
            self._see(b.get("brand", ""))
            d, _ = S.locate(b.get("brand", ""), b.get("run", ""))
            rec = gdrive.deliver(S.root, name, d, b["brand"], b["run"])
            self._send(200, {"folder": rec.get("folder_url", "")})
        else:
            raise KeyError("/".join(a))
        return True

    def _stripe_webhook(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 1 << 20:
            return self._err(400, "bad request")
        payload = self.rfile.read(n)
        cfg = billing.settings(self.studio.root)
        try:
            ev = billing.verify(payload, self.headers.get("Stripe-Signature", ""), cfg["webhook_secret"])
        except (billing.BillingError, ValueError) as e:
            billing.log(self.studio.root, f"webhook refused: {e} (from {self._ip()})")
            return self._err(400, "bad signature")
        try:
            note = billing.handle(self.studio.root, self.auth, ev)
        except Exception as e:                                   # noqa: BLE001 — Stripe retries on 500
            billing.log(self.studio.root, f"webhook error on {ev.get('type')}: {type(e).__name__}: {e}")
            return self._err(500, "couldn't apply that event")
        return self._send(200, {"ok": True, "note": note})

    def _auth_route(self, method, parts):
        """Login, logout, accounts. Returns True when it handled the request."""
        A = self.auth
        if method == "GET" and (parts in (["login"], ["signup"], ["reset"]) or (len(parts) == 2 and parts[0] == "join")):
            with open(os.path.join(os.path.dirname(__file__), "web", "login.html"), "rb") as f:
                self._send(200, f.read(), "text/html")
            return True
        web = os.path.join(os.path.dirname(__file__), "web")
        if method in ("GET", "HEAD") and (parts in (["manifest.webmanifest"], ["sw.js"], ["apple-touch-icon.png"],
                                                    ["apple-touch-icon-precomposed.png"])
                                          or (len(parts) == 2 and parts[0] == "icons")):   # public: the app shell
            name = {"apple-touch-icon.png": "icons/apple-touch-icon.png",
                    "apple-touch-icon-precomposed.png": "icons/apple-touch-icon.png"}.get(parts[0], "/".join(parts))
            path = os.path.realpath(os.path.join(web, name))
            if not path.startswith(os.path.realpath(web) + os.sep) or not os.path.isfile(path):
                self._err(404, "not found")
                return True
            ctype = {".webmanifest": "application/manifest+json", ".js": "text/javascript", ".png": "image/png"}[os.path.splitext(path)[1]]
            extra = {"Cache-Control": "no-cache"} if parts[0] in ("sw.js", "manifest.webmanifest") else {"Cache-Control": "public, max-age=86400"}
            if parts == ["sw.js"]:
                extra["Service-Worker-Allowed"] = "/"
            with open(path, "rb") as f:
                self._send(200, f.read(), ctype, extra)
            return True
        if method == "GET" and parts == ["privacy"]:            # public: needed for Google sign-in
            from .llm import section
            site, sg = section(self.studio.root, "site"), signup.settings(self.studio.root)
            page = open(os.path.join(web, "privacy.html"), encoding="utf-8").read()
            fill = {"company": str(site.get("company") or "studio"), "contact": str(site.get("contact") or sg["smtp_from"] or "the studio's owner"),
                    "ai": ("Studio uses AI to choose the best moments in your footage and to write captions. For your videos this "
                           "runs on the studio computer itself: your footage isn't sent to outside AI services."
                           if not __import__("vstudio.gemini", fromlist=["x"]).settings(self.studio.root)["customers"] else
                           "Studio uses Google's Gemini AI to watch small, low-resolution copies of the clips you choose, pick "
                           "the best moments and write captions. Those copies are sent to Google only for that purpose."),
                    "byline": str(site.get("company") or "studio") + ("" if str(site.get("company") or "studio").lower() == "studio" else " · studio"),
                    "updated": str(site.get("privacy_updated") or time.strftime("%d %B %Y", time.localtime(os.path.getmtime(os.path.join(web, "privacy.html")))))}
            for k, v in fill.items():
                page = page.replace("{{" + k + "}}", html_escape(v))
            self._send(200, page, "text/html")
            return True
        if parts[:1] == ["s"] and len(parts) >= 2:              # public: one shared video and its comments, nothing else
            return self._share_route(method, parts)
        if parts[:1] != ["api"] or A is None:
            return False
        a = parts[1:]
        if a == ["ping"] and method == "GET":                   # public: lets a second `serve` recognise this one
            self._send(200, {"studio": True, "version": __version__, "build": BUILD})
            return True
        if a == ["me"] and method == "GET":
            u = self.user
            body = {"user": None if u is None else u["name"], "admin": bool(u and u.get("admin")),
                    "local": bool(u and u.get("local")), "lan": self.lan, "login": bool(self.require_login or self.lan),
                    "setup": not A.has_users() and self._local(), "accounts": len(A.users()),
                    "signup": signup.is_open(self.studio.root) and bool(self.lan)}
            if u:
                body.update(role=u.get("role", "team"), email=u.get("email", ""),
                            billing=billing.access(self.studio.root, u, A.get(u["name"]) or {}))
            self._send(200, body)
            return True
        if a == ["signup"] and method == "GET":                 # public: is sign-up open, and the bot-check key
            cfg, bc = signup.settings(self.studio.root), billing.settings(self.studio.root)
            self._send(200, {"open": signup.is_open(self.studio.root) and bool(self.lan),
                             "turnstile": cfg["turnstile_site"], "trial": bc["trial"], "price": bc["label"]})
            return True
        if a[:1] in (["signup"], ["reset"]) and len(a) == 2 and method == "POST":
            if not self.lan:
                self._err(403, "sign-up only works on the shared address")
                return True
            b, root, ip, ua = self._body(), self.studio.root, self._ip(), self.headers.get("User-Agent", "")
            try:
                if a == ["signup", "start"]:
                    out = signup.start(root, A, b.get("name", ""), b.get("email", ""), b.get("password", ""), ip,
                                       b.get("turnstile", ""), self._base())
                elif a == ["signup", "verify"]:
                    tok = signup.finish(root, A, b.get("email", ""), b.get("code", ""), ip, ua)
                    self._send(200, {"ok": True}, headers=self._cookie(tok, auth.SESSION_DAYS * 86400))
                    return True
                elif a == ["reset", "start"]:
                    out = signup.reset_start(root, A, b.get("email", ""), ip, b.get("turnstile", ""), self._base())
                elif a == ["reset", "finish"]:
                    tok = signup.reset_finish(root, A, b.get("email", ""), b.get("code", ""), b.get("password", ""), ip, ua)
                    self._send(200, {"ok": True}, headers=self._cookie(tok, auth.SESSION_DAYS * 86400))
                    return True
                else:
                    raise KeyError("/".join(a))
            except (signup.SignupError, auth.AuthError) as e:
                self._err(429 if "too many" in str(e) else 400, str(e))
                return True
            except (OSError, __import__("smtplib").SMTPException) as e:
                signup.log(root, f"email failed: {type(e).__name__}: {e}")
                self._err(502, "couldn't send the email just now: try again in a minute")
                return True
            self._send(200, out)
            return True
        if a == ["login"] and method == "POST":
            b = self._body()
            try:
                token = A.login(b.get("name", ""), b.get("password", ""), self._ip(), self.headers.get("User-Agent", ""))
            except auth.Locked as e:
                self._err(429, str(e))
                return True
            except auth.AuthError as e:
                time.sleep(0.4)                                   # slow down guessing, a little
                self._err(401, str(e))
                return True
            self._send(200, {"ok": True}, headers=self._cookie(token, auth.SESSION_DAYS * 86400))
            return True
        if len(a) == 2 and a[0] == "invite" and method == "GET":   # public: is this invite link still good?
            try:
                inv = A.check_invite(a[1], self._ip())
            except auth.Locked as e:
                self._err(429, str(e))
                return True
            self._send(200, {"valid": bool(inv), "by": inv and inv["by"], "admin": bool(inv and inv["admin"]),
                             "expires": inv and inv["expires"]})
            return True
        if a == ["join"] and method == "POST":                  # public: redeem an invite
            b = self._body()
            try:
                token = A.join(b.get("token", ""), b.get("name", ""), b.get("password", ""), self._ip(), self.headers.get("User-Agent", ""))
            except auth.Locked as e:
                self._err(429, str(e))
                return True
            self._send(200, {"ok": True}, headers=self._cookie(token, auth.SESSION_DAYS * 86400))
            return True
        if a == ["setup"] and method == "POST":                 # first account: only from this Mac, only when none exist
            if A.has_users() or not self._local():
                self._err(403, "accounts already exist — ask an admin, or use ./studio users add on the studio Mac")
                return True
            b = self._body()
            A.add(b.get("name", ""), b.get("password", ""), admin=True)
            token = A.login(b.get("name", ""), b.get("password", ""), self._ip(), self.headers.get("User-Agent", ""))
            self._send(200, {"ok": True}, headers=self._cookie(token, auth.SESSION_DAYS * 86400))
            return True
        if a == ["logout"] and method == "POST":
            A.logout(self._token())
            self._send(200, {"ok": True}, headers=self._cookie("", 0))
            return True
        if self.user is None:
            return False                                        # everything below needs a signed-in user
        me = self.user
        S = self.studio
        if a[:1] == ["google"]:                                 # a customer's own Google Drive
            return self._google(method, a, me, S)
        if a[:1] == ["push"]:                                   # phone notifications for this account
            from . import push
            name = me["name"]
            # at the Mac you're the built-in owner, but your phone signed up under your login: a test from here
            # reaches the owner's devices and every admin's, the same people who hear when a render finishes
            reach = [name] + ([n for n, u in auth.Auth(S.root).users().items() if u.get("admin")] if me.get("local") else [])
            if a == ["push", "key"] and method == "GET":
                self._send(200, {"key": push.public_key(S.root), "devices": push.devices(S.root, name),
                                 "reach": sum(push.devices(S.root, u) for u in dict.fromkeys(reach))})
            elif a == ["push", "subscribe"] and method == "POST":
                n = push.subscribe(S.root, name, self._body().get("subscription") or {}, self.headers.get("User-Agent", ""))
                self._send(200, {"devices": n})
            elif a == ["push", "unsubscribe"] and method == "POST":
                push.unsubscribe(S.root, name, self._body().get("endpoint"))
                self._send(200, {"ok": True})
            elif a == ["push", "inbox"] and method == "GET":
                self._send(200, push.latest(S.root, name) or {"title": "studio", "body": "Open studio to see what's new",
                                                                "url": "/#/activity"})
            elif a == ["push", "test"] and method == "POST":
                n = push.notify(S.root, reach, "studio: notifications are on", "You'll hear here when a render finishes",
                                "/#/activity", f"{self._base()}" if self._base().startswith("https") else "mailto:studio@localhost")
                self._send(200, {"devices": n})
            else:
                raise KeyError("/".join(parts))
            return True
        if a == ["billing"] and method == "GET":
            self._send(200, billing.access(S.root, me, A.get(me["name"]) or {}))
            return True
        if a in (["billing", "checkout"], ["billing", "portal"]) and method == "POST":
            if not workspace.is_customer(me):
                self._err(400, "team accounts don't pay")
                return True
            rec = A.get(me["name"]) or {}
            url = (billing.checkout(S.root, me["name"], me.get("email"), self._base(), rec) if a[1] == "checkout"
                   else billing.portal(S.root, rec, self._base()))
            self._send(200, {"url": url})
            return True
        if a == ["share"] and method == "POST":                 # make a client link for one video
            b = self._body()
            self._see(b.get("brand", ""))
            d, _ = S.locate(b.get("brand", ""), b.get("run", ""))
            m, _ = S._manifest(d)
            v = next((x for x in m.get("variations", []) if x.get("variation") == b.get("variation") and x.get("file")), None)
            if not v or not os.path.isfile(os.path.join(d, v["file"])):
                raise KeyError(b.get("variation", "video"))
            tok = share.create(S.root, me["name"], b["brand"], b["run"], v["variation"], v["file"], b.get("days") or 30,
                               b.get("title") or f"{b['brand'].replace('-', ' ').title()} · {v['variation'].upper()}")
            self._send(200, {"path": f"/s/{tok}", "shares": share.listing(S.root, b["brand"], b["run"])})
            return True
        if len(a) == 4 and a[0] == "shares" and method == "GET":       # /api/shares/<brand>/<run>/list
            self._see(a[1])
            self._send(200, {"shares": share.listing(S.root, a[1], a[2])})
            return True
        if len(a) == 3 and a[0] == "shares" and a[2] == "revoke" and method == "POST":
            self._see(share.brand_of(S.root, a[1]))
            share.revoke(S.root, a[1])
            self._send(200, {"ok": True})
            return True
        if a[:1] == ["comments"] and len(a) >= 4:
            brand, run, v = a[1], a[2], a[3]
            self._see(brand)
            S.locate(brand, run)                                # 404 for runs that don't exist
            if len(a) == 4 and method == "GET":
                self._send(200, {"comments": share.comments(S.root, brand, run, v)})
            elif len(a) == 4 and method == "POST":
                b = self._body()
                self._send(200, share.add(S.root, brand, run, v, b.get("t"), b.get("text"), me["name"] if not me.get("local") else "you", "team"))
            elif len(a) == 6 and a[5] == "resolve" and method == "POST":
                self._send(200, share.set_resolved(S.root, brand, run, v, a[4], bool(self._body().get("done", True))))
            else:
                raise KeyError("/".join(parts))
            return True
        if a == ["logout-all"] and method == "POST" and not me.get("local"):
            A.logout_all(me["name"])
            self._send(200, {"ok": True}, headers=self._cookie("", 0))
            return True
        if a == ["me", "password"] and method == "POST" and not me.get("local"):
            b = self._body()
            if not A.verify(me["name"], b.get("old", "")):
                self._err(403, "your current password isn't right")
                return True
            A.set_password(me["name"], b.get("new", ""))
            token = A.login(me["name"], b.get("new", ""), self._ip(), self.headers.get("User-Agent", ""))
            self._send(200, {"ok": True}, headers=self._cookie(token, auth.SESSION_DAYS * 86400))
            return True
        if a[:1] == ["invites"]:
            if not me.get("admin"):
                self._err(403, "only an admin can invite people")
                return True
            if a == ["invites"] and method == "GET":
                self._send(200, {"invites": A.invites()})
            elif a == ["invites"] and method == "POST":
                b = self._body()
                tok = A.invite(me["name"], bool(b.get("admin")), b.get("hours") or 48, b.get("note", ""))
                self._send(200, {"path": f"/join/{tok}", "expires": A.invites()[0]["expires"]})
            elif len(a) == 3 and a[2] == "revoke" and method == "POST":
                A.revoke(a[1])
                self._send(200, {"ok": True})
            else:
                raise KeyError("/".join(parts))
            return True
        if a[:1] == ["users"]:
            if not me.get("admin"):
                self._err(403, "only an admin can manage accounts")
                return True
            if a == ["users"] and method == "GET":
                self._send(200, {"users": A.public()})
            elif a == ["users"] and method == "POST":
                b = self._body()
                self._send(200, {"name": b.get("name", "").strip().lower(), "admin": A.add(b.get("name", ""), b.get("password", ""), bool(b.get("admin")))})
            elif len(a) == 3 and method == "POST" and a[2] == "password":
                A.set_password(a[1], self._body().get("password", ""))
                self._send(200, {"ok": True})
            elif len(a) == 3 and method == "POST" and a[2] == "free":
                free = bool(self._body().get("free"))
                A.set_free(a[1], free)
                signup.log(S.root, f"{a[1]}: {'made free' if free else 'paywall back on'} by {me['name']}")
                self._send(200, {"ok": True})
            elif len(a) == 3 and method == "POST" and a[2] == "admin":
                A.set_admin(a[1], bool(self._body().get("admin")))
                self._send(200, {"ok": True})
            elif len(a) == 3 and method == "POST" and a[2] == "remove":
                A.remove(a[1])
                self._send(200, {"ok": True})
            else:
                raise KeyError("/".join(parts))
            return True
        return False

    def _share_route(self, method, parts):
        """/s/<token> page · /s/<token>/info · /s/<token>/video · POST /s/<token>/comments — scoped to one video."""
        S = self.studio
        sh = share.get(S.root, parts[1])
        rest = parts[2:]
        if method == "GET" and not rest:
            with open(os.path.join(os.path.dirname(__file__), "web", "share.html"), "rb") as f:
                self._send(200, f.read(), "text/html", {"X-Robots-Tag": "noindex"})
            return True
        if not sh:
            self._err(404, "this link has expired or was turned off: ask for a new one")
            return True
        try:
            d, _ = S.locate(sh["brand"], sh["run"])
        except KeyError:
            self._err(404, "this video was deleted")
            return True
        if rest == ["info"] and method == "GET":
            cs = [{k: c[k] for k in ("id", "t", "text", "name", "via", "at", "resolved")}
                  for c in share.comments(S.root, sh["brand"], sh["run"], sh["variation"])]
            self._send(200, {"title": sh.get("title") or sh["brand"], "expires": sh["expires"], "comments": cs,
                             "poster": os.path.isfile(os.path.join(d, f"cover-{sh['variation']}.jpg"))})
            return True
        if rest == ["video"] and method == "GET":
            self._file(os.path.join(d, sh["file"]), d)
            return True
        if rest == ["poster"] and method == "GET":
            self._file(os.path.join(d, f"cover-{sh['variation']}.jpg"), d)
            return True
        if rest == ["comments"] and method == "POST":
            b = self._body()
            c = share.add(S.root, sh["brand"], sh["run"], sh["variation"], b.get("t"), b.get("text"), b.get("name"), "client")
            self._send(200, c)
            return True
        raise KeyError("/".join(parts[:1] + rest))

    def _route(self, method, parts, q):
        S = self.studio
        if method == "GET" and not parts:
            return self._send(200, _page(), "text/html")
        if parts[0] == "files" and method == "GET":
            if len(parts) < 4:
                raise KeyError("/".join(parts))
            d, _ = S.locate(parts[1], parts[2])
            return self._file(os.path.join(d, *parts[3:]), d)
        if parts[0] == "drivefile" and method == "GET" and len(parts) == 4:   # full quality, streamed from their Drive
            from . import gdrive
            d, _ = S.locate(parts[1], parts[2])
            rec = gdrive.record(d) or {}
            f = (rec.get("files") or {}).get(parts[3])
            src = _read_json(os.path.join(d, ".drive-src.json")) or {}
            if not f or not src.get("user"):
                return self._file(os.path.join(d, parts[3]), d)          # not delivered: it's still here in full
            with gdrive.stream(S.root, src["user"], f["id"]) as r:
                self.send_response(200)
                self.send_header("Content-Type", r.headers.get("Content-Type", "video/mp4"))
                if r.headers.get("Content-Length"):
                    self.send_header("Content-Length", r.headers["Content-Length"])
                self.send_header("Cache-Control", "private, no-store")
                self.end_headers()
                shutil.copyfileobj(r, self.wfile, 1 << 18)
            return
        if parts[0] == "preview" and method in ("GET", "HEAD") and len(parts) == 4:   # light copy for the Watch feed
            from . import preview
            d, _ = S.locate(parts[1], parts[2])
            src = os.path.join(d, parts[3])
            if os.path.dirname(os.path.realpath(src)) != os.path.realpath(d) or not os.path.isfile(src):
                raise KeyError(parts[3])
            return self._file(preview.best(d, parts[3]), d)
        if parts[0] == "jobframe" and method == "GET" and len(parts) == 3:     # a shot frame from a running render
            if not re.fullmatch(r"[\w-]{4,40}", parts[1]) or not re.fullmatch(r"v\d+-\d{2}\.jpg", parts[2]):
                raise KeyError(parts[2])
            d = os.path.join(S.jobs.path(parts[1], "frames"))
            return self._file(os.path.join(d, parts[2]), d)
        if parts[0] == "compare" and method == "GET" and len(parts) == 5:      # /compare/<brand>/<run>/<v>/<i>-<side>.jpg
            m = re.fullmatch(r"(\d+)-(before|after)\.jpg", parts[4])
            if not m:
                raise KeyError(parts[4])
            p = S.compare(parts[1], parts[2], parts[3], int(m.group(1)), m.group(2))
            return self._file(p, os.path.dirname(p))
        if parts[:2] == ["api", "compare"] and method == "GET" and len(parts) == 5:
            shots, _, _ = S.compare_shots(parts[2], parts[3], parts[4])
            return self._send(200, {"shots": shots})
        if parts[0] == "thumb" and method == "GET" and len(parts) == 4:
            p = S.thumb(parts[1], parts[2], parts[3])
            return self._file(p, os.path.dirname(p))
        if parts[0] in ("scenecut", "scenefile") and method in ("GET", "HEAD") and len(parts) == 2:
            if not re.fullmatch(r"[\w.-]{4,80}\.(jpg|mp4)", parts[1]):
                raise KeyError(parts[1])
            d = os.path.join(S.root, ".studio", "scenecut" if parts[0] == "scenecut" else "scenes")
            return self._file(os.path.join(d, parts[1]), d)
        if parts[0] == "assets" and method == "GET":
            return self._file(os.path.join(S.root, "brands", *parts[1:]), os.path.join(S.root, "brands"))
        if parts[0] == "clip" and method == "GET":                   # a clip from a plan's clips folder (shot editor)
            d = S.plan(parts[1], parts[2], parts[3])["clips_dir"]
            return self._file(os.path.join(d, parts[4]), d)
        if parts[0] != "api":
            raise KeyError("/".join(parts))
        a = parts[1:]
        if method == "GET":
            if a == ["state"]:
                u, cust = self.user, workspace.is_customer(self.user)
                o = workspace.owners(S.root)
                see = lambda b: workspace.can_see(S.root, u, b, o)
                jobs = [j for j in S.jobs.all() if see(j.get("brand"))][:40]
                for j in jobs:
                    if j["state"] in ("running", "queued"):
                        j["progress"] = S.jobs.progress(j)
                    if cust:                                          # no paths from this Mac
                        j.pop("argv", None)
                        j["meta"] = {k: v for k, v in (j.get("meta") or {}).items() if k not in ("clips", "drive")}
                if cust:
                    ahead = [j for j in S.jobs.all() if j["state"] in ("queued", "running")]
                    for j in jobs:
                        if j["state"] == "queued":
                            j["ahead"] = sum(1 for x in ahead if x["created"] < j["created"])
                return self._send(200, {"version": __version__, "brands": [b for b in S.brand_names() if see(b)],
                                        "jobs": jobs, "runs": [r for r in S.runs() if see(r["brand"])],
                                        "libraries": [] if cust else S.libraries, "build": BUILD, "customer": cust})
            if a == ["system"]:
                return self._send(200, S.system(deep=q.get("deep") == "1"))
            if a == ["feed"]:                                 # everything the Watch feed needs, in one go
                if q.get("brand"):
                    self._see(q["brand"])
                    pairs = [(q["brand"], q.get("run", ""))]
                else:
                    o = workspace.owners(S.root)
                    pairs = [(r["brand"], r["run"]) for r in S.runs() if workspace.can_see(S.root, self.user, r["brand"], o)][:12]
                return self._send(200, {"items": S.feed(pairs)})
            if a[:1] == ["brands"] and len(a) == 2:
                return self._send(200, S.brand(a[1]))
            if a[:1] == ["runs"] and len(a) == 3:
                return self._send(200, S.run(a[1], a[2]))
            if a[:1] == ["plan"] and len(a) == 4:
                out = S.plan(a[1], a[2], a[3])
                try:
                    b_ = config.load_brand(S.root, a[1])
                    out["style"] = {"color": b_.CAPTION_COLOR, "highlight": b_.CAPTION_HIGHLIGHT, "look": b_.CAPTION_LOOK}
                except config.ConfigError:
                    out["style"] = {"color": "#FFFFFF", "highlight": "#F5C542", "look": "auto"}
                from . import caplooks
                ok = caplooks.available(S.root)
                out["looks"] = {k: {"label": v["label"], "feel": v["feel"], "ok": k in ok,
                                    "for": v["for"] if k in ok else v["for"] + " · needs the subject model: ./install.sh --vfx"}
                                for k, v in caplooks.LOOKS.items()}
                return self._send(200, out)
            if a[:1] == ["jobs"] and len(a) == 3 and a[2] == "trace":
                if workspace.is_customer(self.user):
                    raise PermissionError("that isn't available on your account")
                p = S.jobs.path(a[1], "trace.json") if S.jobs.get(a[1]) else ""
                if not p or not os.path.exists(p):
                    raise KeyError(a[1])
                with open(p, "rb") as f:
                    return self._send(200, f.read(), "application/json", {"Content-Disposition": f'attachment; filename="trace-{a[1]}.json"'})
            if a[:1] == ["jobs"] and len(a) == 2:
                j = S.jobs.get(a[1])
                if not j:
                    raise KeyError(a[1])
                j["progress"] = S.jobs.progress(j)
                j["log"] = S.jobs.tail(a[1], int(q.get("n", 80)))
                if workspace.is_customer(self.user):                # no paths from this Mac
                    j.pop("argv", None)
                    j["meta"] = {k: v for k, v in (j.get("meta") or {}).items() if k not in ("clips", "drive")}
                    for p_ in sorted({S.root, os.path.expanduser("~")}, key=len, reverse=True):
                        j["log"] = j["log"].replace(p_, "…")
                return self._send(200, j)
            if a == ["music"]:
                from . import music as musiclib, gemini
                g = gemini.settings(S.root)
                cust = workspace.is_customer(self.user)
                return self._send(200, {"tracks": [] if cust else musiclib.tracks(S.root),
                                        "score": bool(g["key"]) and (not cust or g["customers"])})
            if a == ["extras"]:
                return self._send(200, {"packs": extras.packs(S.root), "kits": sorted(extras.kits(S.root)),
                                        "looks": sorted(extras.looks(S.root))})
            if a == ["storage"]:
                return self._send(200, storage.status(S.root))
            if a == ["presets"]:
                return self._send(200, {"presets": S.presets()})
            if a == ["taste"]:
                from . import taste
                return self._send(200, {"brands": [taste.explain(S.root, b) for b in S.brand_names()]})
            if a == ["cleanup"]:
                from . import cleanup
                p = cleanup.plan(S.root)
                for it in p["items"]:
                    it.pop("files", None); it.pop("ids", None)
                    it["label"] = cleanup.LABELS[it["kind"]]
                    it["path"] = os.path.relpath(it["path"], S.root) if it["path"].startswith(S.root) else os.path.basename(it["path"])
                p["last"] = cleanup.last(S.root)
                return self._send(200, p)
            if a == ["scenes"]:
                from . import generate, productcut
                return self._send(200, {"scenes": S.scenes_list(), "generator": generate.pick(S.root)[0],
                                        "sam3": productcut.sam_ready(S.root),
                                        "brands": [{"name": b, "product": _brand_product(S.root, b)} for b in S.brand_names()]})
            if a == ["uploads"]:
                if workspace.is_customer(self.user):
                    n = self.user["name"]
                    return self._send(200, {"uploads": workspace.recent(S.root, n), "used_gb": round(workspace.used_bytes(S.root, n) / 1e9, 2),
                                            "cap_gb": signup.settings(S.root)["upload_gb"] or workspace.UPLOAD_GB})
                return self._send(200, {"uploads": storage.recent(S.root)})
            if a == ["trash"]:
                its = [i for i in trash.items(S.root) if workspace.can_see(S.root, self.user, i.get("brand"))]
                return self._send(200, {"items": its, "bytes": sum(i.get("bytes", 0) for i in its), "keep_days": trash.KEEP_DAYS})
            if a == ["results"]:
                if q.get("brand"):
                    self._see(q["brand"])
                es = [e for e in results.load(S.root, q.get("brand") or None) if workspace.can_see(S.root, self.user, e.get("brand"))]
                return self._send(200, {"entries": es, "insights": results.insights(es)})
        if method == "POST":
            if a == ["render"]:
                b = self._body()
                if b.get("mode") != "edit":
                    self._see(b.get("brand", ""))
                counted = self._pay()
                j = S.start_render(b)
                counted()
                return self._send(200, self._job_out(j))
            if a[:1] == ["jobs"] and len(a) == 3 and a[2] == "cancel":
                return self._send(200, self._job_out(S.jobs.cancel(a[1]) or {}))
            if a[:1] == ["jobs"] and len(a) == 3 and a[2] == "retry":
                j = S.jobs.get(a[1])
                if not j:
                    raise KeyError(a[1])
                counted = self._pay()
                meta = {k: v for k, v in (j.get("meta") or {}).items() if k not in ("by", "customer")}
                j = S.jobs.submit(j["kind"], j["brand"], j["argv"], j["title"], meta)
                counted()
                return self._send(200, self._job_out(j))
            if a == ["brands", "new"]:                       # first-run guide: a brand from a website (or the example)
                b = self._body()
                name = (b.get("name") or "").strip().lower()
                name = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")[:40]
                if not name:
                    raise ValueError("give the brand a short name")
                cust = workspace.is_customer(self.user)
                if cust:                                         # names that can't be mistaken for anyone else's
                    taken = S.brand_names()
                    if name == "example" or workspace.is_edit_brand(name) or any(name == t or t.startswith(name + "-") or name.startswith(t + "-") for t in taken):
                        raise ValueError("that brand name is taken: try a longer one (your shop's full name works)")
                    mine = [x for x, who in workspace.owners(S.root).items() if who == self.user["name"] and x in taken
                            and not workspace.is_edit_brand(x)]
                    if len(mine) >= 5:
                        raise ValueError("you can have up to 5 brands: delete one first")
                    workspace.set_owner(S.root, name, self.user["name"])   # claimed before the file exists
                if b.get("site"):
                    from . import brandscan
                    try:
                        notes = []
                        r = brandscan.make_brand(S.root, name, b["site"], b.get("kit") or None, b.get("subject") or None,
                                                 notes.append, public_only=cust)
                    except brandscan.ScanError as e:
                        if cust and not os.path.exists(os.path.join(S.root, "brands", f"{name}.env")):
                            workspace.set_owner(S.root, name, None)
                        raise ValueError(str(e)) from None
                    return self._send(200, r | {"notes": notes})
                dst = os.path.join(S.root, "brands", f"{name}.env")
                if os.path.exists(dst):
                    raise ValueError(f"a brand called {name} already exists")
                src = extras.kits(S.root).get(b.get("kit")) if b.get("kit") else os.path.join(S.root, "brands", "example.env")
                shutil.copy(src, dst)
                if b.get("subject"):
                    config.write_values(dst, {"SUBJECT": b["subject"]})
                return self._send(200, {"brand": name, "name": name, "subject": b.get("subject", ""), "notes": []})
            if a[:1] == ["brands"] and len(a) == 2:
                vals = self._body().get("values") or {}
                if workspace.is_customer(self.user):
                    workspace.check_values(S.root, self.user["name"], a[1], vals)
                return self._send(200, S.save_brand(a[1], vals))
            if a[:1] == ["brands"] and len(a) == 3 and a[2] == "commit":
                return self._send(200, S.commit_brand(a[1], self._body().get("message")))
            if a[:1] == ["plan"] and len(a) == 4:
                b = self._body()
                counted = self._pay()
                j = S.rerender_plan(a[1], a[2], a[3], b.get("shots") or [], bool(b.get("draft", True)))
                counted()
                return self._send(200, self._job_out(j))
            if a == ["cleanup"]:
                from . import cleanup
                kinds = tuple(k for k in (self._body().get("kinds") or cleanup.AUTO) if k in cleanup.LABELS)
                r = cleanup.apply(S.root, kinds)
                r["free_gb"] = round(cleanup.free_gb(S.root), 2)
                return self._send(200, r)
            if a[:1] == ["scenes"] and len(a) == 3 and a[2] == "use":
                return self._send(200, S.scene_to_upload(a[1]))
            if a == ["presets"]:
                b = self._body()
                return self._send(200, S.save_preset(b.get("name"), b.get("form")))
            if a[:1] == ["presets"] and len(a) == 3 and a[2] == "delete":
                return self._send(200, S.delete_preset(unquote(a[1])))
            if a == ["scene", "cut"]:
                return self._send(200, S.scene_cut(self._body()))
            if a == ["scene"]:
                return self._send(200, self._job_out(S.start_scene(self._body())))
            if a == ["recaption"]:
                b = self._body()
                self._see(b.get("brand", ""))
                self._pay()                                       # one job at a time; a re-caption isn't charged
                n = str(b.get("variation") or "v1").lstrip("v")
                return self._send(200, self._job_out(S.recaption(b.get("brand", ""), b.get("run", ""), n, b)))
            if a == ["final"]:
                b = self._body()
                self._see(b.get("brand", ""))
                counted = self._pay()
                j = S.make_final(b.get("brand", ""), b.get("run", ""), b.get("variations"), hq=bool(b.get("hq")))
                counted()
                return self._send(200, self._job_out(j))
            if a == ["pick"]:
                b = self._body()
                self._see(b.get("brand", ""))
                return self._send(200, {"picked": S.set_pick(b["brand"], b["run"], b["variation"], bool(b.get("on")))})
            if a == ["delete"]:
                b = self._body()
                self._see(b.get("brand", ""))
                return self._send(200, S.delete(b.get("brand", ""), b.get("run", ""), b.get("variation") or None))
            if a[:1] == ["trash"] and len(a) == 3 and a[2] == "restore":
                it = next((i for i in trash.items(S.root) if i.get("id") == a[1]), None)
                if it is not None:
                    self._see(it.get("brand", ""))
                return self._send(200, trash.restore(S.root, a[1]))
            if a == ["trash", "empty"]:
                b = self._body()
                return self._send(200, {"freed": trash.purge(S.root, tid=b.get("id") or None)})
            if a == ["results"]:
                b = self._body()
                self._see(b.get("brand", ""))
                return self._send(200, results.record(S.root, b))
            if a == ["open"]:
                b = self._body()
                p, _ = S.locate(b.get("brand", ""), b.get("run", ""))
                from .util import open_path
                open_path(p)
                return self._send(200, {"opened": p})
            if a == ["doctor"]:
                return self._send(200, S.run_cli("doctor"))
            if a == ["update"]:
                b = self._body()
                args = ["update"] + (["--check"] if b.get("check", True) else []) + (["--rollback"] if b.get("rollback") else [])
                return self._send(200, S.run_cli(*args, timeout=900))
            if a == ["upload", "new"]:
                return self._send(200, {"session": uuid.uuid4().hex[:12]})
            if a == ["storage"]:
                if not self.user.get("admin"):
                    return self._err(403, "only an admin can change where uploads go")
                path = storage.set_uploads(S.root, (self._body().get("path") or "").strip())
                return self._send(200, storage.status(S.root) | {"set": path})
        if method == "PUT" and a[:1] == ["music"] and len(a) == 2:        # a song for your track library
            from . import music as musiclib
            if workspace.is_customer(self.user):
                raise PermissionError("choose songs from your Google Drive")
            nm = SAFE_NAME.sub("_", os.path.basename(unquote(a[1]))).strip(" .")
            if os.path.splitext(nm)[1].lower() not in musiclib.AUDIO:
                raise ValueError("that isn't an audio file (mp3, wav, m4a, aac, flac, ogg)")
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 80e6:
                raise ValueError("songs up to 80 MB")
            dst = os.path.join(musiclib.library(S.root), nm)
            with open(dst + ".part", "wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                os.remove(dst + ".part")
                raise ValueError("upload interrupted")
            os.replace(dst + ".part", dst)
            return self._send(200, {"tracks": musiclib.tracks(S.root), "name": nm})
        if method == "PUT" and a[:1] == ["upload"] and len(a) == 3:
            n = int(self.headers.get("Content-Length") or 0)
            return self._send(200, S.upload(a[1], a[2], self.rfile, n, (self.user or {}).get("name", "")))
        raise KeyError("/".join(parts))

    def _file(self, path, base):
        real, base = os.path.realpath(path), os.path.realpath(base)
        if not real.startswith(base + os.sep) or not os.path.isfile(real):
            raise KeyError(os.path.basename(path))
        size = os.path.getsize(real)
        ctype = mimetypes.guess_type(real)[0] or "application/octet-stream"
        if real.endswith(".html"):
            ctype = "text/html"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else end
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        n = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(n))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, max-age=300")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(real, "rb") as f:
            f.seek(start)
            left = n
            while left > 0:
                chunk = f.read(min(1 << 18, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


def probe_size(path):
    """(width, height) of a video, or None."""
    try:
        p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=20)
        w, h = (int(x) for x in p.stdout.strip().split(",")[:2])
        return w, h
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _page():
    with open(os.path.join(os.path.dirname(__file__), "web", "index.html"), encoding="utf-8") as f:
        return f.read()


def _already_running(port):
    """The /api/state of whatever answers on this port, or None."""
    import urllib.error
    import urllib.request
    try:
        for path in ("/api/ping", "/api/state"):                # ping first: it answers even when a login is required
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
                    return json.load(r)
            except urllib.error.HTTPError:
                continue
        return None
    except Exception:                                          # noqa: BLE001
        return None


def lan_addresses(port):
    """Ways to reach this Mac from another device: Bonjour name, LAN IP, Tailscale IP (when installed)."""
    import socket
    out = []
    try:
        host = socket.gethostname().split(".")[0]
        if host:
            out.append(f"http://{host}.local:{port}/")
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))                               # no packet is sent; this just picks the LAN interface
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127."):
            out.append(f"http://{ip}:{port}/")
    except OSError:
        pass
    ts = shutil.which("tailscale") or ("/Applications/Tailscale.app/Contents/MacOS/Tailscale"
                                         if os.path.exists("/Applications/Tailscale.app/Contents/MacOS/Tailscale") else None)
    if ts:
        try:
            ip = subprocess.run([ts, "ip", "-4"], capture_output=True, text=True, timeout=3).stdout.strip().splitlines()
            if ip:
                out.append(f"http://{ip[0]}:{port}/  (Tailscale)")
        except (OSError, subprocess.SubprocessError):
            pass
    return out


def _cloudflared():
    for c in (shutil.which("cloudflared"), "/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared"):
        if c and os.path.exists(c):
            return c
    return None


def start_tunnel(port, name=None, on_url=None, note=None):
    """A Cloudflare tunnel to this dashboard. name=None: a free quick tunnel with a random
    https://….trycloudflare.com link (new each time). name: your own named tunnel (a fixed address on your domain)."""
    cf = _cloudflared()
    if not cf:
        raise RuntimeError("cloudflared isn't installed: brew install cloudflared")
    # a named tunnel is pointed straight at the dashboard (no config.yml); its hostname comes from the DNS route
    args = [cf, "tunnel", "--no-autoupdate"] + (["run", "--url", f"http://127.0.0.1:{port}", name] if name
                                               else ["--url", f"http://127.0.0.1:{port}"])
    if name:                                          # a cloudflared left over from a previous dashboard (killed without
        _stop_stale_tunnels(port, name)               # its child) keeps routing to a dead port: stop it first
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    p.tail = []                                       # its last lines, to say why when it exits
    pat = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

    def watch():
        told, last = False, {}
        for line in p.stdout:
            if line.strip():
                p.tail = (p.tail + [line.strip()])[-12:]
            if note:                                  # so serve.log shows the tunnel's health, not just the link
                if "Registered tunnel connection" in line:
                    loc = re.search(r"location=(\w+)", line)
                    note("tunnel connected" + (f" via Cloudflare {loc.group(1)}" if loc else ""), False)
                elif " ERR " in line:
                    msg = re.sub(r"\s+", " ", line.split(" ERR ", 1)[1]).strip()[:200]
                    key = msg[:60]
                    if time.time() - last.get(key, 0) > 60:          # the same error at most once a minute
                        last[key] = time.time()
                        note("cloudflared: " + msg, True)
            m = pat.search(line)
            if m and not told and on_url:
                told = True
                on_url(m.group(0))
            elif name and not told and "Registered tunnel connection" in line and on_url:
                told = True
                on_url(None)
    threading.Thread(target=watch, daemon=True).start()
    return p


def _stop_stale_tunnels(port, name):
    """Stop cloudflared processes running this exact tunnel to this port that aren't ours (orphans)."""
    try:
        out = subprocess.run(["pgrep", "-f", f"cloudflared tunnel --no-autoupdate run --url http://127.0.0.1:{port} {name}"],
                             capture_output=True, text=True, timeout=5).stdout.split()
    except Exception:                                    # noqa: BLE001 — never let the tidy-up stop the tunnel starting
        return
    for pid in out:
        try:
            if int(pid) != os.getpid():
                os.kill(int(pid), signal.SIGTERM)
        except (ValueError, ProcessLookupError, PermissionError):
            pass
    if out:
        time.sleep(1)


def _why(tail):
    """The useful part of cloudflared's last words: its last error, else its last line."""
    errs = [l for l in tail if " ERR " in l or "error" in l.lower() or "failed" in l.lower()]
    line = (errs or tail or [""])[-1]
    line = re.sub(r"^\S+\s+(ERR|INF|WRN)\s+", "", line)
    return re.sub(r"\s+", " ", line).strip()[:180]


class TunnelKeeper:
    """Keeps a Cloudflare tunnel up for as long as the dashboard runs: if cloudflared exits (network change, sleep,
    a Cloudflare hiccup), it starts again, waiting 3 s, then longer (up to 20 s) while it keeps failing, and says why."""

    def __init__(self, port, name, on_url, say, note=None):
        self.port, self.name, self.on_url, self.say, self.note = port, name, on_url, say, note
        self.proc, self.stopping, self.restarts = None, False, 0

    def start(self):
        self.proc = start_tunnel(self.port, self.name, self.on_url, self.note)   # raises if cloudflared is missing
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        wait = 3
        while not self.stopping:
            up_since = time.time()
            self.proc.wait()
            if self.stopping:
                return
            if time.time() - up_since > 300:
                wait = 3                                          # it had been fine for a while: retry quickly
            self.restarts += 1
            why = _why(getattr(self.proc, "tail", []))
            self.say(f"tunnel dropped (exit {self.proc.returncode}{': ' + why if why else ''}) — reconnecting in {wait}s")
            time.sleep(wait)
            wait = min(20, wait * 2)                              # a dead site costs more than a quick retry
            try:
                self.proc = start_tunnel(self.port, self.name, self.on_url, self.note)
            except RuntimeError as e:
                self.say(f"tunnel can't start: {e}")

    def stop(self):
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def serve(root, port=7860, inbox=None, open_browser=True, libraries=(), lan=False, login=False, tunnel=None):
    import errno
    from . import ui
    url = f"http://127.0.0.1:{port}/"
    # --tunnel: still bound to this Mac only, but reached through Cloudflare by any address, so sign-in is required
    Handler.lan, Handler.require_login = bool(lan or tunnel), bool(lan or login or tunnel)
    Handler.auth = auth.Auth(root)
    Handler.csp = security.csp_mode(root)
    if tunnel and not Handler.auth.has_users():
        ui.error("a live link needs an account first (it's reachable from the internet): ./studio users add <name> --admin")
        return 1
    try:                                                       # bind before touching the job queue
        httpd = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), Handler)
    except OSError as e:
        if e.errno not in (errno.EADDRINUSE, 48, 98):
            raise
        other = _already_running(port)
        stop = f"lsof -ti tcp:{port} | xargs kill"
        if other and other.get("build") == BUILD:
            ui.step("dashboard", f"already running — opening {url}")
            if open_browser:
                from .util import open_path
                open_path(url)
            return 0
        if other:
            ui.error(f"an older dashboard (v{other.get('version', '?')}) is still running on port {port}")
            ui.info(f"stop it (Ctrl-C in its terminal, or: {stop}), then run ./studio serve again")
        else:
            ui.error(f"port {port} is in use by another app — try: ./studio serve --port {port + 10}")
        return 1
    try:
        Handler.studio = Studio(root, inbox, libraries)
    except RuntimeError as e:
        httpd.server_close()
        ui.error(str(e))
        return 1
    httpd.daemon_threads = True
    install_collectors(root, Handler.studio, lambda: tunnel_proc)
    Handler.studio.jobs.log.write("info", "started", version=__version__, port=port, pid=os.getpid(), tunnel=bool(tunnel))
    ui.banner("dashboard", url)
    if lan:
        for a in lan_addresses(port):
            ui.step("other devices", a)
        n = len(Handler.auth.users())
        ui.step("sign-in", f"required · {n} account(s)" + ("" if n else " — create the first one: open the link above on this Mac, or ./studio users add <name>"))
        ui.info("only open it on networks you trust (home Wi-Fi, Tailscale): it's plain http, so use Tailscale away from home")
    elif login:
        ui.step("sign-in", f"required · {len(Handler.auth.users())} account(s)")
    tunnel_proc = None
    from .llm import toml_error
    bad = toml_error(root)
    if bad:
        ui.error(bad)
        Handler.studio.jobs.log.write("error", "studio.toml unreadable", error=bad)
        if tunnel is True:                                      # don't swap your own address for a random link
            ui.info("not starting a temporary link instead of your own address: fix studio.toml, then restart")
            httpd.server_close()
            return 1
    if tunnel is True:                                          # --tunnel alone: your own address if one is set up
        from .tunnel import configured
        tc = configured(root)
        if tc["name"]:
            tunnel = tc["name"]
    fixed = ""
    if tunnel and tunnel is not True:
        from .tunnel import configured
        tc = configured(root)
        fixed = tc["hostname"] if tc["name"] == tunnel else ""
    if tunnel:
        def told(link):
            if link:
                ui.step("live link", f"{link}   (works anywhere · sign-in required · new link each time)")
                if shutil.which("pbcopy"):
                    subprocess.run(["pbcopy"], input=link, text=True)
                    ui.info("copied to your clipboard")
            else:
                ui.step("live link", (f"https://{fixed}   (always the same address · sign-in required)" if fixed
                                      else f"your tunnel {tunnel!r} is connected (its address is the hostname you routed to it)"))
        try:
            tunnel_proc = TunnelKeeper(port, None if tunnel is True else tunnel, told, lambda m: ui.warn(m),
                                       lambda m, bad: (ui.warn if bad else ui.info)(m))
            tunnel_proc.start()
            ui.step("sign-in", f"required · {len(Handler.auth.users())} account(s) · 5 wrong passwords lock a visitor out")
        except RuntimeError as e:
            ui.error(str(e))
            httpd.server_close()
            return 1
    ui.info("Ctrl-C to stop · renders started here keep their logs in .studio/jobs/")
    st = Handler.studio
    runs = st.runs()
    for i, lib in enumerate(st.libraries):
        n = sum(1 for r in runs if r["library"] == ("studio" if i == 0 else lib))
        ui.step("library", f"{lib} · {n} run(s)" + ("" if os.path.isdir(lib) else " · folder not found"))
    for err in CONFIG_ERRORS:
        ui.warn(err)
    if open_browser:
        from .util import open_path
        threading.Timer(0.6, lambda: open_path(url)).start()
    def _term(*_):                                      # launchd stops us with SIGTERM: stop cloudflared too, or it
        raise KeyboardInterrupt                           # lingers, routing the address to a dashboard that isn't there
    signal.signal(signal.SIGTERM, _term)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if tunnel_proc:
            tunnel_proc.stop()                                 # the link stops with the dashboard
    return 0


def metrics_token(root):
    """A bearer token that lets something off this Mac scrape /metrics: env STUDIO_METRICS_TOKEN or studio.toml
    [metrics] token. Without one, /metrics only answers on this Mac."""
    t = os.environ.get("STUDIO_METRICS_TOKEN", "")
    if t:
        return t
    try:
        import tomllib
        with open(os.path.join(root, "studio.toml"), "rb") as f:
            return str((tomllib.load(f).get("metrics") or {}).get("token", ""))
    except (OSError, ValueError, ImportError):
        return ""


def install_collectors(root, studio, tunnel_ref=lambda: None):
    """Gauges read at scrape time: queue, disk, memory, tunnel, backups, watchdog, version, uptime."""
    def collect():
        out = [("studio_build_info", {"version": __version__}, 1, "Running version"),
               ("studio_uptime_seconds", {}, time.time() - obs.START, "Seconds since the dashboard started")]
        jobs = studio.jobs.all()
        for st in ("queued", "running", "preparing"):
            out.append(("studio_jobs", {"state": st}, sum(1 for j in jobs if j["state"] == st), "Jobs by state"))
        out.append(("studio_worker_up", {}, int(studio.jobs.worker_alive()), "1 while the render worker thread is alive"))
        try:
            out.append(("studio_disk_free_bytes", {}, shutil.disk_usage(root).free, "Free disk space"))
        except OSError:
            pass
        mem = obs.mem_available_gb()
        if mem is not None:
            out.append(("studio_memory_available_bytes", {}, mem * 1e9, "Memory available to new processes"))
        tp = tunnel_ref()
        if tp is not None:
            alive = bool(getattr(tp, "proc", None)) and tp.proc.poll() is None
            out += [("studio_tunnel_up", {}, int(alive), "1 while cloudflared is running"),
                    ("studio_tunnel_restarts", {}, getattr(tp, "restarts", 0), "cloudflared restarts")]
        try:
            from . import backup
            d = backup.folder(root)
            zs = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".zip")] if os.path.isdir(d) else []
            if zs:
                out.append(("studio_backup_age_seconds", {}, time.time() - max(os.path.getmtime(z) for z in zs),
                            "Seconds since the newest backup"))
        except Exception:                                       # noqa: BLE001
            pass
        wd = _read_json(os.path.join(root, ".studio", "watchdog.json"), {}) or {}
        for t in ("local", "public"):
            if isinstance(wd.get(t), dict) and wd[t].get("last"):
                out.append(("studio_watchdog_up", {"target": t}, int(bool(wd[t].get("up"))), "Watchdog view of each target"))
        return out
    obs.M.collectors[:] = [collect]


def argv_preview(job):
    return "./studio " + " ".join(shlex.quote(x) for x in job["argv"])
