"""Caption looks: picked for the content and feel, the right words emphasised, editable afterwards."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vstudio import caplooks, config, gemini, server   # noqa: E402
import test_customers as tc                           # noqa: E402

ROOT = os.path.dirname(HERE)


def brand(env):
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "brands"))
    open(os.path.join(root, "brands", "b.env"), "w").write(env)
    return root, config.load_brand(root, "b")


class Picking(unittest.TestCase):
    def test_rules_fit_the_content(self):
        _, b = brand('SUBJECT="raw Libyan thyme honey"\n')
        self.assertEqual(b.CAPTION_LOOK, "auto")
        self.assertEqual(caplooks.rule_look(b, voiced=False)[0], "editorial")
        _, b = brand('SUBJECT="my own footage"\nVOICE_STYLE="edit"\nGRADE="punch"\nBEAT_FX="0.7"\n')
        self.assertEqual(caplooks.rule_look(b, voiced=False), ("impact", "hype edit"))
        _, b = brand('SUBJECT="gym coaching"\nVOICE_STYLE="natural"\n')
        self.assertEqual(caplooks.rule_look(b, voiced=True)[0], "karaoke")     # someone talking: words follow the voice
        _, b = brand('SUBJECT="x"\nCAPTION_MODE="max"\n')
        self.assertEqual(b.CAPTION_LOOK, "brand")                              # a hand-tuned brand keeps its captions

    def test_emphasis_words_and_their_timings(self):
        self.assertEqual(caplooks.rule_emphasis(["It's only £9 this week", "The thickest honey you've tried"]),
                         [["£9"], ["thickest"]])
        words = [{"text": t, "start": i * .5, "end": i * .5 + .4} for i, t in enumerate("the thickest honey. the thickest again".split())]
        lines = [{"text": "the thickest honey.", "start": 0, "end": 1.4}, {"text": "the thickest again", "start": 1.5, "end": 2.9}]
        self.assertEqual(caplooks.emphasis_indices(words, lines, [["thickest"], []]), [1])   # only inside its own line

    def test_gemini_picks_look_and_words(self):
        root, b = brand('SUBJECT="streetwear caps"\n')
        open(os.path.join(root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3-flash"\n')
        reply = json.dumps({"look": "cinematic", "why": "moody fashion film", "emphasis": [["black"], ["invented"]]})
        with mock.patch.object(gemini, "ask", return_value=reply):
            r = caplooks.decide(root, b, ["The black cap.", "Worn everywhere"], False)
        self.assertEqual((r["look"], r["by"]), ("cinematic", "gemini"))
        self.assertEqual(r["emphasis"], [["black"], []])                       # words not in the line are dropped
        with mock.patch.object(gemini, "ask", return_value=reply):
            r = caplooks.decide(root, b, ["The black cap.", "Worn everywhere"], False, choice="boxed")
        self.assertEqual(r["look"], "boxed")                                   # your choice stands

    def test_apply_keeps_a_brands_own_font(self):
        font = tempfile.NamedTemporaryFile(suffix=".ttf", delete=False).name        # any font file the brand chose
        _, b = brand(f'SUBJECT="x"\nCAPTION_FONT="{font}"\n')
        ch = caplooks.apply(b, "boxed", position="high")
        self.assertNotIn("CAPTION_FONT", ch)
        self.assertEqual((b.CAPTION_STYLE, b.CAPTION_POSITION, b.CAPTION_MODE), ("box", "high", "clean"))


class Renderer(unittest.TestCase):
    def test_reveal_box_and_emphasis_render(self):
        d = tempfile.mkdtemp()
        words = [{"text": t, "start": i * .4, "end": i * .4 + .35} for i, t in enumerate("raw thyme honey from Libya".split())]
        json.dump(words, open(os.path.join(d, "w.json"), "w")); json.dump([1], open(os.path.join(d, "e.json"), "w"))
        out = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "captions.py"), "--timings", os.path.join(d, "w.json"),
                              "--out-dir", os.path.join(d, "o"), "--mode", "reveal", "--style", "box", "--duration", "3",
                              "--w", "270", "--h", "480", "--emphasis", os.path.join(d, "e.json")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("5 caption states", out.stdout)                         # one per word: the phrase builds up


class Recaption(tc.LanDashboard):
    def test_edit_captions_makes_a_new_version_from_the_plan(self):
        A = server.Handler.auth
        A.add("mahir", tc.PW, admin=True)
        ck = self.login("mahir", tc.PW)
        d = os.path.join(self.root, "output", "honey", "20261201-0300-draft")
        os.makedirs(d)
        open(os.path.join(d, "v1.mp4"), "wb").write(b"x")
        json.dump({"variations": [{"variation": "v1", "file": "v1.mp4"}], "draft": True}, open(os.path.join(d, "manifest.json"), "w"))
        clips = os.path.join(self.root, "clips"); os.makedirs(clips)
        words = [{"text": t, "start": i * .5, "end": i * .5 + .4} for i, t in enumerate("raw thyme honey poured slow".split())]
        lines = [{"text": "raw thyme honey", "start": 0, "end": 1.4}, {"text": "poured slow", "start": 1.5, "end": 2.4}]
        json.dump({"version": 1, "variation": 1, "clips_dir": clips, "script": "", "voice": {"wav": None, "total": 3, "words": words, "lines": lines},
                   "shots": []}, open(os.path.join(d, "plan-v1.json"), "w"))
        server.Handler.studio.jobs._next = lambda: None
        _, info, _, _ = self.req("GET", "/api/plan/honey/20261201-0300-draft/1", cookie=ck)
        self.assertIn("boxed", info["looks"])
        c, j, _, _ = self.req("POST", "/api/recaption", {"brand": "honey", "run": "20261201-0300-draft", "variation": "v1",
                              "look": "boxed", "position": "high", "scale": 1.2,
                              "lines": ["raw THYME honey", "poured really slowly"], "emphasis": [["THYME"], ["slowly"]]}, cookie=ck)
        self.assertEqual(c, 200, j)
        a = j["argv"]
        self.assertIn("--no-direct", a); self.assertIn("--draft", a)
        p = json.load(open(a[a.index("--use-plan") + 1]))
        self.assertEqual([w["text"] for w in p["voice"]["words"]], ["raw", "THYME", "honey", "poured", "really", "slowly"])
        self.assertEqual(p["voice"]["words"][1]["start"], 0.5)                 # same word count: timing kept
        self.assertTrue(1.5 <= p["voice"]["words"][3]["start"] < p["voice"]["words"][5]["start"] < 2.4)   # re-timed in its line
        self.assertEqual(p["captions"]["look"], "boxed")
        self.assertEqual(p["captions"]["words"], ["THYME", "slowly"])
        self.assertEqual((p["captions"]["position"], p["captions"]["scale"]), ("high", 1.2))


if __name__ == "__main__":
    unittest.main()
