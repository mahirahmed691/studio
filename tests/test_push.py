"""Phone notifications: the signing is real ES256, only real push services get called, and the inbox is per account."""
import base64
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import push   # noqa: E402


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Push(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def test_vapid_signature_verifies(self):
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        except ImportError:
            self.skipTest("cryptography not installed (only used to check the maths)")
        h = push.vapid_header(self.root, "https://fcm.googleapis.com/fcm/send/abc", "https://studio.example.co.uk")
        t, k = h.removeprefix("vapid t=").split(", k=")
        head, body, sig = t.split(".")
        self.assertEqual(json.loads(unb64(body))["aud"], "https://fcm.googleapis.com")
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(k))
        raw = unb64(sig)
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        pub.verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))       # raises if wrong
        self.assertEqual(oct(os.stat(os.path.join(self.root, ".studio", "vapid.json")).st_mode & 0o777), "0o600")
        self.assertEqual(push.public_key(self.root), k)                                # the key is kept

    def test_only_real_push_services(self):
        for ok in ("https://fcm.googleapis.com/fcm/send/x", "https://web.push.apple.com/QK",
                   "https://updates.push.services.mozilla.com/wpush/v2/x"):
            self.assertTrue(push.allowed(ok), ok)
        for bad in ("http://fcm.googleapis.com/x", "https://192.168.1.1/x", "https://evil.com/push.apple.com",
                    "https://push.apple.com.evil.com/", "https://localhost/x", ""):
            self.assertFalse(push.allowed(bad), bad)
        with self.assertRaises(ValueError):
            push.subscribe(self.root, "cara", {"endpoint": "https://192.168.1.1/x"})

    def test_job_done_goes_to_whoever_started_it(self):
        push.subscribe(self.root, "cara", {"endpoint": "https://web.push.apple.com/a"})
        push.subscribe(self.root, "mahir", {"endpoint": "https://fcm.googleapis.com/fcm/send/b"})
        sent = []
        with mock.patch.object(push, "send", lambda root, ep, contact="": sent.append(ep) or 201), \
                mock.patch("threading.Thread", lambda target, args, daemon: mock.Mock(start=lambda: target(*args))):
            push.job_done(self.root, {"id": "j1", "brand": "cara-cakes", "state": "done", "meta": {"by": "cara"},
                                      "result": {"ok": 3, "out_dir": "/x/output/cara-cakes/20261201-0100-draft"}}, ["mahir"], "mailto:x")
            self.assertEqual(sent, ["https://web.push.apple.com/a"])
            n = push.latest(self.root, "cara")
            self.assertEqual(n["title"], "Cara Cakes: 3 videos ready")
            self.assertEqual(n["url"], "/#/watch/cara-cakes/20261201-0100-draft")
            self.assertIsNone(push.latest(self.root, "mahir"))                         # not told about customers' jobs
            sent.clear()
            push.job_done(self.root, {"id": "j2", "brand": "honey", "state": "failed", "error": "ffmpeg died", "meta": {}},
                          ["mahir"], "mailto:x")
            self.assertEqual(sent, ["https://fcm.googleapis.com/fcm/send/b"])          # your own jobs: admins
            self.assertIn("failed", push.latest(self.root, "mahir")["title"])

    def test_dead_subscriptions_are_dropped(self):
        push.subscribe(self.root, "cara", {"endpoint": "https://web.push.apple.com/gone"})
        with mock.patch.object(push, "send", lambda *a, **k: 410):
            push._send_all(self.root, [("cara", "https://web.push.apple.com/gone")], "mailto:x")
        self.assertEqual(push.devices(self.root, "cara"), 0)


if __name__ == "__main__":
    unittest.main()


class FromTheMac(unittest.TestCase):
    """At the Mac you're the built-in owner; your phone signed up under your login. A test (and a finished render)
    must still reach it, and a subscription made in the Mac's own browser must hear about renders too."""

    def test_a_test_from_the_mac_reaches_the_admins_phone(self):
        import http.client
        import threading
        from http.server import HTTPServer
        sys.path.insert(0, HERE)
        from test_dashboard import make_root
        from vstudio import auth, server
        root = make_root()
        auth.Auth(root).add("mahir", "a-long-password-1", admin=True)
        push.subscribe(root, "mahir", {"endpoint": "https://web.push.apple.com/phone"})
        server.Handler.studio = server.Studio(root, inbox=os.path.join(root, "inbox"))
        saved_auth, server.Handler.auth = server.Handler.auth, auth.Auth(root)          # as `studio serve` sets it
        httpd = HTTPServer(("127.0.0.1", 0), server.Handler)               # one thread, started before the patch
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        sent = []
        try:
            with mock.patch.object(push, "send", lambda r, ep, contact="": sent.append(ep) or 201), \
                    mock.patch("threading.Thread", lambda target, args, daemon: mock.Mock(start=lambda: target(*args))):
                c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
                c.request("POST", "/api/push/test", body="{}", headers={"X-Studio": "1", "Content-Type": "application/json"})
                r = json.loads(c.getresponse().read())
            self.assertEqual(r.get("devices"), 1, r)
            self.assertEqual(sent, ["https://web.push.apple.com/phone"])
        finally:
            httpd.shutdown(); httpd.server_close(); server.Handler.auth = saved_auth

    def test_render_alerts_include_this_macs_browser(self):
        from vstudio import server
        root = tempfile.mkdtemp()
        push.subscribe(root, server.LOCAL_OWNER["name"], {"endpoint": "https://fcm.googleapis.com/fcm/send/mac"})
        sent = []
        with mock.patch.object(push, "send", lambda r, ep, contact="": sent.append(ep) or 201), \
                mock.patch("threading.Thread", lambda target, args, daemon: mock.Mock(start=lambda: target(*args))):
            push.job_done(root, {"id": "j", "brand": "honey", "state": "done", "meta": {}, "result": {"ok": 1}},
                          [server.LOCAL_OWNER["name"]], "mailto:x")
        self.assertEqual(sent, ["https://fcm.googleapis.com/fcm/send/mac"])
