"""Your own address: ./studio tunnel setup <hostname> drives cloudflared and remembers it."""
import os
import stat
import sys
import tempfile
import time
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

    def test_the_log_shows_connections_and_errors(self):
        lines = ["2026-12-01T00:01:00Z INF Registered tunnel connection connIndex=0 connection=abc event=0 ip=198.41.200.13 location=lhr13 protocol=quic\n",
                 "2026-12-01T00:01:01Z ERR Failed to serve tunnel connection error=\"dial tcp: i/o timeout\" connIndex=1\n",
                 "2026-12-01T00:01:02Z ERR Failed to serve tunnel connection error=\"dial tcp: i/o timeout\" connIndex=1\n",
                 "2026-12-01T00:01:03Z INF Updated to new configuration\n"]
        noted, urls = [], []

        class P:
            stdout = iter(lines)

            def __init__(self, args, **kw):
                pass
        with mock.patch.object(server, "_cloudflared", return_value="/x/cloudflared"), mock.patch("subprocess.Popen", P):
            server.start_tunnel(7860, "studio", urls.append, lambda m, bad: noted.append((m, bad)))
        for _ in range(50):
            if len(noted) >= 2:
                break
            time.sleep(0.02)
        time.sleep(0.05)
        self.assertEqual(noted[0], ("tunnel connected via Cloudflare lhr13", False))
        self.assertEqual(len(noted), 2)                                   # the repeated error is logged once
        self.assertTrue(noted[1][1] and "i/o timeout" in noted[1][0])
        self.assertEqual(urls, [None])

    def test_status_shows_the_newest_tunnel_line(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "serve.log")
            self.assertEqual(tunnel.last_status(log), "")
            with open(log, "w") as f:
                f.write("\x1b[2m  live link  https://studio.example.co.uk\x1b[0m\nrender started\n  tunnel connected via Cloudflare lhr13\nGET /api/ping\n")
            self.assertEqual(tunnel.last_status(log), "tunnel connected via Cloudflare lhr13")


if __name__ == "__main__":
    unittest.main()


class Keeper(unittest.TestCase):
    def test_why_picks_the_error(self):
        from vstudio.server import _why
        tail = ["2026-12-01T15:40:01Z INF Starting tunnel tunnelID=abc",
                "2026-12-01T15:40:02Z ERR Couldn't resolve SRV record error=\"lookup region1.v2.argotunnel.com: no such host\"",
                "2026-12-01T15:40:02Z INF Quitting"]
        self.assertTrue(_why(tail).startswith("Couldn't resolve SRV record"))
        self.assertEqual(_why([]), "")

    def test_retries_fast_and_says_why(self):
        from unittest import mock
        from vstudio import server
        said, procs = [], []

        class Dead:
            returncode, tail = 1, ["2026-12-01T15:40:02Z ERR failed to dial edge"]
            def wait(self): return 1
            def poll(self): return 1

        def fake_start(*a, **k):
            procs.append(1)
            if len(procs) >= 4:
                keeper.stopping = True
            return Dead()
        keeper = server.TunnelKeeper(7860, "studio", None, said.append)
        keeper.proc = Dead()
        with mock.patch.object(server, "start_tunnel", side_effect=fake_start), \
                mock.patch.object(server.time, "sleep") as sl:
            keeper._watch()
        waits = [c.args[0] for c in sl.call_args_list]
        self.assertEqual(waits[:4], [3, 6, 12, 20])               # capped at 20 s, not a minute
        self.assertIn("failed to dial edge", said[0])
