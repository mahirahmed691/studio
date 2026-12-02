"""Observability: metric exposition, bounded route labels, request ids, traces, readiness, the watchdog."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import obs                                      # noqa: E402


class Metrics(unittest.TestCase):
    def test_prometheus_text(self):
        r = obs.Registry()
        r.describe("x_total", "things", "counter")
        r.inc("x_total", {"a": "1"}); r.inc("x_total", {"a": "1"}, 2)
        r.set("g", 5)
        r.observe("h_seconds", 0.03); r.observe("h_seconds", 3)
        r.collectors.append(lambda: [("c_live", {"k": 'q"uote'}, 7, "collected")])
        t = r.render()
        self.assertIn('# TYPE x_total counter', t)
        self.assertIn('x_total{a="1"} 3', t)
        self.assertIn('h_seconds_bucket{le="0.05"} 1', t)
        self.assertIn('h_seconds_bucket{le="+Inf"} 2', t)
        self.assertIn('h_seconds_count 2', t)
        self.assertIn('c_live{k="q\\"uote"} 7', t)

    def test_a_broken_collector_never_breaks_a_scrape(self):
        r = obs.Registry(); r.collectors.append(lambda: 1 / 0)
        self.assertIsInstance(r.render(), str)

    def test_route_labels_stay_bounded(self):
        t = obs.route_template
        self.assertEqual(t(["api", "runs", "honey", "20261202-010101"]), "/api/runs/:brand/:id")
        self.assertEqual(t(["api", "jobs", "1deeae71e59a", "trace"]), "/api/jobs/:id/trace")
        self.assertEqual(t(["files", "honey", "x", "y.mp4"]), "/files/…")
        self.assertEqual(t(["healthz"]), "/healthz")
        self.assertEqual(t(["some-random-page"]), "/:page")
        self.assertEqual(t([]), "/")
        self.assertEqual(t(["api", "Weird Thing!", "a", "b", "c", "d"]), "/api/:x/a/b/…")   # capped, never the raw path


class LogsAndIds(unittest.TestCase):
    def test_request_id_reuses_safe_upstream_ids_only(self):
        self.assertEqual(obs.request_id({"CF-Ray": "8e1f2a3b4c5d6e7f-LHR"}), "8e1f2a3b4c5d6e7f-LHR")
        self.assertEqual(len(obs.request_id({"X-Request-Id": "<script>"})), 16)

    def test_json_log_rotates(self):
        d = tempfile.mkdtemp(); lg = obs.JsonLog(d)
        with mock.patch.object(obs.JsonLog, "MAX", 300):
            for i in range(30):
                lg.write("info", "hello", i=i)
        self.assertTrue(os.path.exists(lg.path + ".1"))
        self.assertEqual(lg.tail(1)[0]["i"], 29)
        self.assertTrue(all(json.loads(l) for l in open(lg.path)))


class Traces(unittest.TestCase):
    def test_spans_per_stage_and_video(self):
        job = {"id": "a" * 12, "title": "t", "started": 100.0, "ended": 112.0, "state": "done"}
        ev = [{"stage": "scan", "state": "start", "t": 100.5}, {"stage": "scan", "state": "done", "t": 101.0},
              {"stage": "edit", "state": "start", "t": 102.0, "v": 1}, {"stage": "edit", "state": "done", "t": 106.0, "v": 1},
              {"stage": "edit", "state": "start", "t": 106.0, "v": 2}, {"stage": "x", "state": "frame", "t": 107}]
        tr = obs.trace(job, ev)
        spans = [e for e in tr["traceEvents"] if e["ph"] == "X"]
        self.assertEqual([s["name"] for s in spans], ["t", "scan", "edit"])
        self.assertEqual(spans[2]["dur"], 4_000_000)
        self.assertEqual(spans[2]["tid"], 1)
        self.assertEqual(spans[0]["dur"], 12_000_000)


class Health(unittest.TestCase):
    def test_readiness(self):
        d = tempfile.mkdtemp()
        ok, c = obs.readiness(d, worker_alive=False)
        self.assertFalse(ok)
        self.assertFalse(c["worker"]["ok"])
        self.assertTrue(c["writable"]["ok"])
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1e8)):
            self.assertFalse(obs.readiness(d)[1]["disk"]["ok"])


class WatchdogFlow(unittest.TestCase):
    def test_down_alerts_restarts_once_then_all_clear(self):
        d = tempfile.mkdtemp()
        alerts, restarts = [], []
        wd = obs.Watchdog(d, port=1, notify=lambda t, b: alerts.append(t), restart=lambda: restarts.append(1))
        with mock.patch.object(obs, "_get", return_value=(0, b"refused")):
            wd.check()
            self.assertEqual(alerts, [])                      # one blip isn't an outage
            wd.check(); wd.check()
        self.assertEqual(len(alerts), 1)
        self.assertIn("down", alerts[0])
        self.assertEqual(restarts, [1])                       # restarted once, not on every check
        with mock.patch.object(obs, "_get", return_value=(200, b"ok")):
            wd.check()
        self.assertIn("back", alerts[-1])
        self.assertTrue(json.load(open(os.path.join(d, ".studio", "watchdog.json")))["local"]["up"])


if __name__ == "__main__":
    unittest.main()
