"""Real music: your own track plays from its best section; an original score is composed to length; the choice
reaches the render, and customers' songs come from their Drive."""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vstudio import config, music, server, workspace   # noqa: E402
import test_customers as tc                           # noqa: E402


def song(path, quiet=20, loud=20):
    """quiet pad, then a loud, busy section (the 'drop'), then quiet again."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"sine=f=220:d={quiet}",
                    "-f", "lavfi", "-i", f"anoisesrc=d={loud}:a=0.6,volume='if(lt(mod(t,0.5),0.08),1,0.15)':eval=frame",
                    "-f", "lavfi", "-i", f"sine=f=220:d={quiet}",
                    "-filter_complex", "[0:a]volume=0.05[a];[2:a]volume=0.05[c];[a][1:a][c]concat=n=3:v=0:a=1", path],
                   check=True)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Track(unittest.TestCase):
    def test_best_section_is_the_drop_and_fits_the_video(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "song.mp3")
        song(p)
        t0 = music.best_start(p, 10, d)
        self.assertTrue(17 <= t0 <= 26, t0)                          # where the busy part is, not the intro
        out, start = music.fit(p, 10, d)
        self.assertEqual(start, t0)
        self.assertAlmostEqual(music.duration(out), 10.5, delta=0.4)
        self.assertEqual(music.fit(p, 10, d, start="start")[1], 0.0)
        short = os.path.join(d, "short.mp3")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=12", short], check=True)
        self.assertEqual(music.fit(short, 10, d), (short, 0.0))      # barely longer than the video: from the top


class Score(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        open(os.path.join(self.root, "studio.toml"), "w").write('[gemini]\napi_key = "AIzaX"\nmodel = "gemini-3-flash"\n')
        os.makedirs(os.path.join(self.root, "brands"))
        open(os.path.join(self.root, "brands", "b.env"), "w").write('SUBJECT="raw honey"\nMUSIC_SOURCE="score"\n')
        self.brand = config.load_brand(self.root, "b")

    def test_compose_with_lyria(self):
        fake = json.dumps({"steps": [{"type": "model_output", "content": [{"type": "text", "text": "structure"},
                                                                          {"type": "audio", "data": base64.b64encode(b"ID3fake").decode()}]}]}).encode()
        sent = {}

        def urlopen(req, timeout=0):
            sent["body"] = json.loads(req.data)
            sent["url"] = req.full_url
            return mock.MagicMock(__enter__=lambda s: io.BytesIO(fake), __exit__=lambda *a: False)
        with mock.patch("urllib.request.urlopen", urlopen):
            p = music.compose(self.root, "warm acoustic, 92 BPM. Instrumental only, no vocals.", 20, os.path.join(self.root, "c"))
        self.assertEqual(open(p, "rb").read(), b"ID3fake")
        self.assertTrue(sent["url"].endswith("/interactions"))
        self.assertEqual(sent["body"]["model"], music.LYRIA_CLIP)             # ≤30 s: the clip model
        with mock.patch("urllib.request.urlopen", urlopen):
            music.compose(self.root, "x", 45, os.path.join(self.root, "c"))
        self.assertEqual(sent["body"]["model"], music.LYRIA_SONG)
        self.assertTrue(sent["body"]["input"].startswith("Exactly 45 seconds"))
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("cached")):
            self.assertEqual(music.compose(self.root, "warm acoustic, 92 BPM. Instrumental only, no vocals.", 20,
                                           os.path.join(self.root, "c")), p)

    def test_brief_is_instrumental_under_a_voice(self):
        from vstudio import gemini
        with mock.patch.object(gemini, "ask", return_value="Warm Saharan guitar and soft hand drums, 92 BPM, D major, builds at 12s."):
            p, by = music.brief(self.root, self.brand, ["This is Libyan honey"], "a honey dipper", 20)
        self.assertEqual(by, "gemini")
        self.assertIn("no vocals", p.lower())                                 # never sung over a voiceover
        os.remove(os.path.join(self.root, "studio.toml"))
        p, by = music.brief(self.root, self.brand, ["x"], "", 20)
        self.assertEqual(by, "rules")
        self.assertIn("20-second", p)


class Choice(tc.LanDashboard):
    def setUp(self):
        super().setUp()
        A = server.Handler.auth
        A.add("mahir", tc.PW, admin=True)
        A.add("cara", tc.PW, role="customer", email="cara@example.com")
        open(os.path.join(self.root, "brands", "cara-cakes.env"), "w").write('SUBJECT="x"\n')
        workspace.set_owner(self.root, "cara-cakes", "cara")
        server.Handler.studio.jobs._next = lambda: None
        self.ck = {n: self.login(n, tc.PW) for n in ("mahir", "cara")}
        self.clips = os.path.join(self.root, "clips"); os.makedirs(self.clips)

    def render(self, who, body):
        return self.req("POST", "/api/render", body, cookie=self.ck[who])

    def test_team_track_score_and_none(self):
        lib = music.library(self.root)
        open(os.path.join(lib, "our song.mp3"), "wb").write(b"x")
        c, j, _, _ = self.render("mahir", {"brand": "honey", "clips": self.clips, "music": {"source": "track", "track": "our song.mp3"}})
        self.assertEqual(c, 200, j)
        self.assertIn(f"MUSIC={os.path.join(lib, 'our song.mp3')}", j["argv"])
        self.assertIn("MUSIC_SOURCE=track", j["argv"])
        c, r, _, _ = self.render("mahir", {"brand": "honey", "clips": self.clips, "music": {"source": "track", "track": "../../studio.toml"}})
        self.assertEqual(c, 400)                                               # only files in your library
        c, j, _, _ = self.render("mahir", {"brand": "honey", "clips": self.clips, "music": {"source": "none"}})
        self.assertIn("MUSIC_SOURCE=none", j["argv"])
        self.assertEqual(self.req("PUT", "/api/music/x.mp3", None, cookie=self.ck["cara"])[0], 403)

    def test_customer_song_comes_from_their_drive(self):
        workspace.save_drive_session(self.root, "cara", "abcdefabcdef", [{"id": "vid1abcdefghij", "name": "a.mp4", "size": 1}])
        c, r, _, _ = self.render("cara", {"brand": "cara-cakes", "drive": "abcdefabcdef", "music": {"source": "score"}})
        self.assertEqual(c, 400)                                               # scores: off for customers by default
        c, r, _, _ = self.render("cara", {"brand": "cara-cakes", "drive": "abcdefabcdef", "music": {"source": "track"}})
        self.assertEqual(c, 400)
        workspace.set_drive_music(self.root, "cara", "abcdefabcdef", {"id": "aud1abcdefghij", "name": "our tune.mp3", "size": 9})
        c, j, _, _ = self.render("cara", {"brand": "cara-cakes", "drive": "abcdefabcdef", "music": {"source": "track"}})
        self.assertEqual(c, 200, j)
        full = server.Handler.studio.jobs.get(j["id"])
        m = full["meta"]["drive"]["music"]
        self.assertEqual(m["file"]["id"], "aud1abcdefghij")
        self.assertTrue(any(a.startswith("MUSIC=" + m["dir"]) for a in full["argv"]))
        from vstudio import gdrive
        got = []
        with mock.patch.object(gdrive, "fetch", lambda root, user, files, dest, say=None: got.append((files[0]["id"], dest))):
            server.Handler.studio._job_before(full, lambda m: None)
        self.assertEqual(got[1], ("aud1abcdefghij", m["dir"]))


if __name__ == "__main__":
    unittest.main()
