"""Shared plumbing: subprocess runner with logging, ffprobe, cache keys, console output."""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time


class StudioError(Exception):
    pass


class Log:
    """Everything external goes to run.log; the console gets one clean line per step."""

    def __init__(self, path=None):
        self.f = open(path, "a", encoding="utf-8") if path else None
        self.t0 = time.time()
        self.stages = {}
        self.v, self.count = 0, 1                         # current variation, for progress events
        self.progress = os.environ.get("STUDIO_PROGRESS_FILE")

    def event(self, **kw):
        """One JSON line per stage change → the dashboard's live progress (STUDIO_PROGRESS_FILE)."""
        if not self.progress:
            return
        kw.update(t=round(time.time(), 2), v=self.v, count=self.count)
        try:
            with open(self.progress, "a", encoding="utf-8") as f:
                f.write(json.dumps(kw) + "\n")
        except OSError:
            pass

    def write(self, msg):
        if self.f:
            self.f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
            self.f.flush()

    def stage(self, name):
        return _Stage(self, name)

    def tail(self, n=15):
        if not self.f:
            return ""
        self.f.flush()
        with open(self.f.name, encoding="utf-8", errors="replace") as r:
            return "".join(r.readlines()[-n:])


class _Stage:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def __enter__(self):
        self.t = time.time()
        self.log.write(f"── stage {self.name} start")
        self.log.event(stage=self.name, state="start")

    def __exit__(self, *exc):
        dt = time.time() - self.t
        self.log.stages[self.name] = round(self.log.stages.get(self.name, 0) + dt, 2)
        self.log.write(f"── stage {self.name} {'failed' if exc[0] else 'done'} in {dt:.1f}s")
        self.log.event(stage=self.name, state="failed" if exc[0] else "done", seconds=round(dt, 2))


def info(msg):
    from . import ui
    ui.info(msg)


def warn(msg):
    from . import ui
    ui.warn(msg)


def run(cmd, log, what=None, env=None):
    """Run a command with stdin closed (ffmpeg in a loop otherwise eats input), output to the log."""
    log.write("$ " + " ".join(_q(c) for c in cmd))
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, errors="replace", env=env)
    if p.stdout:
        log.write(p.stdout.rstrip()[-4000:])
    if p.returncode != 0:
        tail = "\n".join(p.stdout.strip().splitlines()[-8:])
        raise StudioError(f"{what or os.path.basename(cmd[0])} failed (exit {p.returncode}):\n{tail}")
    return p.stdout


def ffmpeg(args, log, what="ffmpeg"):
    return run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], log, what)


def _q(s):
    s = str(s)
    return s if s and all(c.isalnum() or c in "-_./:=,+@%" for c in s) else "'" + s.replace("'", "'\\''") + "'"


def probe(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if p.returncode != 0:
        return None
    d = json.loads(p.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(d.get("format", {}).get("duration", 0) or (v or {}).get("duration", 0) or 0)
    w, h = (int(v.get("width", 0)), int(v.get("height", 0))) if v else (0, 0)
    rot = 0
    for sd in (v or {}).get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = rot or int((v or {}).get("tags", {}).get("rotate", 0) or 0)
    if abs(rot) in (90, 270):
        w, h = h, w
    fps = 0.0
    if v and v.get("avg_frame_rate", "0/0") not in ("0/0", ""):
        n, dd = v["avg_frame_rate"].split("/")
        fps = float(n) / float(dd) if float(dd) else 0.0
    return {"duration": dur, "width": w, "height": h, "fps": fps, "has_audio": a is not None, "has_video": v is not None}


def file_key(path, *extra):
    st = os.stat(path)
    return hkey(os.path.abspath(path), st.st_size, int(st.st_mtime), *extra)


def hkey(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def notify(title, msg):
    if os.environ.get("STUDIO_NO_NOTIFY"):
        return
    title, msg = (x.replace('"', "'").replace("\\", "/") for x in (title, msg))
    if platform.system() == "Darwin" and shutil.which("osascript"):
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}"'],
                       stdin=subprocess.DEVNULL, capture_output=True)


def open_path(p):
    if platform.system() == "Darwin":
        subprocess.run(["open", p], stdin=subprocess.DEVNULL, capture_output=True)


def die(msg, code=1):
    from . import ui
    ui.error(msg)
    sys.exit(code)


def ram_gb():
    """Physical memory in GB (0 if unknown)."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except (ValueError, OSError, AttributeError):
        return 0.0
