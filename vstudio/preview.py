"""Light copies of finished videos for watching on a phone (the Watch feed), made in the background.

Finals are 1080×1920 with grain: often 10+ Mbps, more than a home connection uploads, so they stall when
streamed through the tunnel. A preview is the same video at 720×1280, about 2 Mbps, ready to start straight away.
They're made with the Mac's hardware encoder when it has one (seconds per video, and the CPU stays free for
renders), at low priority, one at a time, after each render and for older videos the first time they're watched.
Share and Download always use the full-quality original.

    <run>/.preview/<video file>      (moves to the trash with its run)
"""
from .util import part_path
import os
import queue
import shutil
import subprocess
import threading

MAX_BPS = 3_500_000                                       # below this (and ≤1280 tall) the original streams fine
_q, _busy, _lock = queue.Queue(), set(), threading.Lock()
_worker = None
_hw = None


def path(run_dir, name):
    return os.path.join(run_dir, ".preview", name)


def _probe(src):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=height:format=duration,bit_rate", "-of", "default=nw=1", src],
                             capture_output=True, text=True, timeout=15).stdout
        kv = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        return int(kv.get("height") or 0), float(kv.get("bit_rate") or 0) or (
            os.path.getsize(src) * 8 / max(0.1, float(kv.get("duration") or 0)))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0, 0


def needed(src):
    h, bps = _probe(src)
    return h > 1280 or bps > MAX_BPS


def best(run_dir, name):
    """The file to stream for Watch: a fresh preview if there is one, else the original (and one gets made)."""
    src = os.path.join(run_dir, name)
    p = path(run_dir, name)
    if os.path.isfile(p) and os.path.getmtime(p) >= os.path.getmtime(src):
        return p
    if os.path.isfile(p + ".skip"):                        # checked before: the original is light enough
        return src
    queue_one(run_dir, name)
    return src


def queue_one(run_dir, name):
    global _worker
    key = os.path.join(run_dir, name)
    with _lock:
        if key in _busy:
            return
        _busy.add(key)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True)
            _worker.start()
    _q.put((run_dir, name))


def queue_run(run_dir, names):
    for n in names:
        if n and not os.path.isfile(path(run_dir, n)):
            queue_one(run_dir, n)


def _hardware():
    global _hw
    if _hw is None:
        try:
            _hw = "h264_videotoolbox" in subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
                                                         text=True, timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            _hw = False
    return _hw


def make(run_dir, name):
    src, dst = os.path.join(run_dir, name), path(run_dir, name)
    if not os.path.isfile(src) or not shutil.which("ffmpeg"):
        return None
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if not needed(src):
        open(dst + ".skip", "w").close()
        return src
    v = (["-c:v", "h264_videotoolbox", "-b:v", "2M", "-maxrate", "2.6M", "-bufsize", "4M", "-profile:v", "high"]
         if _hardware() else
         ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-maxrate", "2.6M", "-bufsize", "4M", "-profile:v", "high"])
    tmp = part_path(dst, ".mp4")
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vf", "scale=-2:'min(1280,ih)'",
                        "-pix_fmt", "yuv420p", *v, "-g", "60", "-c:a", "aac", "-b:a", "96k", "-ac", "2",
                        "-movflags", "+faststart", tmp], check=True, capture_output=True, timeout=600,
                       preexec_fn=lambda: os.nice(10) if hasattr(os, "nice") else None)
        os.replace(tmp, dst)
        return dst
    except (OSError, subprocess.SubprocessError):
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def _work():
    while True:
        run_dir, name = _q.get()
        try:
            make(run_dir, name)
        finally:
            with _lock:
                _busy.discard(os.path.join(run_dir, name))
