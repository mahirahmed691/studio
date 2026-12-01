"""Public sign-up, customer workspaces and the paywall: strangers only ever see their own things, and pay."""
import hashlib
import hmac
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vstudio import auth, billing, server, signup, workspace   # noqa: E402
import test_auth as ta                                         # noqa: E402

PW = ta.PW


class LanDashboard(unittest.TestCase):                         # the same test server, without test_auth's tests
    setUp, tearDown = ta.LanDashboard.setUp, ta.LanDashboard.tearDown
    req, login = ta.LanDashboard.req, ta.LanDashboard.login

WHSEC = "whsec_test123"


def toml(root, text):
    with open(os.path.join(root, "studio.toml"), "a") as f:
        f.write(text)


def signed(payload, secret=WHSEC, t=None):
    t = int(t or time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


class Customers(LanDashboard):
    def setUp(self):
        super().setUp()
        A = server.Handler.auth
        A.add("mahir", PW, admin=True)
        A.add("cara", PW, role="customer", email="cara@example.com")
        A.add("dev", PW, role="customer", email="dev@example.com")
        A.add("nadia", PW)                                       # invited team member
        for b in ("cara-cakes", "dev-fits"):
            open(os.path.join(self.root, "brands", f"{b}.env"), "w").write('SUBJECT="x"\n')
        workspace.set_owner(self.root, "cara-cakes", "cara")
        workspace.set_owner(self.root, "dev-fits", "dev")
        for brand in ("honey", "cara-cakes", "dev-fits"):
            d = os.path.join(self.root, "output", brand, "run1")
            os.makedirs(d)
            open(os.path.join(d, "v1.mp4"), "wb").write(b"x")
            json.dump({"variations": [{"variation": "v1", "file": "v1.mp4"}]}, open(os.path.join(d, "manifest.json"), "w"))
        self.ck = {n: self.login(n, PW) for n in ("mahir", "cara", "nadia")}

    def get(self, who, path):
        return self.req("GET", path, cookie=self.ck[who])

    def post(self, who, path, body=None):
        return self.req("POST", path, body or {}, cookie=self.ck[who])

    def test_each_sees_only_their_own(self):
        _, st, _, _ = self.get("cara", "/api/state")
        self.assertEqual(st["brands"], ["cara-cakes"])
        self.assertEqual({r["brand"] for r in st["runs"]}, {"cara-cakes"})
        self.assertEqual(st["libraries"], [])                            # no paths from the Mac
        _, st, _, _ = self.get("nadia", "/api/state")
        self.assertEqual(st["brands"], ["honey"])                        # team: your brands, not customers'
        _, st, _, _ = self.get("mahir", "/api/state")
        self.assertEqual(set(st["brands"]), {"honey", "cara-cakes", "dev-fits"})
        for path in ("/api/brands/honey", "/api/brands/dev-fits", "/api/runs/honey/run1", "/files/honey/run1/v1.mp4",
                     "/files/dev-fits/run1/v1.mp4", "/thumb/honey/run1/v1.mp4", "/api/shares/honey/run1/list",
                     "/api/comments/honey/run1/v1"):
            self.assertEqual(self.get("cara", path)[0], 404, path)        # 404: nobody learns what exists
        self.assertEqual(self.get("cara", "/files/cara-cakes/run1/v1.mp4")[0], 200)
        for path, body in (("/api/delete", {"brand": "honey", "run": "run1"}), ("/api/pick", {"brand": "honey", "run": "run1", "variation": "v1", "on": True}),
                           ("/api/share", {"brand": "dev-fits", "run": "run1", "variation": "v1"}),
                           ("/api/brands/honey", {"values": {"SUBJECT": "mine now"}})):
            self.assertEqual(self.post("cara", path, body)[0], 404, path)
        self.assertTrue(os.path.isdir(os.path.join(self.root, "output", "honey", "run1")))

    def test_watch_feed_is_scoped(self):
        _, f, _, _ = self.get("cara", "/api/feed")
        self.assertEqual({i["brand"] for i in f["items"]}, {"cara-cakes"})
        self.assertEqual(self.get("cara", "/api/feed?brand=honey&run=run1")[0], 404)
        self.assertEqual(self.get("cara", "/preview/honey/run1/v1.mp4")[0], 404)
        _, f, _, _ = self.get("mahir", "/api/feed")
        self.assertEqual({i["brand"] for i in f["items"]}, {"honey", "cara-cakes", "dev-fits"})
        self.assertEqual(self.get("mahir", "/preview/honey/run1/../../../studio.toml")[0], 404)

    def test_customers_cant_reach_the_mac(self):
        for path in ("/api/system", "/api/storage", "/api/users", "/api/invites"):
            self.assertIn(self.get("cara", path)[0], (403,), path)
        for path, body in (("/api/open", {"brand": "cara-cakes", "run": "run1"}), ("/api/doctor", {}), ("/api/update", {}),
                           ("/api/trash/empty", {}), ("/api/brands/cara-cakes/commit", {}), ("/api/storage", {"path": "/tmp"})):
            self.assertEqual(self.post("cara", path, body)[0], 403, path)
        c, r, _, _ = self.post("cara", "/api/render", {"brand": "cara-cakes", "clips": os.path.expanduser("~")})
        self.assertEqual(c, 400)
        self.assertIn("upload", r["error"])                               # no folder paths, uploads only
        c, r, _, _ = self.post("cara", "/api/brands/cara-cakes", {"values": {"LOGO": "/Users/mahir/secret.png"}})
        self.assertEqual(c, 400)
        c, r, _, _ = self.post("cara", "/api/brands/cara-cakes", {"values": {"LOGO": "assets/honey-logo.png"}})
        self.assertEqual(c, 400)
        c, r, _, _ = self.post("cara", "/api/brands/cara-cakes", {"values": {"POST_DIR": "/tmp"}})
        self.assertEqual(c, 400)
        c, _, _, _ = self.post("cara", "/api/brands/cara-cakes", {"values": {"CAPTION_FONT": "/System/Library/Fonts/Helvetica.ttc"}})
        self.assertNotEqual(c, 400)                                       # system fonts are fine
        self.assertEqual(self.get("cara", "/assets/honey.env")[0], 404)

    def test_brand_names_cant_shadow_anyones(self):
        for n in ("honey", "cara", "dev", "example", "dev-fits"):
            c, r, _, _ = self.post("cara", "/api/brands/new", {"name": n})
            self.assertEqual(c, 400, n)
        open(os.path.join(self.root, "brands", "example.env"), "w").write('SUBJECT="x"\n')
        c, r, _, _ = self.post("cara", "/api/brands/new", {"name": "Cara Bakes"})
        self.assertEqual((c, r["brand"]), (200, "cara-bakes"))
        self.assertEqual(workspace.owners(self.root)["cara-bakes"], "cara")
        _, st, _, _ = self.get("mahir", "/api/state")
        self.assertIn("cara-bakes", st["brands"])

    def test_site_scan_cant_reach_this_network(self):
        from vstudio import brandscan
        for url in ("http://127.0.0.1:7860/", "http://192.168.1.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/"):
            with self.assertRaises(brandscan.ScanError, msg=url):
                brandscan.make_brand(self.root, "zz-test", url, public_only=True)

    def test_trial_then_paywall_then_paid_or_free(self):
        up = self.root + "/.studio/customers/cara/uploads/2026 · abcdefabcdef"
        os.makedirs(up)
        open(os.path.join(up, "a.mp4"), "wb").write(b"x")
        server.Handler.studio.jobs._next = lambda: None
        body = {"brand": "cara-cakes", "upload": "abcdefabcdef", "count": 9}
        c, j, _, _ = self.post("cara", "/api/render", body)
        self.assertEqual(c, 200)
        self.assertEqual(j["argv"][4], "3")                               # capped at 3 videos
        self.assertTrue(j["meta"]["customer"])
        c, r, _, _ = self.post("cara", "/api/render", body)
        self.assertEqual(c, 400)                                          # one job at a time
        self.assertIn("already", r["error"])
        server.Handler.studio.jobs.cancel(j["id"])
        self.assertEqual(self.post("cara", "/api/render", body)[0], 200)  # 2nd (last) trial render
        for x in server.Handler.studio.jobs.all():
            server.Handler.studio.jobs.cancel(x["id"])
        c, r, _, _ = self.post("cara", "/api/render", body)
        self.assertEqual(c, 402)
        self.assertTrue(r["paywall"])
        self.assertEqual(r["billing"]["why"], "closed")                    # Stripe not set up: can't subscribe yet
        # the owner waives it
        self.assertEqual(self.post("mahir", "/api/users/cara/free", {"free": True})[0], 200)
        self.assertEqual(self.post("cara", "/api/render", body)[0], 200)
        for x in server.Handler.studio.jobs.all():
            server.Handler.studio.jobs.cancel(x["id"])
        self.post("mahir", "/api/users/cara/free", {"free": False})
        self.assertEqual(self.post("cara", "/api/render", body)[0], 402)
        # a subscription through the (signed) webhook
        toml(self.root, f'\n[billing]\nstripe_secret = "sk_test_x"\nwebhook_secret = "{WHSEC}"\nprice_id = "price_1"\nprice_label = "£9/month"\n')
        ev = json.dumps({"id": "evt_1", "type": "customer.subscription.created", "data": {"object": {
            "id": "sub_1", "customer": "cus_1", "status": "active", "metadata": {"studio_user": "cara"}}}}).encode()
        c, _, _, _ = self.raw("/api/stripe/webhook", ev, {"Stripe-Signature": signed(ev, "whsec_wrong")})
        self.assertEqual(c, 400)                                          # forged: ignored
        self.assertEqual(self.post("cara", "/api/render", body)[0], 402)
        c, _, _, _ = self.raw("/api/stripe/webhook", ev, {"Stripe-Signature": signed(ev, t=time.time() - 3600)})
        self.assertEqual(c, 400)                                          # replayed later: ignored
        c, r, _, _ = self.raw("/api/stripe/webhook", ev, {"Stripe-Signature": signed(ev)})
        self.assertEqual(c, 200, r)
        self.assertEqual(self.post("cara", "/api/render", body)[0], 200)
        _, me, _, _ = self.get("cara", "/api/me")
        self.assertEqual((me["role"], me["billing"]["why"]), ("customer", "subscribed"))
        # cancelled
        for x in server.Handler.studio.jobs.all():
            server.Handler.studio.jobs.cancel(x["id"])
        ev = json.dumps({"id": "evt_2", "type": "customer.subscription.deleted", "data": {"object": {
            "id": "sub_1", "customer": "cus_1", "status": "canceled"}}}).encode()
        self.assertEqual(self.raw("/api/stripe/webhook", ev, {"Stripe-Signature": signed(ev)})[0], 200)
        c, r, _, _ = self.post("cara", "/api/render", body)
        self.assertEqual(c, 402)
        self.assertIn("ended", r["error"])
        # team accounts never pay
        _, me, _, _ = self.get("nadia", "/api/me")
        self.assertTrue(me["billing"]["ok"])
        self.assertFalse(me["billing"]["paywall"])

    def raw(self, path, payload, headers):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("POST", path, body=payload, headers={"Content-Type": "application/json", "Host": "127.0.0.1", **headers})
        r = c.getresponse()
        data = json.loads(r.read() or b"{}")
        c.close()
        return r.status, data, None, None

    def test_customer_uploads_stay_in_their_own_folder(self):
        _, s, _, _ = self.post("cara", "/api/upload/new")
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("PUT", f"/api/upload/{s['session']}/clip.mp4", body=b"abc",
                  headers={"X-Studio": "1", "Host": "127.0.0.1", "Cookie": self.ck["cara"], "Content-Length": "3"})
        r = c.getresponse(); r.read(); c.close()
        self.assertEqual(r.status, 200)
        self.assertTrue(any(s["session"] in n for n in os.listdir(workspace.uploads_dir(self.root, "cara"))))
        _, up, _, _ = self.get("cara", "/api/uploads")
        self.assertEqual(len(up["uploads"]), 1)
        _, up, _, _ = self.get("mahir", "/api/uploads")
        self.assertEqual(up["uploads"], [])                               # not mixed into yours
        with mock.patch.object(workspace, "UPLOAD_GB", 0.000001):
            c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
            c.request("PUT", f"/api/upload/{s['session']}/big.mp4", body=b"x" * 2000,
                      headers={"X-Studio": "1", "Host": "127.0.0.1", "Cookie": self.ck["cara"], "Content-Length": "2000"})
            r = c.getresponse(); r.read(); c.close()
            self.assertEqual(r.status, 400)

    def test_customers_cant_be_made_admin(self):
        c, r, _, _ = self.post("mahir", "/api/users/cara/admin", {"admin": True})
        self.assertEqual(c, 400)


class SignUp(LanDashboard):
    def setUp(self):
        super().setUp()
        server.Handler.auth.add("mahir", PW, admin=True)
        toml(self.root, '[signup]\nopen = true\nturnstile_site = "0x4AAA"\nturnstile_secret = "0x4BBB"\n'
                        'smtp_host = "smtp.example.com"\nsmtp_user = "studio@example.com"\nsmtp_password = "app-pass"\n')
        self.mail = []
        signup._hits.clear()
        p1 = mock.patch.object(signup, "send_mail", lambda cfg, to, subj, body: self.mail.append((to, subj, body)))
        p2 = mock.patch.object(signup, "turnstile_ok", lambda cfg, tok, ip="": tok == "human")
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def code(self):
        import re
        return re.search(r"\b(\d{6})\b", self.mail[-1][2]).group(1)

    def test_sign_up_with_an_emailed_code(self):
        _, cfg, _, _ = self.req("GET", "/api/signup")
        self.assertTrue(cfg["open"])
        self.assertEqual(cfg["turnstile"], "0x4AAA")
        new = {"name": "cara", "email": "Cara@Example.com", "password": PW, "turnstile": "bot"}
        self.assertEqual(self.req("POST", "/api/signup/start", new)[0], 400)          # failed the bot check
        new["turnstile"] = "human"
        c, _, _, _ = self.req("POST", "/api/signup/start", new)
        self.assertEqual(c, 200)
        self.assertNotIn(PW, open(os.path.join(self.root, ".studio", "pending.json")).read())
        self.assertNotIn(self.code(), open(os.path.join(self.root, ".studio", "pending.json")).read())
        self.assertIsNone(server.Handler.auth.get("cara"))                         # nothing until the code
        c, _, _, _ = self.req("POST", "/api/signup/verify", {"email": "cara@example.com", "code": "000000"})
        self.assertEqual(c, 400)
        c, _, ck, _ = self.req("POST", "/api/signup/verify", {"email": "cara@example.com", "code": self.code()})
        self.assertEqual(c, 200)
        rec = server.Handler.auth.get("cara")
        self.assertEqual((rec["role"], rec["email"], rec["admin"]), ("customer", "cara@example.com", False))
        _, me, _, _ = self.req("GET", "/api/me", cookie=ck.split(";")[0])
        self.assertEqual(me["user"], "cara")
        self.assertEqual(self.req("POST", "/api/signup/verify", {"email": "cara@example.com", "code": self.code()})[0], 400)  # used up
        self.assertEqual(self.login("cara@example.com", PW)[:14], "studio_session")     # email works as the username

    def test_existing_email_gets_told_by_mail_not_on_screen(self):
        server.Handler.auth.add("cara", PW, role="customer", email="cara@example.com")
        c, r, _, _ = self.req("POST", "/api/signup/start", {"name": "cara2", "email": "cara@example.com", "password": PW, "turnstile": "human"})
        self.assertEqual((c, r), (200, {"sent": True}))
        self.assertIn("already has an account", self.mail[-1][2])

    def test_wrong_codes_burn_the_code(self):
        self.req("POST", "/api/signup/start", {"name": "cara", "email": "c@example.com", "password": PW, "turnstile": "human"})
        good = self.code()
        bad = "111111" if good != "111111" else "222222"
        for _ in range(signup.CODE_TRIES):
            self.req("POST", "/api/signup/verify", {"email": "c@example.com", "code": bad})
        self.assertEqual(self.req("POST", "/api/signup/verify", {"email": "c@example.com", "code": good})[0], 400)

    def test_reset_password(self):
        server.Handler.auth.add("cara", PW, role="customer", email="cara@example.com")
        c, r, _, _ = self.req("POST", "/api/reset/start", {"email": "nobody@example.com", "turnstile": "human"})
        self.assertEqual((c, r, self.mail), (200, {"sent": True}, []))           # same answer, no mail
        self.req("POST", "/api/reset/start", {"email": "cara@example.com", "turnstile": "human"})
        c, _, _, _ = self.req("POST", "/api/reset/finish", {"email": "cara@example.com", "code": self.code(), "password": "a brand new password"})
        self.assertEqual(c, 200)
        self.assertTrue(server.Handler.auth.verify("cara", "a brand new password"))

    def test_rate_limited_and_closed(self):
        for i in range(signup.PER_IP_HOUR):
            self.req("POST", "/api/signup/start", {"name": f"u{i}x", "email": f"u{i}@example.com", "password": PW, "turnstile": "human"})
        c, _, _, _ = self.req("POST", "/api/signup/start", {"name": "late", "email": "late@example.com", "password": PW, "turnstile": "human"})
        self.assertEqual(c, 429)
        open(os.path.join(self.root, "studio.toml"), "w").write("")
        _, cfg, _, _ = self.req("GET", "/api/signup")
        self.assertFalse(cfg["open"])
        signup._hits.clear()
        c, r, _, _ = self.req("POST", "/api/signup/start", {"name": "late", "email": "late@example.com", "password": PW, "turnstile": "human"})
        self.assertEqual(c, 400)


class Webhook(unittest.TestCase):
    def test_signature_rules(self):
        p = b'{"id":"evt"}'
        self.assertEqual(billing.verify(p, signed(p), WHSEC)["id"], "evt")
        for h in ("", "t=1,v1=abc", signed(p, "other"), signed(p, t=time.time() - 400)):
            with self.assertRaises(billing.BillingError):
                billing.verify(p, h, WHSEC)

    def test_form_encoding(self):
        self.assertEqual(billing._form({"line_items": [{"price": "p", "quantity": 1}], "a": {"b": True}}),
                         [("line_items[0][price]", "p"), ("line_items[0][quantity]", "1"), ("a[b]", "true")])


if __name__ == "__main__":
    unittest.main()
