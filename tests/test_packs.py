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
                        self.assertGreater(w.getnframes(), 48000 * 0.3, n)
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


if __name__ == "__main__":
    unittest.main()
