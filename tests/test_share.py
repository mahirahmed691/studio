"""Client share links: one video, no account, comments pinned to moments, revocable."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from test_trash import RUN, make_run         # noqa: E402
from vstudio import auth, server, share      # noqa: E402

PW = "correct horse battery"


class ShareLinks(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "brands"))
        open(os.path.join(self.root, "brands", "honey.env"), "w").write('SUBJECT="honey"\n')
        self.run_dir = make_run(self.root, n=2)
        open(os.path.join(self.root, "brands", "secret.txt"), "w").write("private")
        server.Handler.studio = server.Studio(self.root, inbox=os.path.join(self.root, "inbox"))
        server.Handler.auth = auth.Auth(self.root)
        server.Handler.auth.add("mahir", PW)
        server.Handler.lan, server.Handler.require_login = True, True
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        c = self.req("POST", "/api/login", {"name": "mahir", "password": PW})
        self.me = c[2].split(";")[0]

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        server.Handler.lan = server.Handler.require_login = False

    def req(self, method, path, body=None, cookie=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        h = {"X-Studio": "1", "Content-Type": "application/json", "Host": "studio.example.com", **(headers or {})}
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse(); raw = r.read(); c.close()
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = raw
        return r.status, data, r.getheader("Set-Cookie")

    def share(self, v="v1"):
        code, r, _ = self.req("POST", "/api/share", {"brand": "honey", "run": RUN, "variation": v}, cookie=self.me)
        self.assertEqual(code, 200, r)
        return r["path"]

    def test_a_client_watches_and_comments_without_an_account(self):
        self.assertEqual(self.req("POST", "/api/share", {"brand": "honey", "run": RUN, "variation": "v1"})[0], 401)   # only the team makes links
        link = self.share()
        tok = link.split("/")[-1]
        self.assertNotIn(tok, open(os.path.join(self.root, ".studio", "shares.json")).read())                     # only a hash stored
        self.assertEqual(self.req("GET", link)[0], 200)                                                            # page, no sign-in
        code, info, _ = self.req("GET", link + "/info")
        self.assertEqual((code, info["comments"]), (200, []))
        code, data, _ = self.req("GET", link + "/video", headers={"Range": "bytes=0-9"})
        self.assertEqual((code, len(data)), (206, 10))                                                             # streams, with seeking
        for bad in ("/../brands/secret.txt", "/video/../../brands/secret.txt", "/files"):
            self.assertIn(self.req("GET", link + bad)[0], (401, 404), bad)                                        # nothing else
        self.assertEqual(self.req("GET", "/api/state")[0], 401)                                                     # the link isn't a sign-in
        code, c, _ = self.req("POST", link + "/comments", {"t": 7.4, "text": "Swap this shot for the jar close-up", "name": "Aisha"})
        self.assertEqual((code, c["via"], c["t"]), (200, "client", 7.4))
        team = f"/api/comments/honey/{RUN}/v1"
        code, r, _ = self.req("GET", team, cookie=self.me)
        self.assertEqual(r["comments"][0]["name"], "Aisha")
        self.req("POST", team, {"t": 7.4, "text": "On it: new version tonight"}, cookie=self.me)
        names = [x["name"] for x in self.req("GET", link + "/info")[1]["comments"]]
        self.assertEqual(names, ["Aisha", "mahir"])                                                                 # client sees the reply
        _, run, _ = self.req("GET", f"/api/runs/honey/{RUN}", cookie=self.me)
        self.assertEqual(run["open_comments"], {"v1": 2})
        self.req("POST", f"{team}/{c['id']}/resolve", {"done": True}, cookie=self.me)
        self.assertEqual(self.req("GET", f"/api/runs/honey/{RUN}", cookie=self.me)[1]["open_comments"], {"v1": 1})
        self.assertEqual(self.req("POST", link + "/comments", {"t": 1, "text": "   ", "name": "x"})[0], 400)       # empty refused

    def test_links_can_be_turned_off_expire_and_die_with_the_video(self):
        link = self.share()
        sid = self.req("GET", f"/api/shares/honey/{RUN}/list", cookie=self.me)[1]["shares"][0]["id"]
        self.assertEqual(self.req("POST", f"/api/shares/{sid}/revoke", cookie=self.me)[0], 200)
        self.assertEqual(self.req("GET", link + "/info")[0], 404)
        self.assertEqual(self.req("GET", link + "/video")[0], 404)
        link2 = self.share("v2")
        with mock.patch("time.time", return_value=time.time() + 31 * 86400):
            self.assertIsNone(share.get(self.root, link2.split("/")[-1]))                                         # 30 days
        link3 = self.share("v2")
        self.req("POST", "/api/delete", {"brand": "honey", "run": RUN}, cookie=self.me)                           # whole run to the trash
        code, err, _ = self.req("GET", link3 + "/info")
        self.assertEqual(code, 404)
        self.assertIn("deleted", err["error"])
        self.assertEqual(self.req("GET", "/s/not-a-real-token/info")[0], 404)


@unittest.skipUnless(__import__("shutil").which("ffmpeg"), "ffmpeg missing")
class BeforeAfterAndFrames(unittest.TestCase):
    def test_compare_frames_and_progress_pictures(self):
        import subprocess
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "brands"))
        open(os.path.join(root, "brands", "honey.env"), "w").write('SUBJECT="honey"\n')
        clips, run = os.path.join(root, "clips"), os.path.join(root, "output", "honey", RUN)
        os.makedirs(clips); os.makedirs(run)
        mk = lambda src, out, size: subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",   # noqa: E731
                                                     f"{src}=s={size}:r=24:d=4", "-pix_fmt", "yuv420p", out], check=True)
        mk("testsrc2", os.path.join(clips, "pour.mov"), "1280x720")                  # a landscape original
        mk("smptebars", os.path.join(run, "honey-v1.mp4"), "540x960")
        json.dump({"variations": [{"variation": "v1", "file": "honey-v1.mp4", "timing": {"intro": 0.5}}]}, open(os.path.join(run, "manifest.json"), "w"))
        json.dump({"clips_dir": clips, "shots": [{"start": "0.0", "end": "2.0", "clip": "pour.mov", "src_in": "1.0", "slow": "1.0", "ramp": "True"},
                                                 {"start": "2.0", "end": "3.0", "clip": "gone.mov", "src_in": "0", "slow": "1.0"}]},
                  open(os.path.join(run, "plan-v1.json"), "w"))
        st = server.Studio(root, inbox=os.path.join(root, "inbox"))
        shots, _, _ = st.compare_shots("honey", RUN, "v1")
        self.assertEqual([x["hero"] for x in shots], [True, False])
        from PIL import Image
        for side in ("before", "after"):
            im = Image.open(st.compare("honey", RUN, "v1", 0, side))
            self.assertEqual(im.size, (540, 960), side)                              # same frame, same crop
        with self.assertRaises(KeyError) as e:
            st.compare("honey", RUN, "v1", 1, "before")                              # original clip moved away
        self.assertIn("isn't on this Mac", str(e.exception))
        with self.assertRaises(KeyError):
            st.compare("honey", RUN, "../x", 0, "after")
        # progress: pictures are listed but never move the percentage
        jobs = st.jobs
        j = {"id": "abcd1234", "state": "running", "brand": "honey", "kind": "render", "argv": [], "created": time.time()}
        os.makedirs(os.path.dirname(jobs.path(j["id"])), exist_ok=True)
        with open(jobs.path(j["id"], "progress.jsonl"), "w") as f:
            f.write(json.dumps({"stage": "edit", "state": "start", "v": 1, "count": 1}) + "\n")
            f.write(json.dumps({"stage": "shot", "state": "frame", "frame": "v1-00.jpg", "v": 1, "count": 1}) + "\n")
        p = jobs.progress(j)
        self.assertEqual((p["stage"], p["frames"]), ("edit", ["v1-00.jpg"]))


if __name__ == "__main__":
    unittest.main()
