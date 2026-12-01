"""Gemini edits, studio judges: the judge rewards good windows and best moments and punishes repeats; Gemini's cuts
are made safe; suggestions are kept only when they don't make the edit worse."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import config, editor, gemini   # noqa: E402
from vstudio.assets import Clip             # noqa: E402
from vstudio.plan import Shot               # noqa: E402


def clip(cid, q, peak_at=None, dur=8.0, ai=None, issues=()):
    sc = [1.0] * int(dur * 6)
    if peak_at is not None:
        for i in range(int(peak_at * 6), min(len(sc), int((peak_at + 2) * 6))):
            sc[i] = 5.0
    c = Clip(path=f"/x/{cid}.mp4", name=f"{cid}.mp4", kind="video", hero=False, duration=dur, width=1080, height=1920, fps=30,
             id=cid, analysis={"ok": True, "n": len(sc), "score": sc}, quality=q, description=f"clip {cid}")
    if ai:
        c.analysis["ai_window"] = ai
    c.analysis["ai"] = {"quality": round(q * 9 + 1), "issues": list(issues)}
    return c


class Judge(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "brands"))
        open(os.path.join(root, "brands", "b.env"), "w").write('SUBJECT="honey"\nRAMPS="1"\nRAMP_MAX="1"\n')
        self.brand = config.load_brand(root, "b")
        self.a, self.b, self.c = clip("a", 0.9, peak_at=4, ai=[4, 6]), clip("b", 0.6, peak_at=1), clip("c", 0.3, issues=["shaky"])
        self.clips = [self.a, self.b, self.c]

    def shots(self, plan):
        out = []
        for n, (c, src) in enumerate(plan):
            s = Shot(n * 2.0, n * 2.0 + 2.0, n)
            s.clip, s.src_in, s.slow = c, src, 1.0
            out.append(s)
        return out

    def test_judge_prefers_best_moments_and_variety(self):
        good = editor.score(self.shots([(self.a, 4.0), (self.b, 1.0), (self.a, 0.5)]))[0]
        dull = editor.score(self.shots([(self.a, 0.5), (self.b, 5.0), (self.a, 0.8)]))[0]
        self.assertGreater(good, dull)                                   # the measured best windows win
        repeat = editor.score(self.shots([(self.a, 4.0), (self.a, 4.2), (self.b, 1.0)]))
        self.assertGreater(good, repeat[0])
        self.assertEqual(repeat[1]["back_to_back"], 1)
        self.assertEqual(repeat[1]["reused_footage"], 1)
        shaky = editor.score(self.shots([(self.c, 1.0), (self.b, 1.0), (self.a, 4.0)]))
        self.assertEqual(shaky[1]["problem_shots"], 1)
        self.assertLess(shaky[0], good)                                  # a weak opener costs the most

    def test_gemini_cut_is_made_safe(self):
        base = self.shots([(self.b, 1.0), (self.b, 5.0), (self.c, 1.0)])
        cut = [{"slot": 1, "clip": "a", "in": 7.9, "treatment": "normal"},          # past the end: clamped
               {"slot": 2, "clip": "nope", "in": 1},                                # unknown clip: left alone
               {"slot": 3, "clip": "a", "in": 4.0, "treatment": "slow"}]
        new = editor.apply_cut(base, cut, self.clips, self.brand)
        self.assertIs(new[0].clip, self.a)
        self.assertLessEqual(new[0].src_in + new[0].dur / new[0].slow, self.a.duration - self.brand.TRIM_TAIL + 1e-6)
        self.assertIs(new[1].clip, self.b)
        self.assertGreater(new[2].slow, 1.2)
        self.assertIs(base[0].clip, self.b)                              # the original plan is untouched

    def test_choose_and_fixes_only_when_better(self):
        weak = self.shots([(self.c, 1.0), (self.b, 5.0), (self.b, 1.0)])
        strong = editor.apply_cut(weak, [{"slot": 1, "clip": "a", "in": 4.0}], self.clips, self.brand)
        name, chosen, board = editor.choose([("studio", weak), ("gemini story", strong)], {})
        self.assertEqual(name, "gemini story")
        self.assertEqual(board[0]["cut"], "gemini story")
        fixed, done = editor.apply_fixes(weak, [{"shot": 1, "clip": "a", "in": 4.0, "why": "weak opener"},
                                                {"shot": 1, "clip": "c", "in": 0.5, "why": "worse"}], self.clips, self.brand, {})
        self.assertEqual(len(done), 1)
        self.assertIs(fixed[0].clip, self.a)                             # the swap back to the shaky clip was dropped

    def test_propose_reads_gemini(self):
        root = tempfile.mkdtemp()
        open(os.path.join(root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3-flash"\n')
        reply = json.dumps({"cuts": [{"name": "story", "shots": [{"slot": 1, "clip": "a", "in": 4, "treatment": "ramp"}]},
                                     {"name": "energy", "shots": []}]})
        with mock.patch.object(gemini, "ask", return_value=reply) as ask:
            cuts = editor.propose(root, self.shots([(self.b, 1.0)]), [{"text": "watch it pour"}], self.clips, self.brand,
                                  previous=[["b"]])
        self.assertEqual([n for n, _ in cuts], ["story", "energy"])
        prompt = ask.call_args[0][2][0]["text"]
        self.assertIn("best moment 4.0-6.0s", prompt)
        self.assertIn("problems: shaky", prompt)
        self.assertIn("Make clearly different choices", prompt)


if __name__ == "__main__":
    unittest.main()
