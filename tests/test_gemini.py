"""Gemini: picks a sensible model, watches clips and marks their best moments, falls back to the local model,
and customers' renders stay local unless allowed."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import analyze, gemini   # noqa: E402
from vstudio.assets import Clip      # noqa: E402


class Pick(unittest.TestCase):
    def test_newest_general_flash(self):
        names = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.5-flash-image", "gemini-3-flash", "gemini-3.6-flash-preview",
                 "gemini-3-pro", "gemini-3.6-flash-tts", "gemma-3-27b", "gemini-3.5-flash"]
        self.assertEqual(gemini.pick(names), "gemini-3.6-flash-preview")
        self.assertEqual(gemini.pick([n for n in names if "preview" not in n]), "gemini-3.5-flash")
        self.assertIsNone(gemini.pick(["gemini-3-pro", "gemma-3"]))


class Brain(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        open(os.path.join(self.root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3-flash"\n')

    def test_uses_gemini_then_falls_back(self):
        local = mock.Mock(up=lambda: True)
        local.chat.return_value = "from local"
        said = []
        b = gemini.Brain(self.root, local, say=said.append)
        with mock.patch.object(gemini, "_call", return_value={"candidates": [{"content": {"parts": [{"text": "from gemini"}]}}],
                                                              "usageMetadata": {"totalTokenCount": 42}}):
            self.assertEqual(b.chat("sys", "hi"), "from gemini")
        with mock.patch.object(gemini, "_call", side_effect=gemini.GeminiError("Gemini said 429")):
            self.assertEqual(b.chat("sys", "hi"), "from local")
            self.assertEqual(b.chat("sys", "again"), "from local")
        self.assertEqual(len(said), 1)                                   # told once, not every call
        self.assertIn("429", said[0])

    def test_busy_model_tries_the_backup(self):
        open(os.path.join(self.root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3.8-flash"\nbackup = "gemini-3.7-flash"\n')
        seen = []

        def fake(key, model, system, parts, temperature=0.7, json_out=False, timeout=180):
            seen.append(model)
            if model == "gemini-3.8-flash":
                raise gemini.GeminiError("Gemini said 503: high demand")
            return "ok"
        with mock.patch.object(gemini, "generate", fake):
            self.assertEqual(gemini.Brain(self.root, mock.Mock()).chat("s", "u"), "ok")
        self.assertEqual(seen, ["gemini-3.8-flash", "gemini-3.7-flash"])
        seen.clear()

        def bad(key, model, *a, **k):
            seen.append(model)
            raise gemini.GeminiError("Gemini said 400: API key not valid")
        with mock.patch.object(gemini, "generate", bad), self.assertRaises(gemini.GeminiError):
            gemini.ask(gemini.settings(self.root), "", [{"text": "x"}])
        self.assertEqual(seen, ["gemini-3.8-flash"])                   # a real error doesn't hammer the backups

    def test_customers_stay_local(self):
        self.assertTrue(gemini.enabled(self.root))
        with mock.patch.dict(os.environ, {"STUDIO_AI": "local"}):
            self.assertFalse(gemini.enabled(self.root))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Watch(unittest.TestCase):
    def test_watch_sets_description_quality_and_best_moment(self):
        root = tempfile.mkdtemp()
        open(os.path.join(root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3-flash"\n')
        clips = []
        for n in range(2):
            p = os.path.join(root, f"c{n}.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:d=6:r=30",
                            "-pix_fmt", "yuv420p", p], check=True)
            clips.append(Clip(path=p, name=f"c{n}.mp4", kind="video", hero=False, duration=6.0, width=1080, height=1920, fps=30,
                              analysis={"ok": True, "n": 30, "score": [1.0] * 30}, quality=0.5))
        sent = {}

        def fake(key, model, system, parts, temperature=0.7, json_out=False, timeout=180):
            sent["parts"] = parts
            return json.dumps({"clips": [{"clip": 1, "description": "honey pours off a dipper", "quality": 9, "issues": [],
                                          "best": {"start": 3.0, "end": 5.0}, "why": "the pour"},
                                         {"clip": 2, "description": "a blurry kitchen", "quality": 2, "issues": ["blurry"],
                                          "best": {"start": 0, "end": 1}}]})
        cache = os.path.join(root, "cache")
        with mock.patch.object(gemini, "generate", fake):
            self.assertEqual(gemini.watch(root, clips, "raw honey", cache, mock.Mock()), 2)
        vids = [p for p in sent["parts"] if "inline_data" in p]
        self.assertEqual(len(vids), 2)
        self.assertLess(max(len(v["inline_data"]["data"]) for v in vids), 400_000)  # tiny proxies, not the 1080p files
        a, b = clips
        self.assertEqual(a.description, "honey pours off a dipper")
        self.assertGreater(a.quality, b.quality)
        self.assertEqual(a.analysis["ai_window"], [3.0, 5.0])
        self.assertEqual(b.analysis["ai"]["issues"], ["blurry"])
        # the editor now prefers its moment on an otherwise flat clip
        self.assertAlmostEqual(analyze.best_window(a, 1.5, 0.3, 0.2), 3.0, delta=0.5)
        # second time: from the cache, no request
        again = [Clip(path=c.path, name=c.name, kind="video", hero=False, duration=6.0, width=1080, height=1920, fps=30,
                      analysis={"ok": True, "n": 30, "score": [1.0] * 30}) for c in clips]
        with mock.patch.object(gemini, "generate", side_effect=AssertionError("should be cached")):
            self.assertEqual(gemini.watch(root, again, "raw honey", cache, mock.Mock()), 2)
        self.assertEqual(again[0].description, "honey pours off a dipper")


if __name__ == "__main__":
    unittest.main()
