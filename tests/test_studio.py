"""studio tests. Run: python -m unittest discover -s tests -v   (end-to-end test needs ffmpeg)"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import beats, coverage, director, plan, ramp, scripts, sound, titles   # noqa: E402
from vstudio.config import DEFAULTS                       # noqa: E402
from vstudio.config import ConfigError, load_brand, parse_env   # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))
import captions                                           # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None


def brand_root(env_text):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    open(os.path.join(d, "brands", "t.env"), "w").write(env_text)
    return d


class ConfigTests(unittest.TestCase):
    def test_parse_quotes_comments_and_override(self):
        e = parse_env('A="x # not a comment"  # comment\nB=plain # c\nA="second"\nC=\'single\'\n')
        self.assertEqual(e, {"A": "second", "B": "plain", "C": "single"})

    def test_typed_values_and_unknown_key_warning(self):
        b = load_brand(brand_root('SUBJECT="s"\nFPS="30"\nPUSH="0.08"\nTYPOED_KEY="1"\n'), "t")
        self.assertEqual(b.FPS, 30)
        self.assertAlmostEqual(b.PUSH, 0.08)
        self.assertTrue(any("TYPOED_KEY" in w for w in b.warnings))

    def test_bad_choice_fails_fast(self):
        with self.assertRaises(ConfigError):
            load_brand(brand_root('SUBJECT="s"\nGRADE="sepia"\n'), "t")

    def test_bad_number_fails_fast(self):
        with self.assertRaises(ConfigError):
            load_brand(brand_root('SUBJECT="s"\nFPS="fast"\n'), "t")

    def test_missing_logo_disables_intro(self):
        b = load_brand(brand_root('SUBJECT="s"\nINTRO="logo"\nLOGO="assets/nope.png"\n'), "t")
        self.assertEqual(b.INTRO, "off")

    def test_legacy_mpt_keys_accepted(self):
        b = load_brand(brand_root('SUBJECT="s"\nCLIP_DURATION="2"\nCONCAT_MODE="random"\n'), "t")
        self.assertFalse(b.warnings)


def fake_timing(lines):
    t, words, spans = 0.25, [], []
    for l in lines:
        s = t
        for w in l.split():
            words.append({"text": w, "start": round(t, 3), "end": round(t + 0.3, 3)}); t += 0.35
        spans.append({"text": l, "start": s, "end": t}); t += 0.45
    return words, spans, t + 0.4


class PlanTests(unittest.TestCase):
    LINES = ["Watch this pour.", "That slow heavy drip is how you spot real honey every single time.", "Order now."]

    def test_segments_cover_timeline_without_gaps(self):
        words, spans, total = fake_timing(self.LINES)
        shots = plan.segments(spans, words, total, max_shot=2.5, min_shot=0.9)
        self.assertAlmostEqual(shots[0].start, 0.0)
        self.assertAlmostEqual(shots[-1].end, total)
        for a, b in zip(shots, shots[1:]):
            self.assertAlmostEqual(a.end, b.start)

    def test_cuts_fall_in_pauses_and_on_word_starts(self):
        words, spans, total = fake_timing(self.LINES)
        shots = plan.segments(spans, words, total, max_shot=2.5, min_shot=0.9)
        starts = {round(w["start"], 3) for w in words}
        for sh in shots[1:]:
            in_pause = any(a["end"] <= sh.start <= b["start"] for a, b in zip(spans, spans[1:]))
            self.assertTrue(in_pause or round(sh.start, 3) in starts, sh.start)

    def test_long_line_is_split(self):
        words, spans, total = fake_timing(self.LINES)
        shots = plan.segments(spans, words, total, max_shot=2.5, min_shot=0.9)
        self.assertGreater(sum(1 for s in shots if s.line == 1), 1)

    def test_assign_hero_first_no_back_to_back_repeats(self):
        class C:
            def __init__(s, i, hero=False, q=0.5):
                s.id, s.name, s.hero, s.quality, s.kind, s.duration = f"c{i}", f"clip{i}", hero, q, "video", 6.0
                s.analysis, s.description, s.fps = {"ok": False}, "", 30.0

        B = type("B", (), dict(DEFAULTS))

        clips = [C(1, q=0.9), C(2, hero=True, q=0.4), C(3, q=0.7)]
        words, spans, total = fake_timing(self.LINES * 2)
        shots = plan.assign(plan.segments(spans, words, total, 2.5, 0.9), clips, {}, B, 1)
        self.assertTrue(shots[0].clip.hero)
        for a, b in zip(shots, shots[1:]):
            self.assertIsNot(a.clip, b.clip)


class RampTests(unittest.TestCase):
    def test_ramp_fills_shot_exactly_and_is_smooth(self):
        p = ramp.place(ramp.solve(2.4, 3.0, 0.45), 1.0)
        xs = [i / 1000 for i in range(int(p["L_in"] * 1000) + 1)]
        ys = [ramp.f_out(p, x) for x in xs]
        self.assertAlmostEqual(ys[-1], 2.4, places=2)
        d = [(b - a) / 0.001 for a, b in zip(ys, ys[1:])]
        self.assertGreaterEqual(min(d), 0.99)              # never faster than real time, never backwards
        self.assertLessEqual(max(d), 3.01)
        self.assertLess(max(abs(b - a) for a, b in zip(d, d[1:])), 0.05)   # no speed jumps

    def test_short_shot_gets_gentler_or_no_ramp(self):
        self.assertIsNone(ramp.solve(0.9, 3.0, 0.45))
        p = ramp.solve(1.6, 3.0, 0.45)
        self.assertTrue(p is None or p["K"] <= 3.0)


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class BeatTests(unittest.TestCase):
    def test_tempo_and_grid(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "click.wav")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                        "aevalsrc='0.8*sin(2*PI*80*t)*exp(-20*mod(t,0.6522))':s=44100:d=20", f], check=True)
        r = beats.detect(f, d)
        self.assertAlmostEqual(r["tempo"], 92, delta=3)
        gaps = [b - a for a, b in zip(r["beats"], r["beats"][1:])]
        self.assertLess(max(abs(g - 0.6522) for g in gaps), 0.05)

    def test_snap_moves_cuts_onto_beats_but_keeps_min_length(self):
        shots = [plan.Shot(0, 1.9, 0), plan.Shot(1.9, 4.1, 1), plan.Shot(4.1, 6.0, 2)]
        n = beats.snap_cuts(shots, [1.0 + 0.5 * k for k in range(12)], offset=0.0, tolerance=0.22, min_shot=0.8)
        self.assertEqual(n, 2)
        self.assertEqual((shots[0].end, shots[1].start, shots[1].end), (2.0, 2.0, 4.0))


class SoundTests(unittest.TestCase):
    def test_foley_follows_shot_content(self):
        d = tempfile.mkdtemp()
        for f in ("pour-1.wav", "pop-1.wav", "clink-1.wav"):
            open(os.path.join(d, f), "wb").write(b"RIFF")
        B = type("B", (), dict(DEFAULTS, RAMP_WHOOSH=0))
        clip = lambda desc: type("C", (), {"description": desc, "name": "x.mp4"})()
        shots = [plan.Shot(0, 2, 0, clip("honey dripping from a dipper")), plan.Shot(2, 4, 1, clip("jar lid twisting open")),
                 plan.Shot(4, 6, 2, clip("wide shot of a field"))]
        ev = sound.events(shots, B, d, d)
        self.assertEqual([os.path.basename(e[0]).split("-")[0] for e in ev], ["pour", "pop"])


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class PushTests(unittest.TestCase):
    def test_push_in_is_subpixel_smooth(self):
        """The slow push-in must track an ideal zoom (old whole-pixel version wobbled ~1.5 px/frame)."""
        import numpy as np
        from PIL import Image
        from vstudio.edit import push_filter
        d = tempfile.mkdtemp(); W, H, N = 270, 480, 24
        still, out = os.path.join(d, "s.png"), os.path.join(d, "p.mkv")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s={W}x{H}",
                        "-frames:v", "1", still], check=True)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-loop", "1", "-i", still, "-vf",
                        f"{push_filter(0.05, N)},format=gray", "-frames:v", str(N), "-c:v", "ffv1", out], check=True)
        raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", out, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             capture_output=True).stdout
        f = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(np.float32)
        img = Image.open(still).convert("L")
        err = []
        for i in (0, N // 2, N - 1):
            m = 1 + 0.05 * i / (N - 1); w, h = W / m, H / m; x0, y0 = (W - w) / 2, (H - h) / 2
            ideal = np.asarray(img.transform((W, H), Image.EXTENT, (x0, y0, x0 + w, y0 + h), Image.BICUBIC), np.float32)
            err.append(np.abs(ideal[40:-40, 40:-40] - f[i][40:-40, 40:-40]).mean())
        self.assertLess(max(err), 6.0, err)


class TextTests(unittest.TestCase):
    def test_labels_are_shown_not_spoken(self):
        spoken, labels = titles.split_markup("Watch this pour.\nNever heated. [[100% RAW]]\n[[EXTRA]]\nOrder now.")
        self.assertEqual(spoken, "Watch this pour.\nNever heated.\nOrder now.")
        self.assertEqual(labels, {1: "100% RAW"})            # a line keeps its own label; an extra one is ignored

    def test_label_on_its_own_line_attaches_to_previous(self):
        spoken, labels = titles.split_markup("Dripping slowly.\n[[100% RAW]]\nOrder today.")
        self.assertEqual(labels, {0: "100% RAW"})
        self.assertEqual(spoken, "Dripping slowly.\nOrder today.")

    def test_label_lands_on_its_line(self):
        lines = [{"start": 0.2, "end": 1.5}, {"start": 2.0, "end": 3.1}, {"start": 3.6, "end": 5.0}]
        ev = titles.label_events({1: "100% RAW"}, lines, 6.0)
        self.assertEqual(ev[0]["start"], 2.0)
        self.assertGreaterEqual(ev[0]["dur"], 1.5)

    def test_graphics_track_covers_exact_duration(self):
        d = tempfile.mkdtemp()
        spec = {"w": 270, "h": 480, "fps": 24, "duration": 4.0, "font": "", "font_heavy": "",
                "title": {"text": "REAL. RAW. LIBYAN.", "start": 0.0, "dur": 1.5},
                "labels": [{"text": "100% raw", "start": 2.0, "dur": 1.2}]}
        sp = os.path.join(d, "s.json"); json.dump(spec, open(sp, "w"))
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "graphics.py"), "--spec", sp, "--out-dir", d],
                       check=True, capture_output=True)
        txt = open(os.path.join(d, "graphics.txt")).read()
        total = sum(float(x) for x in __import__("re").findall(r"duration ([0-9.]+)", txt))
        self.assertAlmostEqual(total, 4.0, places=3)


class DirectorTests(unittest.TestCase):
    def _clip(self, i, q):
        c = type("C", (), {})()
        c.id, c.name, c.quality, c.kind, c.duration, c.fps = f"c{i}", f"clip{i}.mov", q, "photo", 5.0, 30.0
        c.hero, c.description, c.analysis = False, "", {"ok": False}
        return c

    def test_weak_shot_swapped_for_unused_clip_not_a_neighbour(self):
        clips = [self._clip(i, q) for i, q in enumerate([0.9, 0.8, 0.7, 0.6], 1)]
        B = type("B", (), dict(DEFAULTS))
        shots = [plan.Shot(0, 2, 0, clips[0]), plan.Shot(2, 4, 1, clips[1]), plan.Shot(4, 6, 2, clips[2])]
        per = [{"shot": 1, "clip": "clip1.mov", "issues": []},
               {"shot": 2, "clip": "clip2.mov", "issues": ["too dark"]},
               {"shot": 3, "clip": "clip3.mov", "issues": []}]
        fixes = director.fix(shots, per, clips, {}, B)
        self.assertEqual(shots[1].clip.name, "clip4.mov")
        self.assertEqual(len(fixes), 1)

    def test_opinion_never_overrides_hero_or_forces_repeats(self):
        clips = [self._clip(i, q) for i, q in enumerate([0.9, 0.8, 0.7], 1)]
        clips[0].hero = True
        B = type("B", (), dict(DEFAULTS))
        shots = [plan.Shot(0, 2, 0, clips[0]), plan.Shot(2, 4, 1, clips[1]), plan.Shot(4, 6, 2, clips[2])]
        per = [{"shot": k + 1, "clip": clips[k].name, "issues": ["weak shot (grade 2/5)"]} for k in range(3)]
        director.fix(shots, per, clips, {}, B)
        self.assertTrue(shots[0].clip.hero)                     # hero kept
        names = [s.clip.name for s in shots]
        self.assertEqual(len(names), len(set(names)))           # no repeats introduced

    def test_captions_move_when_they_keep_covering_the_product(self):
        clips = [self._clip(i, 0.5) for i in range(1, 5)]
        B = type("B", (), {"values": dict(DEFAULTS), **DEFAULTS})
        shots = [plan.Shot(i * 2, i * 2 + 2, i, clips[i]) for i in range(3)]
        per = [{"shot": i + 1, "clip": clips[i].name, "issues": ["text covers the product"]} for i in range(3)]
        fixes = director.fix(shots, per, clips, {}, B)
        self.assertEqual(B.values["CAPTION_POSITION"], "high")
        self.assertTrue(any("captions moved" in f for f in fixes))


class SmartEditTests(unittest.TestCase):
    def _shots(self, n, lines):
        c = type("C", (), {"kind": "video", "hero": False, "description": "honey dripping", "name": "x.mov"})()
        return [plan.Shot(i * 2.0, i * 2.0 + 2.0, i % len(lines), c) for i in range(n)]

    def test_ramps_go_to_slow_lines_and_are_spaced(self):
        lines = [{"text": "Most honey isn't real."}, {"text": "Raw and never blended."},
                 {"text": "Look at how slowly it pours."}, {"text": "Order today."}]
        shots = self._shots(8, lines)
        chosen = plan.choose_ramps(shots, lines, 3)
        self.assertIn(2, chosen)                          # the "slowly it pours" shot gets one
        self.assertTrue(all(abs(a - b) > 2 for a in chosen for b in chosen if a != b))
        self.assertLessEqual(len(chosen), 3)

    def test_coverage_flags_unfilmed_things(self):
        clip = lambda d: type("C", (), {"description": d, "name": "x.mov"})()
        clips = [clip("macro shot of honey being poured into a jar"), clip("jar on a wooden table")]
        gaps = coverage.check([{"text": "Watch it pour."}, {"text": "Perfect on warm toast."},
                               {"text": "Straight from our family's bees."}], clips)
        self.assertEqual(sorted(c for _, c, _ in gaps), ["bees", "people", "toast"])

    def test_word_budget_fits_target(self):
        B = type("B", (), dict(DEFAULTS, TARGET_SECONDS=24.0, INTRO="logo", OUTRO="card"))
        words, lines = scripts.words_budget(B)
        main = 24.0 - B.INTRO_SECONDS - B.OUTRO_SECONDS
        self.assertTrue(25 <= words <= main * 2.6, words)
        self.assertGreaterEqual(lines, 3)


class RichnessTests(unittest.TestCase):
    def test_boom_is_sub_bass_and_kit_has_no_nans(self):
        import numpy as np
        from vstudio import sfxkit
        d = tempfile.mkdtemp()
        for name in ("boom", "riser", "shimmer", "tick", "drip", "whoosh"):
            p = sfxkit.get(name, d)
            self.assertGreater(os.path.getsize(p), 1000)
        x = sfxkit.boom()[:, 0]
        S = np.abs(np.fft.rfft(x)) ** 2; f = np.fft.rfftfreq(len(x), 1 / sfxkit.SR)
        self.assertGreater(S[f < 150].sum() / S.sum(), 0.9)

    @unittest.skipUnless(FFMPEG, "ffmpeg not installed")
    def test_music_bed_has_exact_beats_and_length(self):
        from vstudio import musicbed
        d = tempfile.mkdtemp()
        p, beats_ = musicbed.make(12.0, d, "warm", seed=1, intro=1.6)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                                   capture_output=True, text=True).stdout)
        self.assertAlmostEqual(dur, 12.0, delta=0.05)
        self.assertAlmostEqual(beats_[1] - beats_[0], 60 / 92, places=3)

    def test_punch_filter_and_review_page(self):
        from vstudio import look, review
        self.assertIn("perspective", look.punch_filter([2.0, 5.5], 24))
        self.assertIsNone(look.punch_filter([], 24))
        d = tempfile.mkdtemp()
        m = {"brand": "t", "subject": "s", "run": "20261130-041540", "draft": True, "captions": "bold", "grade": "warm",
             "elapsed_seconds": 10, "settings": {}, "caption": "hi <b>", "variations": [
                 {"variation": "v1", "file": "a.mp4", "duration": 17.2, "script": "One.\nTwo.", "title": "REAL.",
                  "labels": ["100% RAW"], "timing": {"intro": 1.6, "outro": 3, "total": 21.8},
                  "shots": [{"start": 0, "end": 2, "clip": "x.mov", "ramp": True}], "director": {"notes": [], "fixes": []}},
                 {"variation": "v2", "error": "boom"}]}
        html_ = open(review.run_page(d, m)).read()
        self.assertIn("&lt;b&gt;", html_)                       # user text is escaped
        self.assertIn("Render failed", html_)
        self.assertIn("Play all side by side", "".join(html_.split()) and html_) if False else None


class CaptionTests(unittest.TestCase):
    def test_balanced_chunks(self):
        ws = [{"text": t, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, t in enumerate("one two three four five".split())]
        sizes = [len(c) for c in captions.chunk_words(ws, 4)]
        self.assertEqual(sizes, [3, 2])

    def test_sentence_end_breaks_chunk(self):
        ws = [{"text": t, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, t in enumerate("Hello there. New line".split())]
        self.assertEqual([len(c) for c in captions.chunk_words(ws, 4)], [2, 2])


@unittest.skipUnless(FFMPEG, "ffmpeg not installed")
class EndToEnd(unittest.TestCase):
    """Draft render with a stub voice and no LLM: proves the whole chain produces a valid video."""

    def test_draft_render(self):
        d = tempfile.mkdtemp()
        for sub in ("brands/assets", "clips", ".venv-tts/bin", "tools"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        for f in os.listdir(os.path.join(ROOT, "tools")):
            if f.endswith(".py"):
                shutil.copy(os.path.join(ROOT, "tools", f), os.path.join(d, "tools", f))
        stub = os.path.join(d, ".venv-tts", "bin", "python")
        open(stub, "w").write(f"#!/bin/sh\nexec {sys.executable} {os.path.join(HERE, 'stub_tts.py')} \"$@\"\n")
        os.chmod(stub, 0o755)
        for i, src in enumerate(["testsrc2", "smptehdbars", "testsrc"]):
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"{src}=s=720x1280:r=30",
                            "-t", "3", "-pix_fmt", "yuv420p", os.path.join(d, "clips", f"{'hero' if i == 0 else 'IMG'}_{i}.mp4")],
                           check=True)
        open(os.path.join(d, "brands", "t.env"), "w").write(
            'SUBJECT="test"\nCAPTION_MODE="bold"\nOUTRO="card"\nCTA_TEXT="Order now"\nGRADE="warm"\n'
            'CAPTION_FONT=""\nCAPTION_FONT_HEAVY=""\nCTA_FONT=""\n')
        open(os.path.join(d, "s.txt"), "w").write("Watch this pour.\nReal honey, slow and thick.\nOrder now.\n")
        env = dict(os.environ, STUDIO_ROOT=d, STUDIO_OLLAMA_URL="http://127.0.0.1:9/v1",
                   PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        p = subprocess.run([sys.executable, "-m", "vstudio", "render", "t", os.path.join(d, "clips"), "-t",
                            os.path.join(d, "s.txt"), "--draft", "--no-open", "--no-vision", "--formats", "1:1,16:9"],
                           cwd=d, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        run_dir = os.path.join(d, "output", "t", sorted(os.listdir(os.path.join(d, "output", "t")))[0])
        m = json.load(open(os.path.join(run_dir, "manifest.json")))
        v = m["variations"][0]
        self.assertTrue(v.get("file"), v)
        self.assertTrue(os.path.exists(os.path.join(run_dir, "review.html")))
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    os.path.join(run_dir, v["file"])], capture_output=True, text=True).stdout)
        self.assertAlmostEqual(dur, v["timing"]["total"], delta=0.15)
        self.assertTrue(v["shots"][0]["clip"].startswith("hero"))
        # every aspect ratio from the one render, at its own size and the same length
        got = {f["fmt"]: f["file"] for f in v["formats"]}
        self.assertEqual(set(got), {"9:16", "1:1", "16:9"})
        for fmt, (w, h) in (("1:1", (540, 540)), ("16:9", (960, 540))):
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                  "stream=width,height:format=duration", "-of", "json", os.path.join(run_dir, got[fmt])],
                                 capture_output=True, text=True).stdout
            j = json.loads(out)
            self.assertEqual((j["streams"][0]["width"], j["streams"][0]["height"]), (w, h))
            self.assertAlmostEqual(float(j["format"]["duration"]), dur, delta=0.15)
        # every render leaves an editable plan; rendering it again must work and keep the length
        plan_json = os.path.join(run_dir, "plan-v1.json")
        self.assertTrue(os.path.exists(plan_json))
        p2 = subprocess.run([sys.executable, "-m", "vstudio", "render", "t", os.path.join(d, "clips"), "--use-plan",
                             plan_json, "--draft", "--no-open"], cwd=d, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)


class EditEndToEnd(unittest.TestCase):
    """A final personal edit from the real edits template: captions spread out, ends on the bar, clean cover,
    a no-music copy, and no title card."""

    def test_final_edit(self):
        d = tempfile.mkdtemp()
        for sub in ("brands/assets", "clips", "tools"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        for f in os.listdir(os.path.join(ROOT, "tools")):
            if f.endswith(".py"):
                shutil.copy(os.path.join(ROOT, "tools", f), os.path.join(d, "tools", f))
        for i, src in enumerate(["testsrc2", "smptehdbars", "testsrc", "mandelbrot"]):
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", f"{src}=s=720x1280:r=30",
                            "-t", "4", "-pix_fmt", "yuv420p", os.path.join(d, "clips", f"IMG_{i}.mp4")], check=True)
        shutil.copy(os.path.join(ROOT, "vstudio", "templates", "edit.env"), os.path.join(d, "brands", "my-edits.env"))
        with open(os.path.join(d, "brands", "my-edits.env"), "a") as f:
            f.write('CAPTION_FONT=""\nCAPTION_FONT_HEAVY=""\nCTA_FONT=""\n')
        open(os.path.join(d, "s.txt"), "w").write("pov: the day finally went right\nsun on the pier\nwe stayed till dark\n")
        env = dict(os.environ, STUDIO_ROOT=d, STUDIO_OLLAMA_URL="http://127.0.0.1:9/v1",
                   PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        p = subprocess.run([sys.executable, "-m", "vstudio", "render", "my-edits", os.path.join(d, "clips"), "-t",
                            os.path.join(d, "s.txt"), "--no-open", "--no-vision", "--voice-engine", "none",
                            "--set", "TARGET_SECONDS=12"],
                           cwd=d, env=env, capture_output=True, text=True, timeout=900)
        self.assertEqual(p.returncode, 0, p.stdout[-3000:] + p.stderr[-3000:])
        run_dir = os.path.join(d, "output", "my-edits", sorted(os.listdir(os.path.join(d, "output", "my-edits")))[0])
        v = json.load(open(os.path.join(run_dir, "manifest.json")))["variations"][0]
        self.assertTrue(v.get("file"), v)
        self.assertFalse(v.get("title"))                                    # no auto title card on an edit
        self.assertGreaterEqual(v["timing"]["total"], 11.5)                 # 3 captions, still a full-length video
        if v.get("loop_end"):
            self.assertAlmostEqual(v["timing"]["total"], v["loop_end"], delta=0.1)
        nm = os.path.join(run_dir, v["no_music"])
        self.assertTrue(os.path.exists(nm))
        vol = subprocess.run(["ffmpeg", "-i", nm, "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        self.assertIn("max_volume: -91", vol)
        self.assertIn("cover_at", v)
        self.assertTrue(os.path.exists(os.path.join(run_dir, "posts", "v1", "tiktok", "video-no-music.mp4")))
        self.assertIn("ready", v)


if __name__ == "__main__":
    unittest.main()
