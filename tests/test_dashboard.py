"""Dashboard: API, security rails, brand editing, results loop. No renders — those are covered end-to-end elsewhere."""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import config, results, server   # noqa: E402


def make_root():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    shutil.copy(os.path.join(ROOT, "brands", "example.env"), os.path.join(d, "brands", "honey.env"))
    run = os.path.join(d, "output", "honey", "20261130-120000")
    os.makedirs(run)
    with open(os.path.join(run, "manifest.json"), "w") as f:
        json.dump({"brand": "honey", "draft": False, "settings": {"CAPTION_LANG": "en"}, "variations": [
            {"variation": "v1", "file": "honey-v1.mp4", "cover": "cover-v1.jpg", "script": "Line one.\nLine two.",
             "angle": "origin story", "hook_score": 8.2, "formats": [{"fmt": "9:16", "file": "honey-v1.mp4"},
                                                                      {"fmt": "1:1", "file": "honey-v1-1x1.mp4"}]}]}, f)
    with open(os.path.join(run, "honey-v1.mp4"), "wb") as f:
        f.write(bytes(range(256)) * 40)                       # 10 240 bytes of "video"
    failed = os.path.join(d, "output", "honey", "20261130-130000")
    os.makedirs(failed)
    with open(os.path.join(failed, "manifest.json"), "w") as f:
        json.dump({"brand": "honey", "variations": [{"variation": "v1", "error": "boom"}]}, f)
    return d


class DashboardAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = make_root()
        server.Handler.studio = server.Studio(cls.root, inbox=os.path.join(cls.root, "inbox"))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, headers=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"X-Studio": "1", "Content-Type": "application/json"}
        h.update(headers or {})
        c.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, (data if raw else json.loads(data or b"{}")), dict(r.getheaders())

    def test_page_and_state(self):
        code, html, _ = self.req("GET", "/", raw=True)
        self.assertEqual(code, 200)
        self.assertIn(b'data-theme', html)                     # theme switcher ships
        self.assertIn(b'id="collapse"', html)                  # collapsible sidebar ships
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(st["brands"], ["honey"])
        self.assertEqual(len(st["runs"]), 1)                    # the failed run isn't in the gallery
        r = st["runs"][0]
        self.assertEqual((r["best_hook"], r["formats"]), (8.2, ["1:1", "9:16"]))

    def test_security_rails(self):
        code, _, _ = self.req("GET", "/api/state", headers={"Host": "evil.example"})
        self.assertEqual(code, 421)                             # DNS-rebinding guard
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/pick", body="{}", headers={"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)           # writes need X-Studio
        c.close()
        for p in ("/files/../brands/honey.env", "/files/honey/..%2F..%2Fbrands%2Fhoney.env", "/assets/../output/x"):
            code, _, _ = self.req("GET", p)
            self.assertEqual(code, 404, p)                       # no path traversal

    def test_video_range_requests(self):
        code, body, h = self.req("GET", "/files/honey/20261130-120000/honey-v1.mp4", headers={"Range": "bytes=100-199"}, raw=True)
        self.assertEqual(code, 206)
        self.assertEqual(len(body), 100)
        self.assertEqual(h["Content-Range"], "bytes 100-199/10240")
        self.assertEqual(body[0], 100)

    def test_brand_edit_validates_and_keeps_comments(self):
        code, err, _ = self.req("POST", "/api/brands/honey", {"values": {"SFX": "loud"}})
        self.assertEqual(code, 400)
        self.assertIn("SFX", err["error"])
        path = os.path.join(self.root, "brands", "honey.env")
        before = open(path).read()
        self.assertNotIn('SFX="loud"', before)                   # rejected edit never touched the file
        code, b, _ = self.req("POST", "/api/brands/honey", {"values": {"SFX": "subtle", "CTA_TEXT": 'Say "hi"'}})
        self.assertEqual(code, 200)
        self.assertEqual(config.load_brand(self.root, "honey").CTA_TEXT, 'Say "hi"')
        line = next(l for l in open(path) if l.startswith("SFX="))
        self.assertIn("#", line)                                 # its help comment survived
        code, _, _ = self.req("POST", "/api/brands/honey", {"values": {"NOT_A_KEY": "1"}})
        self.assertEqual(code, 400)

    def test_results_loop_and_picks(self):
        for v, views in (("v1", 12000), ("v1", 3000)):
            code, _, _ = self.req("POST", "/api/results", {"brand": "honey", "run": "20261130-120000", "variation": v,
                                                           "platform": "tiktok", "views": views, "saves": 40,
                                                           "angle": "origin story", "opening": f"Opening {views}"})
            self.assertEqual(code, 200)
        code, d, _ = self.req("GET", "/api/results?brand=honey")
        self.assertEqual(d["insights"]["total"]["posts"], 2)
        self.assertEqual(d["insights"]["top"][0]["opening"], "Opening 12000")
        self.assertEqual(results.proven_openings(self.root, "honey", n=1), ["Opening 12000"])
        code, d, _ = self.req("POST", "/api/pick", {"brand": "honey", "run": "20261130-120000", "variation": "v1", "on": True})
        self.assertEqual(d["picked"], ["v1"])

    def test_render_request_is_validated(self):
        code, e, _ = self.req("POST", "/api/render", {"brand": "nope", "clips": "/tmp"})
        self.assertEqual(code, 400)
        code, e, _ = self.req("POST", "/api/render", {"brand": "honey", "clips": "/definitely/not/here"})
        self.assertEqual(code, 400)
        code, e, _ = self.req("PUT", "/api/upload/zzz/x.mov", body=b"x")
        self.assertEqual(code, 400)                              # bad upload session id

    def test_final_needs_saved_plans_and_jobs_are_prepared_before_queueing(self):
        code, e, _ = self.req("POST", "/api/final", {"brand": "honey", "run": "20261130-120000"})
        self.assertEqual(code, 400)
        self.assertIn("plans", e["error"])
        jobs = server.Handler.studio.jobs
        seen = {}

        def prepare(jd, job):
            seen["state"] = jobs.get(job["id"])["state"] if jobs.get(job["id"]) else "unsaved"
            job["argv"].append("--ready")
        j = jobs.submit("render", "honey", ["doctor"], "t", prepare=prepare)
        self.assertEqual(seen["state"], "unsaved")              # the worker can't see a half-made job
        self.assertEqual(jobs.get(j["id"])["argv"], ["doctor", "--ready"])
        jobs.cancel(j["id"])

    def test_quality_draft_final_best(self):
        S = server.Handler.studio
        clips = tempfile.mkdtemp()
        argv = {}
        for q in ("draft", "final", "best"):
            j = S.start_render({"brand": "honey", "clips": clips, "count": 1, "quality": q})
            argv[q] = j["argv"]; S.jobs.cancel(j["id"])
        self.assertIn("--draft", argv["draft"]); self.assertNotIn("--hq", argv["draft"])
        self.assertNotIn("--draft", argv["final"]); self.assertNotIn("--hq", argv["final"])
        self.assertIn("--hq", argv["best"]); self.assertNotIn("--draft", argv["best"])

    def test_progress_from_stage_events(self):
        jobs = server.Handler.studio.jobs
        j = {"id": "a" * 12, "state": "running", "created": 0}
        os.makedirs(jobs.path(j["id"], ""), exist_ok=True)
        with open(jobs.path(j["id"], "progress.jsonl"), "w") as f:
            for e in ({"stage": "variation", "state": "start", "v": 1, "count": 2},
                      {"stage": "voice", "state": "done", "v": 1, "count": 2},
                      {"stage": "edit", "state": "done", "v": 1, "count": 2},
                      {"stage": "finish", "state": "start", "v": 1, "count": 2}):
                f.write(json.dumps(e) + "\n")
        p = jobs.progress(j)
        self.assertEqual(p["stage"], "finish")
        self.assertTrue(25 < p["pct"] < 40, p)                   # 12 setup + (10+30)% of one of two videos


class ServeSurvivesAbortedVideo(unittest.TestCase):
    """Browsers abort video downloads all the time (seek, pause, switch format). The real `studio serve`
    process must shrug that off — it used to die from SIGPIPE."""

    def test_abort_mid_stream_then_keep_serving(self):
        import socket
        import subprocess
        import time
        root = make_root()
        big = os.path.join(root, "output", "honey", "20261130-120000", "honey-v1.mp4")
        with open(big, "wb") as f:
            f.write(os.urandom(8_000_000))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, STUDIO_ROOT=root, STUDIO_PLAIN="1", PYTHONPATH=ROOT)
        p = subprocess.Popen([sys.executable, "-m", "vstudio", "serve", "--no-open", "--port", str(port)], cwd=root, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    socket.create_connection(("127.0.0.1", port), 0.2).close()
                    break
                except OSError:
                    time.sleep(0.1)
            for _ in range(5):                                   # start a download, read a little, hang up
                c = socket.create_connection(("127.0.0.1", port))
                c.sendall(b"GET /files/honey/20261130-120000/honey-v1.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                          b"Range: bytes=0-\r\n\r\n")
                c.recv(4096)
                c.close()                                        # server keeps writing → EPIPE (SIGPIPE)
                time.sleep(0.2)
            time.sleep(0.5)
            self.assertIsNone(p.poll(), "dashboard died after a client hung up")
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/api/state")
            self.assertEqual(c.getresponse().status, 200)
        finally:
            p.terminate()
            p.wait(5)


class ExtraLibraries(unittest.TestCase):
    """Runs from an old install's output folder show up, including pre-manifest runs; nothing escapes a library."""

    def test_extra_and_legacy_runs(self):
        root = make_root()
        old = tempfile.mkdtemp()
        legacy = os.path.join(old, "honey", "20260101-090000")
        os.makedirs(legacy)
        with open(os.path.join(legacy, "honey-1.mp4"), "wb") as f:
            f.write(b"\0" * 64)
        with open(os.path.join(legacy, "honey-1.txt"), "w") as f:
            f.write("An old hook.\nSecond line.")
        with open(os.path.join(root, "studio.toml"), "w") as f:
            f.write(f'[library]\nextra = ["{old}"]\n')
        st = server.Studio(root, inbox=os.path.join(root, "inbox"))
        self.assertEqual(st.libraries, [os.path.join(root, "output"), old])
        runs = {r["run"]: r for r in st.runs()}
        self.assertIn("20260101-090000", runs)
        r = runs["20260101-090000"]
        self.assertTrue(r["legacy"])
        self.assertEqual(r["first"], "An old hook.")
        self.assertTrue(r["cover"].startswith("/thumb/honey/20260101-090000/"))
        m = st.run("honey", "20260101-090000")
        self.assertEqual(m["variations"][0]["file"], "honey-1.mp4")
        for bad in (("..", "x"), ("honey", ".."), ("honey/..", "x"), (".studio", "jobs")):
            with self.assertRaises(KeyError):
                st.locate(*bad)

    def test_broken_manifest_does_not_blank_library(self):
        root = make_root()
        bad = os.path.join(root, "output", "honey", "20261130-140000")
        os.makedirs(bad)
        with open(os.path.join(bad, "manifest.json"), "w") as f:
            f.write('{"variations": [{"file": 5, "hook_score": "x"}]}')
        st = server.Studio(root, inbox=os.path.join(root, "inbox"))
        self.assertEqual([r["run"] for r in st.runs()], ["20261130-120000"])


class ResultsMath(unittest.TestCase):
    def test_latest_entry_wins_and_deletes(self):
        d = tempfile.mkdtemp()
        e = results.record(d, {"brand": "b", "run": "r", "variation": "v1", "views": "100"})
        results.record(d, {**e, "views": 250})
        self.assertEqual([x["views"] for x in results.load(d)], [250])
        results.record(d, {**e, "deleted": True})
        self.assertEqual(results.load(d), [])
        with self.assertRaises(ValueError):
            results.record(d, {"brand": "b"})


if __name__ == "__main__":
    unittest.main()
