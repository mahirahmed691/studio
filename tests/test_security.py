"""Security: headers and CSP modes, rate limiting, idle sessions, and the live server applying all of it."""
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
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)

from vstudio import auth, security                            # noqa: E402


class Headers(unittest.TestCase):
    def test_hsts_only_over_https(self):
        h = dict(security.headers({}, "report"))
        self.assertNotIn("Strict-Transport-Security", h)
        self.assertIn("Strict-Transport-Security", dict(security.headers({"CF-Visitor": '{"scheme":"https"}'}, "report")))
        self.assertEqual(h["X-Frame-Options"], "DENY")

    def test_csp_modes(self):
        rep = dict(security.headers({}, "report", html=True))
        self.assertIn("frame-ancestors 'none'", rep["Content-Security-Policy"])
        self.assertNotIn("script-src", rep["Content-Security-Policy"])          # the core is enforced …
        self.assertIn("report-uri /api/csp-report", rep["Content-Security-Policy-Report-Only"])   # … the rest reported
        enf = dict(security.headers({}, "enforce", html=True))
        self.assertIn("script-src 'self'", enf["Content-Security-Policy"])
        self.assertNotIn("Content-Security-Policy-Report-Only", enf)
        self.assertNotIn("Content-Security-Policy", dict(security.headers({}, "enforce", html=False)))

    def test_csp_allows_only_the_services_studio_uses(self):
        for origin in ("https://apis.google.com", "https://challenges.cloudflare.com", "https://www.googleapis.com"):
            self.assertIn(origin, security.FULL)
        self.assertNotIn("*", security.FULL.replace("https:", ""))


class Limits(unittest.TestCase):
    def test_classes(self):
        c = security.classify
        self.assertEqual(c("POST", ["api", "login"]), "auth")
        self.assertEqual(c("PUT", ["api", "upload", "abc", "x.mp4"]), "upload")
        self.assertEqual(c("POST", ["api", "render"]), "write")
        self.assertEqual(c("GET", ["api", "state"]), "read")
        self.assertIsNone(c("GET", ["files", "honey", "a.mp4"]))
        self.assertIsNone(c("GET", ["healthz"]))

    def test_bucket_refills(self):
        t = [0.0]
        rl = security.RateLimiter({"auth": (3, 60)}, clock=lambda: t[0])
        self.assertTrue(all(rl.take("1.2.3.4", "auth")[0] for _ in range(3)))
        ok, wait = rl.take("1.2.3.4", "auth")
        self.assertFalse(ok); self.assertGreaterEqual(wait, 1)
        self.assertTrue(rl.take("5.6.7.8", "auth")[0])                # per visitor
        t[0] += 20                                                     # 3 per minute → one back every 20 s
        self.assertTrue(rl.take("1.2.3.4", "auth")[0])


class Sessions(unittest.TestCase):
    def test_idle_sessions_end(self):
        root = tempfile.mkdtemp(); A = auth.Auth(root)
        A.add("sam", "a-long-password-1")
        tok = A.session_for("sam")
        self.assertEqual(A.session(tok)["name"], "sam")
        later = time.time() + (auth.IDLE_DAYS + 1) * 86400
        with mock.patch("time.time", return_value=later):
            self.assertIsNone(A.session(tok))


class LiveServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_dashboard import make_root
        from vstudio import server
        cls.server = server
        root = make_root()
        server.Handler.studio = server.Studio(root, inbox=os.path.join(root, "inbox"))
        cls.saved = (server.Handler.auth, server.Handler.limiter, server.Handler.csp)
        server.Handler.auth, server.Handler.csp = auth.Auth(root), "report"
        server.Handler.limiter = __import__("vstudio.security", fromlist=["x"]).RateLimiter({**security.LIMITS, "auth": (2, 60)})
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()
        cls.server.Handler.auth, cls.server.Handler.limiter, cls.server.Handler.csp = cls.saved

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        h = {"X-Studio": "1", "Content-Type": "application/json", **(headers or {})}
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse(); data = r.read()
        return r.status, dict(r.getheaders()), data

    def test_pages_carry_csp_and_every_response_a_request_id(self):
        code, h, _ = self.req("GET", "/")
        self.assertIn("Content-Security-Policy", h)
        self.assertIn("X-Request-Id", h)
        code, h, _ = self.req("GET", "/healthz")
        self.assertEqual(code, 200); self.assertNotIn("Content-Security-Policy", h)

    def test_visitors_through_the_tunnel_are_rate_limited_but_this_mac_is_not(self):
        tunnel = {"CF-Connecting-IP": "203.0.113.9"}
        codes = [self.req("POST", "/api/login", {"name": "x", "password": "y"}, tunnel)[0] for _ in range(4)]
        self.assertEqual(codes[-1], 429)
        code, h, _ = self.req("POST", "/api/login", {"name": "x", "password": "y"}, tunnel)
        self.assertIn("Retry-After", h)
        local = [self.req("GET", "/api/state")[0] for _ in range(5)]
        self.assertNotIn(429, local)

    def test_csp_reports_are_logged(self):
        rep = {"csp-report": {"violated-directive": "script-src", "blocked-uri": "https://evil.example/x.js", "document-uri": "/"}}
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("POST", "/api/csp-report", body=json.dumps(rep), headers={"Content-Type": "application/csp-report"})
        self.assertEqual(c.getresponse().status, 204)
        tail = self.server.Handler.studio.jobs.log.tail(20)
        self.assertTrue(any(r.get("msg") == "csp violation" and "evil.example" in r.get("blocked", "") for r in tail))


if __name__ == "__main__":
    unittest.main()
