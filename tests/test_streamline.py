"""Streamlining: New video presets, Scenes → New video, the setup checklist, the shared AI environment lookup,
and other formats reframed inside the finish encode."""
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
sys.path.insert(0, HERE)

from vstudio import mlenv, setupcheck                       # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None


class Presets(unittest.TestCase):
    def setUp(self):
        from test_dashboard import make_root
        from vstudio import server
        self.root = make_root()
        with mock.patch.object(server.Studio, "_daily_cleanup", lambda self: None):
            self.S = server.Studio(self.root, inbox=os.path.join(self.root, "inbox"))

    def test_save_replace_delete(self):
        self.S.save_preset("Voir Noir drop", {"brand": "honey", "count": 2, "formats": ["4:5"], "scenes": True})
        self.S.save_preset("Voir Noir drop", {"brand": "honey", "count": 1})                  # same name replaces
        ps = self.S.presets()
        self.assertEqual([(p["name"], p["form"]["count"]) for p in ps], [("Voir Noir drop", 1)])
        self.S.delete_preset("Voir Noir drop")
        self.assertEqual(self.S.presets(), [])

    def test_junk_is_refused_or_dropped(self):
        with self.assertRaises(ValueError):
            self.S.save_preset("  ", {"a": 1})
        self.S.save_preset("x", {"ok": 1, "huge": "y" * 5000, "obj": {"nested": 1}})
        self.assertEqual(self.S.presets()[0]["form"], {"ok": 1})

    def test_scene_goes_to_a_new_upload(self):
        sd = os.path.join(self.root, ".studio", "scenes"); os.makedirs(sd)
        open(os.path.join(sd, "scene-20261201-1200-abcd.mp4"), "wb").write(b"video")
        with mock.patch("vstudio.storage.uploads_dir", return_value=os.path.join(self.root, ".studio", "uploads")):
            r = self.S.scene_to_upload("scene-20261201-1200-abcd.mp4")
            from vstudio import storage
            d = storage.session_dir(self.root, r["session"], create=False)
        self.assertTrue(os.path.isfile(os.path.join(d, "scene-20261201-1200-abcd.mp4")))
        with self.assertRaises(KeyError):
            self.S.scene_to_upload("../presets.json")


class Setup(unittest.TestCase):
    def test_checklist_marks_what_fits(self):
        with mock.patch.object(setupcheck, "_free_gb", return_value=4.0), \
                mock.patch.object(setupcheck, "ram_gb", return_value=8.59):
            st = setupcheck.status(tempfile.mkdtemp())
        by = {i["name"]: i for i in st["items"]}
        self.assertIn("won't fit", by["gen"]["status"])          # 15 GB on a 4 GB-free disk
        self.assertIn("has 8 GB", by["gen5b"]["status"])          # 8 GiB reads as 8, not 9
        self.assertTrue(by["vfx"]["fits"])

    def test_shared_env_first_then_its_own(self):
        r = tempfile.mkdtemp()
        for env, pkg in ((".venv-sam", "mlx_vlm"),):
            os.makedirs(os.path.join(r, env, "bin")); open(os.path.join(r, env, "bin", "python"), "w").write("")
            os.makedirs(os.path.join(r, env, "lib", "python3.12", "site-packages", pkg))
        self.assertTrue(mlenv.python_for(r, "mlx_vlm").startswith(os.path.join(r, ".venv-sam")))
        os.makedirs(os.path.join(r, ".venv-ml", "bin")); open(os.path.join(r, ".venv-ml", "bin", "python"), "w").write("")
        os.makedirs(os.path.join(r, ".venv-ml", "lib", "python3.12", "site-packages", "mlx_vlm"))
        self.assertTrue(mlenv.python_for(r, "mlx_vlm").startswith(os.path.join(r, ".venv-ml")))
        self.assertEqual(mlenv.python_for(r, "fastvideo"), "")


class CallToAction(unittest.TestCase):
    def test_never_on_top_of_the_captions(self):
        from vstudio import caplooks, finish
        from vstudio.cli import Ctx
        from vstudio.config import load_brand
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "brands"))
        open(os.path.join(d, "brands", "t.env"), "w").write('SUBJECT="x"\n')
        b = load_brand(d, "t")
        ctx = Ctx(ROOT, os.path.join(d, "out"), draft=False)
        for look in caplooks.LOOKS:
            caplooks.apply(b, look)
            cy = finish._caption_y(b, ctx)
            top = finish.cta_y(b, ctx, 0.06)
            half = 0.075 * max(0.6, float(b.CAPTION_SCALE)) + 0.02
            self.assertTrue(top + 0.06 < cy - half or top > cy + half, (look, cy, top))


class Backup(unittest.TestCase):
    def test_backup_keeps_settings_not_media_and_restores_safely(self):
        import zipfile
        from vstudio import backup
        r = tempfile.mkdtemp()
        for p, body in (("brands/a.env", "SUBJECT=x"), ("studio.toml", "[x]"), (".studio/users.json", "{}"),
                        (".studio/uploads/s/clip.mov", "v"), (".studio/trash/t/item.json", "{}")):
            os.makedirs(os.path.dirname(os.path.join(r, p)), exist_ok=True)
            open(os.path.join(r, p), "w").write(body)
        res = backup.run(r, tempfile.mkdtemp())
        names = set(zipfile.ZipFile(res["path"]).namelist())
        self.assertTrue({"brands/a.env", "studio.toml", ".studio/users.json"} <= names)
        self.assertFalse(any("uploads" in n or "trash" in n for n in names))
        self.assertEqual(oct(os.stat(res["path"]).st_mode)[-3:], "600")
        with self.assertRaises(ValueError):
            backup.restore(r, res["path"])                        # would overwrite: refused
        os.remove(os.path.join(r, "brands", "a.env"))
        backup.restore(r, res["path"], force=True)
        self.assertTrue(os.path.exists(os.path.join(r, "brands", "a.env")))

    def test_restore_rejects_strange_paths(self):
        import zipfile
        from vstudio import backup
        z = os.path.join(tempfile.mkdtemp(), "b.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../evil.sh", "x")
        with self.assertRaises(ValueError):
            backup.restore(tempfile.mkdtemp(), z)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class ReframeInFinish(unittest.TestCase):
    def test_same_picture_as_reframing_first(self):
        from vstudio import finish, formats
        from vstudio.cli import Ctx
        from vstudio.config import load_brand
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "brands"))
        open(os.path.join(d, "brands", "t.env"), "w").write(
            'SUBJECT="x"\nGRAIN=0\nGLOW=0\nLIGHT_LEAKS=0\nVIGNETTE=0\nFADE_IN=0\nFADE_OUT=0\nWATERMARK=0\nBEAT_FX=0\nDETAIL=0\nCAPTION_MODE=off\n')
        b = load_brand(d, "t")
        main = os.path.join(d, "main.mov")
        from vstudio.util import TAGS, TO_YUV                     # like edit.assemble's main.mov: Rec.709, tagged
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=540x960:r=24:d=1", "-vf", TO_YUV,
                        *TAGS, main], check=True)
        ctx = Ctx(ROOT, os.path.join(d, "out"), draft=True); ctx.cache = os.path.join(d, "cache")
        f = formats.ctx_for(ctx, "1:1")
        a, c = os.path.join(d, "a.mp4"), os.path.join(d, "c.mp4")
        finish.finish(main, a, 1, [], b, f, music="", reframe=("1:1", 0.3))
        finish.finish(formats.reframe(main, "1:1", f, 0.3), c, 1, [], b, f, music="")
        grab = lambda p: subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "0.5", "-i", p, "-frames:v", "1", "-f", "rawvideo",
                                         "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout   # noqa: E731
        x, y = grab(a), grab(c)
        self.assertEqual(len(x), len(y))
        diff = sum(abs(p - q) for p, q in zip(x, y)) / len(x)
        self.assertLess(diff, 4.0)                                # same framing; only encode noise differs


if __name__ == "__main__":
    unittest.main()


class ScriptModelFallback(unittest.TestCase):
    def test_a_removed_size_falls_back_to_an_installed_one(self):
        from vstudio import llm
        o = llm.Ollama(tempfile.mkdtemp()); o.model = o.wanted = "qwen2.5:7b"
        o._tags = ["qwen3-vl:4b-instruct", "qwen2.5:3b"]
        self.assertEqual(o.resolve(), "qwen2.5:3b")
        o = llm.Ollama(tempfile.mkdtemp()); o.model = o.wanted = "qwen2.5:7b"; o._tags = ["qwen2.5:3b", "qwen2.5:14b"]
        self.assertEqual(o.resolve(), "qwen2.5:14b")                 # the biggest installed sibling writes best
        o = llm.Ollama(tempfile.mkdtemp()); o.model = o.wanted = "qwen2.5:7b"; o._tags = ["llama3:8b"]
        self.assertEqual(o.resolve(), "qwen2.5:7b")                  # never swaps to a different model family


class TerminalPictures(unittest.TestCase):
    def test_thumbnails_from_photos_and_video_frames(self):
        from vstudio import ui
        d = tempfile.mkdtemp()
        from PIL import Image
        Image.new("RGB", (90, 160), (200, 120, 30)).save(os.path.join(d, "p.jpg"))
        rgb = ui.frame_rgb(os.path.join(d, "p.jpg"), None, 8, 7)
        self.assertEqual(rgb.shape, (14, 8, 3))
        self.assertTrue(abs(int(rgb[7, 4, 0]) - 200) < 8)
        if FFMPEG:
            v = os.path.join(d, "v.mp4")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x1e78c8:s=180x320:d=1:r=12",
                            "-pix_fmt", "yuv420p", v], check=True)
            self.assertEqual(ui.frame_rgb(v, 0.5, 8, 7).shape, (14, 8, 3))
        self.assertIsNone(ui.frame_rgb(os.path.join(d, "missing.mp4"), 0.5))

    def test_plain_mode_draws_nothing(self):
        from vstudio import ui
        with mock.patch.object(ui, "con", None):
            self.assertFalse(ui.result_card("/x/cover.jpg", "v1", []))
            ui.filmstrip([("/x/a.mp4", None, "a")])            # no error, no output
            self.assertEqual(ui.swatch("#ffaa00"), "")


class CaptionModeFlag(unittest.TestCase):
    def test_every_caption_mode_a_brand_can_have_is_a_valid_flag(self):
        """Make final copies the draft's CAPTION_MODE into -c; a look like Story uses "reveal"."""
        from vstudio import cli, config
        p = cli.build_parser() if hasattr(cli, "build_parser") else None
        self.assertEqual(set(cli.CAPTION_MODES), config.CHOICES["CAPTION_MODE"])
        if p:
            for m in config.CHOICES["CAPTION_MODE"]:
                p.parse_args(["render", "b", "/tmp", "-c", m])
