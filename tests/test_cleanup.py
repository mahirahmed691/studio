"""Smart clean-up: what's found, what's protected, what goes where, and that everything trashed comes back."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import cleanup, trash                         # noqa: E402

DAY = 86400


def touch(path, age_days=0.0, size=1000):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    t = time.time() - age_days * DAY
    os.utime(path, (t, t))
    return path


def age_dir(d, days):
    t = time.time() - days * DAY
    for dp, dn, fs in os.walk(d):
        for f in fs:
            os.utime(os.path.join(dp, f), (t, t))
        os.utime(dp, (t, t))


def run(root, brand, name, variations, days=2.0, draft=False):
    rd = os.path.join(root, "output", brand, name)
    os.makedirs(rd)
    for v in variations:
        if v.get("file"):
            touch(os.path.join(rd, v["file"]), size=5000)
    json.dump({"brand": brand, "draft": draft, "variations": variations}, open(os.path.join(rd, "manifest.json"), "w"))
    age_dir(rd, days)
    return rd


class Rules(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "output"))
        p = mock.patch.object(cleanup, "free_gb", return_value=50.0)
        p.start(); self.addCleanup(p.stop)
        t = mock.patch.object(cleanup, "tool_caches", return_value=[])
        t.start(); self.addCleanup(t.stop)

    def test_installer_caches_are_suggested(self):
        c = os.path.join(self.root, "pipcache")
        touch(os.path.join(c, "wheel.whl"), size=60_000_000)
        with mock.patch.object(cleanup, "tool_caches", return_value=[(c, "pip's download cache")]):
            p = cleanup.plan(self.root)
            self.assertEqual([(i["kind"], i["auto"]) for i in p["items"]], [("downloads", False)])
            cleanup.apply(self.root, ("downloads",))
        self.assertFalse(os.path.exists(c))

    def test_old_env_is_a_duplicate_once_shared_has_it(self):
        for env in (".venv-ml", ".venv-sam"):
            os.makedirs(os.path.join(self.root, env, "bin"))
            os.makedirs(os.path.join(self.root, env, "lib", "python3.12", "site-packages", "mlx_vlm"))
            open(os.path.join(self.root, env, "bin", "python"), "w").write("")
        mock.patch.stopall()                                   # the real tool_caches, with an empty home folder
        with mock.patch("os.path.expanduser", return_value=os.path.join(self.root, "nohome")):
            found = [w for _, w in cleanup.tool_caches(self.root)]
        self.assertEqual(found, ["old .venv-sam: the shared .venv-ml has it now"])

    def kinds(self, p):
        return sorted((i["kind"], i.get("run", "")) for i in p["items"])

    def test_failed_render_is_found_but_a_fresh_one_isnt(self):
        run(self.root, "honey", "20261101-100000", [{"variation": "v1", "error": "voice failed"}])
        run(self.root, "honey", "20261201-100000", [{"variation": "v1", "error": "still going?"}], days=0.05)
        run(self.root, "honey", "20261102-100000", [{"variation": "v1", "file": "a.mp4"}])
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [("failed", "20261101-100000")])
        self.assertIn("voice failed", cleanup.plan(self.root)["items"][0]["why"])

    def test_drafts_only_once_every_video_is_final(self):
        run(self.root, "honey", "20261101-100000-draft", [{"variation": "v1", "file": "a.mp4"}, {"variation": "v2", "file": "b.mp4"}], draft=True)
        jd = os.path.join(self.root, ".studio", "jobs", "j1"); os.makedirs(jd)
        job = {"kind": "final", "state": "done", "meta": {"from": "honey/20261101-100000-draft", "variations": ["v1"]}}
        json.dump(job, open(os.path.join(jd, "job.json"), "w"))
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [])               # v2 isn't final yet: keep
        job["meta"]["variations"] = ["v1", "v2"]
        json.dump(job, open(os.path.join(jd, "job.json"), "w"))
        p = cleanup.plan(self.root)
        self.assertEqual(self.kinds(p), [("drafts", "20261101-100000-draft")])
        self.assertFalse(p["items"][0]["auto"])                                # suggested, never automatic

    def test_uploads_kept_while_a_run_needs_them(self):
        up = os.path.join(self.root, ".studio", "uploads")
        used, unused = os.path.join(up, "a-aaaaaaaaaaaa"), os.path.join(up, "b-bbbbbbbbbbbb")
        for d in (used, unused):
            touch(os.path.join(d, "clip.mov"), 30)
            age_dir(d, 30)
        rd = run(self.root, "honey", "20261101-100000", [{"variation": "v1", "file": "a.mp4"}])
        json.dump({"clips_dir": used}, open(os.path.join(rd, "plan-v1.json"), "w"))
        with mock.patch("vstudio.storage.uploads_dir", return_value=up):
            self.assertEqual(self.kinds(cleanup.plan(self.root)), [("uploads", "b-bbbbbbbbbbbb")])

    def test_cache_over_cap_oldest_first_sparing_recent(self):
        c = os.path.join(self.root, ".cache")
        touch(os.path.join(c, "a", "old.bin"), 30, size=600_000)
        touch(os.path.join(c, "b", "mid.bin"), 10, size=600_000)
        touch(os.path.join(c, "c", "new.bin"), 0.5, size=600_000)               # used today: kept even over the cap
        touch(os.path.join(c, "d", "ancient.bin"), 90, size=10)                 # 60+ days: always goes
        p = cleanup.plan(self.root, cache_gb=0.001)
        it = next(i for i in p["items"] if i["kind"] == "cache")
        names = sorted(os.path.basename(f) for f in it["files"])
        self.assertEqual(names, ["ancient.bin", "mid.bin", "old.bin"])
        cleanup.apply(self.root, ("cache",), cache_gb=0.001)
        self.assertTrue(os.path.exists(os.path.join(c, "c", "new.bin")))
        self.assertFalse(os.path.exists(os.path.join(c, "a")))                 # emptied folders tidied

    def test_temp_and_plans(self):
        rd = run(self.root, "honey", "20261101-100000", [{"variation": "v1", "file": "a.mp4"}])
        touch(os.path.join(rd, ".staging", "shot.mov"), 3)
        age_dir(os.path.join(rd, ".staging"), 3)
        pd = os.path.join(self.root, "output", "honey", "plans-20261001-100000"); os.makedirs(pd)
        touch(os.path.join(pd, "plan-v1.json"), 20); age_dir(pd, 20)
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [("plans", "plans-20261001-100000"), ("temp", "20261101-100000")])

    def test_script_folders_are_not_failed_renders(self):
        sd = os.path.join(self.root, "output", "honey", "scripts-20261130-033224"); os.makedirs(sd)
        touch(os.path.join(sd, "script-1.txt"), 2); age_dir(sd, 2)
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [])             # fresh: kept, never "failed"
        age_dir(sd, 20)
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [("plans", "scripts-20261130-033224")])

    def test_old_trash_only_offered_when_low(self):
        rd = run(self.root, "honey", "20261101-100000", [{"variation": "v1", "file": "a.mp4"}])
        it = trash.trash_run(self.root, rd, "honey", "20261101-100000")
        ij = os.path.join(self.root, ".studio", "trash", it["id"], "item.json")
        d = json.load(open(ij)); d["trashed"] = time.time() - 10 * DAY; json.dump(d, open(ij, "w"))
        self.assertEqual(self.kinds(cleanup.plan(self.root)), [])
        with mock.patch.object(cleanup, "free_gb", return_value=2.0):
            self.assertEqual([i["kind"] for i in cleanup.plan(self.root)["items"]], ["trash"])


class Applying(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        p = mock.patch.object(cleanup, "free_gb", return_value=50.0)
        p.start(); self.addCleanup(p.stop)
        t = mock.patch.object(cleanup, "tool_caches", return_value=[])
        t.start(); self.addCleanup(t.stop)

    def test_auto_trashes_failed_and_it_restores(self):
        rd = run(self.root, "honey", "20261101-100000", [{"variation": "v1", "error": "boom"}])
        r = cleanup.apply(self.root)
        self.assertEqual(r["trashed"], 1)
        self.assertFalse(os.path.exists(rd))
        it = trash.items(self.root)[0]
        self.assertEqual((it["kind"], it["why"][:17]), ("run", "no finished video"))
        trash.restore(self.root, it["id"])
        self.assertTrue(os.path.exists(os.path.join(rd, "manifest.json")))
        self.assertEqual(cleanup.last(self.root)["trashed"], 1)

    def test_upload_trash_restores_to_the_same_place(self):
        up = os.path.join(self.root, ".studio", "uploads", "x-cccccccccccc")
        touch(os.path.join(up, "clip.mov"), 30); age_dir(up, 30)
        with mock.patch("vstudio.storage.uploads_dir", return_value=os.path.dirname(up)):
            cleanup.apply(self.root, ("uploads",))
        self.assertFalse(os.path.exists(up))
        it = trash.items(self.root)[0]
        self.assertEqual(it["kind"], "upload")
        trash.restore(self.root, it["id"])
        self.assertTrue(os.path.exists(os.path.join(up, "clip.mov")))

    def test_suggested_kinds_need_asking(self):
        run(self.root, "honey", "20261101-100000-draft", [{"variation": "v1", "file": "a.mp4"}], draft=True)
        jd = os.path.join(self.root, ".studio", "jobs", "j1"); os.makedirs(jd)
        json.dump({"kind": "final", "state": "done", "meta": {"from": "honey/20261101-100000-draft", "variations": ["v1"]}},
                  open(os.path.join(jd, "job.json"), "w"))
        self.assertEqual(cleanup.apply(self.root)["trashed"], 0)
        self.assertEqual(cleanup.apply(self.root, ("drafts",))["trashed"], 1)

    def test_guard_only_acts_when_low(self):
        run(self.root, "honey", "20261101-100000", [{"variation": "v1", "error": "boom"}])
        said = []
        self.assertEqual(cleanup.guard(self.root, said.append), 50.0)
        self.assertEqual(said, [])
        with mock.patch.object(cleanup, "free_gb", return_value=2.0):
            cleanup.guard(self.root, said.append)
        self.assertIn("disk was low", said[0])
        self.assertFalse(os.path.exists(os.path.join(self.root, "output", "honey", "20261101-100000")))

    def test_drafts_need_less_room_than_full_renders(self):
        self.assertLess(cleanup.need_gb(draft=True), cleanup.need_gb())
        self.assertLess(cleanup.need_gb(plan=True), cleanup.need_gb(draft=True))


if __name__ == "__main__":
    unittest.main()
