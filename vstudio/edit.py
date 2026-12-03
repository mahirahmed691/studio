"""Edit engine: render each planned shot (frame-accurate, cached) and butt-splice them with hard cuts."""
import os
import subprocess

from . import ramp as R
from . import vfx
from .util import TAGS, TO_YUV, ffmpeg, file_key, hkey, to_rgb, tonemap_filters, venc


def push_filter(amount, frames, push_in=True):
    """Slow push-in / pull-out with sub-pixel precision (perspective + cubic). Whole-pixel scale/crop
    zooms wobble ~1.5 px per frame; this stays within 0.01 px of the ideal zoom."""
    n = max(frames - 1, 1)
    m = f"(1+{amount}*in/{n})" if push_in else f"(1+{amount}*(1-in/{n}))"
    x0, y0 = f"W/2*(1-1/{m})", f"H/2*(1-1/{m})"
    return (f"perspective=x0='{x0}':y0='{y0}':x1='W-{x0}':y1='{y0}':x2='{x0}':y2='H-{y0}':"
            f"x3='W-{x0}':y3='H-{y0}':interpolation=cubic:eval=frame")


def stabilize_filters(c, src_in, length, brand, ctx):
    """Two-pass vidstab on the exact source segment (cached). Returns filters to put first, or []."""
    mode = brand.STABILIZE
    shaky = c.analysis.get("shake", 0) >= brand.STAB_THRESHOLD
    if c.kind != "video" or mode == "off" or (mode == "auto" and not shaky):
        return []
    if not _has_filter("vidstabdetect"):
        return ["deshake=rx=32:ry=32:edge=mirror", "scale=iw*1.06:ih*1.06", "crop=iw/1.06:ih/1.06"]
    trf = os.path.join(ctx.cache, "stab", hkey(file_key(c.path), round(src_in, 3), round(length, 3), 2) + ".trf")
    if not os.path.exists(trf):
        os.makedirs(os.path.dirname(trf), exist_ok=True)
        ffmpeg(["-ss", f"{src_in:.3f}", "-t", f"{length + 0.25:.3f}", "-i", c.path,
                "-vf", f"vidstabdetect=shakiness=8:accuracy=15:stepsize=4:result='{_esc(trf)}'", "-f", "null", "-"],
               ctx.log, f"stabilise {c.name}")
    return [f"vidstabtransform=input='{_esc(trf)}':smoothing={brand.STAB_SMOOTHING}:optzoom=1:interpol=bicubic"]


_FILTERS = None


def _has_filter(name):
    global _FILTERS
    if _FILTERS is None:
        import subprocess
        _FILTERS = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL).stdout
    return f" {name} " in _FILTERS


def _esc(path):
    """For a single-quoted filter option: only a quote needs escaping (close, escaped quote, reopen)."""
    return path.replace("'", "'\\''")


def _denoise(c, brand):
    """Phone footage in low light is noisy, and grading + sharpening amplifies it. Light temporal denoise when
    the clip is dark (DENOISE=auto), always (on), or never (off)."""
    if brand.DENOISE == "off" or c.kind != "video":
        return []
    dark = c.analysis.get("bright", 128) < 85
    if brand.DENOISE == "on" or dark:
        return ["hqdn3d=1.5:1.2:4:3" if dark else "hqdn3d=1:0.8:3:2"]
    return []


def shot_frames(shots, fps):
    """Frame counts per shot from rounded boundaries, so the sum equals the timeline exactly."""
    return [int(round(s.end * fps)) - int(round(s.start * fps)) for s in shots]


def render_shot(sh, frames, brand, ctx, push=None):
    c = sh.clip
    W, H, fps = ctx.W, ctx.H, brand.FPS
    out_dur = frames / fps
    if push is None:
        push = brand.PUSH if brand.EDIT_STYLE == "cinematic" else 0.0
    if sh.ramp:
        need, max_slow = sh.ramp["L_in"], sh.ramp["K"]
    else:
        need, max_slow = out_dur / sh.slow, sh.slow
    # smooth slow-mo: synthesise in-between frames when slowing would drop below the output frame rate
    interp = bool(brand.SMOOTH_SLOWMO) and c.kind == "video" and max_slow > 1.01 and (c.fps / max_slow) < fps * 0.98
    use_rife = interp and brand.INTERPOLATE != "ffmpeg" and bool(vfx.rife_bin(ctx.root))
    key = hkey(file_key(c.path), c.kind, round(sh.src_in, 3), frames, sh.slow, sh.ramp and sorted(sh.ramp.items()),
               push, sh.push, W, H, fps, ctx.quality, interp, brand.STABILIZE,
               c.analysis.get('shake', 0) >= brand.STAB_THRESHOLD, brand.STAB_SMOOTHING,
               getattr(ctx, 'color_gains', {}).get(c.id), getattr(ctx, 'tone_curves', {}).get(c.id), use_rife, getattr(c, "transfer", ""), _denoise(c, brand), 10,
               *([sh.crop] if getattr(sh, "crop", None) else []))
    out = os.path.join(ctx.cache, "shots", key + ".mp4")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if c.kind == "photo":
        inp = ["-loop", "1", "-framerate", str(fps), "-t", f"{out_dur + 0.5:.3f}", "-i", c.path]
        vf = []
    else:
        inp = ["-ss", f"{sh.src_in:.3f}", "-t", f"{need + 0.25:.3f}", "-i", c.path]
        # HDR (iPhone HLG) → SDR first, then clean up low-light noise, then stabilise
        vf = tonemap_filters(getattr(c, "transfer", "")) + _denoise(c, brand) + stabilize_filters(c, sh.src_in, need, brand, ctx)
        if use_rife:                                  # AI in-betweens first: the slow-mo then has real frames to show
            factor = vfx.rife_factor(max_slow, c.fps, fps)
            hfr = vfx.rife_hfr(c.path, sh.src_in, need + 0.25, factor, W, H, c.fps, ctx, ctx.root, vf)
            if hfr:
                inp, vf, interp = ["-i", hfr], [], False
                ctx.log.write(f"shot {c.name}: RIFE ×{factor} slow-mo")
        if sh.ramp:
            vf.append(R.setpts_expr(sh.ramp))
        elif sh.slow != 1:
            vf.append(f"setpts={sh.slow}*PTS")
    from .framing import crop_filter                                # follow the subject in a wide clip
    vf += [f"scale={W}:{H}:force_original_aspect_ratio=increase", crop_filter(W, H, getattr(sh, "crop", None), out_dur), "setsar=1"]
    gains = getattr(ctx, "color_gains", {}).get(c.id)
    if gains and any(abs(g - 1) > 0.01 for g in gains):            # match this clip's colour to the hero's
        vf += [to_rgb("gbrp"), f"colorchannelmixer=rr={gains[0]}:gg={gains[1]}:bb={gains[2]}", TO_YUV]
    curve = getattr(ctx, "tone_curves", {}).get(c.id)
    if curve:                                                      # ...and its exposure/contrast
        vf += [to_rgb("gbrp"), f"curves=all='{curve}'", TO_YUV]
    if interp:
        vf.append(f"minterpolate=fps={fps}:mi_mode=blend" if ctx.draft else
                  f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    else:
        vf.append(f"fps={fps}")
    if push:
        vf.append(push_filter(push, frames, sh.push > 0))
    vf += ["tpad=stop_mode=clone:stop_duration=1", TO_YUV]   # never short: -frames:v trims exactly
    tmp = out + ".tmp.mp4"
    ffmpeg([*inp, "-vf", ",".join(vf), "-frames:v", str(frames), "-an", "-r", str(fps),
            *venc("inter", ctx.crf_shot, ctx.preset, W, H, ctx.draft, gop=fps), *TAGS, tmp],
           ctx.log, f"shot {c.name}")
    os.replace(tmp, out)
    return out


def render_shots(shots, brand, ctx, advance=None, gfx=None):
    """Every shot: frame-accurate render, then the VFX pass (depth camera, focus, light, lens, transitions)."""
    frames = shot_frames(shots, brand.FPS)
    depth_on = vfx.depth_ready(brand, ctx.root)
    if vfx.enabled(brand):
        picked = vfx.choose_transitions(shots, brand, gfx)
        if picked:
            ctx.log.write(f"transitions: {picked}")
    eng = vfx.Depth(ctx.root) if depth_on else None
    files = []
    for i, (s, f) in enumerate(zip(shots, frames)):
        # the depth camera replaces the flat push-in; keep the push when there's no depth
        p = render_shot(s, f, brand, ctx, push=0.0 if (depth_on and brand.CAMERA_3D > 0) else None)
        try:
            p = vfx.apply(p, s, i, brand, ctx, ctx.root, eng)
        except Exception as e:                       # noqa: BLE001 — a VFX failure never costs the shot
            ctx.log.write(f"vfx skipped on {s.clip.name}: {e}")
        files.append(p)
        _progress_frame(p, i, len(shots), ctx)
        if advance:
            advance(f"shot {i + 1}/{len(shots)} · {s.clip.name}" + (" (slow-mo)" if s.ramp or s.slow > 1.01 else ""))
    return files


def _progress_frame(shot_file, i, n, ctx):
    """When the dashboard is watching (STUDIO_PROGRESS_FILE), drop a small frame of each finished shot next to it,
    so Activity shows the video taking shape instead of only a percentage. Never slows or breaks a render."""
    log = getattr(ctx, "log", None)
    prog = getattr(log, "progress", None)
    if not prog:
        return
    try:
        d = os.path.join(os.path.dirname(prog), "frames")
        os.makedirs(d, exist_ok=True)
        name = f"v{getattr(log, 'v', 0) or 0}-{i:02d}.jpg"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", "0.4", "-i", shot_file, "-frames:v", "1",
                        "-vf", "scale=180:-2", "-q:v", "5", os.path.join(d, name)], capture_output=True, timeout=20)
        if os.path.exists(os.path.join(d, name)):
            log.event(stage="shot", state="frame", frame=name, i=i, n=n)
    except Exception:                                    # noqa: BLE001 — pictures are a nicety
        pass


def assemble(shot_files, voice_wav, total, brand, ctx, dst):
    """Concatenate shots (identical encodes → stream copy) and lay the voice underneath."""
    lst = os.path.join(ctx.stage, "shots.txt")
    with open(lst, "w") as f:
        for p in shot_files:
            f.write(f"file '{p}'\n")
    video = os.path.join(ctx.stage, "picture.mp4")
    ffmpeg(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", video], ctx.log, "concat shots")
    args = ["-i", video]
    if voice_wav:
        args += ["-i", voice_wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le",
                 "-af", f"apad=whole_dur={total:.3f}", "-t", f"{total:.3f}"]
    else:
        args += ["-map", "0:v", "-c:v", "copy", "-t", f"{total:.3f}"]
    ffmpeg([*args, dst], ctx.log, "mux voice")        # dst is .mov: PCM audio keeps voice/caption sync exact
    return dst
