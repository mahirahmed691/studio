"""Delete → trash → undo, for whole runs and single videos."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import server, trash   # noqa: E402

RUN = "20261130-120000"


def touch(path, data=b"x" * 100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def make_run(root, brand="honey", run=RUN, n=3):
    d = os.path.join(root, "output", brand, run)
    vs = []
    for i in range(1, n + 1):
        v = f"v{i}"
        touch(os.path.join(d, f"{brand}-{run}-{v}.mp4"))
        touch(os.path.join(d, f"{brand}-{run}-{v}-4x5.mp4"))
        touch(os.path.join(d, f"cover-{v}.jpg"))
        touch(os.path.join(d, f"plan-{v}.json"), b"{}")
        touch(os.path.join(d, "scripts", f"{v}.txt"))
        touch(os.path.join(d, "voice", f"{v}.wav"))
        touch(os.path.join(d, "voice", f"{v}.words.json"), b"[]")
        touch(os.path.join(d, "posts", v, "tiktok", "video.mp4"))
        vs.append({"variation": v, "file": f"{brand}-{run}-{v}.mp4", "cover": f"cover-{v}.jpg", "script": f"script {i}",
                   "formats": [{"fmt": "9:16", "file": f"{brand}-{run}-{v}.mp4"}, {"fmt": "4:5", "file": f"{brand}-{run}-{v}-4x5.mp4"}],
                   "pack": {"dir": f"posts/{v}"}})
    touch(os.path.join(d, "run.log"))
    touch(os.path.join(d, "review.html"))
    with open(os.path.join(d, "manifest.json"), "w") as f:
        json.dump({"brand": brand, "variations": vs}, f)
    return d


class Files(unittest.TestCase):
    def test_a_variation_owns_exactly_its_files(self):
        root = tempfile.mkdtemp()
        d = make_run(root, n=3)
        os.rename(os.path.join(d, f"honey-{RUN}-v3.mp4"), os.path.join(d, f"honey-{RUN}-v10.mp4"))   # v1 must not grab v10
        m = json.load(open(os.path.join(d, "manifest.json")))
        got = trash.variation_files(d, m["variations"][0])
        self.assertEqual(set(got), {f"honey-{RUN}-v1.mp4", f"honey-{RUN}-v1-4x5.mp4", "cover-v1.jpg", "plan-v1.json",
                                    "scripts/v1.txt", "voice/v1.wav", "voice/v1.words.json", "posts/v1"})
        self.assertNotIn("run.log", got)
        self.assertNotIn(f"honey-{RUN}-v10.mp4", got)

    def test_purge_keeps_recent_and_frees_old(self):
        root = tempfile.mkdtemp()
        it = trash.trash_run(root, make_run(root), "honey", RUN)
        self.assertEqual(trash.purge(root, older_than_days=30), 0)
        p = os.path.join(root, ".studio", "trash", it["id"], "item.json")
        old = json.load(open(p)); old["trashed"] = time.time() - 31 * 86400
        json.dump(old, open(p, "w"))
        self.assertGreater(trash.purge(root, older_than_days=30), 0)
        self.assertEqual(trash.items(root), [])


class TrashAPI(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "brands"))
        open(os.path.join(self.root, "brands", "honey.env"), "w").write('SUBJECT="honey"\n')
        self.run_dir = make_run(self.root)
        server.Handler.studio = server.Studio(self.root, inbox=os.path.join(self.root, "inbox"))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request(method, path, body=json.dumps(body) if body is not None else None,
                  headers={"X-Studio": "1", "Content-Type": "application/json"})
        r = c.getresponse(); data = json.loads(r.read() or b"{}"); c.close()
        return r.status, data

    def variations(self):
        return [v["variation"] for v in json.load(open(os.path.join(self.run_dir, "manifest.json")))["variations"]]

    def test_delete_one_video_then_undo(self):
        self.req("POST", "/api/pick", {"brand": "honey", "run": RUN, "variation": "v2", "on": True})
        code, it = self.req("POST", "/api/delete", {"brand": "honey", "run": RUN, "variation": "v2"})
        self.assertEqual(code, 200, it)
        self.assertEqual(it["kind"], "variation")
        self.assertEqual(self.variations(), ["v1", "v3"])
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "posts", "v2")))
        self.assertTrue(os.path.exists(os.path.join(self.run_dir, "posts", "v1")))
        _, st = self.req("GET", f"/api/runs/honey/{RUN}")
        self.assertEqual([v["variation"] for v in st["variations"]], ["v1", "v3"])
        self.assertNotIn("v2", st["picked"])                             # a deleted video isn't still "picked"
        _, tr = self.req("GET", "/api/trash")
        self.assertEqual(len(tr["items"]), 1)
        self.assertGreater(tr["bytes"], 0)
        code, _ = self.req("POST", f"/api/trash/{it['id']}/restore")
        self.assertEqual(code, 200)
        self.assertEqual(self.variations(), ["v1", "v2", "v3"])            # back in its place
        self.assertTrue(os.path.exists(os.path.join(self.run_dir, "voice", "v2.wav")))
        self.assertEqual(self.req("GET", "/api/trash")[1]["items"], [])

    def test_deleting_the_last_video_deletes_the_run(self):
        for v in ("v1", "v2"):
            self.assertEqual(self.req("POST", "/api/delete", {"brand": "honey", "run": RUN, "variation": v})[0], 200)
        code, it = self.req("POST", "/api/delete", {"brand": "honey", "run": RUN, "variation": "v3"})
        self.assertEqual((code, it["kind"]), (200, "run"))
        self.assertFalse(os.path.exists(self.run_dir))
        _, st = self.req("GET", "/api/state")
        self.assertEqual(st["runs"], [])
        self.req("POST", f"/api/trash/{it['id']}/restore")
        self.assertEqual(self.variations(), ["v3"])

    def test_whole_run_delete_restore_and_empty(self):
        code, it = self.req("POST", "/api/delete", {"brand": "honey", "run": RUN})
        self.assertEqual(code, 200)
        self.assertFalse(os.path.exists(self.run_dir))
        self.assertEqual(self.req("POST", f"/api/trash/{it['id']}/restore")[0], 200)
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir, "manifest.json")))
        _, it = self.req("POST", "/api/delete", {"brand": "honey", "run": RUN})
        code, r = self.req("POST", "/api/trash/empty", {})
        self.assertEqual(code, 200)
        self.assertGreater(r["freed"], 0)
        self.assertEqual(self.req("POST", f"/api/trash/{it['id']}/restore")[0], 404)

    def test_refuses_while_a_job_uses_the_run_and_unsafe_names(self):
        jobs = server.Handler.studio.jobs
        j = {"id": "j1", "state": "running", "brand": "honey", "kind": "final", "title": "honey · final",
             "argv": [], "meta": {"from": f"honey/{RUN}"}, "created": time.time()}
        os.makedirs(os.path.dirname(jobs.path("j1")), exist_ok=True)
        jobs.save(j)
        code, err = self.req("POST", "/api/delete", {"brand": "honey", "run": RUN})
        self.assertEqual(code, 400)
        self.assertIn("using this run", err["error"])
        self.assertTrue(os.path.exists(self.run_dir))
        self.assertEqual(self.req("POST", "/api/delete", {"brand": "..", "run": "output"})[0], 404)
        self.assertEqual(self.req("POST", "/api/trash/..%2F..%2Fx/restore")[0], 404)


if __name__ == "__main__":
    unittest.main()
