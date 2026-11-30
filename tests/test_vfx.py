"""VFX: depth camera, focus, relight, lens, transitions, RIFE plumbing, look presets."""
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import vfx                                    # noqa: E402
from vstudio.config import load_brand                      # noqa: E402

try:
    import cv2  # noqa: F401
    import numpy as np
    HAVE_CV = True
except ImportError:                                        # vfx extras not installed: skip the pixel tests
    HAVE_CV = False
FFMPEG = shutil.which("ffmpeg") is not None


def brand_root(env):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    with open(os.path.join(d, "brands", "t.env"), "w") as f:
        f.write('SUBJECT="s"\n' + env)
    return d


def shot(name="IMG_1.mp4", start=0.0, end=2.0, slow=1.0, ramp=None):
    return types.SimpleNamespace(clip=types.SimpleNamespace(name=name), start=start, end=end, slow=slow, ramp=ramp,
                                 dur=end - start)


class Planning(unittest.TestCase):
    def test_rife_factor(self):
        self.assertEqual(vfx.rife_factor(1.0, 30, 24), 1)        # no slow-mo needed
        self.assertEqual(vfx.rife_factor(2.0, 30, 24), 2)        # 30fps at half speed → 15fps → ×2
        self.assertEqual(vfx.rife_factor(3.0, 30, 24), 4)
        self.assertEqual(vfx.rife_factor(5.0, 60, 24), 2)        # HFR sources need less
        self.assertEqual(vfx.rife_factor(40.0, 24, 24), 8)       # capped

    def test_transitions_are_spread_and_avoid_title(self):
        b = load_brand(brand_root('TRANSITION_MAX="2"\n'), "t")
        shots = [shot(start=i * 1.5, end=(i + 1) * 1.5) for i in range(8)]
        picked = vfx.choose_transitions(shots, b, {"title": {"start": 0, "dur": 2.0}})
        self.assertEqual(len(picked), 2)
        self.assertTrue(all(t > 2.0 for t, _ in picked))
        self.assertEqual([k for _, k in picked], ["whip", "zoom"])
        i = next(j for j, s in enumerate(shots) if s.trans_in)
        self.assertEqual(shots[i - 1].trans_out, shots[i].trans_in)
        self.assertIsNone(shots[-1].trans_in)                    # never on the very last cut
        b2 = load_brand(brand_root('TRANSITIONS="off"\n'), "t")
        self.assertEqual(vfx.choose_transitions(shots, b2), [])
        self.assertTrue(all(s.trans_in is None and s.trans_out is None for s in shots))

    def test_look_preset_fills_only_unset(self):
        b = load_brand(brand_root('LOOK="noir"\nGLOW="0.1"\n'), "t")
        self.assertEqual(b.GRADE, "noir")                        # from the preset (film-engine noir)
        self.assertAlmostEqual(b.GLOW, 0.1)                      # the brand's own value wins
        b = load_brand(brand_root('LOOK="golden"\n'), "t", {"LOOK": "film"})
        self.assertEqual(b.GRADE, "print")                       # --look overrides the file's LOOK


@unittest.skipUnless(HAVE_CV, "opencv/numpy not installed")
class Pixels(unittest.TestCase):
    def frames(self, n=12, w=180, h=320):
        yy, xx = np.mgrid[0:h, 0:w]
        out = []
        for k in range(n):
            img = np.zeros((h, w, 3), np.uint8)
            img[..., 0] = (xx * 255 // w)
            img[..., 1] = (yy * 255 // h)
            img[(xx // 20 + yy // 20 + k) % 2 == 0, 2] = 200
            out.append(img)
        return out

    def depth(self, n=12, w=180, h=320):
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = 1 - np.sqrt(((xx - w / 2) / w) ** 2 + ((yy - h / 2) / h) ** 2) * 2      # centre near, edges far
        return [np.clip(d, 0, 1)] * n

    def test_all_off_is_identity(self):
        b = load_brand(brand_root('CAMERA_3D="0"\nDOF="0"\nRELIGHT="0"\nLENS="0"\nFLARE="0"\n'), "t")
        fr = self.frames()
        S = vfx.Shot(fr, None, shot(), b, 0)
        out = S.frame(3, fr[3])
        self.assertLess(np.abs(out.astype(int) - fr[3].astype(int)).mean(), 1.0)

    def test_dolly_pushes_the_near_subject_more_than_the_background(self):
        b = load_brand(brand_root('DOF="0"\nRELIGHT="0"\nLENS="0"\nFLARE="0"\nCAMERA_3D="1.5"\n'), "t")
        fr, d = self.frames(), self.depth()
        S = vfx.Shot(fr, d, shot(), b, 0, "model")
        self.assertEqual(S.move, "dolly")
        mx0, _ = S._camera_maps(0.0, d[0], 0)
        mx1, _ = S._camera_maps(1.0, d[-1], len(fr) - 1)
        cx = S.cx
        centre_pull = abs((mx1[160, 120] - cx) / (120 - cx)) - abs((mx0[160, 120] - cx) / (120 - cx))
        edge_pull = abs((mx1[10, 170] - cx) / (170 - cx)) - abs((mx0[10, 170] - cx) / (170 - cx))
        self.assertLess(centre_pull, edge_pull)                  # near samples from closer in = magnified more
        out = S.frame(len(fr) - 1, fr[-1])
        self.assertEqual(out.shape, fr[-1].shape)
        self.assertFalse(np.isnan(out).any())

    def test_heuristic_depth_never_drives_the_camera(self):
        b = load_brand(brand_root('CAMERA_3D="1"\n'), "t")
        S = vfx.Shot(self.frames(), self.depth(), shot(), b, 0, "heuristic")
        self.assertIsNone(S.move)

    def test_focus_relight_and_transitions_change_the_right_frames(self):
        b = load_brand(brand_root('CAMERA_3D="0"\nDOF="0.8"\nRELIGHT="0.8"\nLENS="0"\nFLARE="0"\n'), "t")
        fr, d = self.frames(), self.depth()
        sh = shot()
        sh.trans_out = "whip"
        S = vfx.Shot(fr, d, sh, b, 1, "model")
        mid = S.frame(5, fr[5]).astype(float)
        corner, centre = mid[5:30, 5:30].mean(), mid[150:170, 80:100].mean()
        src_corner, src_centre = fr[5][5:30, 5:30].mean(), fr[5][150:170, 80:100].mean()
        self.assertLess(corner / src_corner, centre / max(src_centre, 1))   # background dimmed more than subject
        last = S.frame(len(fr) - 1, fr[-1]).astype(float)
        plain = vfx.Shot(fr, d, shot(), b, 1, "model").frame(len(fr) - 1, fr[-1]).astype(float)
        self.assertGreater(np.abs(last - plain).mean(), 3)        # the whip is on the last frames only
        self.assertLess(np.abs(mid - vfx.Shot(fr, d, shot(), b, 1, "model").frame(5, fr[5])).mean(), 0.5)

    def test_depth_preprocessing_and_normalise(self):
        seen = {}

        class FakeSession:
            def run(self, _, feed):
                x = feed["pixel_values"]
                seen["shape"] = x.shape
                return [np.ones((1, x.shape[2], x.shape[3]), np.float32)]
        D = vfx.Depth.__new__(vfx.Depth)
        D.session, D.inp, D.source = FakeSession(), "pixel_values", "fake"
        out = D(np.zeros((1920, 1080, 3), np.uint8))
        self.assertEqual(out.shape, (1920, 1080))
        _, c, h, w = seen["shape"]
        self.assertEqual((c, h % 14, w % 14), (3, 0, 0))
        self.assertEqual(max(h, w), 518)
        n = vfx.normalise([np.linspace(0, 5, 100, dtype=np.float32).reshape(10, 10)])
        self.assertAlmostEqual(float(n[0].min()), 0.0)
        self.assertAlmostEqual(float(n[0].max()), 1.0)


@unittest.skipUnless(HAVE_CV and FFMPEG, "opencv/ffmpeg not installed")
class Pipeline(unittest.TestCase):
    def test_apply_caches_and_rife_plumbing(self):
        root = brand_root('VFX="on"\n')
        b = load_brand(root, "t")
        src = os.path.join(root, "s.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=24",
                        "-t", "1", "-pix_fmt", "yuv420p", src], check=True)
        log = types.SimpleNamespace(write=lambda *_: None)
        ctx = types.SimpleNamespace(cache=os.path.join(root, ".cache"), preset="veryfast", crf_shot=20, log=log)
        sh = shot()
        out = vfx.apply(src, sh, 0, b, ctx, root)
        self.assertNotEqual(out, src)
        self.assertEqual(vfx._probe(out)[2], 24)                 # same frame count
        t = os.path.getmtime(out)
        self.assertEqual(vfx.apply(src, sh, 0, b, ctx, root), out)
        self.assertEqual(os.path.getmtime(out), t)               # cached, not re-rendered
        off = load_brand(brand_root('VFX="off"\n'), "t")
        self.assertEqual(vfx.apply(src, sh, 0, off, ctx, root), src)
        # RIFE: a stand-in binary with the real CLI doubles the frames
        bindir = os.path.join(root, vfx.RIFE_DIR)
        os.makedirs(os.path.join(bindir, "rife-v4"))
        fake = os.path.join(bindir, "rife-ncnn-vulkan")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nset -e\ni=\"\"; o=\"\"; n=0\nwhile [ $# -gt 0 ]; do case $1 in -i) i=$2;; -o) o=$2;; "
                    "-n) n=$2;; esac; shift; done\nk=1; for f in \"$i\"/*.png; do for r in 1 2; do "
                    "cp \"$f\" \"$o/$(printf %08d $k).png\"; k=$((k+1)); done; done\n")
        os.chmod(fake, 0o755)
        hfr = vfx.rife_hfr(src, 0, 1, 2, 180, 320, 24, ctx, root)
        self.assertTrue(hfr and os.path.exists(hfr))
        w, h, n, fps = vfx._probe(hfr)
        self.assertEqual((w, h, n), (180, 320, 48))
        self.assertAlmostEqual(fps, 48, delta=0.1)


if __name__ == "__main__":
    unittest.main()
