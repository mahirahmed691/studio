"""Product cut-out in busy photos: SAM 3 by name (with a stand-in worker), tap-to-pick, ISNet fallback, sanity
checks, and the Scenes page's endpoints."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from vstudio import productcut, subject                     # noqa: E402
from vstudio.util import Log, StudioError                   # noqa: E402

try:
    import cv2
    import numpy as np
    HAVE_CV = True
except ImportError:
    HAVE_CV = False

# a stand-in for tools/sam3_cut.py: "finds" coloured blobs whose colour word is in the prompt; boxes narrow it down
FAKE_WORKER = r'''
import argparse, json, os
import cv2, numpy as np
ap = argparse.ArgumentParser()
for k in ("--image", "--prompt", "--out-dir", "--model", "--box"):
    ap.add_argument(k, default="")
a = ap.parse_args()
img = cv2.imread(a.image)[..., ::-1]
H, W = img.shape[:2]
colours = {"red": (220, 30, 30), "blue": (30, 30, 220), "green": (30, 200, 30)}
words = [w for w in colours if w in a.prompt] or (list(colours) if "thing" in a.prompt else [])
os.makedirs(a.out_dir, exist_ok=True)
out = []
for w in words:
    m = (np.abs(img.astype(int) - colours[w]).sum(-1) < 60).astype(np.uint8) * 255
    if a.box:
        x0, y0, x1, y1 = (int(float(v)) for v in a.box.split(","))
        keep = np.zeros_like(m); keep[max(0, y0):y1, max(0, x0):x1] = 1; m = m * keep
    if m.sum() == 0:
        continue
    ys, xs = np.where(m > 0)
    cv2.imwrite(os.path.join(a.out_dir, f"cand-{len(out)}.png"), m)
    out.append({"i": len(out), "score": 0.9 if w == "blue" else 0.8, "box": [float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())]})
json.dump({"w": W, "h": H, "candidates": out}, open(os.path.join(a.out_dir, "candidates.json"), "w"))
'''


def busy_photo(path):
    """A cluttered table: a big red box (the most eye-catching thing), a small blue cap in the middle, a green mug."""
    img = np.full((800, 600, 3), 150, np.uint8)
    img[:] = (np.random.default_rng(1).integers(110, 190, (800, 600, 1))).astype(np.uint8)   # noisy table
    cv2.rectangle(img, (20, 40), (300, 360), (30, 30, 220), -1)        # red (BGR) box
    cv2.ellipse(img, (330, 470), (90, 60), 0, 0, 360, (220, 30, 30), -1)   # blue cap
    cv2.rectangle(img, (450, 600), (560, 740), (30, 200, 30), -1)      # green mug
    cv2.imwrite(path, img)
    return path


def sam_root():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "tools"))
    open(os.path.join(d, "tools", "sam3_cut.py"), "w").write(FAKE_WORKER)
    os.makedirs(os.path.join(d, productcut.MODEL_DIR))
    open(os.path.join(d, productcut.MODEL_DIR, "model.safetensors"), "w").write("x")
    os.makedirs(os.path.join(d, ".venv-ml", "bin"))
    os.makedirs(os.path.join(d, ".venv-ml", "lib", "python3.12", "site-packages", "mlx_vlm"))
    os.symlink(sys.executable, os.path.join(d, ".venv-ml", "bin", "python"))
    return d


@unittest.skipUnless(HAVE_CV, "needs numpy and cv2")
class Finding(unittest.TestCase):
    def setUp(self):
        self.root = sam_root()
        self.photo = busy_photo(os.path.join(self.root, "table.jpg"))
        self.log = Log(os.path.join(self.root, "log"))

    def _where(self, a):
        ys, xs = np.where(a > 0.5)
        return xs.mean() / a.shape[1], ys.mean() / a.shape[0]

    def test_named_product_in_a_busy_photo(self):
        rgb, a, info = productcut.matte(self.root, self.photo, "blue cap", None, os.path.join(self.root, ".c"), self.log)
        self.assertEqual(info["by"], "sam3")                   # no ISNet in this root: SAM 3's edges
        x, y = self._where(a)
        self.assertAlmostEqual(x, 330 / 600, delta=0.03)        # the cap, not the bigger red box
        self.assertAlmostEqual(y, 470 / 800, delta=0.03)

    def test_tap_picks_another_instance(self):
        _, a, _ = productcut.matte(self.root, self.photo, "thing", (500 / 600, 670 / 800), os.path.join(self.root, ".c"), self.log)
        x, y = self._where(a)
        self.assertAlmostEqual(x, 505 / 600, delta=0.03)       # the green mug you tapped

    def test_cached(self):
        c = os.path.join(self.root, ".c")
        productcut.candidates(self.root, self.photo, "blue cap", c)
        os.remove(os.path.join(self.root, "tools", "sam3_cut.py"))
        self.assertEqual(len(productcut.candidates(self.root, self.photo, "blue cap", c)["candidates"]), 1)

    def test_not_found_falls_back_to_the_salient_subject(self):
        fake = mock.MagicMock(return_value=np.zeros((800, 600), np.float32))
        fake.return_value[40:360, 20:300] = 1.0
        with mock.patch.object(subject, "pick_model", return_value="isnet"), \
                mock.patch.object(subject, "Segmenter", return_value=fake):
            _, a, info = productcut.matte(self.root, self.photo, "purple vase", None, os.path.join(self.root, ".c"), self.log)
        self.assertEqual(info["by"], "isnet")
        self.assertIn("didn't find", info["note"])

    def test_no_model_at_all_is_a_clear_error(self):
        root = tempfile.mkdtemp()
        with mock.patch.object(subject, "pick_model", return_value=""):
            with self.assertRaises(StudioError) as e:
                productcut.matte(root, busy_photo(os.path.join(root, "p.jpg")), "", None, os.path.join(root, ".c"))
        self.assertIn("install.sh --vfx", str(e.exception))


@unittest.skipUnless(HAVE_CV, "needs numpy and cv2")
class Pieces(unittest.TestCase):
    def test_components_drop_specks_and_follow_a_tap(self):
        a = np.zeros((200, 200), np.float32)
        a[20:120, 20:120] = 1; a[150:190, 150:190] = 1; a[5:7, 190:192] = 1
        kept = productcut._components(a)
        self.assertGreater(kept[60, 60], 0.9)
        self.assertLess(kept[6, 191], 0.1)                     # speck gone
        tapped = productcut._components(a, (170 / 200, 170 / 200))
        self.assertGreater(tapped[170, 170], 0.9)
        self.assertLess(tapped[60, 60], 0.1)                   # only what you tapped
        self.assertIsNone(productcut._components(a, (0.5, 0.95)))   # tapped the background

    def test_sanity(self):
        with self.assertRaises(StudioError):
            productcut._check(np.zeros((100, 100), np.float32))
        with self.assertRaises(StudioError):
            productcut._check(np.ones((100, 100), np.float32))

    def test_png_transparency_wins(self):
        d = tempfile.mkdtemp()
        img = np.zeros((100, 80, 4), np.uint8); img[20:80, 20:60] = (10, 20, 200, 255)
        cv2.imwrite(os.path.join(d, "p.png"), img)
        _, a, info = productcut.matte(d, os.path.join(d, "p.png"), "anything", None, os.path.join(d, ".c"))
        self.assertEqual(info["by"], "png")

    def test_preview_is_written(self):
        d = tempfile.mkdtemp()
        rgb = np.full((300, 200, 3), 200, np.uint8); a = np.zeros((300, 200), np.float32); a[100:200, 50:150] = 1
        out = productcut.preview(rgb, a, os.path.join(d, "x", "p.jpg"))
        im = cv2.imread(out)
        self.assertGreater(int(im[150, 100].sum()), int(im[20, 20].sum()))   # outside the cut is dimmed


@unittest.skipUnless(HAVE_CV, "needs numpy and cv2")
class ScenesPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_dashboard import make_root
        from vstudio import server
        cls.root = make_root()
        r = sam_root()
        for p in ("tools", productcut.MODEL_DIR, ".venv-ml"):
            shutil.move(os.path.join(r, p), os.path.join(cls.root, p))
        cls.studio = server.Studio(cls.root, inbox=os.path.join(cls.root, "inbox"))
        server.Handler.studio = cls.studio
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def req(self, method, path, body=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=60)
        c.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body,
                  headers={"X-Studio": "1", "Content-Type": "application/json"})
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, (data if raw else json.loads(data or b"{}"))

    def test_cut_preview_then_scene_job(self):
        _, up = self.req("POST", "/api/upload/new")
        busy = busy_photo(os.path.join(tempfile.mkdtemp(), "table.jpg"))
        code, _ = self.req("PUT", f"/api/upload/{up['session']}/table.jpg", open(busy, "rb").read())
        self.assertEqual(code, 200)
        code, r = self.req("POST", "/api/scene/cut", {"upload": up["session"], "name": "table.jpg", "product": "blue cap"})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["by"], "sam3")
        code, img = self.req("GET", r["preview"], raw=True)
        self.assertEqual((code, img[:2]), (200, b"\xff\xd8"))       # a JPEG
        code, r = self.req("POST", "/api/scene/cut", {"upload": up["session"], "name": "table.jpg", "product": "blue cap",
                                                       "point": [0.02, 0.02]})
        self.assertFalse(r["ok"])                                   # tapped the empty corner: says so
        code, j = self.req("POST", "/api/scene", {"upload": up["session"], "name": "table.jpg", "product": "blue cap",
                                                   "prompt": "rainy street", "point": [0.55, 0.59], "place": "float"})
        self.assertEqual(code, 200, j)
        argv = j["argv"]
        self.assertEqual(argv[0], "scene")
        for flag in ("--product", "-p", "--pick", "--place", "-o"):
            self.assertIn(flag, argv)
        self.studio.jobs.cancel(j["id"])
        code, lst = self.req("GET", "/api/scenes")
        self.assertIn("scenes", lst)

    def test_rejects_paths(self):
        code, r = self.req("POST", "/api/scene/cut", {"upload": "../../etc", "name": "passwd"})
        self.assertNotEqual(code, 200)
        code, _ = self.req("GET", "/scenefile/..%2F..%2Fstudio.toml", raw=True)
        self.assertNotEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
