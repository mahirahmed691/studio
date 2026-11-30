"""Match cuts and ready-to-post packs."""
import json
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

from vstudio import matchcut, packs                         # noqa: E402
from vstudio.config import load_brand                       # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None


def brand_root(env=""):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    with open(os.path.join(d, "brands", "t.env"), "w") as f:
        f.write('SUBJECT="Raw honey"\n' + env)
    return d


@unittest.skipUnless(matchcut.available() and FFMPEG, "opencv/ffmpeg not installed")
class MatchCuts(unittest.TestCase):
    def clip(self, d, name, x_of_t, dur=6):
        """A bright square whose x position follows x_of_t(seconds), on a dark noisy background (made frame by frame)."""
        import numpy as np
        p = os.path.join(d, name)
        w, h, fps = 360, 640, 24
        rng = np.random.default_rng(1)
        proc = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "gray",
                                 "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-pix_fmt", "yuv420p", p], stdin=subprocess.PIPE)
        for k in range(int(dur * fps)):
            f = (32 + rng.integers(0, 12, (h, w))).astype(np.uint8)
            x = int(x_of_t(k / fps))
            f[280:340, max(0, x):x + 60] = 235
            proc.stdin.write(f.tobytes())
        proc.stdin.close()
        proc.wait()
        return types.SimpleNamespace(path=p, name=name, id=name, kind="video", duration=float(dur))

    def test_in_point_slides_to_continue_position_and_motion(self):
        d = tempfile.mkdtemp()
        # A ends with the square at the right edge; in B the square crosses left→right over 6 s
        a = self.clip(d, "a.mp4", lambda t: 220 + t * 8)            # square sits right, drifting right
        b = self.clip(d, "b.mp4", lambda t: t * 50)                 # square crosses left → right over 6 s
        brand = load_brand(brand_root('MATCH_SHIFT="3"\n'), "t")
        A = types.SimpleNamespace(clip=a, src_in=1.0, start=0.0, end=2.0, dur=2.0, slow=1.0, ramp=None)
        B = types.SimpleNamespace(clip=b, src_in=0.5, start=2.0, end=3.5, dur=1.5, slow=1.0, ramp=None)
        changes = matchcut.apply([A, B], brand, 360, 640, os.path.join(d, ".cache"))
        self.assertEqual(len(changes), 1)
        self.assertGreater(B.src_in, 3.0)                     # moved to where the square is on the right, like A's end
        self.assertGreaterEqual(B.match, 0.6)
        # never overlaps another shot from the same clip, and stays inside the clip
        C = types.SimpleNamespace(clip=b, src_in=4.0, start=3.5, end=5.0, dur=1.5, slow=1.0, ramp=None)
        B2 = types.SimpleNamespace(clip=b, src_in=0.5, start=2.0, end=3.5, dur=1.5, slow=1.0, ramp=None)
        matchcut.apply([A, B2, C], brand, 360, 640, os.path.join(d, ".cache"))
        self.assertTrue(B2.src_in + 1.5 <= C.src_in or B2.src_in >= C.src_in + 1.5)
        self.assertLessEqual(B2.src_in + 1.5, b.duration - brand.TRIM_TAIL + 1e-6)

    def test_off_leaves_plan_alone(self):
        brand = load_brand(brand_root('MATCH_CUTS="0"\n'), "t")
        self.assertEqual(matchcut.apply([object(), object()], brand, 360, 640, "/tmp"), [])

    def test_cost_prefers_same_place_and_direction(self):
        import numpy as np
        e = np.ones(252, np.float32)
        here = {"cx": 0.8, "cy": 0.5, "fx": 0.3, "fy": 0.0, "mag": 0.3, "edges": e}
        same = dict(here)
        other_side = {**here, "cx": 0.2}
        backwards = {**here, "fx": -0.3}
        self.assertLess(matchcut.cut_cost(here, same), matchcut.cut_cost(here, other_side))
        self.assertLess(matchcut.cut_cost(here, same), matchcut.cut_cost(here, backwards))


class Packs(unittest.TestCase):
    def setUp(self):
        self.run = tempfile.mkdtemp()
        for f in ("t-v1.mp4", "t-v1-4x5.mp4"):
            with open(os.path.join(self.run, f), "wb") as fh:
                fh.write(b"\0" * 100)
        from PIL import Image
        Image.new("RGB", (540, 960), (200, 150, 50)).save(os.path.join(self.run, "cover-v1.jpg"))
        self.rec = {"variation": "v1", "file": "t-v1.mp4", "cover": "cover-v1.jpg", "title": "REAL. RAW.",
                    "script": "Most honey isn't what you think.\nThis is raw.",
                    "formats": [{"fmt": "9:16", "file": "t-v1.mp4"}, {"fmt": "4:5", "file": "t-v1-4x5.mp4"}]}

    def llm(self, reply):
        return types.SimpleNamespace(model="m", up=lambda: True, chat_json=lambda *a, **k: reply)

    def test_pack_per_platform_with_links_and_grid_cover(self):
        post = tempfile.mkdtemp()
        b = load_brand(brand_root(f'HASHTAGS="elbadri, rawhoney"\nPOST_DIR="{post}"\n'), "t")
        reply = {"tiktok": "Most honey isn't honey.", "instagram": "Most honey isn't honey.\nThis one is.",
                 "shorts_title": "This honey stands a spoon up — here's why it matters a lot to us",
                 "shorts_description": "Raw honey.", "hashtags": ["#RawHoney", "fyp", "honey", "libyanhoney"]}
        s = packs.build(self.run, self.rec, b, self.llm(reply), os.path.join(self.run, ".cache"))
        self.assertEqual(set(s["platforms"]), {"tiktok", "reels", "shorts", "feed"})   # feed because 4:5 exists
        base = os.path.join(self.run, "posts", "v1")
        self.assertEqual(os.stat(os.path.join(base, "tiktok", "video.mp4")).st_ino,
                         os.stat(os.path.join(self.run, "t-v1.mp4")).st_ino)            # hard link, no extra disk
        cap = open(os.path.join(base, "tiktok", "caption.txt")).read()
        self.assertIn("#RawHoney", cap)
        self.assertNotIn("#fyp", cap)                                                    # generic tags dropped
        self.assertIn("#elbadri", cap)                                                   # brand tags added
        self.assertLessEqual(len(open(os.path.join(base, "shorts", "title.txt")).read().strip()), 60)
        self.assertIn("#Shorts", open(os.path.join(base, "shorts", "description.txt")).read())
        from PIL import Image
        with Image.open(os.path.join(base, "reels", "cover-grid-3x4.jpg")) as im:
            self.assertEqual(im.size, (540, 720))                                        # the profile grid's 3:4
        self.assertTrue(os.path.isdir(s["exported"]))
        self.assertTrue(os.path.exists(os.path.join(s["exported"], "tiktok", "video.mp4")))
        self.assertTrue(os.path.exists(os.path.join(base, "POSTING.md")))

    def test_drafts_skipped_and_model_down_falls_back(self):
        b = load_brand(brand_root(), "t")
        self.assertIsNone(packs.build(self.run, self.rec, b, None, os.path.join(self.run, ".c"), draft=True))
        down = types.SimpleNamespace(model="m", up=lambda: False)
        s = packs.build(self.run, self.rec, b, down, os.path.join(self.run, ".c"))
        self.assertEqual(s["source"], "fallback")
        self.assertIn("Most honey", s["platforms"]["tiktok"]["caption"])
        off = load_brand(brand_root('PACKS="off"\n'), "t")
        self.assertIsNone(packs.build(self.run, self.rec, off, down, os.path.join(self.run, ".c")))
        with open(os.path.join(self.run, ".c", "packs", os.listdir(os.path.join(self.run, ".c", "packs"))[0])) as f:
            self.assertIn("tiktok", json.load(f))                                        # cached per script


if __name__ == "__main__":
    unittest.main()
