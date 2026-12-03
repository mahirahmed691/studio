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
    trc = (v or {}).get("color_transfer", "") or ""
    tags = {k.lower(): val for k, val in {**(d.get("format", {}).get("tags") or {}), **((v or {}).get("tags") or {})}.items()}
    created = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
    return {"duration": dur, "width": w, "height": h, "fps": fps, "has_audio": a is not None, "has_video": v is not None,
            "created": created,
            "transfer": trc, "primaries": (v or {}).get("color_primaries", "") or "",
            "hdr": trc in ("arib-std-b67", "smpte2084")}                 # iPhone HLG / Dolby Vision, PQ


def file_key(path, *extra):
    st = os.stat(path)
    return hkey(os.path.abspath(path), st.st_size, int(st.st_mtime), *extra)


def hkey(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode(), usedforsecurity=False).hexdigest()[:16]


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


# ── colour: everything studio writes is Rec.709 SDR, converted and tagged so phones show the colours we graded
TO_YUV = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def to_rgb(fmt="gbrp"):
    return f"scale=in_color_matrix=bt709:in_range=tv,format={fmt}"


def overlay_ready():
    """For RGBA PNG layers composited over our YUV picture."""
    return "scale=out_color_matrix=bt709:out_range=tv,format=yuva420p"


_ZSCALE = None


def tonemap_filters(transfer):
    """HDR (HLG/PQ, as iPhones record by default) → SDR Rec.709. Without this the footage looks grey and flat."""
    global _ZSCALE
    if transfer not in ("arib-std-b67", "smpte2084"):
        return []
    if _ZSCALE is None:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL).stdout
        _ZSCALE = " zscale " in out and " tonemap " in out
    if _ZSCALE:
        return [f"zscale=tin={transfer}:min=bt2020nc:pin=bt2020:t=linear:npl=203", "format=gbrpf32le",
                "zscale=p=bt709", "tonemap=tonemap=mobius:param=0.3:desat=0.5",
                "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p"]
    # no zimg: approximate (correct matrix + a lift of the flat HLG curve)
    return ["colorspace=all=bt709:iall=bt2020:fast=1", "eq=contrast=1.12:saturation=1.1:gamma=0.92"]


# ── video encoder: Apple's hardware encoder (VideoToolbox) where it helps, x264 where quality is seen
_HW = None


def hw_encoder():
    """True when h264_videotoolbox actually encodes on this machine (checked once with a tiny test encode)."""
    global _HW
    if _HW is None:
        _HW = False
        if sys.platform == "darwin" or os.environ.get("STUDIO_HW_PROBE"):
            try:
                p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                    "color=c=gray:s=256x256:r=24:d=0.25", "-c:v", "h264_videotoolbox", "-b:v", "2M",
                                    "-f", "null", "-"], capture_output=True, timeout=30)
                _HW = p.returncode == 0
            except (OSError, subprocess.SubprocessError):
                _HW = False
    return _HW


def encoder_mode():
    """auto (default) | software | hardware — set in studio.toml [render] encoder, or STUDIO_ENCODER."""
    m = os.environ.get("STUDIO_ENCODER", "auto").strip().lower()
    return m if m in ("auto", "software", "hardware") else "auto"


def venc(kind="inter", crf=18, preset="veryfast", W=1080, H=1920, draft=False, gop=None):
    """Video encoder args.

    kind="inter": a file studio encodes again later (shots, effects, slow-mo, intro/outro, reframes).
    kind="final": what people watch. auto mode uses the M1's hardware encoder for intermediates and drafts
    (several times faster, almost no CPU or RAM, so an 8 GB Mac stays responsive) at bitrates high enough to
    be visually lossless before the next encode; finals keep x264 with its tuning unless encoder = "hardware".
    """
    mode = encoder_mode()
    hw = mode != "software" and hw_encoder() and (kind == "inter" or draft or mode == "hardware")
    g = ["-g", str(gop)] if gop else []
    if hw:
        mp = max(0.2, (W * H) / (1080 * 1920))
        base = 8 if draft else (30 if kind == "inter" else 16)       # Mbit/s at 1080x1920
        rate = max(3, round(base * mp))
        return ["-c:v", "h264_videotoolbox", "-b:v", f"{rate}M", "-maxrate", f"{round(rate * 1.5)}M",
                "-bufsize", f"{rate * 2}M", "-profile:v", "high", "-allow_sw", "1", *g]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), *g]


# ── frames piped into ffmpeg: start it, and when it fails, say why in words
def pipe_encoder(args):
    """ffmpeg reading raw frames on stdin. Its error output goes to a temp file so a failure can be explained."""
    import tempfile
    err = tempfile.TemporaryFile(mode="w+")
    p = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], stdin=subprocess.PIPE, stderr=err)
    p.errfile = err
    return p


def encoder_write(p, data):
    """Write a frame; False when ffmpeg has already stopped (the reason comes from encoder_done)."""
    try:
        p.stdin.write(data)
        return True
    except (BrokenPipeError, OSError):
        return False


def encoder_done(p, what, out=""):
    """Close the pipe, wait, and raise StudioError with the reason if ffmpeg failed."""
    import shutil as _sh
    try:
        p.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    code = p.wait()
    if code == 0:
        return
    try:
        p.errfile.seek(0)
        tail = [l.strip() for l in p.errfile.read().splitlines() if l.strip()][-3:]
    except (OSError, ValueError):
        tail = []
    free = None
    try:
        free = _sh.disk_usage(os.path.dirname(os.path.abspath(out)) or ".").free / 1e9 if out else None
    except OSError:
        pass
    if code in (-9, 137) or (code < 0 and not tail):
        why = "macOS stopped it: the Mac ran out of memory (close other apps; low disk space makes this worse)"
    elif free is not None and free < 0.5:
        why = f"the disk is full ({free:.1f} GB free): ./studio clean --all"
    elif any("No space left" in l for l in tail):
        why = "the disk is full: ./studio clean --all"
    else:
        why = "; ".join(tail)[:300] or f"ffmpeg exit {code}"
    raise StudioError(f"{what} failed: {why}")


def part_path(out, ext=""):
    """A temp name for building `out` that no other process uses (two runs of the same cached item never collide;
    the finished file is moved into place atomically, so the last one simply wins)."""
    import uuid as _uuid
    return f"{out}.{os.getpid()}-{_uuid.uuid4().hex[:6]}.part{ext}"
