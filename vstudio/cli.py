"""studio — brand video pipeline.

  studio render  <brand> <clips> [-n 3] [-t script|dir] [-v voice] [-c mode] [--draft] [--hq] [--plan]
  studio scripts <brand> [-n 3] [-s subject]          write hooks for review, render later with -t
  studio analyze <clips> [--brand b] [--vision]       score footage: sharpness, shake, exposure, duplicates
  studio review  <brand>                              open the gallery of every run
  studio brands                                       list brands and check their settings
  studio doctor                                       check ffmpeg, voice, Ollama, models, fonts
"""
import argparse
import json
import os
import re
import subprocess
import shutil
import sys
import time

from . import analyze as A
from . import arabic, beats, coverage, director, formats, tournament, look, musicbed, edit, finish, plan, planfile, review, scripts, sound, titles, vision, voice
from .assets import scan
from . import config
CAPTION_MODES = sorted(config.CHOICES["CAPTION_MODE"])
from .config import ConfigError, load_brand
from .llm import LLMUnavailable, Ollama
from . import ui
from .util import Log, StudioError, die, ffmpeg, info, notify, open_path, probe, run, warn

ROOT = os.environ.get("STUDIO_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Ctx:
    def __init__(self, root, out_dir, draft=False, hq=False):
        self.root, self.out_dir, self.draft = root, out_dir, draft
        self.py = sys.executable
        self.cache = os.path.join(root, ".cache")
        self.stage = os.path.join(out_dir, ".staging")
        os.makedirs(self.stage, exist_ok=True)
        self.log = Log(os.path.join(out_dir, "run.log"))
        if draft:
            self.W, self.H, self.preset, self.preset_final, self.crf_shot, self.crf_final = 540, 960, "ultrafast", "ultrafast", 26, 28
        else:
            self.W, self.H, self.preset, self.crf_shot = 1080, 1920, "veryfast", 16
            self.preset_final, self.crf_final = ("slow", 16) if hq else ("veryfast", 18)
        self.quality = "draft" if draft else "full"
        self.fmt, self.tag = "9:16", ""          # formats.ctx_for() clones this per aspect ratio

    def tool(self, name, *args):
        return run([self.py, os.path.join(self.root, "tools", name), *[str(a) for a in args]], self.log, name)


def _brand(name, args=None):
    ov = {}
    if args is not None:
        if getattr(args, "captions", None):
            ov["CAPTION_MODE"] = args.captions
        if getattr(args, "no_intro", False):
            ov["INTRO"] = "off"
        if getattr(args, "no_outro", False):
            ov["OUTRO"] = "off"
        if getattr(args, "voice_engine", None):
            ov["VOICE_ENGINE"] = args.voice_engine
        if getattr(args, "packs", None):
            ov["PACKS"] = args.packs
        if getattr(args, "post_dir", None):
            ov["POST_DIR"] = args.post_dir
        if getattr(args, "look", None):
            ov["LOOK"] = args.look
        if getattr(args, "vfx", None):
            ov["VFX"] = args.vfx
        if getattr(args, "lang", None):
            ov["CAPTION_LANG"] = args.lang
        if getattr(args, "sfx", None):
            ov["SFX"] = args.sfx
        if getattr(args, "formats", None):
            ov["FORMATS"] = args.formats
        if getattr(args, "scenes", False) is True:
            ov["SCENES"] = "photos"
        if isinstance(getattr(args, "scene_prompt", None), str) and args.scene_prompt:
            ov["SCENE_PROMPT"] = args.scene_prompt
        if isinstance(getattr(args, "scene_product", None), str) and args.scene_product:
            ov["SCENE_PRODUCT"] = args.scene_product
        if isinstance(getattr(args, "scene_plate", None), str) and args.scene_plate:
            ov["SCENES"] = "photos"
            ov["SCENE_PLATE"] = os.path.abspath(os.path.expanduser(args.scene_plate))
        for kv in getattr(args, "set", None) or []:            # --set KEY=VALUE: one setting, just for this render
            k, _, v = kv.partition("=")
            k = k.strip().upper()
            if k not in config.DEFAULTS or k in ("POST_DIR",):
                die(f"--set: unknown or locked setting {k!r}")
            ov[k] = v
        if os.environ.get("STUDIO_LOWMEM") == "1":              # the queue saw the Mac short of memory: lighter render
            ov.setdefault("INTERPOLATE", "ffmpeg")
            ov.setdefault("SUBJECT_LAYER", "off")
            warn("low memory on this Mac: AI slow-mo and the subject layer are off for this render")
    from . import workspace
    if workspace.is_edit_brand(name) and os.path.isfile(os.path.join(ROOT, "brands", f"{name}.env")):
        workspace.sync_template(os.path.join(ROOT, "brands", f"{name}.env"))   # settings added to the edits template since
    try:
        b = load_brand(ROOT, name, ov)
    except ConfigError as e:
        die(str(e))
    for w in b.warnings:
        warn(w)
    return b


def brain():
    """Gemini when it's set up (and allowed for this render), else the local model. Same interface either way."""
    from . import gemini
    local = Ollama(ROOT)
    local.resolve()                                         # a removed model size falls back to an installed one
    if local.model != local.wanted:
        ui.warn(f"script model {local.wanted} isn't installed: using {local.model} (set it in studio.toml to quiet this)")
    if gemini.enabled(ROOT):
        return gemini.Brain(ROOT, local, say=ui.warn)
    return local



def _subject_stats(main, brand, ctx, fmts):
    """Subject matte stats for steering 4:5 / 1:1 crops, when the brand leaves CROP_FOCUS at 0.5 and the model is in."""
    from . import subject
    if brand.CROP_FOCUS != 0.5 or not any(subject.crop_frac(f) < 1.0 for f in fmts) or not subject.ready(ROOT, brand):
        return None
    try:
        m = subject.build(main, ctx, ROOT, log=ctx.log)
        return subject.stats(m) if m else None
    except Exception as e:                                   # noqa: BLE001 — steering is a nicety, never a failure
        ctx.log.write(f"subject focus skipped: {e}")
        return None

def prepare_clips(folder, brand, log, stage, use_vision, llm):
    with log.stage("scan"):
        clips, skipped = scan(folder, stage, brand, log)
    if not clips:
        die(f"no usable clips/photos in {folder}")
    if brand.SCENES == "photos" and any(c.kind == "photo" for c in clips):
        from . import scenes
        n_ph = sum(1 for c in clips if c.kind == "photo")
        with log.stage("scenes"), ui.status(f"scenes · {n_ph} photo(s) into moving scenes…"):
            clips, made = scenes.apply(clips, brand, ROOT, os.path.join(ROOT, ".cache"), log, llm, say=ui.warn)
        if made:
            gens = sorted({m["generator"] for m in made})
            ui.step("scenes", f"{len(made)} made · background: {', '.join(gens)}")
    with log.stage("analyze"):
        cdir = os.path.join(ROOT, ".cache", "analysis"); os.makedirs(cdir, exist_ok=True)
        for c in clips:
            A.analyze_clip(c, cdir)
        usable, dropped = A.rank(clips, brand.DROP_WEAKEST)
    heroes = sum(1 for c in usable if c.hero)
    ui.step("footage", f"{len(usable)} used · {heroes} hero · {len(dropped)} set aside · {len(skipped)} skipped")
    ui.filmstrip([(c.path, None, ("★ " if c.hero else "") + os.path.splitext(c.name)[0]) for c in usable])
    if dropped:
        log.write("set aside: " + ", ".join(f"{c.name} (q={c.quality:.2f})" for c in dropped))
    from . import gemini
    if use_vision and gemini.enabled(ROOT):
        with log.stage("vision"):
            n = gemini.watch(ROOT, usable, brand.SUBJECT, os.path.join(ROOT, ".cache", "gemini"), log,
                             say=lambda m: ui.step("gemini", m))
            weak = [c for c in usable if not c.hero and (c.analysis.get("ai") or {}).get("quality", 10) <= 3]
            if weak and len(usable) - len(weak) >= 6:           # it watched them and they're unusable: set aside
                usable = [c for c in usable if c not in weak]
                log.write("gemini set aside: " + ", ".join(f"{c.name} ({', '.join(c.analysis['ai']['issues']) or 'weak'})" for c in weak))
            ui.step("gemini", f"watched {n} clip(s)" + (f" · set aside {len(weak)} weak" if weak and len(usable) >= 6 else "")
                    + " · best moments marked")
    if use_vision and brand.MATCH_SHOTS:
        with log.stage("vision"):
            vdir = os.path.join(ROOT, ".cache", "vision"); os.makedirs(vdir, exist_ok=True)
            rest = [c for c in usable if not c.description]
            if rest:
                vision.describe_all(rest, llm, brand.VISION_MODEL, vdir, log)
    return usable


def _candidates(args, brand):
    c = getattr(args, "candidates", None)
    return brand.HOOK_CANDIDATES if c is None else c


def _tournament(llm, brand, subject, keep, candidates, clips, out_dir):
    """Write `candidates` scripts, show the scoreboard, save tournament.json. → (scripts, [(angle, score)])"""
    try:
        with ui.status(f"hook tournament · writing {candidates} scripts…") as st:
            winners, ranked = tournament.run(llm, brand, subject, keep, candidates, clips,
                                             os.path.join(ROOT, ".cache", "judge"),
                                             progress=lambda m: st(f"hook tournament · {m}"))
    except StudioError as e:
        die(str(e))
    rows = []
    for e in ranked:
        first = next((l for l in e["script"].splitlines() if l.strip()), "")
        r = e["rubric"]
        rows.append([("★ " if e["won"] else "  ") + f"{e['score']:.1f}", f"{r['hook']}/{r['specific']}/{r['fit']}/{r['safe']}",
                     ui.e(first[:58] + ("…" if len(first) > 58 else "")), ui.e("; ".join(e["penalties"]) or e["why"][:60])])
    ui.table([("score", "right", ui.GOLD), ("hook/spec/fit/safe", "left", ui.DIM), ("opening line", "left", ""),
              ("notes", "left", ui.DIM)], rows, title=f"hook tournament · best {keep} of {len(ranked)}")
    os.makedirs(out_dir, exist_ok=True)
    json.dump({"keep": keep, "entries": ranked}, open(os.path.join(out_dir, "tournament.json"), "w"), indent=1)
    return [e["script"] for e in winners], [(e["angle"], e["score"]) for e in winners]


# ───────────────────────────────────────────────────────── render
def cmd_render(args):
    brand = _brand(args.brand, args)
    subject = args.subject or brand.SUBJECT
    stamp = time.strftime("%Y%m%d-%H%M%S") + ("-draft" if args.draft else "")
    out_dir = os.path.join(ROOT, "output", brand.name, ("plans-" if args.plan else "") + stamp)
    from . import cleanup
    free = cleanup.guard(ROOT, say=ui.warn)                # low disk: clean up the rebuildable stuff first
    need = cleanup.need_gb(args.draft, args.plan)           # a 540p draft needs far less room than a full render
    if free < need:                                         # checked before the run folder exists: nothing left behind
        die(f"only {free:.2f} GB free on this disk: {'a draft' if args.draft else 'a full render'} needs about "
            f"{need:g} GB of working space. Free some up (./studio clean --all, or System → Storage) and try again"
            + ("" if args.draft else ", or make a draft first (it needs less)"))
    os.makedirs(os.path.join(out_dir, "voice"), exist_ok=True)
    ctx = Ctx(ROOT, out_dir, draft=args.draft, hq=args.hq)
    llm = brain()
    from . import taste as _taste
    try:
        tst = _taste.load(ROOT, brand.name)                 # what this brand's owner keeps: steers the cut and captions
    except Exception as e:                                   # noqa: BLE001 — taste is a nudge, never a blocker
        tst = None
        ctx.log.write(f"taste: skipped ({e})")
    if tst:
        ctx.log.write(f"taste: {tst['votes']} vote(s), confidence {tst['confidence']}")
    t0 = time.time()

    plan_files = []
    if args.use_plan:
        up = os.path.abspath(os.path.expanduser(args.use_plan))
        plan_files = sorted(os.path.join(up, f) for f in os.listdir(up) if f.startswith("plan-v") and f.endswith(".json")) \
            if os.path.isdir(up) else [up]
        if not plan_files:
            die(f"no plan-v*.json in {up}")
        args.count = len(plan_files)
    ctx.log.write(f"render brand={brand.name} clips={args.clips} n={args.count} draft={args.draft} plan={args.plan} use_plan={args.use_plan}")
    ui.banner(f"render · {brand.name}", f"{args.count} variation(s)" + (" · draft 540p" if args.draft else "")
              + (" · plan only" if args.plan else "") + (" · from plan" if args.use_plan else ""))
    ui.step("output", os.path.relpath(out_dir, ROOT))
    if ui.FANCY:                                            # the brand at a glance: its colour, grade and look
        ui.say(f"  [{ui.DIM}]{'brand':<10}[/] {ui.swatch(brand.ACCENT)} [bold]{ui.e(brand.name)}[/]"
               f"   [{ui.DIM}]grade {ui.e(brand.GRADE or 'none')}[/]  [{ui.DIM}]look {ui.e(brand.LOOK or 'none')}[/]"
               f"  [{ui.DIM}]captions {ui.e(brand.CAPTION_LOOK or brand.CAPTION_MODE)}[/]")
    if not args.plan:
        from . import estimate
        per, n_hist, same_brand = estimate.per_video(os.path.join(ROOT, "output"), brand.name, bool(args.draft))
        if per:
            ui.step("estimate", f"{estimate.say(per * args.count)} for {args.count} video{'s' if args.count > 1 else ''} "
                    f"(from your last {n_hist} {'draft' if args.draft else 'final'}s{'' if same_brand else ', any brand'})")

    if plan_files and brand.SCENES != "photos":           # a plan made with scenes: rebuild them (from the cache)
        try:
            sc = json.load(open(plan_files[0], encoding="utf-8")).get("scenes")
        except (OSError, ValueError):
            sc = None
        if isinstance(sc, dict):
            brand.values.update({k: config.coerce(k, str(v)) for k, v in sc.items() if k in planfile.SCENE_KEYS})
    clips = prepare_clips(os.path.abspath(os.path.expanduser(args.clips)), brand, ctx.log, ctx.stage,
                          not args.no_vision and not args.use_plan, llm)
    if args.use_plan:                                     # reuse cached descriptions for the review page
        vdir = os.path.join(ROOT, ".cache", "vision")
        for c in clips:
            from .util import file_key
            cp = os.path.join(vdir, file_key(c.path, brand.VISION_MODEL) + ".txt")
            if os.path.exists(cp):
                c.description = open(cp, encoding="utf-8").read().strip()

    script_list, angles = [], [a.strip() for a in brand.ANGLES.split("|") if a.strip()] or ["-"]
    win_angles = None
    if not args.use_plan:
        with ctx.log.stage("scripts"):
            if args.script:
                script_list = scripts.load_scripts(os.path.abspath(os.path.expanduser(args.script)), args.count)
                ui.step("scripts", f"from {args.script}")
            elif _candidates(args, brand) > args.count:
                script_list, win_angles = _tournament(llm, brand, subject, args.count, _candidates(args, brand), clips, out_dir)
            else:
                with ui.status(f"writing {args.count} script(s) for your footage…"):
                    script_list = scripts.write_scripts(llm, brand, subject, args.count, clips)
        os.makedirs(os.path.join(out_dir, "scripts"), exist_ok=True)
        for i, sc in enumerate(script_list, 1):
            open(os.path.join(out_dir, "scripts", f"v{i}.txt"), "w", encoding="utf-8").write(sc + "\n")

    if brand.COLOR_MATCH:
        with ui.status("matching colour across clips…"):
            ctx.color_gains = look.color_gains(clips, os.path.join(ROOT, ".cache"))
            ctx.tone_curves = look.tone_curves(clips, os.path.join(ROOT, ".cache"))
        if ctx.tone_curves:
            ui.step("match", f"exposure/contrast matched on {len(ctx.tone_curves)} of {len(clips)} clips")
    from . import vfx
    ui.step("vfx", vfx.describe(brand, ROOT) + (f" · look {brand.LOOK}" if brand.LOOK != "none" else ""))
    # intro first: its length offsets the music, so cuts can land on the beat
    intro = None
    if brand.INTRO != "off" and not args.plan:
        try:
            intro = finish.make_intro(brand, ctx)
        except StudioError as e:
            warn(f"intro failed — skipped ({str(e).splitlines()[0]})")
    Di = probe(intro)["duration"] if intro else (brand.INTRO_SECONDS if brand.INTRO == "logo" else 0.0)
    from . import extras
    sfx_dir = [os.path.join(ROOT, "brands", "assets", "sfx")] + extras.dirs(ROOT, "sfx")
    sfx_tags = extras.sfx_tags(ROOT)
    exclude = {brand.path("SFX_INTRO"), brand.path("SFX_CTA")}

    results, previous = [], []
    ctx.log.count = args.count
    from . import caplooks
    cap_keys = [k for k in brand.values if k.startswith("CAPTION_")]
    cap_base = {k: brand.values[k] for k in cap_keys}
    from . import gemini as _gem, postready
    v, recut = 0, False
    while True:
        if v == args.count + recut:                      # every version done: one more cut if none is ready to post
            if recut or args.plan or args.use_plan or not postready.needs_recut(
                    results, brand, args.draft, _gem.enabled(ROOT) and not args.no_vision, recut):
                break
            best = postready.best_of(results)
            recut = True
            ctx.log.count = args.count + 1
            script_list.append(best["script"])
            if win_angles:
                win_angles.append((best.get("angle") or "-", best.get("hook_score") or 0))
            ui.step("re-cut", f"no version reached {postready.READY_SCORE:g}/10 with a {postready.READY_HOOK:g}/10 hook "
                    f"(best {best['critic']['score']:.0f}/10) — one more cut of {best['variation']}'s captions with different shots")
        v += 1
        brand.values.update(cap_base)                    # each video picks its own caption look
        cap_emph, cap_rec, pd = [], None, {}
        ctx.log.v = v
        ctx.log.event(stage="variation", state="start")
        rec = {"variation": f"v{v}"}
        grid = []
        try:
            music = finish.pick_music(brand, seed=v)
            if args.use_plan:
                pd, shots = planfile.load(plan_files[v - 1], clips, brand)
                ranking = {}
                script, music = pd["script"], (pd.get("music") or music)
                spoken, labels = titles.split_markup(script)
                wav, total = pd["voice"]["wav"], pd["voice"]["total"]
                words, lines = pd["voice"]["words"], pd["voice"]["lines"]
                if (not music or not os.path.exists(music)) and brand.MUSIC_AUTO:
                    music, bts_ = _auto_music(brand, Di, total, lines, v)
                    grid = [b - Di for b in bts_]
                rec.update(script=script, angle="from plan")
                ui.step(f"v{v} plan", f"{os.path.basename(plan_files[v - 1])} · {len(shots)} shots · {total:.1f}s")
            else:
                script = script_list[v - 1]
                spoken, labels = titles.split_markup(script)
                rec.update(script=script, angle=None if args.script else
                           (win_angles[v - 1][0] if win_angles else angles[(v - 1) % len(angles)]))
                if win_angles:
                    rec["hook_score"] = win_angles[v - 1][1]
                with ctx.log.stage("voice"):
                    vdir = os.path.join(out_dir, "voice")
                    if args.voice:
                        ui.step(f"v{v} voice", "aligning your voiceover")
                        wav, words, lines, total = voice.own_voice(os.path.abspath(os.path.expanduser(args.voice)), spoken, vdir, v, brand, ctx)
                    elif brand.VOICE_ENGINE == "kokoro":
                        with ui.status(f"v{v} · voicing with Kokoro {brand.KOKORO_VOICE}…"):
                            wav, words, lines, total = voice.kokoro(spoken, vdir, v, brand, ctx)
                        main_target = _main_target(brand)
                        if main_target and total > main_target * 1.1:
                            saved = dict(brand.values)
                            brand.values["LINE_PAUSE"] = min(brand.LINE_PAUSE, 0.25)
                            brand.values["VOICE_SPEED"] = min(1.08, brand.VOICE_SPEED * 1.08)
                            with ui.status(f"v{v} · {total:.0f}s is over the {main_target:.0f}s target — tightening the read…"):
                                wav, words, lines, total = voice.kokoro(spoken, vdir, v, brand, ctx)
                            brand.values.update({k: saved[k] for k in ("LINE_PAUSE", "VOICE_SPEED")})
                        ui.step(f"v{v} voice", f"kokoro {brand.KOKORO_VOICE} · {total:.1f}s"
                                + (f" (target {main_target:.0f}s)" if main_target else ""))
                        if main_target and total > main_target * 1.1:
                            longest = max(range(len(lines)), key=lambda k: lines[k]["end"] - lines[k]["start"])
                            ui.warn(f"still {total - main_target:.0f}s over target — cut a line, e.g. line {longest + 1}: "
                                    f"\"{lines[longest]['text'][:60]}\"")
                    else:
                        wav, words, lines, total = voice.no_voice(spoken, v, vdir, ctx, brand)
                bed_beats = None
                from . import music as musiclib
                loop_pad = LOOP_PAD if brand.VOICE_STYLE == "edit" else 0.0   # room to end on the next bar
                need = Di + total + loop_pad + (brand.OUTRO_SECONDS if brand.OUTRO != "off" else 0.0)
                src = brand.MUSIC_SOURCE
                if src == "none":
                    music = ""                                   # no music at all (and no bed)
                elif src in ("score", "library"):
                    music = ""
                    if src == "score":
                        foot = "; ".join(sorted({c.description for c in clips if c.description}))[:500]
                        try:
                            with ui.status(f"v{v} · composing an original score…"):
                                music, mbrief, mby = musiclib.score(ROOT, brand, [l["text"] for l in lines], foot, need,
                                                                    os.path.join(ROOT, ".cache"), ctx.log)
                            rec["music"] = {"source": "score", "brief": mbrief, "by": mby}
                            ui.step(f"v{v} music", f"original score ({mby} brief) · {mbrief[:80]}…")
                        except musiclib.MusicError as e:
                            warn(f"v{v} original score unavailable ({e}) — trying the free music library")
                    if not music:                                # the free library: real tracks, safe licences
                        try:
                            with ui.status(f"v{v} · finding a track in the free music library…"):
                                raw, minfo = musiclib.find(brand, need, os.path.join(ROOT, ".cache"), seed=v)
                                music, t0 = musiclib.fit(raw, need, os.path.join(ROOT, ".cache"))
                            rec["music"] = {"source": "library", "start": t0, **minfo}
                            ui.step(f"v{v} music", f"\"{minfo['title']}\" by {minfo['creator']} · {(minfo['license'] or '').upper()}"
                                    + (" · credit goes in the caption" if minfo["credit"] else "")
                                    + (f" · from {int(t0 // 60)}:{int(t0 % 60):02d}" if t0 else ""))
                            ctx.log.write(f"library track: {json.dumps(minfo)}")
                        except musiclib.MusicError as e:
                            warn(f"v{v} free music library unavailable ({e}) — using the music bed")
                            music = ""
                elif music and brand.MUSIC_START == "auto":
                    try:
                        music, t0 = musiclib.fit(music, need, os.path.join(ROOT, ".cache"))
                        rec["music"] = {"source": "track", "start": t0}
                        ui.step(f"v{v} music", f"your track · {'from its best section at ' + f'{int(t0 // 60)}:{int(t0 % 60):02d}' if t0 else 'from the top'}")
                    except Exception as e:                       # noqa: BLE001 — a bad file shouldn't stop the render
                        warn(f"v{v} couldn't find the best part of the track ({e}) — playing it from the top")
                if not music and brand.MUSIC_AUTO and src != "none":
                    music, bed_beats = _auto_music(brand, Di, total + loop_pad, lines, v)
                gaps = coverage.check(lines, clips)
                if gaps:
                    ui.note(f"v{v} footage check", [f"line {i + 1} mentions {c} — none of your clips show it: \"{t[:60]}\""
                                                    for i, c, t in gaps], style=ui.WARN)
                rec["coverage"] = [f"line {i + 1} mentions {c}, not in footage" for i, c, _ in gaps]
                with ctx.log.stage("plan"):
                    bt = None
                    if music and brand.BEAT_SYNC:
                        bt = {"beats": bed_beats, "tempo": 60 / (bed_beats[1] - bed_beats[0])} if bed_beats else \
                            beats.detect(music, os.path.join(ROOT, ".cache", "beats"))
                        if loop_pad:                     # a personal edit ends on a bar, hard, so it loops cleanly
                            end = loop_end(total, [b - Di for b in bt["beats"]], loop_pad)
                            if end != total:
                                ui.step(f"v{v} ending", f"on the bar at {end:.1f}s (was {total:.1f}s) · loops cleanly")
                                total = end
                            rec["loop_end"] = round(total, 3)
                    shots = plan.segments(lines, words, total, brand.MAX_SHOT, brand.MIN_SHOT)
                    on_beat, tempo, grid = 0, None, []
                    if bt:
                        tempo = bt["tempo"]
                        on_beat = beats.snap_cuts(shots, bt["beats"], Di, brand.BEAT_TOLERANCE, brand.MIN_SHOT * 0.8)
                        grid = [b - Di for b in bt["beats"]]
                    with ui.status(f"v{v} · matching {len(clips)} clips to {len(lines)} lines…"):
                        ranking = plan.rank_lines(llm if any(c.description for c in clips) else None, lines, clips, v, ctx.log)
                    shots = plan.assign(shots, clips, ranking, brand, v, previous, lines)
                    from . import editor, gemini
                    if gemini.enabled(ROOT) and not args.use_plan:      # Gemini cuts it; studio's judge picks
                        with ui.status(f"v{v} · Gemini is cutting two versions…"):
                            cuts = editor.propose(ROOT, shots, lines, clips, brand, tempo, ctx.log, previous)
                        if cuts:
                            cands = [("studio", shots)] + [(f"gemini {n}", editor.apply_cut(shots, c, clips, brand)) for n, c in cuts]
                            won, shots, board = editor.choose(cands, ranking, tst)
                            ui.step(f"v{v} cut", f"{won} wins · " + " · ".join(f"{b['cut']} {b['score']:.1f}" for b in board))
                            ctx.log.write("edit tournament: " + json.dumps(board))
                            rec["edit"] = {"chosen": won, "board": board}
                    if not args.use_plan:                    # a weak first two seconds loses the viewer: try stronger ones
                        shots, opn = editor.improve_opener(shots, clips, brand, ranking, tst)
                        if opn:
                            ui.step(f"v{v} hook", opn); ctx.log.write("hook: " + opn); rec["hook"] = opn
                    if brand.STORY_ORDER == "time" and not args.use_plan:   # a day told in the order it happened
                        from . import story
                        moved = story.chrono(shots)
                        if moved:
                            ui.step(f"v{v} story", f"{moved} shot(s) put in the order they were filmed")
                            rec["story_order"] = moved
                    previous.append([s.clip.id for s in shots])
                    from . import matchcut
                    if brand.MATCH_CUTS and matchcut.available():
                        with ui.status(f"v{v} · lining up cuts so motion flows across them…"):
                            mc = matchcut.apply(shots, brand, ctx.W, ctx.H, os.path.join(ROOT, ".cache"), ctx.log)
                        rec["match_cuts"] = len(mc)
                matched = "matched to script" if ranking else "quality order"
                extra = f" · {on_beat}/{len(shots) - 1} cuts on the beat ({tempo:.0f} BPM)" if tempo else ""
                ramps_n = sum(1 for s in shots if s.ramp)
                mcs = f" · {rec['match_cuts']} match cut(s)" if rec.get("match_cuts") else ""
                ui.step(f"v{v} edit", f"{len(shots)} shots · {matched}{extra} · {ramps_n} ramp(s){mcs}")

            rec["shots"] = [{"start": round(s.start, 2), "end": round(s.end, 2), "clip": s.clip.name,
                             "desc": s.clip.description, "src_in": s.src_in, "slow": s.slow, "ramp": bool(s.ramp),
                             **({"generated": s.clip.generated} if getattr(s.clip, "generated", "") else {}),
                             "match": getattr(s, "match", None)}
                            for s in shots]
            if args.plan:
                pf = planfile.save(os.path.join(out_dir, f"plan-v{v}.json"), v, script, wav, words, lines, total,
                                   shots, music, os.path.abspath(os.path.expanduser(args.clips)),
                                   scenes=planfile.scenes_of(brand))
                rows = []
                for k, s in enumerate(shots, 1):
                    tag = "ramp" if s.ramp else (("×%.1f" % s.slow) if abs(s.slow - 1) > 0.05 else "")
                    rows.append([str(k), f"{s.start:.1f}–{s.end:.1f}s", ui.e(s.clip.name),
                                 f"[{ui.GOLD}]{tag}[/]" if (ui.FANCY and tag) else tag, ui.e(s.clip.description[:56])])
                ui.table([("#", "right", ui.DIM), ("time", "right", None), ("clip", "left", "bold"), ("", "left", None),
                          ("what's in it", "left", ui.DIM)], rows, title=f"v{v} shot plan")
                rec["plan"] = pf
                results.append(rec)
                continue

            # ── captions: a look picked for this video's content and feel, and the words worth emphasising
            choice = getattr(args, "caption_look", None) or brand.CAPTION_LOOK
            saved = (pd.get("captions") if args.use_plan else None) or None
            if saved and saved.get("look") in caplooks.LOOKS and not getattr(args, "caption_look", None):
                caplooks.apply(brand, saved["look"], saved.get("position"), saved.get("scale"))
                cap_emph = [i for i in saved.get("emphasis", []) if isinstance(i, int)]
                cap_rec = dict(saved)
            elif choice != "brand" and brand.CAPTION_MODE != "off" and lines and not args.no_finish:
                foot = "; ".join(sorted({s_.clip.description for s_ in shots if s_.clip.description}))[:600]
                with ui.status(f"v{v} · choosing the captions…"):
                    pick = caplooks.decide(ROOT, brand, [l["text"] for l in lines], wav is not None, foot, choice, ctx.log)
                learned = _taste.best_look(tst, caplooks.available(ROOT, brand)) if choice == "auto" else ""
                if learned and learned != pick["look"]:     # you keep this look for this brand: it wins on auto
                    pick = dict(pick, look=learned, by="your taste", why="the look you keep most for this brand")
                caplooks.apply(brand, pick["look"])
                cap_emph = caplooks.emphasis_indices(words, lines, pick["emphasis"]) if brand.CAPTION_EMPHASIS else []
                cap_rec = {"look": pick["look"], "kind": pick["kind"], "why": pick["why"], "by": pick["by"],
                           "emphasis": cap_emph, "words": [words[i]["text"] for i in cap_emph]}
                ui.step(f"v{v} captions", f"{caplooks.LOOKS[pick['look']]['label']} ({pick['by']}: {pick['why'][:60]})"
                        + (f" · emphasis: {', '.join(cap_rec['words'][:6])}" if cap_emph else ""))
            if cap_rec:
                rec["captions"] = cap_rec
            ar_spans = None
            if brand.CAPTION_LANG != "en" and not args.no_finish and lines:
                hand = arabic.load_text(os.path.join(os.path.dirname(plan_files[v - 1]), f"arabic-v{v}.txt"), len(lines)) \
                    if args.use_plan else None
                try:
                    with ui.status(f"v{v} · Arabic captions…"):
                        ar = hand or arabic.translate(llm, brand, [l["text"] for l in lines], os.path.join(ROOT, ".cache", "arabic"))
                    arabic.save_text(os.path.join(out_dir, f"arabic-v{v}.txt"), ar)
                    ar_spans, rec["arabic"] = arabic.spans(lines, ar), ar
                    ui.step(f"v{v} arabic", f"{brand.CAPTION_LANG} · {len(ar)} line(s)" + (" · your edits" if hand else "")
                            + f" · fix wording in arabic-v{v}.txt")
                except (LLMUnavailable, ValueError) as e:
                    warn(f"v{v} Arabic captions skipped — {e}")
            from . import framing, natsound
            framed = framing.apply(shots, brand, ctx.W, ctx.H, os.path.join(ctx.cache, "framing"), ctx.log)
            if framed:
                ui.step(f"v{v} framing", f"{framed} shot(s) framed on the subject instead of the centre")
                rec["framed"] = framed
            nat = []
            if not args.no_finish:
                hook_end = lines[0]["end"] if lines and brand.VOICE_STYLE == "edit" else 0.0
                with ui.status(f"v{v} · listening to your clips…"):
                    nat = natsound.choose(shots, brand, ctx, hook_end, voiced=bool(wav), log=ctx.log)
                if nat:
                    ui.step(f"v{v} sound", " · ".join(f"{e['why']} at {e['start']:.1f}s ({e['name']})" for e in nat))
                    rec["nat_sound"] = [{k: e[k] for k in ("start", "dur", "why", "name")} | {"words": len(e["speech"])} for e in nat]
            cap_words = natsound.caption_words(words, nat) if any(e.get("speech") for e in nat) else words
            sfx = sound.events(shots, brand, sfx_dir, os.path.join(ROOT, ".cache"), exclude, sfx_tags) if not args.no_finish else []
            title = titles.hook_title(llm, brand, spoken, os.path.join(ROOT, ".cache", "titles")) if not args.no_finish else ""
            gfx = {"title": {"text": title, "start": 0.0, "dur": brand.TITLE_SECONDS} if title else None,
                   "labels": titles.label_events(labels, lines, total) if brand.LABELS else []}
            if title or gfx["labels"]:
                ui.step(f"v{v} text", f"title \"{title or '-'}\" · {len(gfx['labels'])} label(s)")
            rec["title"], rec["labels"] = title, [l["text"] for l in gfx["labels"]]
            punches = _punch_times(shots, grid, gfx, brand)
            if not args.no_finish:
                sfx += sound.kit_events(shots, brand, os.path.join(ROOT, ".cache"), gfx, Di, total, outro=brand.OUTRO != "off")
                n_all = len(sfx)
                sfx = sound.thin(sfx, brand.SFX)
                ctx.log.write(f"sfx {brand.SFX}: kept {len(sfx)} of {n_all} cues")
            from .util import ram_gb
            if 0 < ram_gb() <= 16 and (vfx.enabled(brand) or brand.SMOOTH_SLOWMO):
                gone = llm.unload()                       # small Mac: give the picture work the AI's memory
                if gone:
                    ctx.log.write(f"memory: unloaded {', '.join(gone)} before the edit ({ram_gb():.0f} GB Mac)")
            ui.filmstrip([(sh.clip.path, sh.src_in + min(0.6, max(0.0, (sh.end - sh.start) / 2)),
                           f"{sh.start:.1f}s" + (" slo" if sh.slow < 1 else "")) for sh in shots if sh.clip],
                         title=f"v{v} · the cut")
            with ctx.log.stage("edit"):
                with ui.progress(f"v{v} · rendering shots", len(shots)) as advance:
                    files = edit.render_shots(shots, brand, ctx, lambda m: advance(f"v{v} · {m}"), gfx)
                main = edit.assemble(files, wav, total, brand, ctx, os.path.join(ctx.stage, f"main-v{v}.mov"))
            final = os.path.join(out_dir, f"{brand.name}-{stamp}-v{v}.mp4")
            with ctx.log.stage("finish"):
                if args.no_finish:
                    ffmpeg(["-i", main, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", final], ctx.log, "export")
                    timing = {"intro": 0, "total": total}
                else:
                    with ui.status(f"v{v} · finishing: grade, captions, text, sound mix…"):
                        timing = finish.finish(main, final, v, cap_words, brand, ctx, seed=v, music=music, intro=intro, sfx=sfx, gfx=gfx,
                                               punches=punches, arabic=ar_spans, emphasis=cap_emph, nat=nat)
                    ld = timing.get("loudness")
                    ui.step(f"v{v} finish", f"captions {brand.CAPTION_MODE} · {len(sfx)} sound cue(s) ({brand.SFX}) · intro {brand.INTRO} · outro {brand.OUTRO}"
                            + (f" · {ld['lufs']:g} LUFS / {ld['tp']:g} dBTP" if ld else ""))
            # ── the director watches the cut and fixes what it can, once
            if brand.DIRECTOR and not args.no_finish and not args.no_direct:
                with ctx.log.stage("director"):
                    from . import editor, gemini
                    gem = gemini.enabled(ROOT) and not args.no_vision
                    # with Gemini, it watches the whole cut below instead of a local model judging single frames
                    vm = None if gem else (vision.pick_model(llm, brand.VISION_MODEL) if not args.no_vision else None)
                    with ui.status(f"v{v} · director watching the cut{' with ' + vm if vm else ''}…"):
                        per, notes = director.review(main, final, shots, timing.get("intro", 0), brand, llm, vm, ctx.log)
                    all_fixes = director.fix(shots, per, clips, ranking, brand) if notes else []
                    if gem:
                        with ui.status(f"v{v} · Gemini is watching the finished cut…"):
                            crit = editor.critique(ROOT, final, timing.get("intro", 0), shots, clips, brand, ctx.log)
                        if crit:
                            rec["critic"] = crit
                            if crit.get("score"):
                                notes.append(f"Gemini: {crit['score']:.0f}/10 overall · hook {crit.get('hook') or 0:.0f}/10")
                            notes += [f"Gemini: {n}" for n in crit.get("notes", [])]
                            if crit.get("fixes"):
                                shots, done = editor.apply_fixes(shots, crit["fixes"], clips, brand, ranking)
                                all_fixes += done
                                if len(done) < len(crit["fixes"]):
                                    all_fixes.append(f"Gemini: kept {len(crit['fixes']) - len(done)} suggestion(s) out: they scored worse")
                    fixes = [f for f in all_fixes if ": kept " not in f]
                    ui.note(f"v{v} director's notes", notes + [f"✓ {f}" for f in fixes] + [f"· {f}" for f in all_fixes if f not in fixes])
                    if fixes:
                        ui.step(f"v{v} recut", f"{len(fixes)} fix(es) — re-rendering")
                        framing.apply(shots, brand, ctx.W, ctx.H, os.path.join(ctx.cache, "framing"), ctx.log)
                        nat = natsound.still_valid(nat, shots)
                        cap_words = natsound.caption_words(words, nat) if any(e.get("speech") for e in nat) else words
                        files = edit.render_shots(shots, brand, ctx, gfx=gfx)
                        main = edit.assemble(files, wav, total, brand, ctx, os.path.join(ctx.stage, f"main-v{v}.mov"))
                        sfx = sound.events(shots, brand, sfx_dir, os.path.join(ROOT, ".cache"), exclude, sfx_tags) + \
                            sound.kit_events(shots, brand, os.path.join(ROOT, ".cache"), gfx, Di, total, outro=brand.OUTRO != "off")
                        sfx = sound.thin(sfx, brand.SFX)
                        timing = finish.finish(main, final, v, cap_words, brand, ctx, seed=v, music=music, intro=intro, sfx=sfx, gfx=gfx,
                                               punches=punches, arabic=ar_spans, emphasis=cap_emph, nat=nat)
                        rec["shots"] = [{"start": round(s_.start, 2), "end": round(s_.end, 2), "clip": s_.clip.name,
                                         "desc": s_.clip.description, "src_in": s_.src_in, "slow": s_.slow,
                                         "ramp": bool(s_.ramp),
                                         **({"generated": s_.clip.generated} if getattr(s_.clip, "generated", "") else {})} for s_ in shots]
                    elif not notes:
                        ui.step(f"v{v} review", "director: no notes")
                    rec["director"] = {"notes": notes, "fixes": fixes}
            # ── other aspect ratios: reframe the master picture, then finish natively at that size
            fmts = formats.parse(brand.FORMATS)[1:]
            if fmts and not args.no_finish:
                rec["formats"] = [{"fmt": "9:16", "file": os.path.basename(final), "use": formats.USE["9:16"]}]
                with ctx.log.stage("formats"), ui.progress(f"v{v} · other formats", len(fmts)) as advance:
                    sst = _subject_stats(main, brand, ctx, fmts)
                    for fmt in fmts:
                        fctx = formats.ctx_for(ctx, fmt)
                        fdst = final.replace(".mp4", f"{fctx.tag}.mp4")
                        try:
                            fy = brand.CROP_FOCUS
                            if sst:                         # CROP_FOCUS left at 0.5 = follow the subject
                                from . import subject
                                fy = subject.focus_y(sst, subject.crop_frac(fmt))
                                fy = brand.CROP_FOCUS if fy is None else fy
                                ctx.log.write(f"{fmt} crop focus {fy}")
                            if brand.OUTRO == "off" and not brand.CAPTION_BEHIND:   # reframe inside the finish: one encode
                                finish.finish(main, fdst, v, cap_words, brand, fctx, seed=v, music=music, intro=None, sfx=sfx,
                                              gfx=gfx, punches=punches, arabic=ar_spans, emphasis=cap_emph, reframe=(fmt, fy), nat=nat)
                            else:                       # the end card / subject layer work from the reframed picture
                                fmain = formats.reframe(main, fmt, fctx, fy)
                                finish.finish(fmain, fdst, v, cap_words, brand, fctx, seed=v, music=music, intro=None,
                                              sfx=sfx, gfx=gfx, punches=punches, arabic=ar_spans, emphasis=cap_emph, nat=nat)
                            rec["formats"].append({"fmt": fmt, "file": os.path.basename(fdst), "use": formats.USE[fmt]})
                        except StudioError as e:
                            warn(f"v{v} {fmt} failed: {str(e).splitlines()[0]}")
                        advance(f"v{v} · {fmt} ({formats.USE[fmt]})")
                ui.step(f"v{v} formats", " · ".join(f["fmt"] for f in rec["formats"]))
            cover = f"cover-v{v}.jpg"
            at = timing.get('intro', 0) + 1.0
            if brand.VOICE_STYLE == "edit":                # a personal edit: the best clean frame, no caption over it
                from . import postready
                di = timing.get("intro", 0)
                busy = [(di + l["start"], di + l["end"] + 0.4) for l in lines]
                try:
                    at = postready.best_cover_time(final, busy, timing.get("total") or total)
                except Exception as e:                    # noqa: BLE001 — a cover must never fail a render
                    ctx.log.write(f"cover pick failed ({e}); using 1.0 s")
            ffmpeg(["-ss", f"{at:.2f}", "-i", final, "-frames:v", "1", "-q:v", "2",
                    os.path.join(out_dir, cover)], ctx.log, "cover")
            rec["cover_at"] = round(at, 2)
            if brand.VOICE_STYLE == "edit" and not args.draft and not args.no_finish:
                from . import postready
                try:                                      # for adding a trending sound in the app
                    rec["no_music"] = postready.no_music_copy(
                        final, main if wav else None, timing.get("intro", 0), timing.get("total") or total,
                        final[:-4] + "-no-music.mp4", float(brand.LOUDNESS), ctx.log)
                except StudioError as e:
                    warn(f"v{v} no-music copy skipped ({str(e).splitlines()[0][:80]})")
            rec.update(file=os.path.basename(final), cover=cover, duration=probe(final)["duration"], timing=timing)
            if not args.no_finish:
                from . import packs
                with ui.status(f"v{v} · writing ready-to-post packs…"):
                    pk = packs.build(out_dir, rec, brand, llm, os.path.join(ROOT, ".cache"), ctx.draft, ctx.log)
                if pk:
                    rec["pack"] = pk
                    ui.step(f"v{v} posts", " · ".join(e["label"] for e in pk["platforms"].values())
                            + (f" · copied to {pk['exported']}" if pk.get("exported") else ""))
            # keep an editable plan next to every render, so a near-miss can be fixed by hand
            planfile.save(os.path.join(out_dir, f"plan-v{v}.json"), v, script,
                          _keep(wav, out_dir, v), words, lines, total, shots, music,
                          os.path.abspath(os.path.expanduser(args.clips)), captions=cap_rec, scenes=planfile.scenes_of(brand))
        except StudioError as e:
            warn(f"v{v} failed: {str(e).splitlines()[0]}  (details: {ctx.log.f.name})")
            ctx.log.write(f"v{v} FAILED: {e}")
            rec["error"] = str(e).splitlines()[0]
        if rec.get("file") and locals().get("shots"):        # what kind of edit this was, for learning your taste
            try:
                from . import editor as _editor
                rec["taste"] = {"features": _editor.features(shots, locals().get("ranking") or {},
                                                             (rec.get("edit") or {}).get("chosen", "studio")),
                                "look": (rec.get("captions") or {}).get("look", ""),
                                "music": (rec.get("music") or {}).get("source", "")}
            except Exception:                                 # noqa: BLE001
                pass
        if recut and v == args.count + 1:
            rec["recut"] = True
        rec["ready"] = postready.ready(rec, args.draft)
        results.append(rec)

    if args.plan:
        shutil.rmtree(ctx.stage, ignore_errors=True)
        ui.note("next", [f"plans saved in {os.path.relpath(out_dir, ROOT)}",
                         'edit any plan-v*.json (swap "clip", toggle "ramp", "src_in": "auto"), then:',
                         f'./studio render {brand.name} "{args.clips}" --use-plan "{out_dir}"'])
        return 0
    ok = [r for r in results if r.get("file")]
    caption = scripts.post_caption(llm, brand, subject, ok[0]["script"]) if ok and llm.up() else ""
    if caption:
        open(os.path.join(out_dir, "caption.txt"), "w", encoding="utf-8").write(caption + "\n")
    manifest = {
        "brand": brand.name, "subject": subject, "run": stamp, "draft": args.draft, "clips_dir": args.clips,
        "captions": brand.CAPTION_MODE, "grade": brand.GRADE, "voice": args.voice or f"{brand.VOICE_ENGINE}:{brand.KOKORO_VOICE}",
        "llm_model": llm.model, "vision_model": brand.VISION_MODEL if any(c.description for c in clips) else None,
        "settings": {k: brand.values[k] for k in sorted(brand.values)},
        "stage_seconds": ctx.log.stages, "elapsed_seconds": int(time.time() - t0),
        "caption": caption, "variations": results,
    }
    json.dump(manifest, open(os.path.join(out_dir, "manifest.json"), "w"), indent=2)
    logo = brand.path("LOGO")
    if logo and os.path.exists(logo):                     # the review page shows the brand's logo
        try:
            from PIL import Image
            im = Image.open(logo); im.thumbnail((600, 200)); im.save(os.path.join(out_dir, "logo.png"))
        except Exception:
            pass
    page = review.run_page(out_dir, manifest)
    review.brand_index(os.path.dirname(out_dir), brand.name)
    shutil.rmtree(ctx.stage, ignore_errors=True)

    carded = 0
    for r in ok:                                          # each finished video: its cover beside what it is
        cap = (r.get("captions") or {}).get("look", "")
        hs = r.get("hook_score")
        d = r.get("director") or {}
        facts = [("length", f"{r['duration']:.1f}s" + (" · draft 540p" if args.draft else "")),
                 *([("hook", f"{ui.meter(hs / 10)} {hs:.1f}")] if isinstance(hs, (int, float)) else []),
                 *([("angle", ui.e(r["angle"]))] if r.get("angle") and r.get("angle") != "from plan" else []),
                 *([("captions", ui.e(caplooks.LOOKS.get(cap, {}).get("label", cap)))] if cap else []),
                 *([("formats", " · ".join(f["fmt"] for f in r["formats"]))] if len(r.get("formats") or []) > 1 else []),
                 ("director", f"{len(d.get('fixes', []))} fix(es)" if d else "–")]
        carded += ui.result_card(os.path.join(out_dir, r.get("cover") or ""), f"{r['variation']} · {(r.get('script') or '').splitlines()[0][:48] if r.get('script') else brand.name}",
                       facts, link=os.path.join(out_dir, r["file"]), accent=f"#{brand.ACCENT.lstrip('#')}" if len(brand.ACCENT.lstrip('#')) == 6 else ui.GOLD)
    rows = []
    for r in results:
        if r.get("file"):
            d = r.get("director") or {}
            rows.append([r["variation"], f"[{ui.OK}]✓[/]" if ui.FANCY else "ok", f"{r['duration']:.1f}s",
                         ui.e(r.get("title") or "–"), f"{len(d.get('fixes', []))} fix" if d else "–", ui.e(r["file"])])
        else:
            rows.append([r["variation"], f"[{ui.BAD}]✗[/]" if ui.FANCY else "FAILED", "–", "–", "–", ui.e(r.get("error", ""))])
    done = f"{len(ok)} of {len(results)} ready in {manifest['elapsed_seconds']}s"
    if carded and carded == len(results):                 # every video already has its card: the table would repeat it
        ui.say(f"[bold {ui.OK}]✓ {done}[/]", f"✓ {done}")
    else:
        ui.table([("", "left", "bold"), ("", "left", None), ("length", "right", None), ("title card", "left", None),
                  ("director", "left", ui.DIM), ("file", "left", ui.DIM)], rows, title=done)
    ui.step("review", page)
    from . import gemini
    if isinstance(llm, gemini.Brain):
        u = gemini.usage()
        ui.step("ai", f"Gemini {llm.gmodel} · {u['calls']} call(s) · {u['tokens']:,} tokens"
                + (f" · {u['fallbacks']} fell back to local" if u["fallbacks"] else ""))
        ctx.log.write(f"gemini usage: {json.dumps(u)}")
    if ok:
        ui.step("tweak", f"edit {os.path.relpath(os.path.join(out_dir, 'plan-v1.json'), ROOT)} → --use-plan")
    if caption:
        ui.note("post caption", caption.splitlines())
    if os.environ.get("STUDIO_RESULT_FILE"):             # for `studio watch`: where this run landed
        json.dump({"out_dir": out_dir, "review": page, "ok": len(ok), "total": len(results)},
                  open(os.environ["STUDIO_RESULT_FILE"], "w"))
    if not ok:
        notify(f"studio: {brand.name}", "all renders failed")
        return 1
    notify(f"studio: {brand.name}", f"{len(ok)} video(s) ready")
    if not args.no_open:
        open_path(page)
    return 0


def _punch_times(shots, grid, gfx, brand):
    """Zoom punches on cuts that change line and land on a beat (or every line change if there's no beat grid),
    skipping the title card, at most PUNCH_MAX, spread out."""
    if not brand.BEAT_PUNCH:
        return []
    title_end = (gfx or {}).get("title", {}) and gfx["title"]["start"] + gfx["title"]["dur"] or 0.0
    out = []
    for a, b in zip(shots, shots[1:]):
        t = b.start
        if b.line == a.line or t < title_end:
            continue
        if grid and min(abs(g - t) for g in grid) > 0.02:
            continue
        if out and t - out[-1] < 3.0:
            continue
        out.append(round(t, 3))
    return out[: int(brand.PUNCH_MAX)]


def _auto_music(brand, Di, total, lines, v):
    Do = brand.OUTRO_SECONDS if brand.OUTRO != "off" else 0.0
    lift = Di + lines[-1]["start"] if lines else None
    with ui.status("composing a music bed for this cut…"):
        path, bts = musicbed.make(Di + total + Do, os.path.join(ROOT, ".cache"), brand.MUSIC_MOOD, seed=v, intro=Di, lift_at=lift)
    ui.step("music", f"auto bed · {brand.MUSIC_MOOD} · {60 / (bts[1] - bts[0]):.0f} BPM  (add your own track to brands/assets/music/ to replace it)")
    return path, bts


LOOP_PAD = 1.6          # how far past the last caption a personal edit may run to end on a bar


def loop_end(total, grid, pad=LOOP_PAD):
    """Where a looping edit should end: the first bar line (every 4th beat of the grid) in [total-0.3, total+pad],
    else the first beat there, else `total` unchanged. Ending on the bar, with no fade, makes the loop seamless."""
    if len(grid) < 2:
        return total
    lo, hi = total - 0.3, total + pad
    bars = [b for i, b in enumerate(grid) if i % 4 == 0 and lo <= b <= hi and b > 4.0]
    any_ = [b for b in grid if lo <= b <= hi and b > 4.0]
    pick = (bars or any_ or [None])[0]
    return round(pick, 3) if pick is not None else total


def _main_target(brand):
    if not brand.TARGET_SECONDS:
        return 0.0
    return max(8.0, brand.TARGET_SECONDS - (brand.INTRO_SECONDS if brand.INTRO != "off" else 0)
               - (brand.OUTRO_SECONDS if brand.OUTRO != "off" else 0))


def _keep(wav, out_dir, v):
    """Voice files live in the run's voice/ folder already; plans point there."""
    return wav


# ───────────────────────────────────────────────────────── other commands
def cmd_scripts(args):
    brand = _brand(args.brand)
    subject = args.subject or brand.SUBJECT
    llm = brain()
    ui.banner(f"scripts · {brand.name}", f"{args.count} hook(s) · {subject}")
    clips = None
    if args.clips:
        tmp = os.path.join(ROOT, ".cache", "tmp"); os.makedirs(tmp, exist_ok=True)
        clips = prepare_clips(os.path.abspath(os.path.expanduser(args.clips)), brand, Log(os.path.join(tmp, "scripts.log")),
                              tmp, True, llm)
    try:
        d = os.path.join(ROOT, "output", brand.name, "scripts-" + time.strftime("%Y%m%d-%H%M%S"))
        if _candidates(args, brand) > args.count:
            lst, _ = _tournament(llm, brand, subject, args.count, _candidates(args, brand), clips, d)
        else:
            with ui.status("writing hooks" + (" for your footage…" if clips else "…")):
                lst = scripts.write_scripts(llm, brand, subject, args.count, clips)
    except StudioError as e:
        die(str(e))
    if clips:
        for i, sc in enumerate(lst, 1):
            gaps = coverage.check([l for l in sc.splitlines() if l.strip()], clips)
            if gaps:
                ui.warn(f"v{i}: " + "; ".join(f"line {k + 1} mentions {c} (not filmed)" for k, c, _ in gaps))
    os.makedirs(d, exist_ok=True)
    for i, s in enumerate(lst, 1):
        open(os.path.join(d, f"v{i}.txt"), "w", encoding="utf-8").write(s + "\n")
        ui.note(f"v{i}", s.splitlines())
        hits = scripts.cliche_hits(s, brand)
        if hits:
            ui.warn(f"v{i} still uses: {', '.join(hits)} — rewrite those words before rendering")
    clips_arg = args.clips or "~/Desktop/your-clips-folder"
    ui.note("next", ["edit them if you like, then:", f'./studio render {brand.name} {clips_arg} -n {args.count} -t "{d}"'])
    return 0


def cmd_serve(args):
    from . import server
    if args.uninstall or args.install:
        from . import service
        if args.uninstall:
            p = service.uninstall()
            info("always-on dashboard removed" if p else "it wasn't installed")
            return 0
        if not (args.tunnel or args.lan):
            die("--install is for a dashboard other devices use: add --tunnel <name> (or --lan)")
        from .tunnel import configured
        if args.tunnel is True and not configured(ROOT)["name"]:
            ui.warn("a quick tunnel gets a NEW address every time it restarts: for one that never changes, run "
                    "./studio tunnel setup studio.yourdomain.co.uk first")
        from . import auth
        if not auth.Auth(ROOT).has_users():
            die("add an account first (the dashboard will be reachable from other devices): ./studio users add <name> --admin")
        fwd = ["--port", str(args.port)] + (["--lan"] if args.lan else []) + (["--login"] if args.login else [])
        fwd += (["--tunnel"] if args.tunnel is True else ["--tunnel", args.tunnel] if args.tunnel else [])
        for lib in args.library:
            fwd += ["--library", lib]
        p = service.install(ROOT, fwd)
        ui.banner("dashboard", "always on")
        ui.step("login item", p)
        ui.step("runs", "now, at every login, and again after any crash · the tunnel reconnects by itself")
        ui.step("awake", "the Mac won't sleep while it's plugged in (the screen still can)")
        ui.step("log", service.log_path())
        ui.info("stop it with: ./studio serve --uninstall")
        return 0
    return server.serve(ROOT, port=args.port, inbox=args.inbox, open_browser=not args.no_open, libraries=args.library,
                        lan=args.lan, login=args.login, tunnel=args.tunnel)


def cmd_storage(args):
    """Where uploaded footage goes: ./studio storage [status|setup|set <folder>|off]."""
    from . import storage
    try:
        if args.action == "off":
            storage.set_uploads(ROOT, "")
            info("uploads now stay on this Mac (.studio/uploads)")
            return 0
        if args.action == "set":
            if not args.path:
                die("usage: ./studio storage set <folder>")
            p = storage.set_uploads(ROOT, args.path)
            info(f"uploads now go to {p} ({storage.provider_of(p)})")
            return 0
        if args.action == "setup":
            found = storage.detect()
            ui.banner("storage", "where should uploaded footage go?")
            if not found:
                ui.say("No cloud folders found. Install Google Drive, Dropbox or OneDrive for Mac (or turn on iCloud Drive),\n"
                       "sign in, then run this again. Or: ./studio storage set <any folder>")
                return 1
            for i, f in enumerate(found, 1):
                ui.step(str(i), f"{f['provider']}{(' · ' + f['account']) if f['account'] else ''}  →  {f['path']}")
            ui.step("0", "this Mac only (.studio/uploads)")
            pick = input("number: ").strip()
            if pick == "0":
                storage.set_uploads(ROOT, "")
                info("uploads stay on this Mac")
                return 0
            if not pick.isdigit() or not 1 <= int(pick) <= len(found):
                die("pick one of the numbers above")
            f = found[int(pick) - 1]
            storage.set_uploads(ROOT, f["path"])
            info(f"uploads now go to {f['provider']}: {f['path']}")
            ui.info("tip: in the cloud app, set this folder to 'available offline' so renders never wait for downloads")
            return 0
        st = storage.status(ROOT)
        ui.banner("storage", f"uploads → {st['provider']}")
        ui.step("folder", st["uploads"] + ("" if st["reachable"] else "   ⚠ not available: is the cloud app running?"))
        ui.step("free here", f"{st['free_gb']} GB")
        for f in st["detected"]:
            ui.step("found", f"{f['provider']}{(' · ' + f['account']) if f['account'] else ''}  →  ./studio storage setup")
        return 0
    except ValueError as e:
        die(str(e))


def cmd_tunnel(args):
    """Your own address for the dashboard: ./studio tunnel setup studio.yourdomain.co.uk · ./studio tunnel status."""
    from . import service, tunnel
    if args.action == "setup":
        if not args.hostname:
            die("usage: ./studio tunnel setup studio.yourdomain.co.uk")
        ui.banner("tunnel", f"setting up {args.hostname}")
        try:
            r = tunnel.setup(ROOT, args.hostname, args.name, say=lambda m: ui.step("·", m))
        except (RuntimeError, subprocess.SubprocessError) as e:
            die(str(e))
        ui.step("address", r["url"])
        ui.note("next", ["./studio users add <name> --admin      (if you haven't made an account yet)",
                         "./studio serve --tunnel --install      always on at " + r["url"],
                         "open " + r["url"] + " on your phone and sign in"])
        return 0
    tc = tunnel.configured(ROOT)
    ui.banner("tunnel", f"https://{tc['hostname']}" if tc["hostname"] else "not set up")
    ui.step("tunnel", tc["name"] or "—   (./studio tunnel setup studio.yourdomain.co.uk)")
    ui.step("always on", "yes" if service.running() else "no   (./studio serve --tunnel --install)")
    last = tunnel.last_status(service.log_path())
    if last:
        ui.step("last seen", last)
    return 0


def _base_url():
    from .tunnel import configured
    h = configured(ROOT)["hostname"]
    return f"https://{h}" if h else ""


def cmd_signup(args):
    """Public sign-up: ./studio signup [status|setup|on|off|test <email>]."""
    import getpass
    from . import signup
    from .storage import _write_setting
    cfg = signup.settings(ROOT)
    if args.action == "setup":
        ui.banner("signup", "bot check + email codes")
        ui.say("1) Turnstile (free bot check): dash.cloudflare.com → Turnstile → Add widget → hostname "
               + (_base_url().removeprefix("https://") or "your studio address") + " → Managed. Copy both keys.")
        site = input(f"  site key [{cfg['turnstile_site'] or 'none'}]: ").strip() or cfg["turnstile_site"]
        sec = getpass.getpass("  secret key (hidden, Enter keeps the current one): ").strip() or cfg["turnstile_secret"]
        ui.say("2) The email account codes come from. Gmail: turn on 2-step verification, then make an app password "
               "at myaccount.google.com/apppasswords (host smtp.gmail.com, port 587).")
        host = input(f"  SMTP host [{cfg['smtp_host'] or 'smtp.gmail.com'}]: ").strip() or cfg["smtp_host"] or "smtp.gmail.com"
        port = input(f"  port [{cfg['smtp_port']}]: ").strip() or str(cfg["smtp_port"])
        user = input(f"  login (email) [{cfg['smtp_user'] or ''}]: ").strip() or cfg["smtp_user"]
        pw = getpass.getpass("  password / app password (hidden, Enter keeps the current one): ").strip() or cfg["smtp_password"]
        frm = input(f"  send as [{cfg['smtp_from'] or user}]: ").strip() or cfg["smtp_from"] or user
        for k, v in (("turnstile_site", site), ("turnstile_secret", sec), ("smtp_host", host), ("smtp_port", int(port)),
                     ("smtp_user", user), ("smtp_password", pw), ("smtp_from", frm)):
            _write_setting(ROOT, "signup", k, v)
        os.chmod(os.path.join(ROOT, "studio.toml"), 0o600)
        info("saved in studio.toml (never committed). Next: ./studio signup test you@example.com, then ./studio signup on")
        return 0
    if args.action == "test":
        if not args.email:
            die("usage: ./studio signup test you@example.com")
        try:
            signup.send_mail(cfg, args.email, "studio: test email", "If you can read this, sign-up codes will arrive.\n")
        except Exception as e:                                   # noqa: BLE001
            die(f"couldn't send: {e}" if isinstance(e, signup.MailError) else f"couldn't send: {type(e).__name__}: {e}")
        info(f"sent to {args.email}: check the inbox (and spam)")
        return 0
    if args.action in ("on", "off"):
        if args.action == "on":
            miss = signup.ready(cfg)
            if miss:
                die("set up " + " and ".join(miss) + " first: ./studio signup setup")
            if not _base_url():
                die("sign-up needs your own address: ./studio tunnel setup studio.yourdomain.co.uk")
        _write_setting(ROOT, "signup", "open", args.action == "on")
        from . import signup as sg
        sg.log(ROOT, f"sign-up turned {args.action} (from this Mac)")
        info(f"sign-up is {'open at ' + _base_url() + '/signup' if args.action == 'on' else 'closed (existing accounts still work)'}"
             " · the dashboard picks this up straight away")
        return 0
    from . import auth, billing
    miss = signup.ready(cfg)
    ui.banner("signup", ("open" if cfg["open"] and not miss else "closed"))
    ui.step("link", (_base_url() + "/signup") if _base_url() else "—   (./studio tunnel setup first)")
    ui.step("bot check", "Turnstile ✓" if cfg["turnstile_site"] and cfg["turnstile_secret"] else "—   (./studio signup setup)")
    ui.step("email", f"{cfg['smtp_user']} via {cfg['smtp_host']}" if "an email account to send codes from" not in miss
            else "—   (./studio signup setup)")
    cs = [u for u in auth.Auth(ROOT).public() if u["role"] == "customer"]
    ui.step("customers", f"{len(cs)} · {sum(1 for u in cs if u['plan'] in billing.OK_STATES)} subscribed · "
                         f"{sum(1 for u in cs if u['free'])} free")
    ui.step("log", ".studio/accounts.log")
    return 0


def cmd_google(args):
    """Customers' own Google Drive: ./studio google [status|setup|off]."""
    import getpass
    from . import gdrive
    from .storage import _write_setting
    base = _base_url()
    cfg = gdrive.settings(ROOT)
    if args.action == "setup":
        if not base:
            die("Google needs your own address: ./studio tunnel setup studio.yourdomain.co.uk")
        host = base.removeprefix("https://")
        ui.banner("google", "Drive for customers")
        from .llm import section
        site = section(ROOT, "site")
        ui.say("Your privacy page (Google links to it): " + base + "/privacy")
        co = input(f"  company name on it [{site.get('company') or 'none'}]: ").strip() or site.get("company") or ""
        ct = input(f"  contact email on it [{site.get('contact') or 'none'}]: ").strip() or site.get("contact") or ""
        _write_setting(ROOT, "site", "company", co)
        _write_setting(ROOT, "site", "contact", ct)
        steps = [
            "console.cloud.google.com → new project 'studio'",
            "APIs & Services → Library → enable 'Google Drive API' and 'Google Picker API'",
            "OAuth consent screen (Google Auth Platform): External · app name studio · your support email",
            f"   Branding: home page {base} · privacy policy {base}/privacy · authorised domain {host.split('.', 1)[1]}",
            "   Data access → add scope …/auth/drive.file (it's non-sensitive: no Google review needed)",
            "   Audience → Publish app (In production)",
            "Credentials → Create → OAuth client ID → Web application",
            f"   Authorised JavaScript origins: {base}",
            f"   Authorised redirect URIs: {base}/api/google/callback",
            "Credentials → Create → API key → restrict it: Google Picker API only, websites " + base + "/*",
            "Project number: the dashboard home page (IAM & Admin → Settings)"]
        for st in steps:
            ui.say("  " + st)
        cid = gdrive._clean_id(input(f"  OAuth client ID [{cfg['client_id'][:24] + '…' if cfg['client_id'] else 'none'}]: ")) or cfg["client_id"]
        sec = getpass.getpass("  OAuth client secret (hidden, Enter keeps the current one): ").strip() or cfg["client_secret"]
        key = input(f"  API key (for the Picker) [{'set' if cfg['api_key'] else 'none'}]: ").strip() or cfg["api_key"]
        app = input(f"  project number [{cfg['app_id'] or 'none'}]: ").strip() or cfg["app_id"]
        if not cid.endswith(".apps.googleusercontent.com"):
            die("that doesn't look like an OAuth client ID (it ends .apps.googleusercontent.com)")
        app = re.sub(r"\D", "", app or "")
        for k, v in (("client_id", cid), ("client_secret", sec), ("api_key", key.strip()), ("app_id", app)):
            _write_setting(ROOT, "google", k, v)
        os.chmod(os.path.join(ROOT, "studio.toml"), 0o600)
        info("saved in studio.toml. Restart the dashboard (./studio serve --tunnel --install); customers now connect "
             "their Drive under New video")
        return 0
    if args.action == "off":
        for k in ("client_id", "client_secret", "api_key", "app_id"):
            _write_setting(ROOT, "google", k, "")
        info("Google Drive off: customers can't choose new footage until it's set up again")
        return 0
    import glob
    n = len(glob.glob(os.path.join(ROOT, ".studio", "google", "*.json")))
    ui.banner("google", "ready" if gdrive.ready(cfg) else "not set up")
    ui.step("client", (cfg["client_id"][:28] + "…") if cfg["client_id"] else "—   (./studio google setup)")
    ui.step("picker", "API key ✓" if cfg["api_key"] else "—")
    ui.step("callback", f"{base}/api/google/callback" if base else "—")
    ui.step("customers", f"{n} connected their Drive")
    return 0


def cmd_scene(args):
    from . import generate, productcut, scenes
    src = os.path.abspath(os.path.expanduser(args.photo))
    if not os.path.isfile(src):
        die(f"no such photo: {args.photo}")
    brand = _brand(args.brand) if args.brand else None
    product = args.product if args.product is not None else (brand.SCENE_PRODUCT if brand else "")
    point = None
    if args.pick:
        try:
            point = tuple(float(v) for v in args.pick.split(","))
            assert len(point) == 2 and all(0 <= v <= 1 for v in point)
        except (ValueError, AssertionError):
            die("--pick x,y: where the product is, as fractions of the photo (0.5,0.6 = middle, a bit low)")
    out = os.path.abspath(os.path.expanduser(args.out)) if args.out else os.path.splitext(src)[0] + "-scene.mp4"
    tmp = os.path.join(ROOT, ".cache", "logs"); os.makedirs(tmp, exist_ok=True)
    log = Log(os.path.join(tmp, "scene.log"))
    gen = "backdrop" if args.backdrop else ""
    if not args.plate and not gen:
        name, why = generate.pick(ROOT)
        ui.step("background", name + (f"  ({why})" if why and name == "backdrop" else ""))
    if product:
        ui.step("product", f"{product!r} · " + ("SAM 3" if productcut.sam_ready(ROOT) else "SAM 3 not installed: the most eye-catching thing (./studio sam setup)"))
    t0 = time.time()
    try:
        with ui.status("making the scene… (a generated background takes a few minutes on an 8 GB Mac)"):
            r = scenes.make(ROOT, src, os.path.join(ROOT, ".cache"), log, brand, args.prompt,
                            os.path.abspath(os.path.expanduser(args.plate)) if args.plate else "", args.seconds,
                            fps=brand.FPS if brand else 30, place=args.place, llm=brain(), say=ui.warn, generator=gen,
                            product=product, point=point)
    except StudioError as e:
        die(str(e))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    shutil.copyfile(r["path"], out)
    json.dump({"photo": os.path.basename(src), "prompt": r["prompt"], "product": product, "generator": r["generator"],
               "cut": r.get("cut", ""), "brand": brand.name if brand else "", "created": time.strftime("%Y-%m-%d %H:%M")},
              open(os.path.splitext(out)[0] + ".json", "w"))
    if r["prompt"]:
        ui.step("prompt", r["prompt"][:140])
    ui.step("scene", f"{os.path.relpath(out)}  ·  background: {r['generator']}  ·  cut: {r.get('cut') or '?'}  ·  {time.time() - t0:.0f}s")


def cmd_taste(args):
    from . import taste
    names = [args.brand] if args.brand else [os.path.splitext(f)[0] for f in sorted(os.listdir(os.path.join(ROOT, "brands")))
                                              if f.endswith(".env") and not f.startswith(".")]
    if args.reset:
        if not args.brand:
            die("which brand? ./studio taste <brand> --reset")
        taste.reset(ROOT, args.brand)
        ui.step("taste", f"{args.brand}: forgotten")
        return
    for b in names:
        x = taste.explain(ROOT, b)
        if x.get("note"):
            ui.step(b, x["note"])
            continue
        likes = ", ".join(l["text"] for l in x["likes"]) or "no strong pattern yet"
        ui.step(b, f"{x['votes']} votes{' · ' + str(x['posted']) + ' with results' if x.get('posted') else ''} · you keep: {likes}"
                + (f" · captions: {x['look']}" if x.get("look") else ""))


def cmd_deploy(args):
    """stage → canary → prod, health-gated, with automatic rollback. See vstudio/deploy.py."""
    from . import deploy, push, service
    from .auth import Auth
    admins = [n for n, u in Auth(ROOT).users().items() if u.get("admin")] + ["this mac"]
    def notify(t, b):
        push.notify(ROOT, admins, t, b, url="/#/system")
    from .llm import section
    cmd = os.environ.get("STUDIO_RESTART_CMD") or section(ROOT, "deploy").get("restart", "")
    def restart():
        if cmd:                                             # e.g. systemctl --user restart studio (Linux)
            r = subprocess.run(cmd, shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,   # nosec B602 — your own setting
                               stderr=subprocess.DEVNULL, timeout=120)
            if r.returncode != 0:
                raise deploy.DeployError("prod", f"restart command exited {r.returncode}")
            return
        if not os.path.exists(service.plist_path()):
            raise deploy.DeployError("prod", "the dashboard isn't running as a service: ./studio serve --tunnel --install")
        service.kickstart(service.LABEL)
    d = deploy.Deploy(ROOT, port=args.port, notify=notify, restart=restart)
    if args.status:
        st = deploy.status(ROOT)
        lv = st["live"] or {}
        ui.step("live", f"v{lv.get('version', '?')} · {str(lv.get('sha', ''))[:8]}")
        if st.get("canary"):
            c = st["canary"]
            ui.step("canary", f"v{c['version']} · {c['sha'][:8]} · {c.get('percent', 0):g}% + admins who opt in")
        if st.get("previous"):
            ui.step("rollback to", st["previous"][:8])
        for h in st["history"]:
            ui.step(time.strftime("%d %b %H:%M", time.localtime(h["at"])), f"{h['result']:<10} v{h.get('version', '?')} {h.get('sha', '')[:8]}  {h.get('note', '')}")
        return 0
    if args.abort:
        d.stop_staging()
        ui.step("deploy", "canary dropped, staging stopped — everyone is on the live version")
        return 0
    if args.rollback:
        try:
            to = d.rollback()
        except deploy.DeployError as e:
            die(str(e))
        deploy.history(ROOT, {"at": time.time(), "sha": to, "version": deploy._version_at(ROOT), "result": "rollback"})
        return 0
    ui.banner("deploy", "stage → canary → prod")
    rel = {}
    try:
        rel = d.stage(args.ref, tests=not args.no_tests)
        d.canary(rel, percent=args.percent, soak_min=args.soak)
        d.promote(rel)
    except deploy.DeployError as e:
        d.stop_staging()                                    # whatever failed, everyone ends up on the live version
        if e.stage in ("stage", "canary"):
            notify("⚠️ studio deploy stopped", f"{e.stage}: {e}")
        deploy.history(ROOT, {"at": time.time(), "sha": rel.get("sha", ""), "version": rel.get("version", ""),
                              "result": f"failed:{e.stage}", "note": str(e)[:120]})
        ui.error(f"{e.stage}: {e}" + ("".join(f"\n  {x}" for x in e.detail) if e.detail else ""))
        return 1
    deploy.history(ROOT, {"at": time.time(), "sha": rel["sha"], "version": rel["version"], "result": "live"})
    notify("✅ studio deployed", f"v{rel['version']} is live.")
    return 0


def cmd_watchdog(args):
    """Uptime watchdog: checks this Mac's dashboard (/readyz) and the public address (/healthz) every minute."""
    from . import obs, push, service
    from .auth import Auth
    from .tunnel import configured
    if args.install or args.uninstall:
        if args.uninstall:
            p = service.uninstall(service.WATCHDOG)
            ui.step("watchdog", "removed" if p else "wasn't installed")
            return 0
        extra = ["--port", str(args.port), "--interval", str(args.interval)] + (["--public", args.public] if args.public else [])
        p = service.install(ROOT, extra, service.WATCHDOG, plist=service.watchdog_plist)
        ui.step("watchdog", f"installed · checks every {args.interval}s · alerts to admins' phones · log {service.log_path('watchdog')}")
        return 0
    public = args.public if args.public is not None else configured(ROOT)["hostname"]
    admins = lambda: [n for n, u in Auth(ROOT).users().items() if u.get("admin")] + ["this mac"]   # noqa: E731
    def alert(title, body):
        n = push.notify(ROOT, admins(), title, body, url="/#/system")
        ui.warn(f"{title} — {body} (pushed to {n} device(s))")
    def restart():
        if service.running(service.LABEL) or os.path.exists(service.plist_path()):
            service.kickstart(service.LABEL)
    wd = obs.Watchdog(ROOT, port=args.port, public=public or None, interval=args.interval, restart=restart, notify=alert)
    if args.once:
        st = wd.check()
        for k, v in st.items():
            if "last" in v:
                ui.step(k, ("up" if v["up"] and not v["fails"] else f"failing ({v['fails']})") + f" · HTTP {v.get('code') or '—'}")
        time.sleep(2)                                       # let a push leave before we exit
        return 0 if all(v["up"] and not v["fails"] for v in st.values() if "last" in v) else 1
    ui.banner("watchdog", f"127.0.0.1:{args.port}" + (f" + https://{public}" if public else "") + f" · every {args.interval}s")
    wd.run()


def cmd_backup(args):
    from . import backup
    if args.test:
        r = backup.verify(ROOT, os.path.abspath(os.path.expanduser(args.folder)) if args.folder.endswith(".zip") else None)
        if r["ok"]:
            ui.step("restore test", f"passed · {r['file']} · {r.get('files', 0)} files · {' · '.join(r['detail'])}")
            return 0
        ui.error(f"restore test FAILED ({r['file'] or 'no backup'}): {' · '.join(r['detail'])}")
        return 1
    if args.restore:
        try:
            names = backup.restore(ROOT, os.path.abspath(os.path.expanduser(args.restore)), args.force)
        except (ValueError, OSError) as e:
            die(str(e))
        ui.step("restored", f"{len(names)} file(s) — restart the dashboard: ./studio serve --tunnel --install")
        return
    r = backup.run(ROOT, args.folder)
    ui.step("backup", f"{r['path']} · {r['files']} files · {r['bytes'] / 1e6:.1f} MB · keeping the last {backup.KEEP}")
    ui.say(f"  [{ui.DIM}]· it holds your keys and sign-ins: keep that folder private. The dashboard now backs up there daily.[/]",
           "  · it holds your keys and sign-ins: keep that folder private. The dashboard now backs up there daily.")


def cmd_setup(args):
    from . import setupcheck
    st = setupcheck.status(ROOT)
    if not args.name:
        ui.step("disk", f"{st['free_gb']} GB free")
        ui.table([("", "left", None), ("piece", "left", "bold"), ("adds", "left", None), ("size", "right", None), ("status", "left", ui.DIM)],
                 [["✓" if it["done"] else ("·" if it["fits"] else "✗"), it["name"], it["what"],
                   f"{it['gb']:.1f} GB" if it["gb"] else "—", it["status"]] for it in st["items"]])
        todo = [it for it in st["items"] if not it["done"] and it["fits"]]
        if todo:
            ui.note("install one", [f"./studio setup {it['name']}" for it in todo])
        return
    it = next(i for i in st["items"] if i["name"] == args.name)
    if it["done"]:
        ui.step(it["name"], "already installed")
        return
    if not it["fits"]:
        die(f"{it['name']}: {it['status']}" + ("  (./studio clean --all frees space)" if "fit" in it["status"] else ""))
    ui.step(it["name"], f"installing: {it['what']} (~{it['gb']:.1f} GB)")
    cmd = it["cmd"]
    if cmd[0].startswith("./"):
        cmd = [os.path.join(ROOT, cmd[0][2:]), *cmd[1:]]
    os.chdir(ROOT)
    os.execvp(cmd[0], cmd)


def cmd_clean(args):
    from . import cleanup
    cap = args.cache_gb if args.cache_gb is not None else cleanup.CACHE_GB
    p = cleanup.plan(ROOT, cache_gb=cap)
    kinds = cleanup.AUTO + (cleanup.SUGGESTED if args.all else ())
    ui.step("disk", f"{p['free_gb']} GB free" + (" — low" if p["low"] else ""))
    if not p["items"]:
        ui.step("clean", "nothing to clean up")
        return
    rows = []
    for it in p["items"]:
        on = it["kind"] in kinds
        rows.append([("✓ " if on else "· ") + cleanup.LABELS[it["kind"]], f"{it['bytes'] / 1e9:.2f} GB",
                     "to Trash" if it["action"] == "trash" else "delete", f"{it.get('brand', '')} {it.get('run', '')}".strip(), it["why"][:70]])
    ui.table([("", "left", "bold"), ("size", "right", None), ("", "left", None), ("what", "left", None), ("why", "left", ui.DIM)], rows)
    if not args.all and any(not it["auto"] for it in p["items"]):
        ui.say(f"  [{ui.DIM}]· = suggested only: ./studio clean --all includes them[/]", "  · = suggested only: ./studio clean --all includes them")
    if args.dry_run:
        return
    r = cleanup.apply(ROOT, kinds, cache_gb=cap)
    ui.step("cleaned", f"deleted {r['freed'] / 1e9:.2f} GB · {r['trashed']} item(s) to the Trash"
            + (" (restore from System → Trash for 30 days)" if r["trashed"] else ""))
    ui.step("disk", f"{cleanup.free_gb(ROOT):.1f} GB free")


def cmd_sam(args):
    from . import productcut
    if args.action == "setup":
        os.execv("/bin/bash", ["/bin/bash", os.path.join(ROOT, "setup-ml.sh"), "sam"])
    if args.action == "test":
        if not args.photo:
            die("usage: ./studio sam test <photo> <what to find>")
        try:
            rgb, a, info = productcut.matte(ROOT, os.path.abspath(os.path.expanduser(args.photo)), args.product or "",
                                            None, os.path.join(ROOT, ".cache"), Log(os.path.join(ROOT, ".cache", "sam-test.log")))
        except StudioError as e:
            die(str(e))
        out = os.path.splitext(os.path.abspath(os.path.expanduser(args.photo)))[0] + "-cut.jpg"
        productcut.preview(rgb, a, out)
        ui.step("cut", f"{os.path.relpath(out)} · by {info['by']}" + (f" · {info['note']}" if info.get("note") else ""))
        return
    st = productcut.status(ROOT)
    ui.step("SAM 3", "installed: name the product and it's found even in busy photos" if st["sam3"]
            else "not installed: ./studio sam setup (~1 GB)")
    ui.step("ISNet", "installed (edges, and the fallback)" if st["isnet"] else "not installed: ./install.sh --vfx")


def cmd_generate(args):
    from . import generate
    if args.action == "setup":
        os.execv("/bin/bash", ["/bin/bash", os.path.join(ROOT, "setup-ml.sh"), "gen5b" if args.model == "5b" else "gen"])
    st = generate.status(ROOT)
    if args.action == "test":
        if st["generator"] == "backdrop":
            die("no video model installed: ./studio generate setup")
        tmp = os.path.join(ROOT, ".cache", "logs"); os.makedirs(tmp, exist_ok=True)
        log = Log(os.path.join(tmp, "generate.log"))
        prompt = generate.write_prompt(args.prompt, None, None)
        t0 = time.time()
        with ui.status(f"generating with {st['generator']} ({st['free_gb']} GB free)…"):
            path, gen = generate.generate(ROOT, prompt, os.path.join(ROOT, ".cache"), log, st["generator"],
                                          llm_unload=Ollama(ROOT).unload, say=ui.warn)
        if not path:
            die(f"generation didn't finish: see {log.f.name}")
        out = os.path.join(ROOT, "output", "generate-test.mp4"); os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(path, out)
        ui.step("plate", f"{os.path.relpath(out)} · {gen} · {time.time() - t0:.0f}s")
        return
    ui.step("generator", st["generator"] + (f"  ({st['why']})" if st["why"] else ""))
    ui.step("memory", f"{st['ram_gb']} GB · {st['free_gb']} GB free now")
    ui.step("installed", ", ".join(st["installed"]) or "none: ./studio generate setup (~14 GB download)")


def cmd_ai(args):
    """Gemini as studio's AI: ./studio ai [status|setup|off|customers on|off]."""
    import getpass
    from . import gemini
    from .storage import _write_setting
    cfg = gemini.settings(ROOT)
    if args.action == "setup":
        ui.banner("ai", "Gemini")
        ui.say("Get a free key: aistudio.google.com → Get API key → Create API key (starts AIza…, no card needed).")
        key = getpass.getpass("  API key (hidden, Enter keeps the current one): ").strip() or cfg["key"]
        if not key:
            die("no key given")
        try:
            names = gemini.models(key)
        except gemini.GeminiError as e:
            die(f"that key didn't work: {e}")
        order = gemini.ranked(names)
        if not order:
            die("that key can't use any Gemini Flash model")
        model, notes = None, []
        for m in order[:5]:                                   # newest first; a busy one isn't a dead end
            try:
                gemini.generate(key, m, "", [{"text": "Reply with the single word: ready"}], 0)
                model = m
                break
            except gemini.GeminiError as e:
                notes.append(f"{m}: {e}")
                ui.step("·", f"{m} didn't answer ({str(e)[:70]}) — trying the next one")
        if not model:
            die("no Gemini Flash model answered right now (Google may be busy): try again in a few minutes\n" + "\n".join(notes))
        backup = [m for m in order[:4] if m != model]
        _write_setting(ROOT, "gemini", "api_key", key)
        _write_setting(ROOT, "gemini", "model", model)
        _write_setting(ROOT, "gemini", "backup", ",".join(backup))
        os.chmod(os.path.join(ROOT, "studio.toml"), 0o600)
        ui.step("model", model + "  (newest that answered; setup again picks up newer ones)")
        if backup:
            ui.step("backups", ", ".join(backup) + "  (used when it's busy)")
        ui.step("renders", "yours: Gemini · customers': local (./studio ai customers on to change)")
        info("on. Restart the dashboard (./studio serve --tunnel --install) so its renders use it")
        return 0
    if args.action == "off":
        _write_setting(ROOT, "gemini", "api_key", "")
        info("Gemini off: the local model does everything again")
        return 0
    if args.action == "customers":
        on = (args.value or "").lower() == "on"
        if on:
            ui.warn("On Gemini's free tier Google may use what's sent to improve its products: customers' footage "
                    "included. Move the key's project to the paid tier first, and say so in your privacy page.")
            if input("  turn it on for customers anyway? [y/N] ").strip().lower() != "y":
                return 0
        _write_setting(ROOT, "gemini", "customers", on)
        info(f"customers' renders: {'Gemini' if on else 'local model'}")
        return 0
    ui.banner("ai", ("Gemini · " + (cfg["model"] or "?")) if cfg["key"] else "local model only")
    ui.step("key", "set ✓" if cfg["key"] else "—   (./studio ai setup)")
    ui.step("customers", "Gemini" if cfg["customers"] else "local model (private)")
    import glob
    ui.step("watched", f"{len(glob.glob(os.path.join(ROOT, '.cache', 'gemini', '*.json')))} clip(s) so far (cached)")
    return 0


def cmd_billing(args):
    """The paywall: ./studio billing [status|setup|off]."""
    import getpass
    from . import auth, billing
    from .storage import _write_setting
    if args.action == "setup":
        base = _base_url()
        if not base:
            die("Stripe needs your own address to send payments to: ./studio tunnel setup studio.yourdomain.co.uk")
        ui.banner("billing", "Stripe")
        ui.say("Your secret key: dashboard.stripe.com → Developers → API keys. Start with the TEST key (sk_test_…).")
        key = getpass.getpass("  secret key (hidden): ").strip()
        try:
            cfg = billing.setup(ROOT, key, base, args.price, args.price_id, args.currency, say=lambda m: ui.step("·", m))
        except billing.BillingError as e:
            die(str(e))
        if args.trial is not None:
            _write_setting(ROOT, "billing", "trial_renders", str(max(0, args.trial)) if args.trial else "0")
        ui.step("price", cfg["label"])
        if billing.mode(cfg) == "live":
            ui.warn("LIVE mode: payments are real. To test first: ./studio billing off, then setup again with sk_test_…")
            ui.note("next", ["restart the dashboard: ./studio serve --tunnel --install",
                             "test with a real card, refund yourself in Stripe → Payments"])
        else:
            ui.note("next", ["restart the dashboard: ./studio serve --tunnel --install",
                             "sign up as a test customer, use card 4242 4242 4242 4242, then ./studio users",
                             "all good? ./studio billing off, then setup again with your live key (sk_live_…)"])
        return 0
    if args.action == "off":
        billing.off(ROOT)
        info("billing off: customers keep their free renders, nobody can subscribe until you set it up again")
        return 0
    if args.trial is not None:
        _write_setting(ROOT, "billing", "trial_renders", str(max(0, args.trial)) if args.trial else "0")
    cfg = billing.settings(ROOT)
    ui.banner("billing", (billing.mode(cfg) + " mode") if billing.enabled(cfg) else "not set up")
    ui.step("price", cfg["label"] or "—   (./studio billing setup --price 9.99)")
    ui.step("free trial", f"{cfg['trial']} render(s)")
    ui.step("webhook", f"{_base_url()}/api/stripe/webhook" if cfg["webhook_secret"] else "—")
    cs = [u for u in auth.Auth(ROOT).public() if u["role"] == "customer"]
    for u in cs:
        ui.step(u["name"], "free" if u["free"] else (u["plan"] or f"trial ({u['renders']} used)"))
    if not cs:
        ui.info("no customers yet")
    return 0


def cmd_users(args):
    """Dashboard accounts: ./studio users [list|add|remove|passwd|admin] <name>."""
    import getpass
    from . import auth
    A = auth.Auth(ROOT)

    def ask():
        pw = getpass.getpass(f"password for {args.name}: ")
        if pw != getpass.getpass("again: "):
            die("the passwords don't match")
        return pw
    try:
        if args.action == "list" or not args.action:
            us = A.public()
            ui.banner("users", f"{len(us)} account(s) · .studio/users.json")
            for u in us:
                last = time.strftime("%d %b %H:%M", time.localtime(u["last_login"])) if u["last_login"] else "never"
                kind = "admin" if u["admin"] else "member" if u["role"] != "customer" else (
                    "customer · " + ("free (no paywall)" if u["free"] else u["plan"] or f"trial · {u['renders']} render(s) used"))
                ui.step(u["name"], kind + (f" · {u['email']}" if u["email"] else "") + f" · last sign-in {last}")
            if not us:
                ui.say("No accounts yet. ./studio users add <name> --admin, then ./studio serve --lan")
            return 0
        if args.action == "invite":
            tok = A.invite("this mac", args.admin, args.hours, args.name or "")
            from .tunnel import configured
            host = configured(ROOT)["hostname"]
            base = (args.url or (f"https://{host}" if host else "")).rstrip("/")
            ui.banner("users", "invite link · works once · expires in %d h" % args.hours)
            ui.step("link", f"{base}/join/{tok}" if base else f"<your live link>/join/{tok}")
            if not base:
                ui.info("add it to the address people use: e.g. https://xyz.trycloudflare.com/join/… (or pass --url)")
            return 0
        if not args.name:
            die(f"usage: ./studio users {args.action} <name>")
        if args.action == "add":
            if args.customer:                                  # e.g. to try the customer experience yourself
                if args.admin:
                    die("customers can't be admins")
                A.add(args.name, ask(), role="customer", email=args.email or None)
                info(f"added customer {args.name.lower()}" + (f" <{args.email}>" if args.email else "")
                     + f" · {('free' if args.free else 'trial')} · sign in at {_base_url() or 'your address'}/login")
                if args.free:
                    A.set_free(args.name.lower(), True)
                return 0
            admin = A.add(args.name, ask(), args.admin)
            info(f"added {args.name.lower()}" + (" (admin)" if admin else ""))
        elif args.action == "passwd":
            A.set_password(args.name, ask())
            info(f"password changed for {args.name} — signed out everywhere")
        elif args.action == "remove":
            A.remove(args.name)
            info(f"removed {args.name}")
        elif args.action == "admin":
            A.set_admin(args.name, not args.revoke)
            info(f"{args.name} is {'no longer ' if args.revoke else ''}an admin")
        elif args.action in ("free", "paywall"):
            if (A.get(args.name) or {}).get("role") != "customer":
                if not A.get(args.name):
                    raise KeyError(args.name)
                info(f"{args.name} is a team account: they never see the paywall")
                return 0
            A.set_free(args.name, args.action == "free")
            from .signup import log
            log(ROOT, f"{args.name}: {'made free' if args.action == 'free' else 'paywall back on'} (from this Mac)")
            info(f"{args.name}: " + ("free, no paywall" if args.action == "free" else "paywall back on"))
    except KeyError:
        die(f"no account called {args.name!r}")
    except auth.AuthError as e:
        die(str(e))
    return 0


def cmd_update(args):
    from . import update
    return update.run(ROOT, check=args.check, rollback=args.rollback)


def cmd_watch(args):
    from . import watch
    _brand(args.brand)                                   # validate before going quiet in the background
    base = []
    if args.draft:
        base.append("--draft")
    if args.count:
        base += ["-n", str(args.count)]
    for flag, val in (("--formats", args.formats), ("--lang", args.lang), ("--sfx", args.sfx)):
        if val:
            base += [flag, val]
    inbox = os.path.abspath(os.path.expanduser(args.inbox))
    if args.uninstall:
        p = watch.uninstall(args.brand)
        ui.step("watch", f"removed login item {p}" if p else "no login item was installed")
        return 0
    if args.return_videos:
        base_flags = base + ["--return-videos"]
    else:
        base_flags = base
    if args.install:
        p = watch.install(ROOT, args.brand, inbox, base_flags, settle=args.settle)
        ui.note("watch installed", [f"runs at login and restarts if it crashes ({os.path.basename(p)})",
                                    f"drop a folder of clips into {inbox}",
                                    f"log: {os.path.join(inbox, 'watch.log')} · state: status.json",
                                    f"service log: {watch.log_path(args.brand)} · check: launchctl print gui/$(id -u)/{watch.label(args.brand)}",
                                    f"remove: ./studio watch {args.brand} {args.inbox} --uninstall"])
        return 0
    return watch.run(ROOT, args.brand, inbox, base, settle=args.settle, once=args.once,
                     open_review=not args.no_open, give_back=args.return_videos)


def cmd_analyze(args):
    brand = _brand(args.brand) if args.brand else None
    if brand is None:
        from .config import DEFAULTS, Brand
        brand = Brand("default", ROOT, dict(DEFAULTS, SUBJECT="-"))
    tmp = os.path.join(ROOT, ".cache", "tmp"); os.makedirs(tmp, exist_ok=True)
    log = Log(os.path.join(tmp, "analyze.log"))
    ui.banner("analyze", args.clips)
    clips, skipped = scan(os.path.abspath(os.path.expanduser(args.clips)), tmp, brand, log)
    cdir = os.path.join(ROOT, ".cache", "analysis"); os.makedirs(cdir, exist_ok=True)
    with ui.progress("scoring footage", len(clips)) as advance:
        for c in clips:
            A.analyze_clip(c, cdir); advance(f"scoring {c.name}")
    usable, dropped = A.rank(clips, brand.DROP_WEAKEST)
    if args.vision:
        vdir = os.path.join(ROOT, ".cache", "vision"); os.makedirs(vdir, exist_ok=True)
        vision.describe_all(clips, Ollama(ROOT), brand.VISION_MODEL, vdir, log)
    dropped_ids = {c.id for c in dropped}
    rows = []
    for c in sorted(clips, key=lambda c: -c.quality):
        a = c.analysis
        st = "set aside" if c.id in dropped_ids else ("HERO" if c.hero else "")
        if ui.FANCY:
            st = f"[{ui.DIM}]set aside[/]" if st == "set aside" else (f"[bold {ui.GOLD}]HERO[/]" if st else "")
            shake = a.get("shake", 0)
            shake_s = f"[{ui.BAD}]{shake:.1f}[/]" if shake >= 15 else (f"[{ui.WARN}]{shake:.1f}[/]" if shake >= 8 else f"{shake:.1f}")
        else:
            shake_s = f"{a.get('shake', 0):.1f}"
        rows.append([ui.e(c.name), ui.quality_bar(c.quality), f"{c.quality:.2f}", shake_s, f"{a.get('bright', 0):.0f}", st,
                     ui.e(c.description[:70]) if c.description else ""])
    ui.table([("clip", "left", "bold"), ("quality", "left", None), ("", "right", None), ("shake", "right", None),
              ("light", "right", ui.DIM), ("", "left", None), ("what's in it", "left", ui.DIM)], rows,
             title=f"{len(clips)} clips · {len(clips) - len(dropped)} usable",
             caption="shake: green < 8 · amber 8–15 · red > 15 (stabilised automatically)" if ui.FANCY else None)
    return 0


def cmd_fonts(args):
    from . import fonts as F
    if args.install:
        ui.banner("fonts", "free Google Fonts for brand video")
        ui.say(F.install_hint().replace("brew install", f"[bold {ui.GOLD}]brew install[/]") if ui.FANCY else F.install_hint(),
               F.install_hint())
        ui.note("then", ['name them in brands/<brand>.env, e.g.  CAPTION_FONT="Playfair Display SemiBold"'])
        return 0
    if not args.brand:
        die("usage: ./studio fonts <brand>   |   ./studio fonts --install")
    brand = _brand(args.brand, args)
    ui.banner(f"fonts · {brand.name}", "caption typography preview")
    ui.step("captions", os.path.basename(brand.CAPTION_FONT) or "(default)")
    ui.step("heavy", os.path.basename(brand.CAPTION_FONT_HEAVY) or "(default)")
    ui.step("titles", os.path.basename(brand.TITLE_FONT) or "(default)")
    ui.step("style", f"{brand.CAPTION_STYLE or 'per mode'} · tracking {brand.CAPTION_TRACKING} · gradient {brand.CAPTION_GRADIENT or 'none'}")
    tmp = os.path.join(ROOT, ".cache", "fontpreview"); shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    log = Log(os.path.join(tmp, "log"))
    W, H = 540, 960
    # clean warm background (covers already have captions burned in)
    bg = os.path.join(tmp, "bg.png")
    ffmpeg(["-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0=0x1a1008:c1=0x9c6a22:x0=0:y0=0:x1={W}:y1={H}:d=1",
            "-vf", "vignette=angle=PI/4", "-frames:v", "1", bg], log)
    words, t = [], 0.3
    for w in "Most honey in UK shops isn't what you think it is.".split():
        words.append({"text": w, "start": round(t, 2), "end": round(t + 0.32, 2)}); t += 0.38
    wj = os.path.join(tmp, "w.json"); json.dump(words, open(wj, "w"))
    panels = []
    for mode in ("min", "clean", "karaoke", "bold", "max"):
        d = os.path.join(tmp, mode)
        run([sys.executable, os.path.join(ROOT, "tools", "captions.py"), "--timings", wj, "--duration", "5",
             "--out-dir", d, "--mode", mode, "--w", str(W), "--h", str(H), "--font", brand.CAPTION_FONT,
             "--font-heavy", brand.CAPTION_FONT_HEAVY, "--color", brand.CAPTION_COLOR, "--highlight", brand.CAPTION_HIGHLIGHT,
             "--scale", str(brand.CAPTION_SCALE), "--tracking", str(brand.CAPTION_TRACKING),
             *(["--style", brand.CAPTION_STYLE] if brand.CAPTION_STYLE else []),
             *(["--gradient", brand.CAPTION_GRADIENT] if brand.CAPTION_GRADIENT else [])], log)
        imgs = sorted(f for f in os.listdir(d) if f.startswith("c"))
        pick = imgs[min(len(imgs) - 1, max(0, len(imgs) // 3))]
        out = os.path.join(tmp, f"p-{mode}.png")
        ffmpeg(["-i", bg, "-i", os.path.join(d, pick), "-filter_complex", "overlay", "-frames:v", "1", out], log)
        panels.append(out)
    sheet = os.path.join(ROOT, "output", brand.name, "font-preview.png")
    os.makedirs(os.path.dirname(sheet), exist_ok=True)
    ffmpeg([*sum((["-i", p] for p in panels), []), "-filter_complex", f"hstack=inputs={len(panels)}", "-frames:v", "1", sheet], log)
    info(f"preview (min · clean · karaoke · bold · max): {sheet}")
    open_path(sheet)
    return 0


def cmd_looks(args):
    """Your real frames through every look, side by side: pick a look in seconds, not a render."""
    from . import lookbook
    brand = _brand(args.brand, args)
    if args.strength is not None:
        brand.GRADE_STRENGTH = max(0.0, min(1.0, args.strength))
    ui.banner(f"looks · {brand.name}", args.clips)
    tmp = os.path.join(ROOT, ".cache", "tmp"); os.makedirs(tmp, exist_ok=True)
    log = Log(os.path.join(tmp, "looks.log"))
    clips, _ = scan(os.path.abspath(os.path.expanduser(args.clips)), tmp, brand, log)
    if not clips:
        die(f"no usable clips in {args.clips}")
    cdir = os.path.join(ROOT, ".cache", "analysis"); os.makedirs(cdir, exist_ok=True)
    with ui.progress("reading footage", len(clips)) as advance:
        for c in clips:
            A.analyze_clip(c, cdir); advance(c.name)
    try:
        cols = lookbook.columns(brand, [x.strip() for x in args.looks.split(",") if x.strip()] if args.looks else None, args.pack)
    except ValueError as e:
        die(str(e))
    n_frames = args.frames if args.frames else (4 if len(cols) <= 8 else 2 if len(cols) <= 16 else 1)
    if len(cols) > 12 and not (args.looks or args.pack):
        ui.warn(f"{len(cols)} looks installed: showing 1 frame each. Narrow it with --pack <pack> or --looks a,b,c")
    frames = lookbook.pick_frames(clips, n_frames)
    ctx = {}
    if brand.COLOR_MATCH:
        ctx = {"gains": look.color_gains(clips, os.path.join(ROOT, ".cache")),
               "curves": look.tone_curves(clips, os.path.join(ROOT, ".cache"))}
    out = os.path.join(ROOT, "output", brand.name, "look-preview.png")
    with ui.progress("grading frames", len(frames) * len(cols)) as advance:
        lookbook.sheet(frames, brand, os.path.join(ROOT, ".cache", "lookbook"), out, ctx, on_tile=advance, cols=cols)
    ui.step("frames", " · ".join(c.name for c, _ in frames))
    ui.step("strength", f"{brand.GRADE_STRENGTH:g}  (try --strength 0.6 for subtler)")
    info(f"preview: {out}")
    ui.note("use one", [f'GRADE="golden" in brands/{brand.name}.env (or Brands → Look in the dashboard)',
                        f"or one render: ./studio render {brand.name} {args.clips} --look golden"])
    if not args.no_open:
        open_path(out)
    return 0


def cmd_init(args):
    """Make a new brand from the example (or an extras kit)."""
    from . import extras
    name = args.name.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", name):
        die("brand names are lowercase letters, numbers, - and _ (e.g. my-cafe)")
    dst = os.path.join(ROOT, "brands", f"{name}.env")
    if os.path.exists(dst):
        die(f"brands/{name}.env already exists — edit it, or pick another name")
    if args.from_site:
        from . import brandscan
        ui.banner(f"init · {name}", f"from {args.from_site}")
        try:
            r = brandscan.make_brand(ROOT, name, args.from_site, args.kit, args.subject, log=lambda m: ui.step("scan", m))
        except brandscan.ScanError as e:
            die(str(e))
        ui.step("brand", f"{r['name']} · {r['subject']}")
        ui.step("voice", r["tone"])
        if r["tagline"]:
            ui.step("tagline", r["tagline"])
        ui.step("look", f"{r['grade']} ({r['niche']})" + (f" · accent {r['colours'][0]}" if r["colours"] else ""))
        ui.step("logo", r["logo"] or "none found: add one to brands/assets/ and set LOGO=")
        if r["fonts"]:
            ui.step("fonts", ", ".join(r["fonts"]) + ("" if r["font_used"] else "  (not installed on this Mac: captions use the default)"))
        for f in r["facts"]:
            ui.step("fact", f)
        ui.note("next", [f"check brands/{name}.env (or ./studio serve → Brands): FACTS are what scripts may claim",
                         f"./studio looks {name} <clips>", f"./studio render {name} <clips> -n 1 --draft"])
        return 0
    if args.kit:
        kits = extras.kits(ROOT)
        if args.kit not in kits:
            die(f"no kit called {args.kit!r}" + (f" — installed kits: {', '.join(sorted(kits))}" if kits else
                                                " — install a pack first: ./studio extras install <pack.zip>"))
        src = kits[args.kit]
    else:
        src = os.path.join(ROOT, "brands", "example.env")
    if not os.path.exists(src):
        die("brands/example.env is missing — run ./studio update")
    text = open(src, encoding="utf-8").read()
    if args.subject:
        text = re.sub(r'(?m)^SUBJECT=.*$', 'SUBJECT=' + json.dumps(args.subject, ensure_ascii=False), text, count=1)
    open(dst, "w", encoding="utf-8").write(text)
    ui.banner(f"init · {name}", "new brand" + (f" from kit {args.kit}" if args.kit else ""))
    ui.step("brand file", os.path.relpath(dst, ROOT))
    ui.note("next", [f"set SUBJECT, SCRIPT_PROMPT and FACTS in brands/{name}.env (or ./studio serve → Brands)",
                     "put your logo in brands/assets/ and set LOGO=", f"./studio looks {name} <clips>   pick a look",
                     f"./studio render {name} <clips> -n 1 --draft"])
    return 0


def cmd_extras(args):
    from . import extras
    if args.action == "install":
        if not args.target:
            die("usage: ./studio extras install <pack.zip>")
        try:
            pk = extras.install(ROOT, os.path.abspath(os.path.expanduser(args.target)))
        except ValueError as e:
            die(str(e))
        ui.banner("extras", f"installed {pk['name']}")
        ui.step("contains", f"{pk['looks']} look(s) · {pk['kits']} kit(s) · {pk['sfx']} sound(s) · {pk['music']} track(s) · {pk['luts']} LUT(s)")
        if pk.get("skipped"):
            ui.warn(f"skipped {len(pk['skipped'])} file(s) that aren't data (packs never install code): {pk['skipped'][0]}…")
        return 0
    if args.action == "remove":
        try:
            extras.remove(ROOT, args.target or "")
        except KeyError:
            die(f"no pack called {args.target!r}")
        info(f"removed {args.target}")
        return 0
    ps = extras.packs(ROOT)
    ui.banner("extras", f"{len(ps)} pack(s) in extras/")
    if not ps:
        ui.say("No packs yet. Packs add film looks, brand kits, sound effects and music: ./studio extras install <pack.zip>")
        return 0
    ui.table([("pack", "left", "bold"), ("version", "left", ui.DIM), ("looks", "right", None), ("kits", "right", None),
              ("sfx", "right", None), ("music", "right", None), ("luts", "right", None)],
             [[ui.e(p["name"]), ui.e(p["version"]), str(p["looks"]), str(p["kits"]), str(p["sfx"]), str(p["music"]), str(p["luts"])]
              for p in ps])
    lk, kt = sorted(extras.looks(ROOT)), sorted(extras.kits(ROOT))
    if lk:
        ui.step("looks", " · ".join(lk) + "   → GRADE=\"<look>\" or ./studio looks <brand> <clips>")
    if kt:
        ui.step("kits", " · ".join(kt) + "   → ./studio init <brand> --kit <kit>")
    return 0


def cmd_review(args):
    d = os.path.join(ROOT, "output", args.brand)
    if not os.path.isdir(d):
        die(f"no runs for {args.brand} yet")
    p = review.brand_index(d, args.brand)
    info(p); open_path(p)
    return 0


def cmd_brands(args):
    bd = os.path.join(ROOT, "brands")
    rows, warns = [], []
    for f in sorted(os.listdir(bd)):
        if f.endswith(".env"):
            name = f[:-4]
            try:
                b = load_brand(ROOT, name)
                st = (f"[{ui.OK}]ok[/]" if ui.FANCY else "ok") if not b.warnings else \
                    (f"[{ui.WARN}]{len(b.warnings)} warning(s)[/]" if ui.FANCY else f"{len(b.warnings)} warning(s)")
                rows.append([name, st, b.KOKORO_VOICE, b.CAPTION_MODE, b.GRADE, b.INTRO, b.OUTRO])
                warns += [f"{name}: {w}" for w in b.warnings]
            except ConfigError as e:
                rows.append([name, f"[{ui.BAD}]error[/]" if ui.FANCY else "ERROR", ui.e(str(e)), "", "", "", ""])
    ui.table([("brand", "left", "bold"), ("status", "left", None), ("voice", "left", ui.DIM), ("captions", "left", None),
              ("grade", "left", None), ("intro", "left", ui.DIM), ("outro", "left", ui.DIM)], rows, title="brands")
    ui.note("warnings", warns, style=ui.WARN)
    return 0


def cmd_doctor(args):
    ok = True
    ui.banner("doctor", "checking your setup")
    def check(label, good, fix=""):
        nonlocal ok
        if good:
            ui.say(f"  [{ui.OK}]✓[/] {ui.e(label)}", f"  ✓ {label}")
        else:
            ui.say(f"  [{ui.BAD}]✗[/] {ui.e(label)}  [{ui.DIM}]→ {ui.e(fix)}[/]", f"  ✗ {label}   → {fix}")
        ok &= bool(good)
    from .llm import toml_error
    bad = toml_error(ROOT)
    check("studio.toml" if not bad else bad, not bad, "fix the line it names (every setting in the file is ignored until then)")
    from . import cleanup as _cl
    fg = _cl.free_gb(ROOT)                                   # the thing that most often stops a render on a small Mac
    if fg >= _cl.LOW_GB:
        check(f"disk: {fg:.1f} GB free", True)
    elif fg >= _cl.need_gb():
        ui.say(f"  [{ui.WARN}]![/] disk: {fg:.1f} GB free — renders work, but it's tight  [{ui.DIM}]→ ./studio clean --all[/]",
               f"  ! disk: {fg:.1f} GB free — tight   → ./studio clean --all")
    else:
        check(f"disk: {fg:.2f} GB free — a full render needs {_cl.need_gb():g} GB, a draft {_cl.need_gb(True):g} GB",
              False, "./studio clean --all, then System → Storage")
    check("ffmpeg", shutil.which("ffmpeg"), "brew install ffmpeg")
    if shutil.which("ffmpeg"):
        from .edit import _has_filter
        good = _has_filter("vidstabdetect")
        if good:
            ui.say(f"  [{ui.OK}]✓[/] ffmpeg with vidstab (best stabilisation)", "  ✓ ffmpeg with vidstab")
        else:
            ui.say(f"  [{ui.DIM}]· ffmpeg without vidstab — built-in deshake is used (fine)[/]",
                   "  · ffmpeg without vidstab — built-in deshake is used")
    if shutil.which("ffmpeg"):
        from .util import encoder_mode, hw_encoder
        mode = encoder_mode()
        if hw_encoder() and mode != "software":
            ui.say(f"  [{ui.OK}]✓[/] hardware encoding (VideoToolbox) for "
                   + ("everything" if mode == "hardware" else "shots, effects and drafts; finals use x264"),
                   "  ✓ hardware encoding (VideoToolbox)")
        else:
            ui.say(f"  [{ui.DIM}]· software encoding (x264)" + (" — set in studio.toml" if mode == "software" else "") + "[/]",
                   "  · software encoding (x264)")
    check("python " + sys.version.split()[0], sys.version_info >= (3, 10), "use python 3.11+")
    try:
        import numpy, PIL  # noqa
        check("numpy + Pillow", True)
    except ImportError:
        check("numpy + Pillow", False, f"{sys.executable} -m pip install numpy pillow")
    tts = os.path.join(ROOT, ".venv-tts", "bin", "python")
    check("Kokoro voice (.venv-tts)", os.path.exists(tts), "./setup-voice.sh")
    fw = subprocess.run([sys.executable, "-c", "import faster_whisper"], capture_output=True)   # own process: PyAV and
    check("faster-whisper (for -v alignment and speech in your clips)", fw.returncode == 0,                             # OpenCV in one process make
          f"{sys.executable} -m pip install faster-whisper")                                    # macOS print objc warnings
    try:                                                   # Arabic captions (optional)
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import arabic_text
        f, raqm = arabic_text.load("", 40)
        ui.say(f"  [{ui.OK}]✓[/] Arabic captions · {os.path.basename(f.spec)} · "
               + ("full shaping (raqm)" if raqm else "built-in shaping") +
               ("" if raqm else f"  [{ui.DIM}](optional: brew install fribidi)[/]"),
               f"  ✓ Arabic captions · {os.path.basename(f.spec)} · " + ("raqm" if raqm else "built-in shaping"))
    except Exception as e:
        ui.say(f"  [{ui.DIM}]· Arabic captions unavailable: {ui.e(str(e))}[/]", f"  · Arabic captions unavailable: {e}")
    from . import vfx as _vfx
    vs = _vfx.status(ROOT)
    if vs["opencv"] and vs["onnxruntime"] and vs["depth_model"]:
        check("VFX: depth model (camera moves, focus, relight)", True)
    else:
        ui.say(f"  [{ui.DIM}]· VFX depth effects off — ./install.sh --vfx adds them (~150 MB)[/]",
               "  · VFX depth effects off — ./install.sh --vfx adds them (~150 MB)")
    from . import subject as _subj
    ss = _subj.status(ROOT)
    if ss["ready"]:
        check("subject layer: " + " + ".join(k for k in _subj.MODELS if ss[k]) + " (words behind the subject, smart crops)", True)
    else:
        ui.say(f"  [{ui.DIM}]· subject layer off — ./install.sh --vfx adds it (ISNet, ~180 MB)[/]",
               "  · subject layer off — ./install.sh --vfx adds it (ISNet, ~180 MB)")
    from . import productcut as _pc
    if _pc.sam_ready(ROOT):
        check("product finder: SAM 3 (cuts the named product out of busy photos)", True)
    else:
        ui.say(f"  [{ui.DIM}]· product finder: SAM 3 not installed — ./studio sam setup (~1 GB) for busy photos[/]",
               "  · product finder: SAM 3 not installed — ./studio sam setup (~1 GB) for busy photos")
    from . import generate as _gen
    gs = _gen.status(ROOT)
    if gs["generator"] != "backdrop":
        check(f"scene backgrounds: {gs['generator']} (local video model)", True)
    else:
        ui.say(f"  [{ui.DIM}]· scene backgrounds: studio backdrop — ./studio generate setup adds the video model (~14 GB)[/]",
               "  · scene backgrounds: studio backdrop — ./studio generate setup adds the video model (~14 GB)")
    if vs["rife"]:
        check("RIFE AI slow-mo", True)
    else:
        ui.say(f"  [{ui.DIM}]· slow-mo uses ffmpeg interpolation — ./install.sh --vfx adds RIFE[/]",
               "  · slow-mo uses ffmpeg interpolation — ./install.sh --vfx adds RIFE")
    llm = Ollama(ROOT)
    up = llm.up()
    check(f"Ollama at {llm.base}", up, "open the Ollama app or run: ollama serve")
    if up:
        llm.resolve()
        swapped = f" (set in studio.toml: {llm.wanted}, not installed — using this)" if llm.model != llm.wanted else ""
        check(f"script model {llm.model}{swapped}", llm.has(llm.model), f"ollama pull {llm.model}")
        try:
            vm = load_brand(ROOT, next(f[:-4] for f in sorted(os.listdir(os.path.join(ROOT, 'brands'))) if f.endswith('.env'))).VISION_MODEL
        except Exception:
            vm = "qwen3-vl:4b-instruct"
        from . import gemini as _gm
        if llm.has(vm):
            check(f"vision model {vm} (shot matching)", True)
        elif _gm.enabled(ROOT):                      # Gemini watches your footage; the local one is for customers + backup
            ui.say(f"  [{ui.WARN}]![/] vision model {vm}: optional with Gemini on (customers' renders, "
                   f"and the backup when Gemini is down) → ollama pull {vm}",
                   f"  ! vision model {vm}: optional with Gemini on → ollama pull {vm}")
        else:
            check(f"vision model {vm} (shot matching)", False, f"ollama pull {vm}")
    for f in ("Arial Bold.ttf", "Arial Black.ttf", "Georgia Bold.ttf"):
        p = f"/System/Library/Fonts/Supplemental/{f}"
        if sys.platform == "darwin":
            check(f"font {f}", os.path.exists(p), "set CAPTION_FONT to a .ttf in brands/assets/fonts/")
    ui.say(f"\n  [bold {ui.OK}]all good[/]" if ok else f"\n  [bold {ui.BAD}]fix the ✗ items above[/]",
           "\n  all good" if ok else "\n  fix the ✗ items above")
    return 0 if ok else 1


COMMANDS = [
    ("serve", "the dashboard: library, new renders, live progress", "./studio serve"),
    ("render", "make videos", "./studio render my-brand ~/Desktop/clips -t hook.txt --draft"),
    ("scripts", "write hook scripts to review", "./studio scripts my-brand -n 3 --clips ~/Desktop/clips"),
    ("watch", "auto-render folders dropped in an inbox", "./studio watch my-brand ~/Movies/studio-inbox --install"),
    ("analyze", "score + describe your footage", "./studio analyze ~/Desktop/clips --brand my-brand --vision"),
    ("review", "open the gallery of every run", "./studio review my-brand"),
    ("fonts", "preview caption styles · install fonts", "./studio fonts my-brand"),
    ("brands", "check brand settings", "./studio brands"),
    ("doctor", "check your setup", "./studio doctor"),
    ("update", "get the latest version safely", "./studio update"),
]
RENDER_FLAGS = [
    ("-n 3", "three variations, each a different hook and cut"),
    ("-t file|folder", "your script(s); omit to let the AI write them"),
    ("-v vo.m4a", "your own voiceover"),
    ("-c max", "caption style: min · clean · karaoke · bold · max"),
    ("--draft", "fast 540p preview"),
    ("--plan / --use-plan", "save an editable shot plan / render one"),
    ("--formats all", "also 4:5, 1:1 and 16:9 — reframed, captions in each app's safe zone"),
    ("--lang en+ar", "Arabic captions under the English (or ar for Arabic only)"),
    ("--sfx subtle", "sound design: off · subtle · balanced · full"),
    ("--candidates 8", "hook tournament: write 8 scripts, keep the best -n (0 = off)"),
    ("--no-intro --no-outro --no-direct", "skip logo intro, end card, director"),
]


def home():
    from . import __version__
    ui.banner(f"v{__version__}", "brand videos from a folder of clips")
    ui.table([("command", "left", f"bold {ui.GOLD}"), ("what it does", "left", None), ("example", "left", ui.DIM)],
             [[c, ui.e(d), ui.e(x)] for c, d, x in COMMANDS], title="commands")
    ui.table([("render flag", "left", "bold"), ("", "left", ui.DIM)], [[ui.e(f), ui.e(d)] for f, d in RENDER_FLAGS])
    bd = os.path.join(ROOT, "brands")
    names = sorted(f[:-4] for f in os.listdir(bd) if f.endswith(".env")) if os.path.isdir(bd) else []
    if names:
        ui.step("brands", " · ".join(names))
    runs = os.path.join(ROOT, "output")
    if os.path.isdir(runs):
        recent = sorted((os.path.getmtime(os.path.join(runs, b)), b) for b in os.listdir(runs)
                        if os.path.isdir(os.path.join(runs, b)))
        if recent:
            ui.step("last used", recent[-1][1])
    ui.step("help", "./studio <command> --help   for every option")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    from .llm import section
    enc = section(ROOT, "render").get("encoder")
    if enc:
        os.environ.setdefault("STUDIO_ENCODER", str(enc))       # child renders (dashboard, watch) inherit it
    if not argv or argv in (["-h"], ["--help"], ["help"]):
        return home()
    ap = argparse.ArgumentParser(prog="studio", description="Brand video pipeline", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="make videos")
    r.add_argument("brand"); r.add_argument("clips")
    r.add_argument("-n", "--count", type=int, default=1)
    r.add_argument("-t", "--script", help="script .txt or a folder of them (one per variation)")
    r.add_argument("-v", "--voice", help="your own voiceover file")
    r.add_argument("-s", "--subject")
    r.add_argument("-c", "--captions", choices=CAPTION_MODES)           # the same set brand files accept
    r.add_argument("--voice-engine", choices=["kokoro", "none"])
    r.add_argument("--draft", action="store_true", help="fast 540p preview")
    r.add_argument("--candidates", type=int, metavar="N", help="hook tournament: write N scripts, keep the best -n (0 = off)")
    r.add_argument("--lang", choices=["en", "en+ar", "ar"], help="caption language: English, English + Arabic, Arabic")
    r.add_argument("--packs", choices=["final", "always", "off"], help="ready-to-post folders per platform (default: finals only)")
    r.add_argument("--post-dir", metavar="FOLDER", help="also copy packs here, e.g. a Google Drive folder")
    r.add_argument("--look", choices=["none", "golden", "clean-luxe", "noir", "film"], help="look preset (grade, glow, lens, light)")
    r.add_argument("--vfx", choices=["auto", "on", "off"], help="depth camera, focus, relight, lens, transitions")
    r.add_argument("--sfx", choices=["off", "subtle", "balanced", "full"], help="how much sound design (default: brand SFX, balanced)")
    r.add_argument("--formats", metavar="LIST", help="extra aspect ratios, e.g. 4:5,1:1,16:9 or all (9:16 is always made)")
    r.add_argument("--hq", action="store_true", help="slower, higher-quality final encode")
    r.add_argument("--set", action="append", metavar="KEY=VALUE", help="change one brand setting for this render only")
    r.add_argument("--caption-look", choices=["auto", "brand", "editorial", "pop", "karaoke", "boxed", "cinematic", "story", "impact", "behind"],
                   help="caption design for this render (auto = picked for the content and feel)")
    r.add_argument("--scenes", action="store_true", help="turn every photo into a moving scene: the product cut out, in a generated background")
    r.add_argument("--scene-prompt", metavar="TEXT", help="the place for scenes, e.g. 'rainy neon street at night' (default: the AI picks)")
    r.add_argument("--scene-plate", metavar="CLIP", help="use this background clip for scenes instead of generating one")
    r.add_argument("--scene-product", metavar="TEXT", help="what to cut out of busy photos, e.g. 'black cap' (SAM 3)")
    r.add_argument("--plan", action="store_true", help="make editable shot plans (plan-v*.json) and stop")
    r.add_argument("--use-plan", help="render from a plan-v*.json file or a folder of them")
    r.add_argument("--no-vision", action="store_true", help="skip clip descriptions / script matching")
    r.add_argument("--no-intro", action="store_true"); r.add_argument("--no-outro", action="store_true")
    r.add_argument("--no-finish", action="store_true"); r.add_argument("--no-open", action="store_true")
    r.add_argument("--no-direct", action="store_true", help="skip the AI director's review/fix pass")
    s = sub.add_parser("scripts", help="write hook scripts for review")
    s.add_argument("brand"); s.add_argument("-n", "--count", type=int, default=3); s.add_argument("-s", "--subject")
    s.add_argument("--clips", help="footage folder: write scripts around what you actually filmed")
    s.add_argument("--candidates", type=int, metavar="N", help="hook tournament: write N, keep the best -n (0 = off)")
    tn = sub.add_parser("tunnel", help="your own address for the dashboard (Cloudflare): setup <hostname> | status")
    tn.add_argument("action", nargs="?", choices=["status", "setup"], default="status")
    tn.add_argument("hostname", nargs="?", help="e.g. studio.prolificdigitaltech.co.uk")
    tn.add_argument("--name", default="studio", help="the Cloudflare tunnel's name (default: studio)")
    so = sub.add_parser("storage", help="where uploaded footage goes: Google Drive, iCloud, Dropbox, OneDrive, Box or this Mac")
    so.add_argument("action", nargs="?", choices=["status", "setup", "set", "off"], default="status")
    so.add_argument("path", nargs="?")
    us = sub.add_parser("users", help="dashboard accounts: list | add | invite | remove | passwd | admin | free | paywall")
    sg = sub.add_parser("signup", help="public sign-up (customers): status | setup | on | off | test <email>")
    sg.add_argument("action", nargs="?", choices=["status", "setup", "on", "off", "test"], default="status")
    sg.add_argument("email", nargs="?")
    sc = sub.add_parser("scene", help="a photo → a moving scene: the subject cut out, in a generated background")
    sc.add_argument("photo")
    sc.add_argument("-p", "--prompt", default="", help="the place, e.g. 'marble kitchen, morning light' (default: the AI picks)")
    sc.add_argument("--plate", help="a background clip of your own instead of generating one")
    sc.add_argument("--backdrop", action="store_true", help="skip the video model: a lit studio set in the brand colour")
    sc.add_argument("--brand", help="brand for the colour and the AI's sense of the product")
    sc.add_argument("--place", choices=["ground", "float"], default="", help="stand it on the floor (default) or float it")
    sc.add_argument("--seconds", type=float, default=5.0)
    sc.add_argument("--product", default=None, help="what to cut out in a busy photo, e.g. 'black cap' (SAM 3)")
    sc.add_argument("--pick", metavar="X,Y", help="where the product is, as fractions of the photo (a tap)")
    sc.add_argument("-o", "--out", help="output .mp4 (default: next to the photo)")
    ta = sub.add_parser("taste", help="what studio has learned about the edits you keep, per brand")
    ta.add_argument("brand", nargs="?")
    ta.add_argument("--reset", action="store_true", help="forget this brand's taste")
    dp = sub.add_parser("deploy", help="release a new version: stage → canary → prod with health checks and automatic rollback")
    dp.add_argument("ref", nargs="?", help="tag, branch or commit (default: the newest on your branch)")
    dp.add_argument("--soak", type=float, default=10, help="minutes to watch the canary (default 10)")
    dp.add_argument("--percent", type=float, default=0, help="also send this %% of visitors to the canary (default 0: admins opt in)")
    dp.add_argument("--port", type=int, default=7860, help="the live dashboard's port")
    dp.add_argument("--no-tests", action="store_true", help="skip the new version's smoke tests (not recommended)")
    dp.add_argument("--status", action="store_true", help="what's live, on canary, and recent releases")
    dp.add_argument("--rollback", action="store_true", help="back to the version before the last deploy")
    dp.add_argument("--abort", action="store_true", help="drop the canary and stop staging")
    wd = sub.add_parser("watchdog", help="uptime checks for the dashboard and its public address; pushes alerts and restarts it")
    wd.add_argument("--once", action="store_true", help="check once and exit (exit 1 if anything is down)")
    wd.add_argument("--port", type=int, default=7860)
    wd.add_argument("--interval", type=int, default=60, help="seconds between checks (default 60)")
    wd.add_argument("--public", default=None, help="public hostname to check (default: your tunnel's)")
    wd.add_argument("--install", action="store_true", help="run it as a login item (macOS), next to the dashboard")
    wd.add_argument("--uninstall", action="store_true")
    bk = sub.add_parser("backup", help="back up accounts, settings and brands to a folder (remembered; daily from the dashboard)")
    bk.add_argument("folder", nargs="?", default="")
    bk.add_argument("--restore", metavar="ZIP", help="put a backup back")
    bk.add_argument("--force", action="store_true", help="with --restore: replace files that exist")
    bk.add_argument("--test", action="store_true", help="prove the newest backup (or the ZIP given) restores; exit 1 if not")
    su = sub.add_parser("setup", help="every optional piece: what it adds, its size, whether it fits — or install one")
    su.add_argument("name", nargs="?", choices=["voice", "vfx", "gemini", "vision", "sam", "gen", "gen5b"])
    cl = sub.add_parser("clean", help="free space: failed renders, temp files, cache over its cap (--all: finished drafts, old uploads too)")
    cl.add_argument("--all", action="store_true", help="also the suggested ones: drafts already made final, old unused uploads, old trash")
    cl.add_argument("--dry-run", action="store_true", help="show what would go, change nothing")
    cl.add_argument("--cache-gb", type=float, default=None, help="cache size cap (default 2)")
    sm = sub.add_parser("sam", help="SAM 3, the model that finds a named product in busy photos: status | setup | test <photo> <what>")
    sm.add_argument("action", nargs="?", choices=["status", "setup", "test"], default="status")
    sm.add_argument("photo", nargs="?")
    sm.add_argument("product", nargs="?")
    gn = sub.add_parser("generate", help="the local video model for scene backgrounds: status | setup | test \"prompt\"")
    gn.add_argument("action", nargs="?", choices=["status", "setup", "test"], default="status")
    gn.add_argument("prompt", nargs="?", default="")
    gn.add_argument("--model", choices=["1.3b", "5b"], default="1.3b", help="setup: which model to install (5b needs 16 GB+)")
    ai = sub.add_parser("ai", help="Gemini as the AI that watches footage and writes: status | setup | off | customers on|off")
    ai.add_argument("action", nargs="?", choices=["status", "setup", "off", "customers"], default="status")
    ai.add_argument("value", nargs="?", choices=["on", "off"])
    go = sub.add_parser("google", help="customers' own Google Drive for footage and videos: status | setup | off")
    go.add_argument("action", nargs="?", choices=["status", "setup", "off"], default="status")
    bl = sub.add_parser("billing", help="the paywall (Stripe): status | setup | off")
    bl.add_argument("action", nargs="?", choices=["status", "setup", "off"], default="status")
    bl.add_argument("--price", help="with setup: monthly price to create, e.g. 9.99")
    bl.add_argument("--price-id", help="with setup: use an existing monthly Stripe price instead")
    bl.add_argument("--currency", default="gbp")
    bl.add_argument("--trial", type=int, help="free renders before the paywall (default 2)")
    us.add_argument("action", nargs="?", choices=["list", "add", "invite", "remove", "passwd", "admin", "free", "paywall"], default="list")
    us.add_argument("name", nargs="?")
    us.add_argument("--admin", action="store_true", help="with add: can manage accounts and update studio")
    us.add_argument("--revoke", action="store_true", help="with admin: take admin away")
    us.add_argument("--customer", action="store_true", help="with add: a customer account (own workspace, Drive, paywall)")
    us.add_argument("--email", help="with add --customer: their email (they can sign in with it)")
    us.add_argument("--free", action="store_true", help="with add --customer: no paywall")
    us.add_argument("--hours", type=int, default=48, help="with invite: how long the link works (default 48)")
    us.add_argument("--url", help="with invite: your dashboard's address, e.g. https://studio.example.com")
    sv = sub.add_parser("serve", help="open the dashboard in your browser")
    sv.add_argument("--port", type=int, default=7860)
    sv.add_argument("--inbox", default="~/Movies/studio-inbox", help="drop-folder inbox to show (studio watch)")
    sv.add_argument("--no-open", action="store_true", help="don't open the browser")
    sv.add_argument("--lan", action="store_true", help="open it to other devices (home Wi-Fi, Tailscale): sign-in required")
    sv.add_argument("--login", action="store_true", help="require sign-in even on this Mac")
    sv.add_argument("--install", action="store_true", help="always on: start at login, restart after crashes, keep the Mac awake")
    sv.add_argument("--uninstall", action="store_true", help="remove the always-on dashboard")
    sv.add_argument("--tunnel", nargs="?", const=True, metavar="NAME",
                    help="a live https link that works anywhere (Cloudflare; sign-in required). "
                         "No NAME: a free random trycloudflare.com link. NAME: your own named tunnel on your domain")
    sv.add_argument("--library", action="append", default=[], metavar="FOLDER",
                    help="also show runs from this output folder (repeatable), e.g. ~/MoneyPrinterTurbo/output")
    u = sub.add_parser("update", help="get the latest version (rolls back if it fails its checks)")
    u.add_argument("--check", action="store_true", help="show what's new, change nothing")
    u.add_argument("--rollback", action="store_true", help="go back to the version before the last update")
    w = sub.add_parser("watch", help="render every folder dropped into an inbox")
    w.add_argument("brand"); w.add_argument("inbox", nargs="?", default="~/Movies/studio-inbox")
    w.add_argument("-n", "--count", type=int, help="variations per job (default: render's default)")
    w.add_argument("--draft", action="store_true", help="fast 540p drafts")
    w.add_argument("--formats"); w.add_argument("--lang", choices=["en", "en+ar", "ar"])
    w.add_argument("--sfx", choices=["off", "subtle", "balanced", "full"])
    w.add_argument("--settle", type=float, default=20.0, help="seconds a folder must stay unchanged before rendering")
    w.add_argument("--once", action="store_true", help="render what's there, then exit")
    w.add_argument("--no-open", action="store_true", help="don't open the review page after each job")
    w.add_argument("--return-videos", action="store_true",
                   help="copy finished videos into done/<job>/renders (for a shared Google Drive inbox)")
    w.add_argument("--install", action="store_true", help="macOS: start the watcher at login (launchd)")
    w.add_argument("--uninstall", action="store_true", help="remove the login item")
    a = sub.add_parser("analyze", help="score footage")
    a.add_argument("clips"); a.add_argument("--brand"); a.add_argument("--vision", action="store_true")
    v = sub.add_parser("review", help="open the run gallery"); v.add_argument("brand")
    fo = sub.add_parser("fonts", help="preview caption typography, or list fonts to install")
    fo.add_argument("brand", nargs="?"); fo.add_argument("--install", action="store_true")
    fo.add_argument("-c", "--captions", help=argparse.SUPPRESS)
    lk = sub.add_parser("looks", help="preview every look on your own frames, side by side (seconds, no render)")
    lk.add_argument("brand"); lk.add_argument("clips")
    lk.add_argument("--frames", type=int, help="how many clips to sample (default: 4, fewer when many looks are installed)")
    lk.add_argument("--pack", help="only this extras pack's looks (see ./studio extras)")
    lk.add_argument("--looks", help="only these looks, comma-separated, e.g. golden,espresso,luxe-mono")
    lk.add_argument("--strength", type=float, help="look strength 0–1 (default: brand GRADE_STRENGTH)")
    lk.add_argument("--no-open", action="store_true")
    it = sub.add_parser("init", help="make a new brand (from the example, or an extras kit)")
    it.add_argument("name"); it.add_argument("--kit", help="start from a kit in an installed extras pack")
    it.add_argument("-s", "--subject", help="what you sell, e.g. \"handmade soy candles\"")
    it.add_argument("--from-site", metavar="URL", help="set the brand up from your website: logo, colours, fonts, products, voice, facts")
    ex = sub.add_parser("extras", help="add-on packs: looks, brand kits, sound, music")
    ex.add_argument("action", nargs="?", choices=["list", "install", "remove"], default="list")
    ex.add_argument("target", nargs="?", help="pack.zip to install, or pack name to remove")
    sub.add_parser("brands", help="list brands + validate settings")
    sub.add_parser("doctor", help="check dependencies")
    args = ap.parse_args(argv)
    if (getattr(args, "count", 1) or 1) < 1 or (getattr(args, "count", 1) or 1) > 20:
        die("--count must be 1–20")
    try:
        return {"render": cmd_render, "scripts": cmd_scripts, "watch": cmd_watch, "update": cmd_update, "serve": cmd_serve, "analyze": cmd_analyze, "review": cmd_review,
                "brands": cmd_brands, "doctor": cmd_doctor, "fonts": cmd_fonts, "looks": cmd_looks,
                "init": cmd_init, "extras": cmd_extras, "users": cmd_users,
                "storage": cmd_storage, "tunnel": cmd_tunnel, "signup": cmd_signup, "billing": cmd_billing, "google": cmd_google, "ai": cmd_ai,
                "scene": cmd_scene, "generate": cmd_generate, "sam": cmd_sam, "clean": cmd_clean, "setup": cmd_setup, "backup": cmd_backup, "taste": cmd_taste,
                "watchdog": cmd_watchdog, "deploy": cmd_deploy}[args.cmd](args)
    except KeyboardInterrupt:
        ui.error("stopped"); return 130
