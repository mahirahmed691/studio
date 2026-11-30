"""Always-on dashboard: the login item is right, and a dropped tunnel comes back by itself."""
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import server, service   # noqa: E402


class LoginItem(unittest.TestCase):
    def test_plist_keeps_it_alive_awake_and_at_normal_speed(self):
        p = service.serve_plist("/Users/me/studio", ["--tunnel", "studio"])
        self.assertEqual(p["ProgramArguments"][:2], ["/usr/bin/caffeinate", "-is"])          # no sleep while plugged in
        self.assertEqual(p["ProgramArguments"][2:5], ["/Users/me/studio/studio", "serve", "--no-open"])
        self.assertEqual(p["ProgramArguments"][-2:], ["--tunnel", "studio"])
        self.assertIs(p["KeepAlive"], True)
        self.assertEqual(p["ProcessType"], "Standard")                                        # renders aren't throttled
        self.assertNotIn("CloudStorage", p["StandardOutPath"])
        import plistlib
        plistlib.dumps(p)                                                                     # valid plist


class TunnelComesBack(unittest.TestCase):
    def test_a_dropped_tunnel_reconnects(self):
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "cloudflared")
        n = os.path.join(d, "n")
        script = ("#!/bin/sh\n"
                  f"echo x >> {n}\n"
                  f'echo "INF |  https://try-$(wc -l < {n} | tr -d \' \').trycloudflare.com  |"\n'
                  "sleep 0.3\nexit 1\n")
        open(fake, "w").write(script)
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        urls, said = [], []
        real_sleep = time.sleep
        with mock.patch.object(server, "_cloudflared", return_value=fake), \
                mock.patch("vstudio.server.time.sleep", side_effect=lambda s: real_sleep(min(s, 0.05))):
            k = server.TunnelKeeper(7860, None, urls.append, said.append)
            k.start()
            for _ in range(60):
                if len(urls) >= 3:
                    break
                real_sleep(0.1)
            k.stop()
        self.assertGreaterEqual(len(urls), 3)                                                # came back, more than once
        self.assertEqual(len(set(urls)), len(urls))                                          # each reconnect's address reported
        self.assertTrue(any("reconnecting" in m for m in said))


if __name__ == "__main__":
    unittest.main()
