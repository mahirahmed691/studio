"""Paid packs build and install cleanly (only in the private repo: packs/ isn't published)."""
import json
import os
import sys
import tempfile
import unittest
import wave
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKS = os.path.join(ROOT, "packs")
sys.path.insert(0, ROOT)


@unittest.skipUnless(os.path.isfile(os.path.join(PACKS, "build.py")), "packs/ is private")
class PaidPacks(unittest.TestCase):
    def test_every_pack_builds_installs_and_its_kits_load(self):
        sys.path.insert(0, PACKS)
        import build                                                    # packs/build.py
        from vstudio import extras
        from vstudio.config import load_brand
        out = tempfile.mkdtemp()
        for name in sorted(d for d in os.listdir(PACKS) if os.path.isfile(os.path.join(PACKS, d, "pack.json"))):
            zp = build.build(name, out)
            with zipfile.ZipFile(zp) as z:
                names = z.namelist()
                self.assertFalse([n for n in names if n.endswith((".py", ".sh"))])
                for n in names:
                    if n.endswith(".wav"):
                        w = wave.open(z.open(n))
                        self.assertEqual(w.getframerate(), 48000, n)
                        self.assertGreater(w.getnframes(), 48000 * 0.15, n)
            r = tempfile.mkdtemp()
            os.makedirs(os.path.join(r, "brands"))
            import shutil
            shutil.copy(os.path.join(ROOT, "brands", "example.env"), os.path.join(r, "brands"))
            pk = extras.install(r, zp)
            self.assertEqual(pk["skipped"], [])
            meta = json.load(open(os.path.join(PACKS, name, "pack.json")))
            self.assertGreater(pk["looks"], 0)
            for kit, path in extras.kits(r).items():
                shutil.copy(path, os.path.join(r, "brands", f"k-{kit}.env"))
                b = load_brand(r, f"k-{kit}")                          # kit's GRADE is one of the pack's looks
                self.assertIn(b.GRADE, extras.looks(r))
            for tag in meta.get("sfx_tags", {}):
                self.assertTrue(any(f.startswith(tag) for d in extras.dirs(r, "sfx") for f in os.listdir(d)), tag)


    def test_trigger_words_dont_fire_on_ordinary_shots(self):
        """Matching is by substring, so a short or generic word puts a sound on the wrong shot (fast → breakfast)."""
        ordinary = ("breakfast on a table", "pancakes in a cafe", "company showcase video", "personal trainer talking to camera",
                    "plate of food", "angel wings", "captured outdoors", "slow camera pan across the room", "a coach smiling",
                    "camera pans over the shop", "texture of the bread", "drop shipping", "hearty stew")
        words = {}
        for name in os.listdir(PACKS):
            pj = os.path.join(PACKS, name, "pack.json")
            if os.path.isfile(pj):
                for tag, ws in json.load(open(pj)).get("sfx_tags", {}).items():
                    for w in ws:
                        words[w] = f"{name}:{tag}"
        hits = [(w, words[w], o) for o in ordinary for w in words if w in o]
        self.assertEqual(hits, [])
        all_tags = [t for name in os.listdir(PACKS) if os.path.isfile(os.path.join(PACKS, name, "pack.json"))
                    for t in json.load(open(os.path.join(PACKS, name, "pack.json"))).get("sfx_tags", {})]
        self.assertEqual(len(all_tags), len(set(all_tags)))                  # no two packs claim the same new tag


if __name__ == "__main__":
    unittest.main()
