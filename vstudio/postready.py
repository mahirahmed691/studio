"""Making a finished edit ready to post: a clean cover, a music-free copy, and the ready-to-post gate.

  best_cover_time()  the sharpest, best-exposed moment with no caption on screen (falls back to the sharpest)
  no_music_copy()    the same picture with the music taken out (voice kept if there is one), so a trending
                     sound can be added in TikTok / Instagram, where those sounds are licensed
  ready()            a final video the critic rates 7+ overall and 7+ on the hook
  needs_recut()      a final personal edit where no version passed: worth one more cut
"""
import os

import numpy as np

from .util import ffmpeg

READY_SCORE = 7.0
READY_HOOK = 7.0
COVER_FPS = 4
CW, CH = 108, 192


def _gray_frames(path, fps=COVER_FPS):
    import subprocess
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path,
           "-vf", f"fps={fps},scale={CW}:{CH},format=gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True).stdout
    n = len(raw) // (CW * CH)
    if not n:
        return np.zeros((0, CH, CW), np.float32)
    return np.frombuffer(raw[: n * CW * CH], np.uint8).reshape(n, CH, CW).astype(np.float32)


def frame_score(f):
    """Sharp and well exposed scores high; dark, blown-out or flat frames low."""
    lap = -4 * f[1:-1, 1:-1] + f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:]
    sharp = float(np.log1p(lap.var()))
    mean = float(f.mean())
    exposure = 1.0 - min(1.0, abs(mean - 120) / 120)
    contrast = min(1.0, float(f.std()) / 50)
    return sharp + 1.5 * exposure + 1.0 * contrast


def pick_time(scores, fps, busy, total, edge=0.5):
    """Index → time of the best-scoring sample that isn't inside a `busy` span (captions, title), keeping away from
    the very start and end. Falls back to the best sample anywhere in range, then to 1.0 s."""
    cands = [(s, i / fps) for i, s in enumerate(scores) if edge <= i / fps <= total - 0.3]
    clear = [(s, t) for s, t in cands if not any(a - 0.15 <= t <= b + 0.15 for a, b in busy)]
    pool = clear or cands
    return round(max(pool)[1], 2) if pool else 1.0


def best_cover_time(video, busy, total):
    frames = _gray_frames(video)
    return pick_time([frame_score(f) for f in frames], COVER_FPS, busy, total)


def no_music_copy(final, voice_src, delay, total, dst, loudness, log):
    """`final` with its audio replaced: the voice alone (from `voice_src`, delayed by `delay` s) or silence."""
    if voice_src:
        args = ["-i", final, "-i", voice_src, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                "-af", f"adelay=delays={int(delay * 1000)}:all=1,apad,loudnorm=I={loudness}:TP=-1.5:LRA=11",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:                                                   # a silent track: some apps reject video with no audio
        args = ["-i", final, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "128k"]
    ffmpeg([*args, "-t", f"{total:.3f}", "-movflags", "+faststart", dst], log, "no-music copy")
    return os.path.basename(dst)


def ready(rec, draft):
    c = rec.get("critic") or {}
    return bool(rec.get("file")) and not draft and (c.get("score") or 0) >= READY_SCORE and (c.get("hook") or 0) >= READY_HOOK


def needs_recut(results, brand, draft, gemini_on, already):
    """One extra cut for a final personal edit when the critic watched every version and none passed."""
    ok = [r for r in results if r.get("file")]
    return (not already and not draft and gemini_on and brand.VOICE_STYLE == "edit" and ok
            and all((r.get("critic") or {}).get("score") for r in ok) and not any(ready(r, draft) for r in ok))


def best_of(results):
    ok = [r for r in results if r.get("file")]
    return max(ok, key=lambda r: ((r.get("critic") or {}).get("score") or 0, (r.get("critic") or {}).get("hook") or 0))
