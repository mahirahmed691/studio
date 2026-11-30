"""Picture: film look engine, detail, beat hits, HDR tone-mapping, colour tagging."""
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

from vstudio import filmlook, look                          # noqa: E402
from vstudio.config import load_brand                       # noqa: E402
from vstudio.util import TAGS, TO_YUV, tonemap_filters      # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
except ImportError:                                          # pragma: no cover
    np = None


def brand(env=""):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    with open(os.path.join(d, "brands", "t.env"), "w") as f:
        f.write('SUBJECT="s"\n' + env)
    return load_brand(d, "t")


def runs(vf, extra_in=()):
    p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", *extra_in, "-f", "lavfi", "-i",
                        "testsrc2=s=320x568:r=24:d=1", "-vf", vf, "-f", "null", "-"], capture_output=True, text=True)
    return p.returncode == 0, p.stderr


@unittest.skipIf(np is None, "numpy missing")
class FilmLooks(unittest.TestCase):
    def test_every_look_is_monotonic_keeps_white_and_natural_is_neutral(self):
        grey = np.linspace(0, 1, 21)[:, None].repeat(3, 1)
        for name, p in filmlook.LOOKS.items():
            out = filmlook.transform(grey, p)
            luma = out @ np.array([0.2126, 0.7152, 0.0722])
            self.assertTrue(np.all(np.diff(luma) >= -1e-9), name)          # never inverts tones
            self.assertGreater(luma[-1], 0.95, name)                       # white stays (near) white
            self.assertLess(luma[0], 0.07, name)                           # black stays dark (a little matte is fine)
        n = filmlook.transform(grey, filmlook.LOOKS["natural"])
        self.assertLess(np.abs(n - grey).max(), 0.04)
        self.assertLess(np.abs(filmlook.transform(grey, filmlook.LOOKS["golden"], 0.0) - grey).max(), 1e-9)

    def test_golden_warms_and_enriches_honey_without_clipping_hue(self):
        honey = np.array([[0.85, 0.55, 0.12]])
        g = filmlook.transform(honey, filmlook.LOOKS["golden"])[0]
        self.assertGreater(g[0] - g[2], honey[0][0] - honey[0][2])          # more amber separation
        self.assertTrue(g[0] >= g[1] >= g[2])                               # still the same hue order
        noir = filmlook.transform(honey, filmlook.LOOKS["noir"])[0]
        self.assertLess(np.ptp(noir), 0.02)                                 # black and white really is

    @unittest.skipUnless(FFMPEG, "ffmpeg missing")
    def test_cube_file_loads_in_ffmpeg(self):
        cube = filmlook.cube_path("golden", 0.8, tempfile.mkdtemp())
        with open(cube) as f:
            lines = f.read().splitlines()
        self.assertIn("LUT_3D_SIZE 33", lines)
        self.assertEqual(len([ln for ln in lines if ln and ln[0].isdigit()]), 33 ** 3)
        ok, err = runs(f"scale=in_color_matrix=bt709,format=gbrp16le,lut3d=file='{cube}':interp=tetrahedral,{TO_YUV}")
        self.assertTrue(ok, err)


@unittest.skipUnless(FFMPEG, "ffmpeg missing")
class Filters(unittest.TestCase):
    def test_detail_and_beat_fx_build_valid_filters(self):
        b = brand('DETAIL="1"\n')
        f = look.detail_filters(b)
        self.assertEqual(len(f), 2)
        ok, err = runs(",".join(f))
        self.assertTrue(ok, err)
        self.assertEqual(look.detail_filters(b, draft=True), [])
        fx = look.beat_fx([0.2, 0.6], 320, 568, 0.8)
        ok, err = runs(",".join(fx))
        self.assertTrue(ok, err)
        self.assertEqual(look.beat_fx([], 320, 568), [])

    def test_hdr_hlg_is_tone_mapped_and_sdr_untouched(self):
        self.assertEqual(tonemap_filters("bt709"), [])
        self.assertEqual(tonemap_filters(""), [])
        f = tonemap_filters("arib-std-b67")
        self.assertTrue(f)
        d = tempfile.mkdtemp()
        hlg = os.path.join(d, "hlg.mp4")                     # a clip tagged the way an iPhone tags HDR video
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x568:r=24:d=1",
                        "-pix_fmt", "yuv420p10le", "-c:v", "libx264", "-color_primaries", "bt2020", "-color_trc",
                        "arib-std-b67", "-colorspace", "bt2020nc", hlg], check=True)
        from vstudio.util import probe
        self.assertTrue(probe(hlg)["hdr"])
        out = os.path.join(d, "sdr.mp4")
        p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", hlg, "-vf", ",".join(f + [TO_YUV]),
                            "-c:v", "libx264", *TAGS, out], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(probe(out)["transfer"], "bt709")

    def test_denoise_only_for_dark_clips_in_auto(self):
        from vstudio.edit import _denoise
        b = brand()
        dark = types.SimpleNamespace(kind="video", analysis={"bright": 40})
        bright = types.SimpleNamespace(kind="video", analysis={"bright": 150})
        self.assertTrue(_denoise(dark, b))
        self.assertEqual(_denoise(bright, b), [])
        self.assertTrue(_denoise(bright, brand('DENOISE="on"\n')))
        self.assertEqual(_denoise(dark, brand('DENOISE="off"\n')), [])
        ok, err = runs(",".join(_denoise(dark, b)))
        self.assertTrue(ok, err)


class ToneMatch(unittest.TestCase):
    def test_curves_pull_toward_the_reference_within_limits(self):
        from vstudio.look import tone_curve
        self.assertIsNone(tone_curve([0.03, 0.45, 0.95], [0.03, 0.45, 0.95]))          # matched: no filter at all
        cv = tone_curve([0.10, 0.30, 0.70], [0.03, 0.45, 0.95], limit=0.10)             # flat, dark clip vs punchy hero
        pts = [tuple(map(float, p.split("/"))) for p in cv.split()]
        self.assertEqual(pts[0], (0.0, 0.0))
        self.assertEqual(pts[-1], (1.0, 1.0))
        self.assertTrue(all(b[0] > a[0] and b[1] > a[1] for a, b in zip(pts, pts[1:])))   # strictly increasing
        self.assertTrue(all(abs(y - x) <= 0.10 + 1e-9 for x, y in pts))                    # never more than the limit
        mid = dict(pts)[0.3]
        self.assertGreater(mid, 0.3)                                                       # midtones lifted
        self.assertLess(dict(pts)[0.1], 0.1)                                               # blacks deepened

    @unittest.skipUnless(FFMPEG, "ffmpeg missing")
    def test_curve_is_a_valid_ffmpeg_filter(self):
        from vstudio.look import tone_curve
        from vstudio.util import to_rgb
        cv = tone_curve([0.0, 0.2, 1.0], [0.0, 0.5, 1.0])
        ok, err = runs(f"{to_rgb('gbrp')},curves=all='{cv}',{TO_YUV}")
        self.assertTrue(ok, err)


@unittest.skipUnless(FFMPEG and np is not None, "ffmpeg/numpy missing")
class Grain(unittest.TestCase):
    def grain_std(self, level):
        W, H = 160, 284
        fc = look.grain_graph("0:v", "o", W, H, 24, 1, 5, 1.6)
        p = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                            f"color=c=0x{level:02x}{level:02x}{level:02x}:s={W}x{H}:r=24:d=1", "-filter_complex", fc,
                            "-map", "[o]", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return np.frombuffer(p.stdout, np.uint8).astype(float).std()

    def test_grain_lives_in_the_midtones(self):
        mid, black, white = self.grain_std(128), self.grain_std(16), self.grain_std(240)
        self.assertGreater(mid, 1.5)                          # visible on midtones
        self.assertLess(black, mid / 2.5)                     # deep blacks stay clean
        self.assertLess(white, mid / 2.5)                     # so do whites


class Presets(unittest.TestCase):
    def test_looks_use_the_film_engine(self):
        self.assertEqual(brand('LOOK="golden"\n').GRADE, "golden")
        self.assertEqual(brand('LOOK="film"\n').GRADE, "print")
        self.assertEqual(brand('LOOK="noir"\n').GRADE, "noir")
        self.assertEqual(brand('LOOK="golden"\nGRADE="warm"\n').GRADE, "warm")   # the brand's own choice wins


if __name__ == "__main__":
    unittest.main()
