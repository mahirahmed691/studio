"""Safe releases: canary assignment, the canary's error-rate gate, metrics parsing, and the undo point."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import deploy                                    # noqa: E402

METRICS = """# TYPE studio_http_requests_total counter
studio_http_requests_total{code="200",method="GET",route="/api/state"} 90
studio_http_requests_total{code="500",method="POST",route="/api/render"} 4
studio_http_requests_total{code="200",method="GET",route="/healthz"} 500
"""


class Channels(unittest.TestCase):
    def test_no_canary_means_stable(self):
        self.assertEqual(deploy.channel_for({}, None, {}), ("stable", None))

    def test_admins_opt_in_and_stay(self):
        self.assertEqual(deploy.channel_for({}, "canary", {"percent": 0}), ("canary", None))
        self.assertEqual(deploy.channel_for({}, None, {"percent": 0}), ("stable", None))

    def test_percent_is_sticky(self):
        with mock.patch("random.random", return_value=0.05):
            ch, cookie = deploy.channel_for({}, None, {"percent": 10})
        self.assertEqual(ch, "canary")
        self.assertIn("studio_channel=canary", cookie)
        with mock.patch("random.random", return_value=0.5):
            self.assertEqual(deploy.channel_for({}, None, {"percent": 10})[0], "stable")

    def test_state_file_drives_the_live_switch(self):
        root = tempfile.mkdtemp()
        self.assertEqual(deploy.canary(root, ttl=0), {})
        deploy._write_state(root, canary={"port": 7870, "sha": "abc", "version": "x", "percent": 0})
        self.assertEqual(deploy.canary(root, ttl=0)["port"], 7870)
        deploy._write_state(root, canary=None)
        self.assertEqual(deploy.canary(root, ttl=0), {})


class Gates(unittest.TestCase):
    def test_error_rate_ignores_health_checks(self):
        with mock.patch.object(deploy, "_get_json", return_value=(200, METRICS)):
            self.assertEqual(deploy.error_rate(7870), (94, 4))

    def test_canary_aborts_on_errors(self):
        d = deploy.Deploy(tempfile.mkdtemp(), say=lambda *a: None)
        rates = iter([(0, 0), (100, 9)])
        with mock.patch.object(deploy, "error_rate", lambda p: next(rates)), \
                mock.patch.object(deploy, "_get_json", return_value=(200, {})), mock.patch("time.sleep"):
            with self.assertRaises(deploy.DeployError) as e:
                d.canary({"sha": "a" * 40, "version": "x"}, soak_min=1, poll=0)
        self.assertIn("9 of 100", str(e.exception))

    def test_canary_aborts_when_not_ready(self):
        d = deploy.Deploy(tempfile.mkdtemp(), say=lambda *a: None)
        with mock.patch.object(deploy, "error_rate", return_value=(0, 0)), \
                mock.patch.object(deploy, "_get_json", return_value=(503, {})), mock.patch("time.sleep"):
            with self.assertRaises(deploy.DeployError):
                d.canary({"sha": "a" * 40, "version": "x"}, soak_min=1, poll=0)

    def test_a_little_traffic_is_a_health_soak_not_a_verdict(self):
        d = deploy.Deploy(tempfile.mkdtemp(), say=lambda *a: None)
        rates = iter([(0, 0)] + [(5, 2)] * 50)                  # 40% errors, but only 5 requests
        t = [0.0]
        with mock.patch.object(deploy, "error_rate", lambda p: next(rates)), \
                mock.patch.object(deploy, "_get_json", return_value=(200, {})), \
                mock.patch("time.sleep", lambda s: t.__setitem__(0, t[0] + 30)), mock.patch("time.time", lambda: t[0]):
            self.assertEqual(d.canary({"sha": "a" * 40, "version": "x"}, soak_min=1, poll=30), (5, 2))


class History(unittest.TestCase):
    def test_history_is_capped(self):
        root = tempfile.mkdtemp()
        for i in range(40):
            deploy.history(root, {"at": i, "result": "live"})
        h = deploy.history(root)
        self.assertEqual(len(h), 30)
        self.assertEqual(h[-1]["at"], 39)
        self.assertTrue(json.load(open(os.path.join(root, ".studio", "releases.json"))))


if __name__ == "__main__":
    unittest.main()
