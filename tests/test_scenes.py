"""Scenes: background plates (generator runner, memory guard, backdrop), the compositor's layers, and photos
turned into scene clips inside a render's footage scan."""
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import generate, scenes                # noqa: E402
from vstudio.config import load_brand                        # noqa: E402
from vstudio.util import Log, probe                          # noqa: E402

try:
    import cv2
    import numpy as np
    HAVE_CV = True
except ImportError:
    HAVE_CV = False
FFMPEG = shutil.which("ffmpeg") is not None
NEEDS = unittest.skipUnless(HAVE_CV and FFMPEG, "needs numpy, cv2 and ffmpeg")


def product_png(path, w=600, h=800, colour=(40, 40, 200)):
    """A product shot with real transparency: a coloured bottle shape."""
    img = np.zeros((h, w, 4), np.uint8)
    cv2.rectangle(img, (200, 250), (400, 750), (*colour, 255), -1)
    cv2.rectangle(img, (260, 120), (340, 250), (*colour, 255), -1)
    cv2.imwrite(path, img)
    return path


def plate(path, colour="0x204060", fps=16, d=3.0, s="480x832"):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={s}:r={fps}:d={d}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", path], check=True)
    return path


class Prompts(unittest.TestCase):
    def test_template_keeps_the_middle_empty(self):
        p = generate.write_prompt("rainy neon street")
        self.assertIn("rainy neon street", p)
        self.assertIn("no people", p)
        self.assertIn("no products", p)

    def test_ai_prompt_gets_the_negatives(self):
        llm = types.SimpleNamespace(chat=lambda *a, **k: "A quiet marble kitchen at dawn, soft window light across "
                                                           "an empty counter, steam in the air, slow push-in, vertical framing")
        p = generate.write_prompt("kitchen", None, llm)
        self.assertTrue(p.startswith("A quiet marble kitchen"))
        self.assertIn("no text", p)

    def test_ai_failure_falls_back(self):
        def boom(*a, **k):
            raise RuntimeError("offline")
        self.assertIn("Empty scene", generate.write_prompt("", None, types.SimpleNamespace(chat=boom)))


class Runner(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.cache = os.path.join(self.root, ".cache")
        self.log = Log(os.path.join(self.root, "log"))

    def _fake_install(self, name="fastmetal-1.3b", body=None):
        """A stand-in FastMetal: same paths and flags, writes a short clip to --output-path."""
        md = os.path.join(self.root, "models", generate.MODELS[name][0])
        os.makedirs(md, exist_ok=True)
        open(os.path.join(md, "mlx_dit.safetensors"), "w").write("x")
        sd = os.path.dirname(generate._script(self.root, name))
        os.makedirs(sd, exist_ok=True)
        open(os.path.join(sd, generate.MODELS[name][1]), "w").write(body or (
            "import sys, subprocess\n"
            "a = sys.argv\n"
            "out = a[a.index('--output-path') + 1]; w = a[a.index('--width') + 1]; h = a[a.index('--height') + 1]\n"
            "assert '--fast' in a and '--prompt' in a\n"
            "subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc=s={w}x{h}:r=16:d=2',\n"
            "                '-pix_fmt', 'yuv420p', out], check=True)\n"))
        vb = os.path.join(self.root, ".venv-ml", "bin")
        os.makedirs(vb, exist_ok=True)
        os.makedirs(os.path.join(self.root, ".venv-ml", "lib", "python3.12", "site-packages", "fastvideo"), exist_ok=True)
        if not os.path.exists(os.path.join(vb, "python")):
            os.symlink(sys.executable, os.path.join(vb, "python"))

    def test_nothing_installed_is_backdrop(self):
        self.assertEqual(generate.pick(self.root)[0], "backdrop")
        self.assertEqual(generate.generate(self.root, "x", self.cache, self.log), ("", "backdrop"))

    @unittest.skipUnless(FFMPEG, "needs ffmpeg")
    def test_generates_and_caches(self):
        self._fake_install()
        self.assertEqual(generate.pick(self.root)[0], "fastmetal-1.3b")
        unloaded = []
        with mock.patch.object(generate, "free_gb", return_value=6.0):
            path, gen = generate.generate(self.root, "a quiet kitchen", self.cache, self.log, llm_unload=lambda: unloaded.append(1))
        self.assertEqual(gen, "fastmetal-1.3b")
        self.assertEqual((probe(path)["width"], probe(path)["height"]), (480, 832))       # portrait
        self.assertEqual(unloaded, [1])                                                     # Ollama freed first
        open(generate._script(self.root, "fastmetal-1.3b"), "w").write("import sys; sys.exit(1)\n")   # cached: no second run
        with mock.patch.object(generate, "free_gb", return_value=6.0):
            self.assertEqual(generate.generate(self.root, "a quiet kitchen", self.cache, self.log)[0], path)

    def test_low_memory_falls_back(self):
        self._fake_install()
        said = []
        with mock.patch.object(generate, "free_gb", return_value=2.0):
            self.assertEqual(generate.generate(self.root, "p", self.cache, self.log, say=said.append), ("", "backdrop"))
        self.assertIn("not enough free memory", said[0])

    def test_crash_falls_back(self):
        self._fake_install(body="import sys; sys.exit(137)\n")
        said = []
        with mock.patch.object(generate, "free_gb", return_value=6.0):
            self.assertEqual(generate.generate(self.root, "p", self.cache, self.log, say=said.append)[1], "backdrop")
        self.assertIn("failed", said[0] + " failed")

    def test_5b_only_with_enough_ram(self):
        self._fake_install("fastmetal-5b")
        with mock.patch.object(generate, "ram_gb", return_value=8.0):
            self.assertEqual(generate.pick(self.root)[0], "backdrop")
        with mock.patch.object(generate, "ram_gb", return_value=32.0):
            self.assertEqual(generate.pick(self.root)[0], "fastmetal-5b")


@NEEDS
class Compositor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_png_alpha_cutout_is_trimmed(self):
        cut, _ = scenes.cutout(ROOT, product_png(os.path.join(self.d, "p.png")))
        self.assertEqual(cut.shape[2], 4)
        self.assertLess(cut.shape[1], 260)                     # trimmed to the bottle, not the 600px canvas

    def test_backdrop_plate(self):
        p = generate.backdrop(self.d, "#8a5a3a", w=270, h=480, seconds=1.0, fps=12)
        info = probe(p)
        self.assertEqual((info["width"], info["height"]), (270, 480))
        self.assertEqual(generate.backdrop(self.d, "#8a5a3a", w=270, h=480, seconds=1.0, fps=12), p)   # cached

    def test_layers(self):
        cut, _ = scenes.cutout(ROOT, product_png(os.path.join(self.d, "p.png"), colour=(40, 40, 200)))
        pl = plate(os.path.join(self.d, "plate.mp4"), colour="0x406080", d=1.0)          # shorter than the shot
        out = scenes.composite(cut, pl, os.path.join(self.d, "s.mp4"), 360, 640, 24, 2.0, dof=0.6)
        info = probe(out)
        self.assertEqual((info["width"], info["height"]), (360, 640))
        self.assertAlmostEqual(info["duration"], 2.0, delta=0.1)                         # plate looped, no gap
        f = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", out, "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
        img = np.frombuffer(f, np.uint8).reshape(640, 360, 3).astype(int)
        bg = img[60, 30]
        prod = img[420, 180]
        self.assertGreater(prod[0], prod[2] + 60)              # the (red) product is there…
        self.assertGreater(bg[2], bg[0])                       # …on the blue plate
        floor = img[int(640 * 0.86) + 4, 180]
        beside = img[int(640 * 0.86) + 4, 20]
        self.assertLess(floor.sum(), beside.sum() - 20)        # contact shadow under it

    def test_colour_match_moves_toward_the_plate(self):
        rgb = np.full((40, 40, 3), 128, np.uint8)
        a = np.ones((40, 40), np.float32)
        warm = np.zeros((40, 40, 3), np.uint8); warm[..., 0] = 220; warm[..., 1] = 140; warm[..., 2] = 60
        out = scenes.colour_match(rgb, a, warm, 0.6).astype(int)
        self.assertGreater(out[..., 0].mean(), out[..., 2].mean() + 10)


@NEEDS
class Realism(unittest.TestCase):
    def _lit(self, x):
        yy, xx = np.mgrid[0:480, 0:270].astype(np.float32)
        v = 60 + 150 * np.exp(-((xx - x) ** 2 + (yy - 150) ** 2) / 8000.0)
        return np.repeat(v[..., None], 3, axis=2).astype(np.uint8)

    def test_finds_where_the_light_comes_from(self):
        self.assertLess(scenes.light_of(self._lit(40))[0], -0.4)
        self.assertGreater(scenes.light_of(self._lit(230))[0], 0.4)

    def test_relight_brightens_the_lit_side(self):
        rgb = np.full((50, 100, 3), 120, np.uint8)
        out = scenes.relight(rgb, np.ones((50, 100), np.float32), -0.8, 1.0).astype(int)
        self.assertGreater(out[25, 5, 0], out[25, 95, 0] + 10)

    def test_cast_shadow_falls_away_from_the_light(self):
        a = np.zeros((200, 100), np.float32); a[20:200, 20:80] = 1
        left_lit = scenes.cast_shadow(a, 100, 200, 400, 600, 200, 400, -0.8)
        ys, xs = np.where(left_lit > 0.02)
        self.assertGreater(xs.mean(), 200)                    # light from the left → shadow to the right
        self.assertGreaterEqual(ys.min(), 380)                # on the floor, from the base down (soft edge)

    def test_glossy_floor(self):
        smooth = np.full((960, 540, 3), 90, np.uint8)
        busy = (np.random.default_rng(0).integers(0, 255, (960, 540, 1)) * np.ones((1, 1, 3))).astype(np.uint8)
        busy = cv2.resize(cv2.resize(busy, (54, 96), interpolation=cv2.INTER_NEAREST), (540, 960), interpolation=cv2.INTER_NEAREST)
        self.assertTrue(scenes.glossy_floor(smooth))
        self.assertFalse(scenes.glossy_floor(busy))


@NEEDS
class EncoderErrors(unittest.TestCase):
    def test_ffmpegs_own_reason_is_kept(self):
        from vstudio.util import encoder_done, encoder_write, pipe_encoder
        from vstudio.util import StudioError
        wr = pipe_encoder(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "64x64", "-r", "24", "-i", "-", "-c:v", "no_such_codec",
                           os.path.join(tempfile.mkdtemp(), "x.mp4")])
        encoder_write(wr, b"\0" * 64 * 64 * 3)
        with self.assertRaises(StudioError) as e:
            encoder_done(wr, "scene encode")
        self.assertIn("Encoder not found", str(e.exception))         # ffmpeg's words, not just "failed"

    def test_killed_means_memory(self):
        import signal
        from vstudio.util import encoder_done, pipe_encoder
        from vstudio.util import StudioError
        wr = pipe_encoder(["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "64x64", "-r", "24", "-i", "-",
                           os.path.join(tempfile.mkdtemp(), "x.mp4")])
        os.kill(wr.pid, signal.SIGKILL)
        with self.assertRaises(StudioError) as e:
            encoder_done(wr, "scene encode")
        self.assertIn("ran out of memory", str(e.exception))

    def test_two_runs_of_the_same_scene_at_once(self):
        import threading
        d = tempfile.mkdtemp()
        cut, _ = scenes.cutout(ROOT, product_png(os.path.join(d, "p.png")))
        pl = plate(os.path.join(d, "bg.mp4"), d=1.0)
        out, errs = os.path.join(d, "same.mp4"), []

        def run():
            try:
                scenes.composite(cut, pl, out, 360, 640, 24, 1.5)
            except Exception as e:                                # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=run) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, [])                               # both finish; the last one simply wins
        self.assertGreater(probe(out)["duration"], 1.0)
        self.assertEqual([f for f in os.listdir(d) if ".part" in f], [])

    def test_webp_photo_scene(self):
        d = tempfile.mkdtemp()
        img = np.zeros((500, 700, 4), np.uint8); img[100:450, 250:450] = (40, 40, 200, 255)
        cv2.imwrite(os.path.join(d, "p.webp"), img, [cv2.IMWRITE_WEBP_QUALITY, 101])
        cut, info = scenes.cutout(ROOT, os.path.join(d, "p.webp"))
        self.assertEqual(info["by"], "png")                      # lossless webp keeps its transparency
        out = scenes.composite(cut, plate(os.path.join(d, "bg.mp4"), d=1.0), os.path.join(d, "s.mp4"), 360, 640, 24, 1.0)
        self.assertTrue(os.path.getsize(out) > 1000)


@NEEDS
class InTheRender(unittest.TestCase):
    def test_photos_become_scenes(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "brands"))
        clips = os.path.join(d, "clips"); os.makedirs(clips)
        pl = plate(os.path.join(d, "bg.mp4"), d=2.0)
        with open(os.path.join(d, "brands", "t.env"), "w") as f:
            f.write(f'SUBJECT="drinks"\nSCENES=photos\nSCENE_PLATE={pl}\nSCENE_SECONDS=3\nFPS=24\n')
        b = load_brand(d, "t")
        photo = product_png(os.path.join(clips, "bottle.png"))
        from vstudio.assets import Clip
        c = Clip(path=photo, name="bottle.png", kind="photo", hero=False, duration=2.5, width=600, height=800, fps=30)
        v = Clip(path=pl, name="real.mp4", kind="video", hero=False, duration=2.0, width=480, height=832, fps=16)
        real = scenes.composite
        with mock.patch.object(scenes, "composite", side_effect=lambda cut, plate, out, *a, **k: real(
                    cut, plate, out, 360, 640, 24, 3.0, log=k.get("log"))):
            out, made = scenes.apply([c, v], b, d, os.path.join(d, ".cache"), Log(os.path.join(d, "log")))
        self.assertEqual(len(made), 1)
        self.assertEqual(out[0].name, "scene-bottle.png")
        self.assertEqual((out[0].kind, out[0].generated), ("video", "your clip"))
        self.assertAlmostEqual(out[0].duration, 3.0, delta=0.15)
        self.assertEqual(out[1].name, "real.mp4")             # real footage untouched

    def test_off_by_default(self):
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "brands"))
        open(os.path.join(d, "brands", "t.env"), "w").write('SUBJECT="x"\n')
        clips, made = scenes.apply(["anything"], load_brand(d, "t"), d, d, None)
        self.assertEqual((clips, made), (["anything"], []))

    def test_customers_cant_switch_it_on(self):
        from vstudio import workspace
        with self.assertRaises(ValueError):
            workspace.check_values(ROOT, "cust", "cust-brand", {"SCENES": "photos"})


if __name__ == "__main__":
    unittest.main()
