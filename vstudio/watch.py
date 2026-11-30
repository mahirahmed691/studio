"""Drop-folder automation: `studio watch <brand> <inbox>`.

Drop a folder of clips into the inbox (optionally with script.txt / scripts/*.txt and a job.txt of extra
render flags such as `-n 2 --formats all --lang en+ar`). When the folder has stopped changing for SETTLE
seconds (AirDrop / Finder copies finish), it is rendered, then moved to inbox/done/ (or inbox/failed/
with the error), and you get a notification with the review page.

Safety rails:
  • one watcher per inbox (lock file holding the pid; stale locks are taken over)
  • jobs are claimed with an atomic rename into .processing/, so a crash never renders twice;
    anything left there on start goes back to the queue once, then to failed/
  • a render runs as a child process with a timeout; the watcher survives any failure
  • no render starts with less than MIN_FREE_GB free disk
  • every event goes to inbox/watch.log and the current state to inbox/status.json
"""
import json
import os
import platform
import plistlib
import shlex
import shutil
import signal
import subprocess
import sys
import time

from . import ui
from .util import notify, open_path

VIDEO = {".mov", ".mp4", ".m4v", ".heic", ".jpg", ".jpeg", ".png"}
SKIP = {"done", "failed", ".processing"}
MIN_FREE_GB = 3.0


class Inbox:
    def __init__(self, path, settle=20.0):
        self.path = os.path.abspath(os.path.expanduser(path))
        self.settle = settle
        for d in SKIP:
            os.makedirs(os.path.join(self.path, d), exist_ok=True)
        self.log_path = os.path.join(self.path, "watch.log")
        self._seen = {}                                  # name -> (signature, first time seen unchanged)

    # ── observability
    def log(self, msg):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        ui.info(msg)

    def status(self, state, **kw):
        """Written only when something changes — on a synced (Drive) inbox, rewriting every poll would churn uploads."""
        kw.update(state=state, pid=os.getpid(), queued=[j for j in self.candidates()])
        if kw == getattr(self, "_last_status", None):
            return
        self._last_status = dict(kw)
        kw["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        tmp = os.path.join(self.path, ".status.tmp")
        with open(tmp, "w") as f:
            json.dump(kw, f, indent=1)
        os.replace(tmp, os.path.join(self.path, "status.json"))

    # ── locking
    def lock(self):
        lp = os.path.join(self.path, ".watch.lock")
        if os.path.exists(lp):
            try:
                pid = int(open(lp).read().strip() or 0)
                os.kill(pid, 0)
                if pid != os.getpid():
                    raise SystemExit(f"another watcher (pid {pid}) is already running on {self.path}")
            except (ValueError, ProcessLookupError, PermissionError):
                pass                                     # stale lock: previous watcher died
        open(lp, "w").write(str(os.getpid()))
        return lp

    # ── jobs
    def candidates(self):
        try:
            names = sorted(os.listdir(self.path))
        except FileNotFoundError:
            return []
        return [n for n in names if n not in SKIP and not n.startswith(".")
                and os.path.isdir(os.path.join(self.path, n))]

    def signature(self, folder):
        n, size, newest = 0, 0, 0.0
        for root, _, files in os.walk(folder):
            for f in files:
                try:
                    st = os.stat(os.path.join(root, f))
                except FileNotFoundError:
                    continue
                n += 1; size += st.st_size; newest = max(newest, st.st_mtime)
        return n, size, newest

    def ready(self, now=None):
        """Job folders that hold media and haven't changed for `settle` seconds."""
        now = now or time.time()
        out = []
        for name in self.candidates():
            folder = os.path.join(self.path, name)
            sig = self.signature(folder)
            if not has_media(folder):
                continue
            prev = self._seen.get(name)
            if not prev or prev[0] != sig:
                self._seen[name] = (sig, now)
                continue
            if now - prev[1] >= self.settle and now - sig[2] >= self.settle:
                out.append(name)
        return out

    def claim(self, name):
        src = os.path.join(self.path, name)
        dst = os.path.join(self.path, ".processing", name)
        os.rename(src, dst)                              # atomic on one filesystem
        self._seen.pop(name, None)
        return dst

    def finish(self, work, ok, note=""):
        name = os.path.basename(work)
        dest_dir = os.path.join(self.path, "done" if ok else "failed")
        dst = os.path.join(dest_dir, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}")
        os.rename(work, dst)
        if note:
            open(os.path.join(dst, "result.txt" if ok else "error.txt"), "w", encoding="utf-8").write(note + "\n")
        return dst

    def recover(self):
        """Jobs left in .processing by a crash: retry once, then give up into failed/."""
        proc = os.path.join(self.path, ".processing")
        for name in os.listdir(proc):
            src = os.path.join(proc, name)
            if os.path.exists(os.path.join(src, ".retried")):
                self.finish(src, False, "watcher stopped twice while rendering this — check watch.log")
                self.log(f"✗ {name}: interrupted twice, moved to failed/")
            else:
                open(os.path.join(src, ".retried"), "w").close()
                os.rename(src, os.path.join(self.path, name))
                self.log(f"↻ {name}: interrupted last time, queued again")


def has_media(folder):
    for root, _, files in os.walk(folder):
        if any(os.path.splitext(f)[1].lower() in VIDEO for f in files):
            return True
    return False


def job_args(folder):
    """Extra render flags from job.txt, plus the folder's own script(s)."""
    extra = []
    jt = os.path.join(folder, "job.txt")
    if os.path.exists(jt):
        lines = [l for l in open(jt, encoding="utf-8").read().splitlines() if l.strip() and not l.lstrip().startswith("#")]
        extra = shlex.split(" ".join(lines))
    if "-t" not in extra and "--script" not in extra:
        for cand in ("scripts", "script.txt"):
            p = os.path.join(folder, cand)
            if os.path.exists(p):
                extra += ["-t", p]
                break
    brand = None
    if "--brand" in extra:                              # job.txt may switch brand: --brand other-brand
        i = extra.index("--brand")
        brand = extra[i + 1] if i + 1 < len(extra) else None
        del extra[i:i + 2]
    return brand, extra


def clips_dir(folder):
    """The job folder itself, or its clips/ subfolder if there is one."""
    sub = os.path.join(folder, "clips")
    return sub if os.path.isdir(sub) else folder


def render_job(root, brand, folder, base_args, timeout, log):
    jb, extra = job_args(folder)
    brand = jb or brand
    result = os.path.join(folder, ".result.json")
    cmd = [sys.executable, "-m", "vstudio", "render", brand, clips_dir(folder), "--no-open", *base_args, *extra]
    env = dict(os.environ, STUDIO_PLAIN="1", STUDIO_NO_NOTIFY="1", STUDIO_RESULT_FILE=result,
               PYTHONPATH=root, STUDIO_ROOT=root)
    log(f"▶ {os.path.basename(folder)}: {' '.join(shlex.quote(c) for c in cmd[3:])}")
    t0 = time.time()
    with open(os.path.join(folder, "render.log"), "w", encoding="utf-8") as out:
        try:
            p = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                               timeout=timeout)
            code = p.returncode
        except subprocess.TimeoutExpired:
            code = -9
    res = json.load(open(result)) if os.path.exists(result) else {}
    res.update(code=code, seconds=round(time.time() - t0), brand=brand)
    if code == -9:
        res["error"] = f"timed out after {timeout // 60} min"
    elif code != 0 and not res.get("ok"):
        lines = [l.strip() for l in open(os.path.join(folder, "render.log"), encoding="utf-8", errors="replace")
                 .read().splitlines() if l.strip()]
        key = [l for l in lines if l.startswith(("✖", "Traceback")) or "failed" in l or l.startswith("⚠")]
        res["error"] = " | ".join((key or lines)[-3:]) or f"exit {code}"
    return res


def free_gb(path):
    return shutil.disk_usage(path).free / 1e9


def return_videos(res, dst):
    """Copy finished videos next to the job in done/ — on a shared Drive folder, whoever dropped the clips gets them."""
    out = res.get("out_dir") or ""
    if not os.path.isdir(out):
        return 0
    rd = os.path.join(dst, "renders")
    os.makedirs(rd, exist_ok=True)
    n = 0
    for f in sorted(os.listdir(out)):
        if f.endswith(".mp4"):
            shutil.copy2(os.path.join(out, f), os.path.join(rd, f))
            n += 1
    return n


def run(root, brand, inbox_path, base_args=(), settle=20.0, poll=5.0, once=False, open_review=True, timeout=3600,
        give_back=False):
    try:
        inbox = Inbox(inbox_path, settle)
        lp = inbox.lock()
    except PermissionError as e:
        # macOS privacy: a background item may not read cloud/Desktop folders until you allow it
        print(f"studio watch: no permission for {inbox_path} ({e}).\n"
              "  Fix: System Settings → Privacy & Security → Full Disk Access → add "
              f"{sys.executable} (or run the watcher from a terminal once and click Allow).", file=sys.stderr, flush=True)
        notify("studio watch", "needs permission for the inbox folder — see Privacy & Security")
        return 0                                          # exit cleanly: launchd won't loop on it

    stop = {"now": False}

    def _stop(*_):
        stop["now"] = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    ui.banner(f"watch · {brand}", inbox.path)
    inbox.log(f"watching {inbox.path} (brand {brand}, settle {settle:.0f}s, flags: {' '.join(base_args) or '-'})")
    inbox.recover()
    done = 0
    try:
        while not stop["now"]:
            jobs = inbox.ready()
            inbox.status("idle" if not jobs else "starting", done=done)
            for name in jobs:
                if stop["now"]:
                    break
                if free_gb(inbox.path) < MIN_FREE_GB:
                    inbox.log(f"⚠ only {free_gb(inbox.path):.1f} GB free — waiting before rendering {name}")
                    inbox.status("low-disk", done=done)
                    break
                work = inbox.claim(name)
                inbox.status("rendering", job=name, done=done)
                res = render_job(root, brand, work, list(base_args), timeout, inbox.log)
                ok = res.get("ok", 0) > 0
                note = json.dumps(res, indent=1)
                dst = inbox.finish(work, ok, note)
                done += 1
                if ok:
                    inbox.log(f"✓ {name}: {res['ok']}/{res['total']} video(s) in {res['seconds']}s → {res.get('out_dir')}")
                    if give_back:
                        inbox.log(f"  ↩ {return_videos(res, dst)} video(s) copied to done/{os.path.basename(dst)}/renders")
                    notify(f"studio: {name}", f"{res['ok']} video(s) ready")
                    if open_review and res.get("review"):
                        open_path(res["review"])
                else:
                    inbox.log(f"✗ {name}: {res.get('error', 'failed')} (folder moved to {os.path.relpath(dst, inbox.path)})")
                    notify(f"studio: {name}", "render failed — see failed/ in the inbox")
            if once and not any(has_media(os.path.join(inbox.path, n)) for n in inbox.candidates()):
                break
            if once and not jobs:
                # --once: wait only as long as a pending folder needs to settle
                time.sleep(min(poll, 1.0))
                continue
            time.sleep(poll)
    finally:
        inbox.status("stopped", done=done)
        inbox.log(f"stopped after {done} job(s)")
        try:
            os.remove(lp)
        except FileNotFoundError:
            pass
    return 0


# ── run at login (macOS launchd)
def label(brand):
    return f"com.studio.watch.{brand}"


def plist_path(brand):
    return os.path.expanduser(f"~/Library/LaunchAgents/{label(brand)}.plist")


def plist(root, brand, inbox, base_args=()):
    inbox = os.path.abspath(os.path.expanduser(inbox))
    return {
        "Label": label(brand),
        "ProgramArguments": [os.path.join(root, "studio"), "watch", brand, inbox, *base_args],
        "WorkingDirectory": root,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},             # restart if it crashes, not if you stop it
        "ThrottleInterval": 30,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "Nice": 5,
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                                 "STUDIO_PLAIN": "1", "PYTHONUNBUFFERED": "1"},
        # launchd opens these itself, before studio runs: they must be somewhere it can always write. A cloud
        # folder (~/Library/CloudStorage/…) isn't — launchd fails with "Bootstrap failed: 5: Input/output error".
        "StandardOutPath": log_path(brand),
        "StandardErrorPath": log_path(brand),
    }


def log_path(brand):
    return os.path.expanduser(f"~/Library/Logs/studio/watch-{brand}.log")


def install(root, brand, inbox, base_args=(), settle=20.0):
    base_args = list(base_args) + (["--settle", f"{settle:g}"] if settle != 20.0 else [])
    if platform.system() != "Darwin":
        raise SystemExit("--install sets up a macOS login item (launchd). On Linux, run it under systemd --user instead.")
    os.makedirs(os.path.expanduser(inbox), exist_ok=True)
    p = plist_path(brand)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.makedirs(os.path.dirname(log_path(brand)), exist_ok=True)
    uid = os.getuid()
    target = f"gui/{uid}/{label(brand)}"
    subprocess.run(["launchctl", "bootout", target], capture_output=True)   # replace any old one
    for _ in range(20):                                   # bootout is asynchronous: wait until it's really gone
        if subprocess.run(["launchctl", "print", target], capture_output=True).returncode != 0:
            break
        time.sleep(0.25)
    with open(p, "wb") as f:
        plistlib.dump(plist(root, brand, inbox, base_args), f)
    lint = subprocess.run(["plutil", "-lint", p], capture_output=True, text=True)
    if lint.returncode != 0:
        raise SystemExit(f"the login item file is invalid: {lint.stdout.strip()}")
    r = None
    for attempt in range(3):
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", p], capture_output=True, text=True)
        if r.returncode == 0:
            break
        time.sleep(1.0 + attempt)
    if r.returncode != 0:
        raise SystemExit(f"launchctl bootstrap failed: {r.stderr.strip() or r.returncode}\n"
                         f"  details: launchctl print {target}   ·   log: {log_path(brand)}\n"
                         f"  meanwhile you can run the watcher in a terminal: drop --install from the command")
    return p


def uninstall(brand):
    p = plist_path(brand)
    if platform.system() == "Darwin":
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label(brand)}"], capture_output=True)
    if os.path.exists(p):
        os.remove(p)
        return p
    return None
