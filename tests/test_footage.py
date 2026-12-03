"""Footage smarts: subject-aware framing, the clips' own sound and speech, story order by capture time."""
import os
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import framing, natsound, story            # noqa: E402
from vstudio.assets import Clip, parse_time            # noqa: E402
from vstudio.plan import Shot                          # noqa: E402

HAS_FF = bool(__import__("shutil").which("ffmpeg"))


def clip(name, taken=0.0, dur=10.0, kind="video", w=1920, h=1080, path=None):
    return Clip(path=path or f"/x/{name}", name=name, kind=kind, hero=False, duration=dur, width=w, height=h, fps=30,
                id=name, taken=taken)


def brand(**kw):
    v = {"SMART_CROP": "on", "NAT_SOUND": "auto", "NAT_MAX": 2, "ALIGN_MODEL": "small", "STORY_ORDER": "time"}
    v.update(kw)
    return types.SimpleNamespace(**v)


class Framing(unittest.TestCase):
    def test_slack(self):
        self.assertAlmostEqual(framing.slack(1920, 1080, 1080, 1920), 0.316, places=3)
        self.assertGreaterEqual(framing.slack(1080, 1920, 1080, 1920), 0.99)

    def test_subject_on_the_right_moves_the_crop_right(self):
        v = framing.slack(1920, 1080, 1080, 1920)
        a, b = framing.plan([0.75] * 6, v)
        self.assertGreater(a, 0.8)
        self.assertEqual(a, b)                                  # still subject: holds

    def test_moving_subject_pans_capped(self):
        v = framing.slack(1920, 1080, 1080, 1920)
        a, b = framing.plan([0.2, 0.25, 0.3, 0.7, 0.75, 0.8], v)
        self.assertLess(a, b)
        self.assertLessEqual(b - a, framing.MAX_PAN + 1e-9)

    def test_small_drift_holds(self):
        v = framing.slack(1920, 1080, 1080, 1920)
        a, b = framing.plan([0.5, 0.51, 0.52, 0.5, 0.51, 0.52], v)
        self.assertEqual(a, b)

    def test_no_slack_no_crop(self):
        self.assertIsNone(framing.plan([0.9] * 6, 1.0))

    def test_detail_x_finds_detail(self):
        f = np.zeros((90, 160), np.uint8)
        f[30:60, 120:150] = (np.indices((30, 30)).sum(0) % 2 * 255).astype(np.uint8)   # a checkerboard on the right
        self.assertGreater(framing.detail_x(f), 0.6)

    def test_crop_filter(self):
        self.assertEqual(framing.crop_filter(1080, 1920, None, 2), "crop=1080:1920")
        self.assertIn("0.8000", framing.crop_filter(1080, 1920, (0.8, 0.8), 2))
        self.assertIn("cos", framing.crop_filter(1080, 1920, (0.2, 0.6), 2))

    @unittest.skipUnless(HAS_FF, "needs ffmpeg")
    def test_real_clip_subject_right(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "wide.mp4")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=2:r=24",
                        "-f", "lavfi", "-i", "testsrc2=s=240x240:d=2:r=24", "-filter_complex", "[0][1]overlay=x=960:y=240",
                        "-pix_fmt", "yuv420p", p], check=True)
        c = clip("wide.mp4", dur=2.0, w=1280, h=720, path=p)
        a, b = framing.shot_crop(c, 0.0, 2.0, 540, 960, os.path.join(d, "cache"))
        self.assertGreater(a, 0.75)
        self.assertEqual(framing.shot_crop(c, 0.0, 2.0, 540, 960, os.path.join(d, "cache")), (a, b))   # cached

    def test_apply_skips_off_and_tall(self):
        sh = Shot(0, 2, 0, clip=clip("tall", w=1080, h=1920))
        self.assertEqual(framing.apply([sh], brand(SMART_CROP="off"), 1080, 1920, None), 0)
        self.assertEqual(framing.apply([sh], brand(), 1080, 1920, None), 0)
        self.assertIsNone(sh.crop)


class NatSound(unittest.TestCase):
    def test_window_peak_and_usual(self):
        db = np.full(200, -50.0)                                 # 10 s of quiet
        db[100:110] = -12.0                                      # a loud half-second at 5 s
        self.assertGreater(natsound.window_peak(db, 4.5, 1.5), -20)
        self.assertLess(natsound.window_peak(db, 0.0, 2.0), -45)
        self.assertEqual(natsound.usual(db), -50.0)

    def test_fit_speech_starts_the_phrase_after_the_cut(self):
        words = [{"text": t, "start": s, "end": s + 0.3} for t, s in (("no", 3.0), ("way", 3.4), ("look", 3.8), ("at", 4.2), ("this", 4.5))]
        src_in, inside = natsound.fit_speech(words, 3.2, 2.0, 10.0)       # the cut would clip "no"
        self.assertAlmostEqual(src_in, 2.85)
        self.assertEqual([w["text"] for w in inside], ["no", "way", "look", "at", "this"])
        self.assertEqual(natsound.fit_speech([], 3.2, 2.0, 10.0), (3.2, []))

    def test_caption_words_step_aside(self):
        written = [{"text": "pov:", "start": 0.2, "end": 0.5}, {"text": "later", "start": 6.1, "end": 6.4}]
        ev = [{"start": 6.0, "dur": 2.0, "speech": [{"text": "no", "start": 6.2, "end": 6.4}, {"text": "way", "start": 6.5, "end": 6.8}]}]
        out = natsound.caption_words(written, ev)
        self.assertEqual([w["text"] for w in out], ["pov:", "no", "way"])

    def test_duck_expr(self):
        e = natsound.duck_expr([{"start": 2.0, "dur": 1.0}], 0.0)
        self.assertIn("1.750", e)
        self.assertEqual(natsound.duck_expr([], 0.0), "1")

    def _ctx(self, d):
        return types.SimpleNamespace(cache=os.path.join(d, "cache"), py=sys.executable, root=ROOT)

    @unittest.skipUnless(HAS_FF, "needs ffmpeg")
    def test_choose_finds_a_sound_moment_not_the_hook(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.mp4")
        # quiet room tone, a loud burst at 5-5.6 s
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=10:r=24",
                        "-f", "lavfi", "-i", "anoisesrc=d=10:a=0.003", "-f", "lavfi", "-i", "sine=f=500:d=0.6",
                        "-filter_complex", "[2]adelay=5000|5000,volume=4[b];[1][b]amix=inputs=2:normalize=0[a]",
                        "-map", "0:v", "-map", "[a]", "-pix_fmt", "yuv420p", "-c:a", "aac", p], check=True)
        c = clip("a.mp4", path=p)
        shots = [Shot(0, 2, 0, clip=c, src_in=0.0), Shot(2, 4, 1, clip=c, src_in=2.5),
                 Shot(4, 6, 1, clip=c, src_in=4.5), Shot(6, 8, 2, clip=c, src_in=8.0)]
        natsound._WHISPER[sys.executable] = False               # no speech model in CI
        ev = natsound.choose(shots, brand(), self._ctx(d), hook_end=1.5)
        self.assertEqual([e["i"] for e in ev], [2])
        self.assertEqual(ev[0]["why"], "sound")
        self.assertEqual(natsound.choose(shots, brand(), self._ctx(d), voiced=True), [])       # never over a voiceover
        self.assertEqual(natsound.choose(shots, brand(NAT_SOUND="off"), self._ctx(d)), [])
        slow = [Shot(4, 6, 1, clip=c, src_in=4.5, slow=2.0)]
        self.assertEqual(natsound.choose(slow, brand(), self._ctx(d)), [])                    # out of sync if slowed

    def test_still_valid(self):
        c = clip("a")
        shots = [Shot(0, 2, 0, clip=c, src_in=1.0)]
        ev = [{"i": 0, "clip": c.path, "src_in": 1.0, "start": 0}]
        self.assertEqual(natsound.still_valid(ev, shots), ev)
        shots[0].src_in = 2.0
        self.assertEqual(natsound.still_valid(ev, shots), [])


class Story(unittest.TestCase):
    def test_reorders_by_capture_time_keeping_the_opener(self):
        hook, a, b, c = clip("hook", 50), clip("morning", 10), clip("noon", 20), clip("night", 30)
        shots = [Shot(0, 2, 0, clip=hook), Shot(2, 4, 0, clip=c), Shot(4, 6, 0, clip=a), Shot(6, 8, 0, clip=b)]
        self.assertEqual(story.chrono(shots), 3)
        self.assertEqual([s.clip.name for s in shots], ["hook", "morning", "noon", "night"])

    def test_same_clip_not_back_to_back(self):
        a, b = clip("a", 10), clip("b", 20)
        shots = [Shot(0, 2, 0, clip=clip("h", 99)), Shot(2, 4, 0, clip=b, src_in=1), Shot(4, 6, 0, clip=a, src_in=1),
                 Shot(6, 8, 0, clip=a, src_in=4), Shot(8, 9, 0, clip=b, src_in=5)]
        story.chrono(shots)
        names = [s.clip.name for s in shots[1:]]
        self.assertEqual(names, ["a", "b", "a", "b"])
        self.assertTrue(all(x != y for x, y in zip(names, names[1:])))

    def test_unknown_times_leave_it(self):
        shots = [Shot(0, 2, 0, clip=clip("h", 1)), Shot(2, 4, 0, clip=clip("x", 0)), Shot(4, 6, 0, clip=clip("y", 5))]
        self.assertEqual(story.chrono(shots), 0)

    def test_clip_too_short_for_its_new_slot_leaves_it(self):
        short = clip("short", 10, dur=1.0)
        shots = [Shot(0, 2, 0, clip=clip("h", 1)), Shot(2, 6, 0, clip=clip("long", 20)), Shot(6, 7, 0, clip=short)]
        self.assertEqual(story.chrono(shots), 0)
        self.assertEqual(shots[1].clip.name, "long")

    def test_ramps_stay_put(self):
        a, b, r = clip("a", 30), clip("b", 10), clip("r", 5)
        shots = [Shot(0, 2, 0, clip=clip("h", 1)), Shot(2, 4, 0, clip=a), Shot(4, 6, 0, clip=r, ramp={"L_in": 1}),
                 Shot(6, 8, 0, clip=b)]
        story.chrono(shots)
        self.assertEqual([s.clip.name for s in shots], ["h", "b", "r", "a"])


class CaptureTime(unittest.TestCase):
    def test_formats(self):
        t = parse_time("2026-07-14T18:22:05.000000Z")
        self.assertEqual(parse_time("2026-07-14T19:22:05+0100"), t)
        self.assertEqual(parse_time("2026:07:14 18:22:05"), t)
        self.assertEqual(parse_time(""), 0.0)
        self.assertEqual(parse_time("1970-01-01T00:00:00Z"), 0.0)
        self.assertEqual(parse_time("garbage"), 0.0)

    @unittest.skipUnless(HAS_FF, "needs ffmpeg")
    def test_scan_reads_creation_time(self):
        from vstudio.assets import scan
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "c"))
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=720x1280:d=1:r=24",
                        "-metadata", "creation_time=2026-07-14T18:22:05Z", "-pix_fmt", "yuv420p",
                        os.path.join(d, "c", "a.mp4")], check=True)

        class Log:
            def write(self, *_):
                pass
        clips, _ = scan(os.path.join(d, "c"), d, types.SimpleNamespace(PHOTO_SECONDS=3.0, MIN_CLIP_SECONDS=0.5), Log())
        self.assertEqual(clips[0].taken, parse_time("2026-07-14T18:22:05Z"))


@unittest.skipUnless(HAS_FF, "needs ffmpeg")
class FootageEndToEnd(unittest.TestCase):
    """A final personal edit from wide clips with a subject off to the right, a loud moment in each clip and
    capture times in reverse filename order: framed on the subject, a sound moment let through, told in order."""

    def test_edit_uses_the_footage(self):
        import json
        import shutil
        d = tempfile.mkdtemp()
        for sub in ("brands/assets", "clips", "tools"):
            os.makedirs(os.path.join(d, sub))
        for f in os.listdir(os.path.join(ROOT, "tools")):
            if f.endswith(".py"):
                shutil.copy(os.path.join(ROOT, "tools", f), os.path.join(d, "tools", f))
        for i, src in enumerate(["testsrc2", "smptehdbars", "testsrc", "rgbtestsrc"]):
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                            "-f", "lavfi", "-i", "color=c=0x202830:s=1280x720:d=6:r=30",
                            "-f", "lavfi", "-i", "anoisesrc=d=6:a=0.003", "-f", "lavfi", "-i", f"sine=f={400 + i * 100}:d=0.8",
                            "-f", "lavfi", "-i", f"{src}=s=300x300:d=6:r=30",
                            "-filter_complex", f"[0][3]overlay=x={880 + i * 15}:y=210[v];"
                                               f"[2]adelay={1500 + i * 700}|{1500 + i * 700},volume=4[b];[1][b]amix=inputs=2:normalize=0[a]",
                            "-map", "[v]", "-map", "[a]", "-metadata", f"creation_time=2026-07-14T1{8 - i}:00:00Z",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(d, "clips", f"IMG_{i}.mp4")], check=True)
        shutil.copy(os.path.join(ROOT, "vstudio", "templates", "edit.env"), os.path.join(d, "brands", "my-edits.env"))
        with open(os.path.join(d, "brands", "my-edits.env"), "a") as f:
            f.write('CAPTION_FONT=""\nCAPTION_FONT_HEAVY=""\nCTA_FONT=""\n')
        open(os.path.join(d, "s.txt"), "w").write("pov: the day finally went right\nsun on the pier\nwe stayed till dark\n")
        env = dict(os.environ, STUDIO_ROOT=d, STUDIO_OLLAMA_URL="http://127.0.0.1:9/v1",
                   PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
        p = subprocess.run([sys.executable, "-m", "vstudio", "render", "my-edits", os.path.join(d, "clips"), "-t",
                            os.path.join(d, "s.txt"), "--no-open", "--no-vision", "--voice-engine", "none",
                            "--set", "TARGET_SECONDS=12"], cwd=d, env=env, capture_output=True, text=True, timeout=900)
        self.assertEqual(p.returncode, 0, p.stdout[-3000:] + p.stderr[-3000:])
        out = os.path.join(d, "output", "my-edits")
        run_dir = os.path.join(out, sorted(os.listdir(out))[0])
        v = json.load(open(os.path.join(run_dir, "manifest.json")))["variations"][0]
        self.assertTrue(v.get("file"), v)
        self.assertGreater(v.get("framed", 0), 0)                       # the subject is off-centre in every clip
        self.assertTrue(v.get("nat_sound"))                              # a loud moment came through
        ev = v["nat_sound"][0]
        self.assertGreaterEqual(ev["start"], 0.5)                        # never over the hook caption
        self.assertGreater(v.get("story_order", 0), 0)                   # IMG_3 was filmed first, IMG_0 last
        taken = [int(s["clip"][4]) for s in v["shots"][1:]]              # (the director may still swap a weak shot)
        inversions = sum(1 for i in range(len(taken)) for j in range(i + 1, len(taken)) if taken[i] < taken[j])
        self.assertLessEqual(inversions, len(taken) // 2, taken)


if __name__ == "__main__":
    unittest.main()
