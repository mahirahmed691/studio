"""Reliability: jobs survive restarts, stalled renders are stopped and retried, memory is waited for, backups restore."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)

from vstudio import backup, obs, server                       # noqa: E402


def job_file(root, jid, **kw):
    d = os.path.join(root, ".studio", "jobs", jid)
    os.makedirs(d, exist_ok=True)
    j = {"id": jid, "kind": "render", "brand": "honey", "argv": ["doctor"], "title": "t", "created": time.time(), **kw}
    json.dump(j, open(os.path.join(d, "job.json"), "w"))


class Restarts(unittest.TestCase):
    def test_a_running_job_is_requeued_once_after_a_restart(self):
        root = tempfile.mkdtemp()
        job_file(root, "a" * 12, state="running")
        job_file(root, "b" * 12, state="running", attempt=2)
        with mock.patch.object(server.Jobs, "_worker", lambda self: None):
            jobs = server.Jobs(root)
        a, b = jobs.get("a" * 12), jobs.get("b" * 12)
        self.assertEqual((a["state"], a["attempt"]), ("queued", 2))
        self.assertEqual(b["state"], "interrupted")                     # already its second go: a person decides
        self.assertIn("twice", b["error"])


class Stalls(unittest.TestCase):
    def test_a_silent_render_is_stopped_and_retried_once(self):
        root = tempfile.mkdtemp()
        real = subprocess.Popen

        def sleeper(args, **kw):                                         # a "render" that never writes anything
            return real([sys.executable, "-c", "import time; time.sleep(60)"], **kw)
        with mock.patch.object(server.Jobs, "_worker", lambda self: None), mock.patch.object(server.Jobs, "STALL_MIN", 0.03), \
                mock.patch.object(server.subprocess, "Popen", sleeper), mock.patch.object(server.Jobs, "_wait_for_memory", lambda self, j: 8.0):
            jobs = server.Jobs(root)
            j = jobs.submit("render", "honey", ["render", "honey", "/tmp"], "stall test")
            t0 = time.time()
            jobs._run(jobs.get(j["id"]))
        self.assertLess(time.time() - t0, 20)
        done = jobs.get(j["id"])
        self.assertEqual(done["state"], "failed")
        self.assertIn("stalled", done["error"])
        retry = [x for x in jobs.all() if x["id"] != j["id"]]
        self.assertEqual(len(retry), 1)
        self.assertEqual((retry[0]["state"], retry[0]["attempt"]), ("queued", 2))
        self.assertTrue(os.path.exists(jobs.path(j["id"], "trace.json")))


class Memory(unittest.TestCase):
    def test_waits_for_memory_then_goes_light(self):
        root = tempfile.mkdtemp()
        with mock.patch.object(server.Jobs, "_worker", lambda self: None):
            jobs = server.Jobs(root)
        seq = iter([0.4, 0.6, 1.5])
        with mock.patch.object(obs, "mem_available_gb", lambda: next(seq)), mock.patch.object(server.time, "sleep", lambda s: None):
            got = jobs._wait_for_memory({"id": "c" * 12})
        self.assertEqual(got, 1.5)                                        # waited until there was room …
        self.assertLess(got, jobs.MEM_LOW_GB)                             # … and the render will run light

    def test_lowmem_render_turns_heavy_models_off(self):
        from vstudio import cli
        import types
        args = types.SimpleNamespace(set=None)
        with mock.patch.dict(os.environ, {"STUDIO_LOWMEM": "1"}), mock.patch.object(cli, "warn"):
            b = cli._brand("example", args)
        self.assertEqual((b.INTERPOLATE, b.SUBJECT_LAYER), ("ffmpeg", "off"))


class Restore(unittest.TestCase):
    def test_backup_round_trip_and_a_broken_one(self):
        from test_dashboard import make_root
        root = make_root()
        dest = tempfile.mkdtemp()
        backup.run(root, dest)
        r = backup.verify(root)
        self.assertTrue(r["ok"], r)
        self.assertTrue(json.load(open(os.path.join(root, ".studio", "restore-test.json")))["ok"])
        bad = os.path.join(dest, "studio-backup-29990101-000000.zip")
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("BACKUP.txt", "x"); z.writestr("brands/broken.env", "VOICE_SPEED=not-a-number\n")
        self.assertFalse(backup.verify(root, bad)["ok"])


if __name__ == "__main__":
    unittest.main()
