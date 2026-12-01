"""Uploads into a cloud-synced folder (Google Drive, iCloud, Dropbox, OneDrive, Box) or this Mac."""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import auth, server, storage   # noqa: E402


def fake_home():
    h = tempfile.mkdtemp()
    cs = os.path.join(h, "Library", "CloudStorage")
    os.makedirs(os.path.join(cs, "GoogleDrive-me@gmail.com", "My Drive"))
    os.makedirs(os.path.join(cs, "Dropbox"))
    os.makedirs(os.path.join(h, "Library", "Mobile Documents", "com~apple~CloudDocs"))
    return h


class Setup(unittest.TestCase):
    def test_detects_cloud_folders(self):
        h = fake_home()
        found = {f["provider"]: f for f in storage.detect(h)}
        self.assertEqual(set(found), {"Google Drive", "Dropbox", "iCloud Drive"})
        self.assertEqual(found["Google Drive"]["account"], "me@gmail.com")
        self.assertTrue(found["Google Drive"]["path"].endswith(os.path.join("My Drive", "studio-uploads")))

    def test_setting_keeps_the_rest_of_studio_toml(self):
        h, root = fake_home(), tempfile.mkdtemp()
        open(os.path.join(root, "studio.toml"), "w").write('# mine\n[ollama]\nmodel = "qwen2.5:7b"\n\n[render]\nencoder = "auto"\n')
        target = storage.detect(h)[0]["path"]
        with mock.patch("os.path.expanduser", side_effect=lambda p: p.replace("~", h, 1)):
            storage.set_uploads(root, target)
            self.assertEqual(storage.configured(root), target)
            self.assertTrue(os.path.isdir(target))
            with self.assertRaises(ValueError):
                storage.set_uploads(root, "/etc/studio-uploads")                 # only inside your home folder
            storage.set_uploads(root, target)                                    # again: replaced, not duplicated
        text = open(os.path.join(root, "studio.toml")).read()
        self.assertEqual(text.count("uploads ="), 1)
        self.assertIn('model = "qwen2.5:7b"', text)
        self.assertIn("# mine", text)
        storage.set_uploads(root, "")                                             # back to this Mac
        self.assertEqual(storage.configured(root), "")
        self.assertNotIn("[storage]", open(os.path.join(root, "studio.toml")).read())   # no empty heading left behind
        self.assertIn("[render]", open(os.path.join(root, "studio.toml")).read())

    def test_storage_never_hides_old_ollama_settings(self):
        from vstudio.llm import settings
        root = tempfile.mkdtemp()
        open(os.path.join(root, "config.toml"), "w").write('[app]\nollama_base_url = "http://127.0.0.1:11998/v1"\nollama_model_name = "qwen2.5:7b"\n')
        before = settings(root)
        self.assertTrue(before)
        with mock.patch("os.path.expanduser", side_effect=lambda p: p.replace("~", root, 1)):
            storage.set_uploads(root, os.path.join(root, "up"))
        self.assertEqual(settings(root), before)                                   # studio.toml has only [storage]
        storage.set_uploads(root, "")
        self.assertFalse(os.path.exists(os.path.join(root, "studio.toml")))        # emptied → removed
        self.assertEqual(storage.uploads_dir(root), os.path.join(root, ".studio", "uploads"))

    def test_sessions_and_an_unavailable_cloud(self):
        h, root = fake_home(), tempfile.mkdtemp()
        target = os.path.join(h, "Library", "CloudStorage", "GoogleDrive-me@gmail.com", "My Drive", "studio-uploads")
        with mock.patch("os.path.expanduser", side_effect=lambda p: p.replace("~", h, 1)):
            storage.set_uploads(root, target)
        d = storage.session_dir(root, "a1b2c3d4e5f6", "sam")
        self.assertTrue(os.path.basename(d).endswith(" · sam · a1b2c3d4e5f6"))
        self.assertEqual(storage.session_dir(root, "a1b2c3d4e5f6"), d)                # found again by id
        open(os.path.join(d, "pour.mov"), "w").write("x")
        self.assertEqual([u["id"] for u in storage.recent(root)], ["a1b2c3d4e5f6"])
        with self.assertRaises(ValueError):
            storage.session_dir(root, "../../etc")
        with self.assertRaises(KeyError):
            storage.session_dir(root, "ffffffffffff", create=False)
        os.rename(os.path.dirname(target), os.path.dirname(target) + "-gone")       # Google Drive quit
        with self.assertRaises(ValueError) as e:
            storage.session_dir(root, "bbbbbbbbbbbb")
        self.assertIn("Google Drive isn't available", str(e.exception))
        self.assertFalse(os.path.exists(target))                                   # never a stray local folder


class UploadsAPI(unittest.TestCase):
    def setUp(self):
        self.home, self.root = fake_home(), tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "brands"))
        open(os.path.join(self.root, "brands", "honey.env"), "w").write('SUBJECT="honey"\n')
        server.Handler.studio = server.Studio(self.root, inbox=os.path.join(self.root, "inbox"))
        server.Handler.auth = auth.Auth(self.root)
        server.Handler.lan, server.Handler.require_login = True, True
        server.Handler.auth.add("mahir", "correct horse battery")
        server.Handler.auth.add("sam", "blue river lamp 99")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        server.Handler.lan = server.Handler.require_login = False

    def req(self, method, path, body=None, cookie=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        h = {"X-Studio": "1", "Content-Type": "application/json"}
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, body=raw if raw is not None else (json.dumps(body) if body is not None else None), headers=h)
        r = c.getresponse(); d = json.loads(r.read() or b"{}"); c.close()
        return r.status, d, r.getheader("Set-Cookie")

    def login(self, name, pw):
        return self.req("POST", "/api/login", {"name": name, "password": pw})[2].split(";")[0]

    def test_phone_upload_lands_in_the_cloud_folder(self):
        boss, sam = self.login("mahir", "correct horse battery"), self.login("sam", "blue river lamp 99")
        target = storage.detect(self.home)[0]["path"]
        self.assertEqual(self.req("POST", "/api/storage", {"path": target}, cookie=sam)[0], 403)   # members can't move it
        with mock.patch("os.path.expanduser", side_effect=lambda p: p.replace("~", self.home, 1)):
            code, st, _ = self.req("POST", "/api/storage", {"path": target}, cookie=boss)
            self.assertEqual((code, st["provider"]), (200, "Google Drive"))
            sid = self.req("POST", "/api/upload/new", {}, cookie=sam)[1]["session"]
            code, r, _ = self.req("PUT", f"/api/upload/{sid}/IMG_0412.MOV", cookie=sam, raw=b"\0" * 2048)
            self.assertEqual(code, 200, r)
            ups = self.req("GET", "/api/uploads", cookie=sam)[1]["uploads"]
        self.assertEqual(len(ups), 1)
        self.assertIn("· sam ·", ups[0]["name"])                                     # who uploaded it
        self.assertTrue(os.path.exists(os.path.join(target, ups[0]["name"], "IMG_0412.MOV")))
        self.assertEqual(self.req("GET", "/api/uploads")[0], 401)                    # not without signing in


if __name__ == "__main__":
    unittest.main()
