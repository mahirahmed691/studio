"""Accounts and sign-in for serve --lan: nothing reachable without a session, brute force locked out."""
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

from vstudio import auth, server   # noqa: E402

PW = "correct horse battery"


class Store(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.A = auth.Auth(self.root)

    def test_passwords_are_hashed_and_rules_hold(self):
        self.assertTrue(self.A.add("Mahir", PW))                          # first account is always admin
        raw = open(os.path.join(self.root, ".studio", "users.json")).read()
        self.assertNotIn(PW, raw)
        self.assertEqual(oct(os.stat(os.path.join(self.root, ".studio", "users.json")).st_mode & 0o777), "0o600")
        self.assertTrue(self.A.verify("mahir", PW))
        self.assertFalse(self.A.verify("mahir", PW + "x"))
        self.assertFalse(self.A.verify("nobody", PW))
        for name, pw in (("x", PW), ("ok-name", "short"), ("ok-name", "aaaaaaaaaaaa"), ("sam", "sam-is-great-123"), ("../etc", PW)):
            with self.assertRaises(auth.AuthError):
                self.A.add(name, pw)
        with self.assertRaises(auth.AuthError):
            self.A.add("mahir", PW)                                         # no duplicates
        self.assertFalse(self.A.add("sam", PW))                             # later accounts aren't admin unless asked
        with self.assertRaises(auth.AuthError):
            self.A.remove("mahir")                                          # never remove the last admin

    def test_sessions_tokens_lockout(self):
        self.A.add("mahir", PW)
        tok = self.A.login("mahir", PW, "1.2.3.4")
        self.assertEqual(self.A.session(tok)["name"], "mahir")
        self.assertNotIn(tok, open(os.path.join(self.root, ".studio", "sessions.json")).read())   # only its hash is kept
        self.assertIsNone(self.A.session("forged"))
        self.A.set_password("mahir", PW + "!")                              # new password signs every device out
        self.assertIsNone(self.A.session(tok))
        for _ in range(auth.MAX_FAILS):
            with self.assertRaises(auth.AuthError):
                self.A.login("mahir", "wrong password!", "6.6.6.6")
        with self.assertRaises(auth.Locked):
            self.A.login("mahir", PW + "!", "6.6.6.6")                     # even the right password, while locked
        self.assertTrue(self.A.login("mahir", PW + "!", "1.2.3.4"))       # but the owner's own devices still work
        with mock.patch("time.time", return_value=__import__("time").time() + auth.LOCKOUT + 1):
            self.assertTrue(self.A.login("mahir", PW + "!", "6.6.6.6"))   # lock expires
        tok = self.A.login("mahir", PW + "!", "1.2.3.4")
        with mock.patch("time.time", return_value=__import__("time").time() + auth.SESSION_DAYS * 86400 + 5):
            self.assertIsNone(self.A.session(tok))                          # sessions expire


class LanDashboard(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "brands"))
        open(os.path.join(self.root, "brands", "honey.env"), "w").write('SUBJECT="honey"\n')
        server.Handler.studio = server.Studio(self.root, inbox=os.path.join(self.root, "inbox"))
        server.Handler.auth = auth.Auth(self.root)
        server.Handler.lan, server.Handler.require_login = True, True
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        server.Handler.lan = server.Handler.require_login = False

    def req(self, method, path, body=None, cookie=None, host="127.0.0.1", via=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        h = {"X-Studio": "1", "Content-Type": "application/json", "Host": host}
        if via:                                                             # as relayed by a Cloudflare tunnel
            h["CF-Connecting-IP"] = via
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse(); raw = r.read(); c.close()
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            data = raw
        return r.status, data, r.getheader("Set-Cookie"), r.getheader("Location")

    def login(self, name, pw):
        code, _, ck, _ = self.req("POST", "/api/login", {"name": name, "password": pw})
        self.assertEqual(code, 200)
        self.assertIn("HttpOnly", ck)
        self.assertIn("SameSite=Lax", ck)
        return ck.split(";")[0]

    def test_everything_needs_a_session(self):
        code, _, _, loc = self.req("GET", "/")
        self.assertEqual((code, loc), (303, "/login?next=%2F"))
        for p in ("/api/state", "/api/runs", "/files/honey/x/a.mp4", "/thumb/honey/x/v1", "/api/trash", "/api/users"):
            self.assertEqual(self.req("GET", p)[0], 401, p)
        self.assertEqual(self.req("POST", "/api/delete", {"brand": "honey", "run": "x"})[0], 401)
        self.assertEqual(self.req("GET", "/login")[0], 200)
        self.assertEqual(self.req("GET", "/api/ping")[0], 200)
        _, me, _, _ = self.req("GET", "/api/me", host="192.168.1.20")
        self.assertIsNone(me["user"])
        self.assertTrue(me["login"])

    def test_first_account_only_from_this_mac_then_sign_in(self):
        code, _, _, _ = self.req("POST", "/api/setup", {"name": "mahir", "password": PW}, host="192.168.1.20")
        self.assertEqual(code, 403)                                         # not from another device
        self.assertTrue(self.req("GET", "/api/me")[1]["setup"])
        code, _, ck, _ = self.req("POST", "/api/setup", {"name": "mahir", "password": PW})
        self.assertEqual(code, 200)
        self.assertEqual(self.req("POST", "/api/setup", {"name": "eve", "password": PW})[0], 403)   # once only
        cookie = ck.split(";")[0]
        self.assertEqual(self.req("GET", "/api/state", cookie=cookie, host="192.168.1.20")[0], 200)   # any host, with a session
        self.assertEqual(self.req("GET", "/", cookie=cookie)[0], 200)
        self.assertEqual(self.req("POST", "/api/logout", cookie=cookie)[0], 200)
        self.assertEqual(self.req("GET", "/api/state", cookie=cookie)[0], 401)               # logged out = token dead

    def test_wrong_passwords_lock_out_and_members_cant_admin(self):
        server.Handler.auth.add("mahir", PW)
        server.Handler.auth.add("sam", "blue river lamp 99")
        for _ in range(auth.MAX_FAILS):
            self.assertEqual(self.req("POST", "/api/login", {"name": "mahir", "password": "nope nope nope"})[0], 401)
        self.assertEqual(self.req("POST", "/api/login", {"name": "mahir", "password": PW})[0], 429)
        server.Handler.auth.locked_until.clear()
        sam = self.login("sam", "blue river lamp 99")
        self.assertEqual(self.req("GET", "/api/users", cookie=sam)[0], 403)
        self.assertEqual(self.req("POST", "/api/users", {"name": "evil", "password": PW}, cookie=sam)[0], 403)
        self.assertEqual(self.req("POST", "/api/update", {}, cookie=sam)[0], 403)
        self.assertEqual(self.req("GET", "/api/state", cookie=sam)[0], 200)               # members can still work
        boss = self.login("mahir", PW)
        code, r, _, _ = self.req("POST", "/api/users", {"name": "kay", "password": "green hill door 12"}, cookie=boss)
        self.assertEqual((code, r["admin"]), (200, False))
        self.assertEqual(self.req("POST", "/api/users/sam/remove", cookie=boss)[0], 200)
        self.assertEqual(self.req("GET", "/api/state", cookie=sam)[0], 401)                # removed = signed out at once
        self.assertEqual(self.req("POST", "/api/me/password", {"old": "bad", "new": PW + "2"}, cookie=boss)[0], 403)

    def test_writes_still_need_the_studio_header(self):
        server.Handler.auth.add("mahir", PW)
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("POST", "/api/login", body=json.dumps({"name": "mahir", "password": PW}), headers={"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)                       # a cross-site form can't sign anyone in


class Invites(LanDashboard):
    def test_invite_link_once_own_password_expiry_and_revoke(self):
        A = server.Handler.auth
        A.add("mahir", PW)
        boss = self.login("mahir", PW)
        code, r, _, _ = self.req("POST", "/api/invites", {"note": "sam from the shop"}, cookie=boss)
        self.assertEqual(code, 200)
        token = r["path"].split("/")[-1]
        self.assertNotIn(token, open(os.path.join(self.root, ".studio", "invites.json")).read())   # only the hash is kept
        self.assertEqual(self.req("GET", r["path"])[0], 200)                                     # public page
        self.assertTrue(self.req("GET", f"/api/invite/{token}")[1]["valid"])
        code, err, _, _ = self.req("POST", "/api/join", {"token": token, "name": "mahir", "password": "blue river lamp 99"})
        self.assertEqual(code, 400)                                                              # name taken…
        self.assertTrue(self.req("GET", f"/api/invite/{token}")[1]["valid"])                    # …invite still usable
        code, _, ck, _ = self.req("POST", "/api/join", {"token": token, "name": "sam", "password": "blue river lamp 99"})
        self.assertEqual(code, 200)
        sam = ck.split(";")[0]
        self.assertEqual(self.req("GET", "/api/state", cookie=sam)[0], 200)                     # signed straight in
        self.assertEqual(self.req("GET", "/api/users", cookie=sam)[0], 403)                     # as a member
        self.assertEqual(self.req("POST", "/api/join", {"token": token, "name": "sam2", "password": "blue river lamp 99"})[0], 400)  # once
        self.assertEqual(self.req("POST", "/api/invites", {}, cookie=sam)[0], 403)              # members can't invite
        _, r2, _, _ = self.req("POST", "/api/invites", {"admin": True}, cookie=boss)
        iid = self.req("GET", "/api/invites", cookie=boss)[1]["invites"][0]["id"]
        self.assertEqual(self.req("POST", f"/api/invites/{iid}/revoke", cookie=boss)[0], 200)
        self.assertFalse(self.req("GET", f"/api/invite/{r2['path'].split('/')[-1]}")[1]["valid"])
        tok3 = A.invite("mahir", hours=1)
        with mock.patch("time.time", return_value=__import__("time").time() + 3601):
            self.assertIsNone(A.check_invite(tok3))                                              # expired
        A.locked_until.clear()
        for _ in range(auth.MAX_FAILS):
            self.req("GET", "/api/invite/made-up-token-123", via="203.0.113.50")
        self.assertEqual(self.req("GET", f"/api/invite/{tok3}", via="203.0.113.50")[0], 429)   # guessing invites locks out too


class Tunnel(LanDashboard):
    def test_visitors_through_a_tunnel_are_told_apart_and_cant_set_up(self):
        self.assertEqual(self.req("POST", "/api/setup", {"name": "eve", "password": PW}, host="localhost", via="203.0.113.9")[0], 403)
        self.assertFalse(self.req("GET", "/api/me", via="203.0.113.9")[1]["setup"])
        server.Handler.auth.add("mahir", PW)
        for _ in range(auth.MAX_FAILS):                                     # an attacker on the internet…
            self.req("POST", "/api/login", {"name": "mahir", "password": "guessing guess"}, host="x.trycloudflare.com", via="203.0.113.9")
        self.assertEqual(self.req("POST", "/api/login", {"name": "mahir", "password": PW}, host="x.trycloudflare.com", via="203.0.113.9")[0], 429)
        code, _, ck, _ = self.req("POST", "/api/login", {"name": "mahir", "password": PW}, host="x.trycloudflare.com", via="198.51.100.7")
        self.assertEqual(code, 200)                                         # …doesn't lock the owner out on their phone
        self.req("GET", "/api/state", cookie=ck.split(";")[0], host="x.trycloudflare.com", via="198.51.100.7")

    def test_tunnel_reports_its_link(self):
        import stat
        import time
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "cloudflared")
        open(fake, "w").write("#!/bin/sh\necho 'INF Requesting new quick Tunnel'\n"
                              "echo 'INF |  https://brave-honey-video.trycloudflare.com  |'\nsleep 5\n")
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        got = []
        with mock.patch.object(server, "_cloudflared", return_value=fake):
            p = server.start_tunnel(7860, on_url=got.append)
        for _ in range(50):
            if got:
                break
            time.sleep(0.1)
        p.terminate()
        self.assertEqual(got, ["https://brave-honey-video.trycloudflare.com"])
        with mock.patch.object(server, "_cloudflared", return_value=None):
            with self.assertRaises(RuntimeError):
                server.start_tunnel(7860)


class LocalOnly(unittest.TestCase):
    def test_localhost_dashboard_is_unchanged(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "brands"))
        server.Handler.studio = server.Studio(root, inbox=os.path.join(root, "inbox"))
        server.Handler.auth = auth.Auth(root)
        server.Handler.lan = server.Handler.require_login = False
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
            c.request("GET", "/api/state"); self.assertEqual(c.getresponse().status, 200)            # no sign-in
            c.request("GET", "/api/state", headers={"Host": "evil.example"}); r = c.getresponse(); r.read()
            self.assertEqual(r.status, 421)                                                         # still refuses other hosts
        finally:
            httpd.shutdown(); httpd.server_close()


if __name__ == "__main__":
    unittest.main()
