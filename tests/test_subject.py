"""Subject layer: matte planning, windows where words can sit behind the subject, crop focus, and the finish
compositing (with a stand-in segmenter, so no model download is needed)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import caplooks, subject                      # noqa: E402
from vstudio.config import load_brand                      # noqa: E402

try:
    import cv2  # noqa: F401
    import numpy as np
    HAVE_CV = True
except ImportError:
    HAVE_CV = False
FFMPEG = shutil.which("ffmpeg") is not None


def brand_root(env=""):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    with open(os.path.join(d, "brands", "t.env"), "w") as f:
        f.write('SUBJECT="fashion caps"\n' + env)
    return d


class Planning(unittest.TestCase):
    def test_samples_cover_scene_edges(self):
        s = subject.plan_samples(60, 24.0, [25], sample_fps=8)
        for f in (0, 24, 25, 59):
            self.assertIn(f, s)
        self.assertTrue(all(b - a <= 3 for a, b in zip(s, s[1:])))

    def test_scenes(self):
        self.assertEqual(subject.scenes([10, 0, 30, 99], 30), [(0, 10), (10, 30)])

    @unittest.skipUnless(HAVE_CV, "numpy/cv2 not installed")
    def test_interpolate_never_blends_across_a_cut(self):
        a, b, c = (np.full((4, 4), v, np.uint8) for v in (0, 200, 100))
        out = subject.interpolate({0: a, 4: b, 5: c, 9: c}, 10, [5])
        self.assertEqual(int(out[2][0, 0]), 100)            # halfway between 0 and 200
        self.assertEqual(int(out[4][0, 0]), 200)            # last frame before the cut keeps its own matte
        self.assertEqual(int(out[5][0, 0]), 100)

    @unittest.skipUnless(HAVE_CV, "numpy/cv2 not installed")
    def test_to_matte_logits_and_empty(self):
        m = subject.to_matte(np.full((8, 8), 6.0), 4, 4)     # logits → sigmoid
        self.assertGreater(float(m.min()), 0.9)
        self.assertEqual(float(subject.to_matte(np.full((8, 8), 0.1), 4, 4).max()), 0.0)


class Windows(unittest.TestCase):
    def test_behind_only_where_words_stay_readable(self):
        fps = 10.0
        clear = [0.1] * 64                                   # subject covers 10% of every row
        blocked = [0.9] * 64
        rows = [clear] * 20 + [blocked] * 20 + [clear] * 20
        w = subject.behind_windows({"rows": rows, "fps": fps}, (0.2, 0.3), 6.0)
        self.assertEqual(w, [(0.0, 2.0), (4.0, 6.0)])

    def test_short_blips_smoothed(self):
        fps = 10.0
        rows = [[0.1] * 64] * 20 + [[0.9] * 64] * 2 + [[0.1] * 64] * 20 + [[0.9] * 64] * 30 + [[0.1] * 64] * 3
        w = subject.behind_windows({"rows": rows, "fps": fps}, (0.2, 0.3), 7.5)
        self.assertEqual(w, [(0.0, 4.2)])                    # 0.2 s "front" gap filled, 0.3 s behind blip dropped

    def test_enable_expr(self):
        self.assertEqual(subject.enable_expr([(0, 1.5)]), "between(t,0.000,1.500)")
        self.assertEqual(subject.enable_expr([]), "0")

    def test_focus_follows_subject(self):
        st = {"cy": [0.3] * 10 + [None] * 2}
        fy = subject.focus_y(st, subject.crop_frac("1:1"))
        self.assertAlmostEqual(fy, (0.3 - 0.5625 / 2) / (1 - 0.5625), places=2)
        self.assertIsNone(subject.focus_y({"cy": [None] * 10}, 0.5))
        self.assertIsNone(subject.focus_y(st, subject.crop_frac("16:9")))


class Looks(unittest.TestCase):
    def test_behind_needs_the_model(self):
        r = brand_root()
        b = load_brand(r, "t")
        with mock.patch.object(subject, "ready", return_value=False):
            self.assertNotIn("behind", caplooks.available(r, b))
            self.assertEqual(caplooks.rule_look(b, False, r)[0], "cinematic")
        with mock.patch.object(subject, "ready", return_value=True):
            self.assertIn("behind", caplooks.available(r, b))
            self.assertEqual(caplooks.rule_look(b, False, r)[0], "behind")

    def test_apply_sets_behind_and_other_looks_clear_it(self):
        b = load_brand(brand_root(), "t")
        caplooks.apply(b, "behind")
        self.assertEqual((b.CAPTION_BEHIND, b.CAPTION_MODE, b.CAPTION_POSITION), (1, "max", "high"))
        caplooks.apply(b, "pop")
        self.assertEqual(b.CAPTION_BEHIND, 0)

    def test_layer_off(self):
        b = load_brand(brand_root("SUBJECT_LAYER=off\n"), "t")
        self.assertFalse(subject.ready(ROOT, b))


class RedSubject:
    """Stand-in segmenter: red things are the subject."""
    def __init__(self, root, name):
        self.name = name

    def __call__(self, rgb):
        r, g = rgb[..., 0].astype(np.float32), rgb[..., 1].astype(np.float32)
        return ((r > 150) & (g < 90)).astype(np.float32)


@unittest.skipUnless(HAVE_CV and FFMPEG, "needs numpy, cv2 and ffmpeg")
class Compositing(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.main = os.path.join(self.d, "main.mov")
        # grey background, a red "person" 30% wide crossing the caption band, then a cut to a blue scene
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=0x404040:s=540x960:r=24:d=1.5",
                        "-f", "lavfi", "-i", "color=c=0x2040a0:s=540x960:r=24:d=1.0",
                        "-filter_complex", "[0:v]drawbox=x=190:y=120:w=160:h=700:color=0xe01010:t=fill[a];[a][1:v]concat=n=2:v=1[v]",
                        "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", self.main], check=True)

    def _ctx(self):
        from vstudio.cli import Ctx
        ctx = Ctx(ROOT, os.path.join(self.d, "out"), draft=True)
        ctx.cache = os.path.join(self.d, "cache")
        return ctx

    def test_matte_build(self):
        ctx = self._ctx()
        with mock.patch.object(subject, "Segmenter", RedSubject), \
                mock.patch.object(subject, "pick_model", return_value="isnet"):
            m = subject.build(self.main, ctx, ROOT)
        st = subject.stats(m)
        self.assertEqual(st["frames"], 60)
        self.assertEqual(st["cuts"], [36])
        self.assertAlmostEqual(st["cy"][10], (120 + 350) / 960, delta=0.05)
        self.assertIsNone(st["cy"][50])                       # nothing red after the cut
        self.assertEqual(subject.focus_y(st, 0.5) is not None, True)

    def test_finish_puts_the_subject_over_the_words(self):
        from vstudio import finish
        words = [{"text": "HELLO", "start": 0.1, "end": 0.7}, {"text": "WORLD", "start": 0.7, "end": 1.4}]
        outs = {}
        for behind in (0, 1):
            r = brand_root("INTRO=off\nOUTRO=off\nGRAIN=0\nGLOW=0\nLIGHT_LEAKS=0\nVIGNETTE=0\nFADE_IN=0\nFADE_OUT=0\n"
                           "WATERMARK=0\nBEAT_FX=0\nBEAT_PUNCH=0\nGRADE=none\nDETAIL=0\nCAPTION_COLOR=#00FF00\n")
            b = load_brand(r, "t")
            caplooks.apply(b, "behind")
            b.values["CAPTION_BEHIND"] = behind
            ctx = self._ctx()
            dst = os.path.join(self.d, f"final-{behind}.mp4")
            with mock.patch.object(subject, "Segmenter", RedSubject), \
                    mock.patch.object(subject, "pick_model", return_value="isnet"), \
                    mock.patch.object(subject, "ready", return_value=True):
                finish.finish(self.main, dst, 1, words, b, ctx, music="")
            f = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", "0.5", "-i", dst, "-frames:v", "1",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
            outs[behind] = np.frombuffer(f, np.uint8).reshape(960, 540, 3).astype(int)
        band = slice(int(960 * 0.12), int(960 * 0.36))
        green_front = (outs[0][band, 200:340, 1] > 180).sum()
        green_behind = (outs[1][band, 200:340, 1] > 180).sum()
        self.assertGreater(green_front, 50)                   # the words cross the red subject…
        self.assertLess(green_behind, green_front * 0.2)      # …and with the subject layer they go behind it
        outside = np.abs(outs[0][band, :150] - outs[1][band, :150]).mean()
        self.assertLess(outside, 6)                           # nothing else changes


if __name__ == "__main__":
    unittest.main()
