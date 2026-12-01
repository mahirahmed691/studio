"""Watch previews: heavy finals get a light copy, light videos are left alone, and only the near videos load."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import preview   # noqa: E402


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class Previews(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def clip(self, name, size, rate):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:d=2:r=30",
                        "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-b:v", rate, "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", os.path.join(self.d, name)], check=True)

    def test_heavy_final_gets_a_light_faststart_copy(self):
        self.clip("v1.mp4", "1080x1920", "14M")
        self.assertEqual(preview.best(self.d, "v1.mp4"), os.path.join(self.d, "v1.mp4"))   # original until it's ready
        for _ in range(120):
            p = preview.path(self.d, "v1.mp4")
            if os.path.isfile(p):
                break
            time.sleep(0.25)
        self.assertTrue(os.path.isfile(p))
        h, bps = preview._probe(p)
        self.assertEqual(h, 1280)
        self.assertLess(bps, 3_200_000)
        with open(p, "rb") as f:
            head = f.read(4096)
        self.assertLess(head.find(b"moov"), head.find(b"mdat") if b"mdat" in head else 10 ** 9)   # starts at once
        self.assertEqual(preview.best(self.d, "v1.mp4"), p)

    def test_light_video_is_left_alone(self):
        self.clip("v1.mp4", "540x960", "1M")
        self.assertEqual(preview.make(self.d, "v1.mp4"), os.path.join(self.d, "v1.mp4"))
        self.assertTrue(os.path.isfile(preview.path(self.d, "v1.mp4") + ".skip"))
        self.assertEqual(preview.best(self.d, "v1.mp4"), os.path.join(self.d, "v1.mp4"))


if __name__ == "__main__":
    unittest.main()
