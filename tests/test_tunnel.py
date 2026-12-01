"""Your own address: ./studio tunnel setup <hostname> drives cloudflared and remembers it."""
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import server, tunnel   # noqa: E402

FAKE = r'''#!/bin/sh
echo "$@" >> "$LOG"
case "$1 $2" in
  "tunnel login") mkdir -p "$HOME/.cloudflared"; echo cert > "$HOME/.cloudflared/cert.pem";;
  "tunnel list") if [ -f "$HOME/made" ]; then echo '[{"id":"6ff42ae2-765d-4adf-8112-31c55c1551ef","name":"studio"}]'; else echo 'null'; fi;;
  "tunnel create") touch "$HOME/made"; echo "Created tunnel studio with id 6ff42ae2-765d-4adf-8112-31c55c1551ef";;
  "tunnel route") echo "Added CNAME";;
esac
'''


class Setup(unittest.TestCase):
    def test_setup_logs_in_creates_routes_and_remembers(self):
        home, root = tempfile.mkdtemp(), tempfile.mkdtemp()
        fake, log = os.path.join(home, "cloudflared"), os.path.join(home, "calls")
        open(fake, "w").write(FAKE)
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        env = {"HOME": home, "LOG": log}
        with mock.patch.dict(os.environ, env), mock.patch.object(server, "_cloudflared", return_value=fake):
            r = tunnel.setup(root, "https://Studio.ProlificDigitalTech.co.uk/", say=lambda *_: None)
            self.assertEqual(r["url"], "https://studio.prolificdigitaltech.co.uk")
            self.assertEqual(tunnel.configured(root), {"name": "studio", "hostname": "studio.prolificdigitaltech.co.uk"})
            tunnel.setup(root, "studio.prolificdigitaltech.co.uk", say=lambda *_: None)             # again: reuses it
            with self.assertRaises(RuntimeError):
                tunnel.setup(root, "not a host", say=lambda *_: None)
        calls = open(log).read().splitlines()
        self.assertEqual(sum(c.startswith("tunnel login") for c in calls), 1)                       # signed in once
        self.assertEqual(sum(c.startswith("tunnel create") for c in calls), 1)                      # created once
        self.assertIn("tunnel route dns --overwrite-dns studio studio.prolificdigitaltech.co.uk", calls)

    def test_named_tunnel_points_straight_at_the_dashboard(self):
        captured = {}

        class P:
            stdout = iter(())

            def __init__(self, args, **kw):
                captured["args"] = args
        with mock.patch.object(server, "_cloudflared", return_value="/x/cloudflared"), mock.patch("subprocess.Popen", P):
            server.start_tunnel(7860, "studio")
        self.assertEqual(captured["args"], ["/x/cloudflared", "tunnel", "--no-autoupdate", "run", "--url", "http://127.0.0.1:7860", "studio"])


if __name__ == "__main__":
    unittest.main()
