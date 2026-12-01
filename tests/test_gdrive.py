"""Customers' Google Drive: sign-in is bound to the account, only chosen media is used, footage is fetched just for
the render and deleted after, finished videos go to their Drive and only light copies stay here."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vstudio import gdrive, preview, server, workspace   # noqa: E402
import test_customers as tc                               # noqa: E402

CFG = '[google]\nclient_id = "123.apps.googleusercontent.com"\nclient_secret = "s3cret"\napi_key = "AIzaX"\napp_id = "123"\n'


class FakeGoogle:
    """Just enough of Google's token + Drive endpoints."""
    def __init__(self):
        self.files = {"vid1abcdefghij": {"name": "pour.mov", "mimeType": "video/quicktime", "size": "4"},
                      "doc1abcdefghij": {"name": "notes.pdf", "mimeType": "application/pdf", "size": "4"}}
        self.n = 0

    def req(self, method, url, token=None, data=None, headers=None, raw=False, timeout=60):
        if url == gdrive.TOKEN:
            return {"access_token": "ya29.x", "expires_in": 3600, "refresh_token": "1//r", "scope": gdrive.SCOPE,
                    "id_token": "h." + __import__("base64").urlsafe_b64encode(b'{"email":"cara@gmail.com"}').decode().rstrip("=") + ".s"}
        if url.startswith(gdrive.API + "/files?"):
            self.n += 1
            return {"id": f"folder{self.n}", "webViewLink": f"https://drive.google.com/drive/folders/folder{self.n}"}
        fid = url.split("/files/")[1].split("?")[0]
        if raw:
            r = io.BytesIO(b"FULL-QUALITY-BYTES" if fid.startswith("up") else b"clip")
            r.headers = {"Content-Type": "video/mp4", "Content-Length": str(len(r.getvalue()))}
            return r
        if fid.startswith("folder"):
            return {"id": fid, "trashed": False}
        if fid not in self.files:
            raise gdrive.DriveError("Google Drive said 404")
        return {"id": fid, **self.files[fid]}


class Drive(tc.LanDashboard):
    def setUp(self):
        super().setUp()
        tc.toml(self.root, CFG)
        A = server.Handler.auth
        A.add("mahir", tc.PW, admin=True)
        A.add("cara", tc.PW, role="customer", email="cara@example.com")
        open(os.path.join(self.root, "brands", "cara-cakes.env"), "w").write('SUBJECT="x"\n')
        workspace.set_owner(self.root, "cara-cakes", "cara")
        self.g = FakeGoogle()
        p = mock.patch.object(gdrive, "_req", self.g.req)
        p.start(); self.addCleanup(p.stop)
        gdrive._tokens.clear()
        self.ck = {n: self.login(n, tc.PW) for n in ("mahir", "cara")}

    def connect(self):
        c, _, _, loc = self.req("GET", "/api/google/connect", cookie=self.ck["cara"])
        self.assertEqual(c, 302)
        self.assertIn("scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fdrive.file", loc)
        state = loc.split("state=")[1].split("&")[0]
        c, _, _, loc = self.req("GET", f"/api/google/callback?code=abc&state={state}", cookie=self.ck["cara"])
        self.assertEqual((c, loc), (302, "/#/new?drive=ok"))

    def test_sign_in_is_bound_to_the_account(self):
        c, _, _, loc = self.req("GET", "/api/google/connect", cookie=self.ck["cara"])
        state = loc.split("state=")[1].split("&")[0]
        A = server.Handler.auth
        A.add("dev", tc.PW, role="customer", email="dev@example.com")
        c, _, _, loc = self.req("GET", f"/api/google/callback?code=abc&state={state}", cookie=self.login("dev", tc.PW))
        self.assertIn("didn", loc)                                          # someone else's sign-in: refused
        self.assertIsNone(gdrive.connection(self.root, "dev"))
        self.connect()
        p = os.path.join(self.root, ".studio", "google", "cara.json")
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")
        _, g, _, _ = self.req("GET", "/api/google", cookie=self.ck["cara"])
        self.assertEqual((g["connected"], g["email"]), (True, "cara@gmail.com"))
        self.assertNotIn("s3cret", json.dumps(g))                          # the client secret never leaves the Mac
        self.assertEqual(self.req("POST", "/api/google/footage", {"ids": ["vid1abcdefghij"]}, cookie=self.ck["mahir"])[0], 400)

    def test_customers_render_from_drive_only(self):
        self.assertEqual(self.req("POST", "/api/upload/new", {}, cookie=self.ck["cara"])[0], 403)   # nothing onto this Mac
        c, r, _, _ = self.req("POST", "/api/render", {"brand": "cara-cakes"}, cookie=self.ck["cara"])
        self.assertEqual(c, 400)
        self.assertIn("Google Drive", r["error"])
        self.connect()
        c, r, _, _ = self.req("POST", "/api/google/footage", {"ids": ["doc1abcdefghij"]}, cookie=self.ck["cara"])
        self.assertEqual(c, 400)                                            # not a video or photo
        c, r, _, _ = self.req("POST", "/api/google/footage", {"ids": ["vid1abcdefghij"]}, cookie=self.ck["cara"])
        self.assertEqual((c, r["files"][0]["name"]), (200, "pour.mov"))
        server.Handler.studio.jobs._next = lambda: None
        c, j, _, _ = self.req("POST", "/api/render", {"brand": "cara-cakes", "drive": r["session"]}, cookie=self.ck["cara"])
        self.assertEqual(c, 200, j)
        self.assertNotIn("drive", j["meta"])                                # no paths/ids back to the customer…
        full = server.Handler.studio.jobs.get(j["id"])
        clips = full["meta"]["drive"]["clips"]
        self.assertTrue(clips.startswith(os.path.join(self.root, ".studio", "customers", "cara")))
        self.assertEqual(os.listdir(clips), [])                             # …and nothing downloaded until it runs
        server.Handler.studio._job_before(full, lambda m: None)
        self.assertEqual(os.listdir(clips), ["pour.mov"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_delivery_leaves_only_light_copies_and_no_footage(self):
        self.connect()
        S = server.Handler.studio
        out = os.path.join(self.root, "output", "cara-cakes", "20261201-0200")
        os.makedirs(out)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:d=2:r=30",
                        "-c:v", "libx264", "-b:v", "14M", "-pix_fmt", "yuv420p", os.path.join(out, "v1.mp4")], check=True)
        json.dump({"variations": [{"variation": "v1", "file": "v1.mp4"}]}, open(os.path.join(out, "manifest.json"), "w"))
        clips = os.path.join(self.root, ".studio", "customers", "cara", "work", "abcdefabcdef")
        os.makedirs(clips); open(os.path.join(clips, "pour.mov"), "wb").write(b"clip")
        big = os.path.getsize(os.path.join(out, "v1.mp4"))
        sent = []
        with mock.patch.object(gdrive, "upload", lambda tok, p, parent, name=None: sent.append(os.path.getsize(p)) or
                               {"id": "up1abcdefghij", "webViewLink": "https://drive.google.com/file/d/up1"}):
            S._job_after_drive({"id": "j1", "state": "done", "brand": "cara-cakes", "result": {"out_dir": out},
                                "meta": {"drive": {"user": "cara", "files": [{"id": "vid1abcdefghij", "name": "pour.mov", "size": 4}], "clips": clips}}})
        self.assertEqual(sent, [big])                                       # the full-quality file went to Drive
        self.assertLess(os.path.getsize(os.path.join(out, "v1.mp4")), big / 2)   # a light copy stays here
        self.assertFalse(os.path.exists(clips))                             # the footage is gone
        _, m, _, _ = self.req("GET", "/api/runs/cara-cakes/20261201-0200", cookie=self.ck["cara"])
        self.assertEqual(m["drive"]["files"]["v1.mp4"], "https://drive.google.com/file/d/up1")
        c, body, _, _ = self.req("GET", "/drivefile/cara-cakes/20261201-0200/v1.mp4", cookie=self.ck["cara"])
        self.assertEqual((c, body), (200, b"FULL-QUALITY-BYTES"))           # Share: streamed from Drive
        _, p, _, _ = self.req("GET", "/api/plan/cara-cakes/20261201-0200/1", cookie=self.ck["cara"])

    def test_privacy_page_is_public(self):
        tc.toml(self.root, '\n[site]\ncompany = "Prolific Digital Tech Ltd"\ncontact = "hello@example.com"\n')
        c, body, _, _ = self.req("GET", "/privacy")
        self.assertEqual(c, 200)
        self.assertIn(b"Prolific Digital Tech Ltd", body)
        self.assertIn(b"Limited Use", body)


if __name__ == "__main__":
    unittest.main()
