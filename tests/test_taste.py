"""Taste: votes from picks, finals, deletions and posted results become per-brand weights that nudge the judge."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import editor, taste, trash                    # noqa: E402

FAST = {"pace": 0.9, "hook": 0.7, "hook_motion": 0.8, "motion": 0.7, "arc": 0.7, "slow": 0.1, "ramp": 0.1,
        "variety": 0.9, "on_script": 0.5, "photos": 0.0, "quality": 0.6, "story": 0.0, "energy": 1.0}
SLOW = dict(FAST, pace=0.3, hook_motion=0.2, motion=0.2, slow=0.6, energy=0.0, story=1.0)


def root_with(runs, picks=None, finals=(), results=()):
    r = tempfile.mkdtemp()
    for run, vs in runs.items():
        rd = os.path.join(r, "output", "honey", run)
        os.makedirs(rd)
        man = {"variations": []}
        for name, feats, look in vs:
            open(os.path.join(rd, f"{name}.mp4"), "w").write("x")
            man["variations"].append({"variation": name, "file": f"{name}.mp4",
                                      "taste": {"features": feats, "look": look, "music": "library"}})
        json.dump(man, open(os.path.join(rd, "manifest.json"), "w"))
    os.makedirs(os.path.join(r, ".studio", "jobs"))
    json.dump(picks or {}, open(os.path.join(r, ".studio", "picks.json"), "w"))
    for i, (run, vs) in enumerate(finals):
        jd = os.path.join(r, ".studio", "jobs", f"f{i}"); os.makedirs(jd)
        json.dump({"kind": "final", "state": "done", "meta": {"from": f"honey/{run}", "variations": vs}},
                  open(os.path.join(jd, "job.json"), "w"))
    if results:
        with open(os.path.join(r, ".studio", "results.jsonl"), "w") as f:
            for i, (run, v, views) in enumerate(results):
                f.write(json.dumps({"id": f"r{i}", "brand": "honey", "run": run, "variation": v, "views": views}) + "\n")
    return r


class Learning(unittest.TestCase):
    def test_learns_you_keep_fast_edits(self):
        runs = {f"2026110{i}-100000": [("v1", FAST, "pop"), ("v2", SLOW, "editorial")] for i in range(1, 5)}
        picks = {f"honey/{k}": ["v1"] for k in runs}
        r = root_with(runs, picks)
        t = taste.load(r, "honey")
        self.assertGreater(t["weights"]["pace"], 0)
        self.assertGreater(taste.bonus(t, FAST), 0.2)
        self.assertLess(taste.bonus(t, SLOW), -0.2)
        x = taste.explain(r, "honey")
        said = {l["text"] for l in x["likes"]}                       # fast vs slow differ on several things at once
        self.assertTrue(said & {"faster cutting", "openers with movement", "high-energy footage", "less slow motion",
                                "Gemini's energy cuts", "cuts other than Gemini's story cut"}, said)
        self.assertEqual(taste.best_look(t, {"pop", "editorial"}), "pop")

    def test_finals_and_deletions_count_and_deletions_survive_the_trash(self):
        runs = {"20261101-100000-draft": [("v1", SLOW, "editorial"), ("v2", FAST, "pop")],
                "20261102-100000-draft": [("v1", SLOW, "editorial"), ("v2", FAST, "pop")]}
        r = root_with(runs, finals=[("20261101-100000-draft", ["v1"]), ("20261102-100000-draft", ["v1"])])
        rd = os.path.join(r, "output", "honey", "20261102-100000-draft")
        trash.trash_variation(r, rd, "honey", "20261102-100000-draft", "v2", os.path.join(rd, "manifest.json"))
        taste.learn(r, "honey")
        trash.purge(r, 0)                                     # the Trash empties…
        ex = taste.learn(r, "honey")["examples"]
        self.assertEqual(ex["20261102-100000-draft/v2"]["label"], taste.LABELS["deleted"])   # …the vote stays
        self.assertEqual(ex["20261101-100000-draft/v1"]["label"], taste.LABELS["final"])
        self.assertLess(taste.bonus(taste.load(r, "honey"), FAST), 0)

    def test_results_outrank_picks(self):
        runs = {f"2026110{i}-100000": [("v1", SLOW, "editorial"), ("v2", FAST, "pop")] for i in range(1, 5)}
        picks = {f"honey/{k}": ["v1"] for k in runs}                       # you picked the slow ones…
        res = [(k, "v1", 300) for k in runs] + [(k, "v2", 40000) for k in runs]   # …the fast ones did 100× better
        r = root_with(runs, picks, results=res)
        t = taste.load(r, "honey")
        self.assertGreater(taste.bonus(t, FAST), taste.bonus(t, SLOW))
        self.assertEqual(taste.explain(r, "honey")["posted"], 8)

    def test_no_votes_no_nudge(self):
        r = root_with({"20261101-100000": [("v1", FAST, "pop")]})
        self.assertIsNone(taste.load(r, "honey"))
        self.assertEqual(taste.bonus(None, FAST), 0.0)
        self.assertIn("vote", taste.explain(r, "honey")["note"])

    def test_bonus_is_capped(self):
        t = {"weights": {k: 50.0 for k in editor.FEATURES}, "means": {k: 0.0 for k in editor.FEATURES},
             "confidence": 1.0, "votes": 40}
        self.assertEqual(taste.bonus(t, FAST), taste.CAP)


class Judge(unittest.TestCase):
    def test_smarter_cut_terms_and_taste_in_the_score(self):
        from types import SimpleNamespace as NS
        def clip(i, motion, q=0.7):
            return NS(id=f"c{i}", kind="video", quality=q, name=f"c{i}", description="",
                      analysis={"ok": True, "n": 40, "score": [0.5] * 40, "motion": [motion] * 40})
        def shot(c, dur, line=0):
            return NS(clip=c, src_in=0.0, dur=dur, slow=1.0, ramp=None, line=line, start=0, end=dur)
        moving = [shot(clip(i, 4 + i * 4), 1.5) for i in range(5)]           # short moving opener, rising energy
        sagging = [shot(clip(i, 20 - i * 4), 3.5 if i == 0 else 1.5) for i in range(5)]   # long opener, sagging
        a, why_a = editor.score(moving)
        b, _ = editor.score(sagging)
        self.assertGreater(why_a["arc"], 0)
        self.assertGreater(a, b - 0.01)
        f = editor.features(moving, None, "gemini energy")
        self.assertEqual(f["energy"], 1.0)
        t = {"weights": {k: (1.0 if k == "energy" else 0.0) for k in editor.FEATURES}, "means": {"energy": 0.0},
             "confidence": 0.9, "votes": 10}
        self.assertGreater(editor.score(moving, None, t, "gemini energy")[0], editor.score(moving, None, None, "gemini energy")[0])


class Opener(unittest.TestCase):
    def _clip(self, i, motion, q=0.6, peak_at=None):
        from vstudio.assets import Clip
        mo = [motion] * 60
        sc = [0.5] * 60
        if peak_at is not None:                                  # a burst of movement and quality mid-clip
            for k in range(peak_at, peak_at + 8):
                mo[k], sc[k] = 22.0, 0.9
        return Clip(path=f"/x/c{i}.mp4", name=f"c{i}.mp4", kind="video", hero=False, duration=15.0, width=1080,
                    height=1920, fps=30, id=f"c{i}", quality=q,
                    analysis={"ok": True, "n": 60, "score": sc, "motion": mo})

    def test_a_static_opener_is_replaced_by_a_moving_moment(self):
        from vstudio.config import load_brand
        from vstudio.plan import Shot
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "brands"))
        open(os.path.join(d, "brands", "t.env"), "w").write('SUBJECT="x"\n')
        b = load_brand(d, "t")
        dull, a, c, burst = self._clip(0, 1.0, 0.5), self._clip(1, 6.0), self._clip(2, 6.0), self._clip(3, 4.0, 0.7, peak_at=30)
        shots = []
        for i, cl in enumerate((dull, a, c)):
            sh = Shot(i * 1.8, (i + 1) * 1.8, i, clip=cl, src_in=1.0)
            shots.append(sh)
        new, note = __import__("vstudio.editor", fromlist=["x"]).improve_opener(shots, [dull, a, c, burst], b)
        self.assertIs(new[0].clip, burst)
        self.assertTrue(30 / 6 - 1.8 <= new[0].src_in <= 30 / 6)     # the 1.8 s window covers its burst (6 samples/s)
        self.assertIn("opener", note)
        same, note2 = __import__("vstudio.editor", fromlist=["x"]).improve_opener(new, [dull, a, c, burst], b)
        self.assertEqual(note2, "")                                   # already strong: left alone


if __name__ == "__main__":
    unittest.main()
