"""Finishing: look (grade/LUT/vignette/grain/letterbox), captions, logo, intro + outro, and the sound mix."""
import json
import os
import random

from . import formats
from .edit import push_filter
from .util import TAGS, TO_YUV, StudioError, ffmpeg, file_key, hkey, overlay_ready, probe, to_rgb, venc, warn


def pick_music(brand, seed=0):
    music = brand.path("MUSIC")
    if music and os.path.isdir(music):
        tracks = sorted(os.path.join(music, f) for f in os.listdir(music)
                        if os.path.splitext(f)[1].lower() in (".mp3", ".wav", ".m4a", ".aac", ".flac"))
        music = random.Random(seed).choice(tracks) if tracks else ""
    return music or ""


def _hex(c):
    return "0x" + c.lstrip("#")


def final_venc(ctx, W, H):
    """The deliverable: x264 High with psycho-visual AQ (gradients and texture survive re-encodes) — or the
    hardware encoder for drafts / when studio.toml says encoder = "hardware"."""
    v = venc("final", ctx.crf_final, ctx.preset_final, W, H, ctx.draft)
    if v[1] == "libx264":
        v += ["-profile:v", "high", "-x264-params", "aq-mode=3:aq-strength=0.9:deblock=-1,-1"]
    return v


def conform(src, dst, ctx, fps):
    ffmpeg(["-i", src, "-vf", f"scale={ctx.W}:{ctx.H}:force_original_aspect_ratio=increase,crop={ctx.W}:{ctx.H},"
            f"setsar=1,fps={fps},{TO_YUV}", "-an",
            *venc("inter", ctx.crf_shot, ctx.preset, ctx.W, ctx.H, ctx.draft), *TAGS, dst], ctx.log, "conform clip")


def make_intro(brand, ctx):
    fps = brand.FPS
    logo = brand.path("LOGO")
    key = hkey("intro", brand.INTRO, brand.path("INTRO_CLIP"), logo and file_key(logo), brand.INTRO_SECONDS,
               brand.INTRO_BG, brand.INTRO_TAGLINE, fps, ctx.W, ctx.H, brand.CAPTION_FONT, brand.TAGLINE_TRACKING, 6)
    out = os.path.join(ctx.cache, "cards", f"intro-{key}.mp4")
    if os.path.exists(out):
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp.mp4"
    if brand.INTRO == "clip":
        conform(brand.path("INTRO_CLIP"), tmp, ctx, fps)
    else:
        D, lw = brand.INTRO_SECONDS, int(ctx.W * 0.45) // 2 * 2
        inputs = ["-f", "lavfi", "-i", f"color=c={_hex(brand.INTRO_BG)}:s={ctx.W}x{ctx.H}:r={fps}:d={D}",
                  "-loop", "1", "-t", str(D), "-i", logo]
        ease = "(1-pow(1-min(t/1.1\\,1)\\,3))"
        fc = (f"[1:v]format=rgba,scale={lw}:-2,fade=t=in:st=0.1:d=0.6:alpha=1[lg0];"
              f"[lg0]scale=w='trunc({lw}*(0.92+0.08*{ease})/2)*2':h=-2:eval=frame[lg];"
              f"[0:v][lg]overlay=(W-w)/2:(H-h)/2-{ctx.H // 24}:eval=frame[l2]")
        last = "l2"
        if brand.INTRO_TAGLINE:
            tag = os.path.join(ctx.stage, f"tagline{ctx.tag}.png")
            ctx.tool("cards.py", "tagline", "--text", brand.INTRO_TAGLINE, "--out", tag, "--font", brand.CAPTION_FONT,
                     "--tracking", str(brand.TAGLINE_TRACKING), "--w", ctx.W, "--h", ctx.H)
            inputs += ["-loop", "1", "-t", str(D), "-i", tag]
            fc += f";[2:v]format=rgba,scale={ctx.W}:{ctx.H},fade=t=in:st=0.55:d=0.5:alpha=1[tg];[l2][tg]overlay=0:0[l3]"
            last = "l3"
        fc += f";[{last}]fade=t=out:st={D - 0.3:.2f}:d=0.3,{TO_YUV}[v]"
        ffmpeg([*inputs, "-filter_complex", fc, "-map", "[v]", "-t", str(D),
                *venc("inter", ctx.crf_shot, ctx.preset, ctx.W, ctx.H, ctx.draft), *TAGS, tmp], ctx.log, "intro")
    os.replace(tmp, out)
    return out


def make_outro(main, v, brand, ctx):
    fps, D = brand.FPS, brand.OUTRO_SECONDS
    out = os.path.join(ctx.stage, f"outro-v{v}{ctx.tag}.mp4")
    if brand.OUTRO == "clip":
        conform(brand.path("OUTRO_CLIP"), out, ctx, fps)
        return out
    bg = brand.OUTRO_BG
    if bg == "blur":
        last = os.path.join(ctx.stage, f"last-v{v}{ctx.tag}.png")
        ffmpeg(["-sseof", "-0.4", "-i", main, "-frames:v", "1", last], ctx.log, "last frame")
        bg = "blur:" + last
    elif not bg.startswith("#"):
        bg = brand.path("OUTRO_BG") if not os.path.isabs(bg) else bg
    assets = "|".join(p if os.path.isabs(p) else os.path.join(ctx.root, "brands", p)
                      for p in brand.OUTRO_ASSETS.split("|") if p.strip())
    card = os.path.join(ctx.stage, f"outro-v{v}{ctx.tag}.png")
    ctx.tool("cards.py", "outro", "--out", card, "--bg", bg, "--logo", brand.path("LOGO"), "--assets", assets,
             "--cta", brand.CTA_TEXT, "--lines", brand.OUTRO_LINES, "--font", brand.CAPTION_FONT,
             "--font-heavy", brand.TITLE_FONT, "--accent", brand.ACCENT, "--w", ctx.W, "--h", ctx.H)
    W, H = ctx.W, ctx.H
    ffmpeg(["-loop", "1", "-framerate", str(fps), "-t", str(D), "-i", card,
            "-vf", f"scale={W}:{H},{push_filter(0.04, int(D * fps))},setsar=1,"
                   f"fade=t=out:st={D - 0.6:.2f}:d=0.6,{TO_YUV}",
            "-t", str(D), *venc("inter", ctx.crf_shot, ctx.preset, W, H, ctx.draft), *TAGS, out], ctx.log, "outro")
    return out


def _caption_y(brand, ctx):
    """Where captions.py puts the caption block (fraction of height), for this format and position."""
    import importlib.util as _u
    spec = _u.spec_from_file_location("captions_tool", os.path.join(ctx.root, "tools", "captions.py"))
    mod = _u.module_from_spec(spec); spec.loader.exec_module(mod)
    pos = brand.CAPTION_POSITION or mod.MODES.get(brand.CAPTION_MODE, {}).get("pos", "low")
    table = mod.SAFE.get(ctx.fmt, mod.POS_Y) if brand.SAFE_ZONES else mod.POS_Y
    return table.get(pos, mod.POS_Y.get(pos, 0.78))


def place_captions(main, brand, ctx):
    """Move the captions off the product: when the position came from a look (or the brand left it empty), pick the
    band the subject covers least — the subject matte when there is one, else a quick edge/contrast map."""
    if brand.CAPTION_MODE == "off" or not brand.CAPTION_AUTOPLACE or brand.CAPTION_BEHIND:
        return None
    if not getattr(brand, "caption_pos_auto", not brand.CAPTION_POSITION):
        return None
    from . import subject
    import importlib.util as _u
    spec = _u.spec_from_file_location("captions_tool", os.path.join(ctx.root, "tools", "captions.py"))
    mod = _u.module_from_spec(spec); spec.loader.exec_module(mod)
    prefer = brand.CAPTION_POSITION or mod.MODES.get(brand.CAPTION_MODE, {}).get("pos", "low")
    table = mod.SAFE.get(ctx.fmt, mod.POS_Y) if brand.SAFE_ZONES else mod.POS_Y
    rows, how = [], "picture"
    try:
        root = getattr(ctx, "root", None) or brand.root
        if subject.ready(root, brand):
            matte = subject.build(main, ctx, root, log=ctx.log)
            rows, how = (subject.stats(matte).get("rows") or [] if matte else []), "subject"
        if not rows:
            rows, how = subject.busy_rows(main), "picture"
    except Exception as e:                                  # noqa: BLE001 — placement is a nicety, never a failure
        ctx.log.write(f"caption placement skipped ({str(e).splitlines()[0][:80]})")
        return None
    pos, cover = subject.clear_position(rows, table, brand.CAPTION_SCALE, prefer)
    ctx.log.write(f"caption placement ({how}): " + ", ".join(f"{k} {v:.0%}" for k, v in cover.items())
                  + (f" → {pos} (was {prefer})" if pos != prefer else f" → keep {pos}"))
    brand.values["CAPTION_POSITION"] = pos
    ctx.cover_rows = rows                                   # the call-to-action uses the same map to stay off the product
    return pos


def _behind_plan(main, brand, ctx, dur):
    """{"matte", "enable"} to put the subject in front of the captions where the words stay readable; None if off."""
    from . import subject
    root = getattr(ctx, "root", None) or brand.root
    if not subject.ready(root, brand):
        ctx.log.write("behind captions: no subject model — words stay in front (./install.sh --vfx adds it)")
        return None
    try:
        matte = subject.build(main, ctx, root, log=ctx.log)
    except Exception as e:                                  # noqa: BLE001 — a matte problem never costs the render
        warn(f"subject layer skipped ({str(e).splitlines()[0][:80]})")
        return None
    if not matte:
        return None
    try:
        band = subject.caption_band(_caption_y(brand, ctx), brand.CAPTION_SCALE)
    except Exception:                                       # noqa: BLE001
        band = subject.caption_band(0.24, brand.CAPTION_SCALE)
    wins = subject.behind_windows(subject.stats(matte), band, dur)
    ctx.log.write(f"behind captions: band {band[0]:.2f}-{band[1]:.2f}, {len(wins)} window(s) "
                  f"{sum(b - a for a, b in wins):.1f}s of {dur:.1f}s")
    return {"matte": matte, "enable": subject.enable_expr(wins), "windows": wins} if wins else None


def cta_y(brand, ctx, box_h):
    """Where the call-to-action box goes (top, as a fraction of the height): clear of the caption band (they show at
    the same time) and, when finish has mapped the picture, on the spot the product covers least. Without a map:
    62% down unless the captions live there, then the nearest clear spot inside the platform-safe middle."""
    spots = (0.62, 0.40, 0.30, 0.70, 0.76)                  # 0.76 still clears the app buttons at 9:16
    clear = list(spots)
    if brand.CAPTION_MODE != "off":
        try:
            cy = _caption_y(brand, ctx)
            half = 0.075 * max(0.6, float(brand.CAPTION_SCALE or 1.0)) + 0.02
            clear = [t for t in spots if t + box_h < cy - half or t > cy + half]
        except Exception:                                    # noqa: BLE001
            clear = list(spots)
    if not clear:
        return spots[1] if brand.CAPTION_MODE != "off" and _caption_y(brand, ctx) > 0.5 else spots[0]
    rows = getattr(ctx, "cover_rows", None)
    if rows:
        from . import subject
        return min(clear, key=lambda t: (round(subject.band_cover(rows, (t, t + box_h)), 2), clear.index(t)))
    return clear[0]


def make_cta_png(brand, ctx, path):
    from PIL import Image, ImageDraw, ImageFont
    W, H = ctx.W, ctx.H
    size = max(18, H // 26)
    try:
        import importlib.util as _u
        spec = _u.spec_from_file_location("captions_tool", os.path.join(ctx.root, "tools", "captions.py"))
        mod = _u.module_from_spec(spec); spec.loader.exec_module(mod)
        f = mod.load_font(brand.TITLE_FONT or brand.CTA_FONT or brand.CAPTION_FONT, size)
    except Exception:
        f = ImageFont.load_default()
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(img)
    l, t, r, b = d.textbbox((0, 0), brand.CTA_TEXT, font=f); tw, th = r - l, b - t
    pad = size // 2; x = (W - tw) // 2
    y = int(H * cta_y(brand, ctx, (th + 2 * pad) / H))
    d.rounded_rectangle((x - pad, y - pad, x + tw + pad, y + th + pad), radius=pad, fill=(0, 0, 0, 150))
    d.text((x - l, y - t), brand.CTA_TEXT, font=f, fill=(255, 255, 255, 255))
    img.save(path)


GRADES = {
    "warm": ["eq=contrast=1.05:saturation=1.12", "colorbalance=rs=0.05:gs=0.02:bs=-0.05:rh=0.03:bh=-0.03"],
    "cool": ["eq=contrast=1.06:saturation=0.95", "colorbalance=rs=-0.03:bs=0.04:rh=-0.02:bh=0.03"],
    "mono": ["hue=s=0", "eq=contrast=1.12"],
    "punch": ["eq=contrast=1.1:saturation=1.2", "unsharp=5:5:0.6"],
    "film": ["curves=preset=medium_contrast", "eq=saturation=0.9", "colorbalance=rs=0.03:bs=-0.03:bh=0.04:rh=0.02"],
    "none": [],
}
VOICE_FX = {
    "cinematic": ["highpass=f=75", "equalizer=f=140:t=q:w=1:g=2", "equalizer=f=320:t=q:w=1.2:g=-2.5",
                  "equalizer=f=3500:t=q:w=1:g=2.5", "deesser=i=0.4",
                  "acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2", "aecho=0.8:0.5:35:0.08"],
    "clean": ["highpass=f=75", "acompressor=threshold=-18dB:ratio=2.5:attack=5:release=100:makeup=1.5"],
    "none": [],
}


def finish(main, dst, v, words, brand, ctx, seed=0, music=None, intro=None, sfx=(), gfx=None, punches=(), arabic=None,
           emphasis=(), reframe=None, nat=()):
    """reframe=(fmt, focus_y): main is the 9:16 master and is reframed to ctx's size inside this one encode
    (other formats: one lossy generation fewer than reframing to a file first)."""
    p = probe(main)
    dur, has_audio = p["duration"], p["has_audio"]
    W, H, fps = ctx.W, ctx.H, brand.FPS
    outro = None
    Di = Do = 0.0
    if intro is None and brand.INTRO != "off":
        try:
            intro = make_intro(brand, ctx)
        except StudioError as e:
            warn(f"intro failed — skipped ({str(e).splitlines()[0]})")
    if intro:
        Di = probe(intro)["duration"]
    if brand.OUTRO != "off":
        try:
            outro = make_outro(main, v, brand, ctx); Do = probe(outro)["duration"]
        except StudioError as e:
            warn(f"outro failed — skipped ({str(e).splitlines()[0]})")
    total = Di + dur + Do
    fade_out_at = max(0.0, dur - brand.FADE_OUT)

    from . import filmlook, look
    chain = look.detail_filters(brand, ctx.draft)            # clarity + adaptive sharpening, on luma, before the grade
    film = []                                                 # applied last, so glow and light leaks go "through the film" too
    looks = filmlook.all_looks(getattr(ctx, "root", None) or brand.root)
    if brand.GRADE in looks:                                  # film look engine: one 3D LUT in 16-bit RGB
        cube = filmlook.cube_path(brand.GRADE, brand.GRADE_STRENGTH, ctx.cache, looks[brand.GRADE])
        film += [to_rgb("gbrp16le"), f"lut3d=file='{cube}':interp=tetrahedral"]
    else:
        chain += list(GRADES[brand.GRADE])
    if brand.LUT:
        film += [to_rgb("gbrp16le"), f"lut3d=file='{brand.path('LUT')}':interp=tetrahedral"]
    if brand.VIGNETTE:
        chain.append("vignette=angle=PI/5")
    if brand.LETTERBOX:
        lb = float(brand.LETTERBOX)
        chain += [f"drawbox=x=0:y=0:w=iw:h=ih*{lb}:color=black:t=fill",
                  f"drawbox=x=0:y=ih-ih*{lb}:w=iw:h=ih*{lb}:color=black:t=fill"]
    if not intro and brand.FADE_IN:
        chain.append(f"fade=t=in:st=0:d={brand.FADE_IN}")
    if not outro and brand.FADE_OUT:
        chain.append(f"fade=t=out:st={fade_out_at:.3f}:d={brand.FADE_OUT}")
    chain.append("setsar=1")

    args, n, cur = ["-i", main], 1, "base"
    hits = [t for t in punches if 0.2 < t < dur - 0.3]
    pf = look.punch_filter(hits, fps) if brand.BEAT_PUNCH else None
    fx = look.beat_fx(hits, W, H, brand.BEAT_FX) if brand.BEAT_FX > 0 else []
    chain = fx + chain                                       # beat hits on the picture, before grade/grain
    if pf:
        chain.insert(0, pf)                                  # punch first, so grain/vignette stay put
    src, pre = "[0:v]", []
    if reframe:
        pre = [formats.reframe_filter(reframe[0], W, H, reframe[1]).replace("[v]", "[rf]")]
        src = "[rf]"
    if brand.GLOW and brand.GLOW > 0:                        # halation: highlights bloom warm
        sig = max(4, H // 60)
        fc = pre + [f"{src}{','.join(chain)},{to_rgb('gbrp')},split[ga][gb]",
              f"[gb]curves=all='0/0 0.70/0 1/1',gblur=sigma={sig},colorchannelmixer=rr=1.0:gg=0.78:bb=0.45[gl]",
              f"[ga][gl]blend=all_mode=screen:all_opacity={brand.GLOW}[glowed]"]
        last = "glowed"
    else:
        fc = pre + [f"{src}{','.join(chain)}[glowed]"]
        last = "glowed"
    if brand.LIGHT_LEAKS:                                     # warm light leaks into the first line and the end card
        windows = [(0.0, min(1.4, dur * 0.3), 0.55)]
        if dur > 6:
            windows.append((max(0.0, dur - 1.9), dur, 0.45))
        try:
            leak = look.leak_track(os.path.join(ctx.cache, "leaks", hkey(W, H, fps, round(dur, 2), str(windows), seed) + ".mp4"),
                                   W, H, fps, dur, windows, seed=seed + 3)
            args += ["-i", leak]
            fc.append(f"[{n}:v]{to_rgb('gbrp')},setsar=1[lk];[{last}]{to_rgb('gbrp')}[lb];[lb][lk]blend=all_mode=screen:shortest=0:repeatlast=0[leaked]")
            last = "leaked"; n += 1
        except Exception as e:
            warn(f"light leaks skipped ({str(e)[:80]})")
    if brand.GRAIN and not ctx.draft:                          # organic film grain, under the film look
        fc.append(look.grain_graph(last, "grained", W, H, fps, dur, brand.GRAIN, brand.GRAIN_SIZE, seed=seed + 7))
        last = "grained"
    fc.append(f"[{last}]{','.join(film + [TO_YUV])}[base]")

    gfx = gfx or {}
    title_end = gfx["title"]["start"] + gfx["title"]["dur"] if gfx.get("title") else 0.0
    emph_words = {(round(words[i]["start"], 3), words[i]["text"]) for i in (emphasis or ()) if 0 <= i < len(words)}
    if title_end:                                          # the title card speaks for the opening line
        words = [w for w in words if w["start"] >= title_end - 0.05]
    ar = [a for a in (arabic or []) if a["start"] >= title_end - 0.05] if brand.CAPTION_LANG != "en" else []
    if brand.CAPTION_LANG == "ar":
        words = []                                       # Arabic only: the Arabic lines carry the captions
    behind = None
    if words or ar:
        place_captions(main, brand, ctx)
    if (words or ar) and brand.CAPTION_MODE != "off" and brand.CAPTION_BEHIND:
        behind = _behind_plan(main, brand, ctx, dur)
        if behind:
            fc.append("[base]split=2[basem][bsub]"); cur = "basem"
    if (words or ar) and brand.CAPTION_MODE != "off":
        cdir = os.path.join(ctx.stage, f"cap-v{v}{ctx.tag}")
        wj = os.path.join(ctx.stage, f"words-v{v}{ctx.tag}.json")
        json.dump(words, open(wj, "w"))
        ej = os.path.join(ctx.stage, f"emphasis-v{v}{ctx.tag}.json")
        json.dump([i for i, w in enumerate(words) if (round(w["start"], 3), w["text"]) in emph_words] if brand.CAPTION_EMPHASIS else [],
                  open(ej, "w"))
        aj = os.path.join(ctx.stage, f"arabic-v{v}{ctx.tag}.json")
        json.dump(ar, open(aj, "w", encoding="utf-8"), ensure_ascii=False)
        try:
            ctx.tool("captions.py", "--timings", wj, "--duration", f"{dur:.3f}", "--out-dir", cdir,
                     "--mode", brand.CAPTION_MODE, "--fps", str(fps), "--w", str(W), "--h", str(H),
                     "--safe", ctx.fmt if brand.SAFE_ZONES else "",
                     *(["--arabic", aj, "--lang", brand.CAPTION_LANG, "--arabic-font", brand.ARABIC_FONT] if ar else []),
                     "--font", brand.CAPTION_FONT, "--font-heavy", brand.CAPTION_FONT_HEAVY,
                     "--color", brand.CAPTION_COLOR, "--highlight", brand.CAPTION_HIGHLIGHT,
                     "--scale", str(brand.CAPTION_SCALE), "--tracking", str(brand.CAPTION_TRACKING),
                     *(["--style", brand.CAPTION_STYLE] if brand.CAPTION_STYLE else []),
                     "--emphasis", ej,
                     *(["--gradient", brand.CAPTION_GRADIENT] if brand.CAPTION_GRADIENT else []),
                     *(["--position", brand.CAPTION_POSITION] if brand.CAPTION_POSITION else []),
                     *(["--case", brand.CAPTION_CASE] if brand.CAPTION_CASE else []))
            args += ["-f", "concat", "-safe", "0", "-i", os.path.join(cdir, "captions.txt")]
            fc.append(f"[{n}:v]{overlay_ready()}[cap];[{cur}][cap]overlay=0:0:eof_action=pass[v{n}]"); cur = f"v{n}"; n += 1
        except StudioError as e:
            warn(f"captions failed — rendering without ({str(e).splitlines()[0]})")

    if gfx.get("title") or gfx.get("labels"):               # animated title card + labels
        gdir = os.path.join(ctx.stage, f"gfx-v{v}{ctx.tag}")
        spec = {"w": W, "h": H, "fps": fps, "duration": round(dur, 3), "font": brand.CAPTION_FONT,
                "font_heavy": brand.TITLE_FONT or brand.CAPTION_FONT_HEAVY, "color": brand.CAPTION_COLOR,
                "accent": brand.ACCENT, "gradient": brand.CAPTION_GRADIENT,
                "title": gfx.get("title"), "labels": gfx.get("labels", []), "glint": int(brand.TITLE_GLINT),
                **formats.graphics_y(ctx.fmt)}
        sp = os.path.join(ctx.stage, f"gfx-v{v}{ctx.tag}.json"); json.dump(spec, open(sp, "w"))
        try:
            ctx.tool("graphics.py", "--spec", sp, "--out-dir", gdir)
            args += ["-f", "concat", "-safe", "0", "-i", os.path.join(gdir, "graphics.txt")]
            fc.append(f"[{n}:v]{overlay_ready()}[gx];[{cur}][gx]overlay=0:0:eof_action=pass[v{n}]"); cur = f"v{n}"; n += 1
        except StudioError as e:
            warn(f"title/labels failed — rendering without ({str(e).splitlines()[0]})")

    if behind:                                              # the subject, cut out of the same picture, back over the words
        args += ["-i", behind["matte"]]
        fc.append(f"[{n}:v]scale={W}:{H}:flags=bicubic,format=gray,boxblur=1:1[mt];[bsub]format=yuva420p[bs];"
                  f"[bs][mt]alphamerge[subj];[{cur}][subj]overlay=0:0:eof_action=pass:enable='{behind['enable']}'[v{n}]")
        cur = f"v{n}"; n += 1

    logo = brand.path("LOGO")
    if logo and brand.WATERMARK:
        args += ["-i", logo]
        m = min(W, H)                                    # same mark size in every aspect ratio
        fc.append(f"[{n}:v]scale={int(m * 0.18) // 2 * 2}:-2[wm];[{cur}][wm]overlay=W-w-{m // 22}:{max(m // 26, int(H * 0.035))}[v{n}]")
        cur = f"v{n}"; n += 1

    cta_start = max(0.0, dur - brand.CTA_SECONDS - brand.FADE_OUT)
    if not outro and brand.CTA_TEXT:
        cta = os.path.join(ctx.stage, f"cta{ctx.tag}.png"); make_cta_png(brand, ctx, cta)
        args += ["-loop", "1", "-i", cta]
        fc.append(f"[{cur}][{n}:v]overlay=0:0:shortest=1:enable='gte(t,{cta_start:.3f})'[v{n}]"); cur = f"v{n}"; n += 1

    parts = []
    if intro:
        args += ["-i", intro]; fc.append(f"[{n}:v]scale={W}:{H},fps={fps},setsar=1,{TO_YUV}[in]"); parts.append("[in]"); n += 1
    fc.append(f"[{cur}]fps={fps},{TO_YUV}[main]"); parts.append("[main]")
    if outro:
        args += ["-i", outro]; fc.append(f"[{n}:v]scale={W}:{H},fps={fps},setsar=1,{TO_YUV}[out]"); parts.append("[out]"); n += 1
    fc.append(f"{''.join(parts)}concat=n={len(parts)}:v=1:a=0[vout]" if len(parts) > 1 else "[main]null[vout]")

    # ── sound across the whole timeline
    mix = []
    di_ms = int(Di * 1000)
    if music is None:
        music = pick_music(brand, seed)
    duck = bool(music) and brand.DUCK and has_audio
    if has_audio:
        vch = VOICE_FX[brand.VOICE_FX] + ["aresample=48000", f"adelay=delays={di_ms}:all=1", f"apad=whole_dur={total:.3f}"]
        fc.append(f"[0:a]{','.join(vch)}" + (",asplit=2[vo][vsc]" if duck else "[vo]")); mix.append("[vo]")
    if music:
        args += ["-stream_loop", "-1", "-i", music]
        m = (f"[{n}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
             f"extrastereo=m=1.25,volume={brand.MUSIC_VOLUME},"
             f"afade=t=in:d={0.05 if brand.VOICE_STYLE == 'edit' else 1}," +
             (f"afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5" if brand.VOICE_STYLE != "edit"   # an edit ends on the
              else f"afade=t=out:st={max(0, total - 0.04):.3f}:d=0.04"))                          # bar: loops cleanly
        if nat:                                            # the clips' own moments: music dips underneath
            from .natsound import duck_expr
            m += f",volume='{duck_expr(nat, Di)}':eval=frame"
        fc.append(m + ("[mus];[mus][vsc]sidechaincompress=threshold=0.03:ratio=8:attack=30:release=450:makeup=1[bed]" if duck else "[bed]"))
        mix.append("[bed]"); n += 1
    for key, at in (("SFX_INTRO", 0.0), ("SFX_CTA", Di + (dur if outro else cta_start))):
        path = brand.path(key)
        if path and (key == "SFX_INTRO" or outro or brand.CTA_TEXT):
            ms = int(at * 1000)
            args += ["-i", path]
            fc.append(f"[{n}:a]aresample=48000,adelay=delays={ms}:all=1,volume=0.9[sx{n}]"); mix.append(f"[sx{n}]"); n += 1
    for f, at, vol in sfx:                                 # per-shot foley + ramp whooshes
        ms = int((Di + at) * 1000)
        args += ["-i", f]
        fc.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,adelay=delays={ms}:all=1,volume={vol}[sx{n}]")
        mix.append(f"[sx{n}]"); n += 1
    if nat:
        from .natsound import mix_inputs
        na, nf, nl = mix_inputs(nat, Di, n)
        args += na; fc += nf; mix += nl; n += len(nl)
    amap = ["-an"]
    if mix:
        src = mix[0]
        if len(mix) > 1:
            fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=longest[amx]"); src = "[amx]"
        fc.append(f"{src}atrim=0:{total:.3f},acompressor=threshold=-16dB:ratio=2:attack=25:release=250:makeup=1,"
                  f"loudnorm=I={brand.LOUDNESS}:TP=-1.5:LRA=11,"
                  f"afade=t=in:d={0.02 if not brand.FADE_IN else 0.15},"
                  f"afade=t=out:st={max(0, total - max(0.04, brand.FADE_OUT)):.3f}:d={max(0.04, brand.FADE_OUT)}[aout]")
        amap = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]

    ffmpeg([*args, "-filter_complex", ";".join(fc), "-map", "[vout]", *amap,
            *final_venc(ctx, W, H), "-pix_fmt", "yuv420p", *TAGS,
            "-r", str(fps), "-t", f"{total:.3f}", "-movflags", "+faststart", dst], ctx.log, "finish")
    loud = None
    try:                                                         # second pass: exactly on target, every format
        from .sound import master
        loud = master(dst, float(brand.LOUDNESS), ctx.log)
    except StudioError as e:
        warn(f"loudness mastering skipped ({str(e).splitlines()[0][:80]})")
    return {"intro": Di, "main": dur, "outro": Do, "total": total, "music": os.path.basename(music) if music else None,
            "sfx": len(sfx), "loudness": loud}
