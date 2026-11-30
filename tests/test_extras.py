"""Open core: extras packs (data only), brand kits, `init`, and the public snapshot."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import extras, filmlook          # noqa: E402
from vstudio.config import ConfigError, load_brand   # noqa: E402

STARTER = os.path.join(ROOT, "examples", "extras", "starter-pack")


def zip_dir(src, dst, extra=None):
    with zipfile.ZipFile(dst, "w") as z:
        for dp, _, fs in os.walk(src):
            for f in fs:
                p = os.path.join(dp, f)
                z.write(p, os.path.relpath(p, os.path.dirname(src)))
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return dst


def fresh_root():
    r = tempfile.mkdtemp()
    os.makedirs(os.path.join(r, "brands"))
    shutil.copy(os.path.join(ROOT, "brands", "example.env"), os.path.join(r, "brands", "example.env"))
    return r


class Packs(unittest.TestCase):
    def test_install_list_use_remove(self):
        r = fresh_root()
        z = zip_dir(STARTER, os.path.join(r, "starter.zip"), {"starter-pack/run-me.sh": "rm -rf ~", "starter-pack/hook.py": "x"})
        pk = extras.install(r, z)
        self.assertEqual(pk["slug"], "starter-pack")
        self.assertEqual((pk["looks"], pk["kits"]), (2, 1))
        self.assertEqual(sorted(pk["skipped"]), ["hook.py", "run-me.sh"])           # code never installed
        self.assertFalse(os.path.exists(os.path.join(r, "extras", "starter-pack", "run-me.sh")))
        lk = extras.looks(r, filmlook.LOOKS)
        self.assertIn("teal-orange", lk)
        self.assertIn("teal-orange", filmlook.all_looks(r))
        self.assertIn("golden", filmlook.all_looks(r))                               # built-ins still there
        b = load_brand(r, "example", {"GRADE": "teal-orange"})                        # an extras look is a valid GRADE
        self.assertEqual(b.GRADE, "teal-orange")
        self.assertEqual(sorted(extras.kits(r)), ["cafe"])
        extras.install(r, z)                                                         # reinstall = upgrade, no error
        extras.remove(r, "starter-pack")
        self.assertEqual(extras.packs(r), [])
        with self.assertRaises(ConfigError):
            load_brand(r, "example", {"GRADE": "teal-orange"})                        # gone with its pack

    def test_unsafe_zips_are_refused(self):
        r = fresh_root()
        bad = os.path.join(r, "bad.zip")
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("pack/../../escape.json", "{}")
        with self.assertRaises(ValueError):
            extras.install(r, bad)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(r), "escape.json")))
        notzip = os.path.join(r, "x.zip")
        open(notzip, "w").write("hello")
        with self.assertRaises(ValueError):
            extras.install(r, notzip)
        with self.assertRaises(KeyError):
            extras.remove(r, "../brands")

    def test_look_files_are_clamped_and_bad_ones_skipped(self):
        p = extras.parse_look({"con": 99, "sat": -5, "wb": [9, 1, 0], "mono": 1})
        self.assertEqual((p["con"], p["sat"], p["mono"]), (2.0, 0.0, True))
        self.assertEqual(p["wb"], (1.5, 1.0, 0.5))
        r = fresh_root()
        d = os.path.join(r, "extras", "mine", "looks")
        os.makedirs(d)
        open(os.path.join(d, "broken.json"), "w").write("{not json")
        json.dump({"con": 1.2}, open(os.path.join(d, "golden.json"), "w"))          # clashes with a built-in
        lk = extras.looks(r, filmlook.LOOKS)
        self.assertNotIn("broken", lk)
        self.assertIn("mine-golden", lk)                                             # renamed, built-in untouched
        self.assertEqual(filmlook.all_looks(r)["golden"], filmlook.LOOKS["golden"])


class SfxTags(unittest.TestCase):
    def test_packs_add_new_sound_tags_but_cant_redefine_built_ins(self):
        from types import SimpleNamespace as NS
        from vstudio import sound
        r = fresh_root()
        d = os.path.join(r, "extras", "foods")
        os.makedirs(os.path.join(d, "sfx"))
        json.dump({"name": "Foods", "sfx_tags": {"sizzle": ["fry", "grill"], "pour": ["everything"], "bad": "nope"}},
                  open(os.path.join(d, "pack.json"), "w"))
        open(os.path.join(d, "sfx", "sizzle-1.wav"), "wb").write(b"RIFF")
        tags = extras.sfx_tags(r)
        self.assertEqual(tags, {"sizzle": ("fry", "grill")})                       # pour is built in; bad isn't a list
        brand = NS(SFX_AUTO=1, SFX_VOLUME=0.5, RAMP_WHOOSH=0)
        shot = NS(clip=NS(description="burger patty on a hot grill", name="c1.mov"), start=2.0, ramp=None)
        ev = sound.events([shot], brand, extras.dirs(r, "sfx"), r, (), tags)
        self.assertEqual([os.path.basename(e[0]) for e in ev], ["sizzle-1.wav"])
        self.assertEqual(sound.events([shot], brand, extras.dirs(r, "sfx"), r), [])  # without the pack's tags: nothing


class Init(unittest.TestCase):
    def run_cli(self, root, *args):
        env = dict(os.environ, STUDIO_ROOT=root, PYTHONPATH=ROOT)
        return subprocess.run([sys.executable, "-m", "vstudio", *args], capture_output=True, text=True, env=env, cwd=root)

    def test_init_from_example_and_from_kit(self):
        r = fresh_root()
        p = self.run_cli(r, "init", "my-cafe", "-s", "Handmade soy candles")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        b = load_brand(r, "my-cafe")
        self.assertEqual(b.SUBJECT, "Handmade soy candles")
        self.assertNotEqual(self.run_cli(r, "init", "my-cafe").returncode, 0)        # never overwrites
        self.assertNotEqual(self.run_cli(r, "init", "../evil").returncode, 0)
        self.assertNotEqual(self.run_cli(r, "init", "x", "--kit", "cafe").returncode, 0)   # no pack yet
        extras.install(r, zip_dir(STARTER, os.path.join(r, "s.zip")))
        p = self.run_cli(r, "init", "corner-cafe", "--kit", "cafe")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(load_brand(r, "corner-cafe").GRADE, "teal-orange")


@unittest.skipUnless(shutil.which("git"), "git missing")
class PublicSnapshot(unittest.TestCase):
    def test_private_brands_and_history_stay_private(self):
        src, dest = tempfile.mkdtemp(), tempfile.mkdtemp()
        g = lambda d, *a: subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, check=True)   # noqa: E731
        for d in (src, dest):
            g(d, "init", "-q"); g(d, "config", "user.email", "t@t"); g(d, "config", "user.name", "t")
        os.makedirs(os.path.join(src, "brands")); os.makedirs(os.path.join(src, "scripts")); os.makedirs(os.path.join(src, "vstudio"))
        shutil.copy(os.path.join(ROOT, "scripts", "publish.sh"), os.path.join(src, "scripts", "publish.sh"))
        open(os.path.join(src, "vstudio", "__init__.py"), "w").write('__version__ = "9.9.9"\n')
        open(os.path.join(src, "brands", "example.env"), "w").write('SUBJECT="example"\n')
        open(os.path.join(src, "brands", "mine.env"), "w").write('SUBJECT="secret recipe"\n')
        open(os.path.join(src, ".publicignore"), "w").write("# private\nbrands/mine.env\n.publicignore\n")
        g(src, "add", "-A"); g(src, "commit", "-qm", "private history: my launch plans")
        p = subprocess.run(["sh", "scripts/publish.sh", dest], cwd=src, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.exists(os.path.join(dest, "brands", "example.env")))
        self.assertFalse(os.path.exists(os.path.join(dest, "brands", "mine.env")))
        self.assertFalse(os.path.exists(os.path.join(dest, ".publicignore")))
        log = g(dest, "log", "--format=%s").stdout
        self.assertEqual(log.strip(), "studio v9.9.9")                               # one clean commit, no private history
        open(os.path.join(src, "brands", "example.env"), "w").write('SUBJECT="leak sk-' + "a" * 30 + '"\n')
        g(src, "commit", "-qam", "oops")
        p = subprocess.run(["sh", "scripts/publish.sh", dest], cwd=src, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)                                         # secret scan stops it
        self.assertIn("secret", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
