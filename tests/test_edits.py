"""Just an edit: no brand needed, each account gets its own edits space, vibes set the look, captions aren't ads."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from vstudio import config, scripts, server, workspace   # noqa: E402
import test_customers as tc                               # noqa: E402


class Edits(tc.LanDashboard):
    def setUp(self):
        super().setUp()
        A = server.Handler.auth
        A.add("mahir", tc.PW, admin=True)
        A.add("cara", tc.PW, role="customer", email="cara@example.com")
        A.add("dev", tc.PW, role="customer", email="dev@example.com")
        server.Handler.studio.jobs._next = lambda: None
        self.ck = {n: self.login(n, tc.PW) for n in ("mahir", "cara", "dev")}

    def render(self, who, body):
        return self.req("POST", "/api/render", body, cookie=self.ck[who])

    def test_team_edit_needs_no_brand(self):
        clips = os.path.join(self.root, "clips"); os.makedirs(clips)
        c, j, _, _ = self.render("mahir", {"mode": "edit", "vibe": "hype", "length": 30, "clips": clips})
        self.assertEqual(c, 200, j)
        self.assertEqual(j["brand"], "my-edits")
        a = j["argv"]
        for want in ("GRADE=punch", "MUSIC_MOOD=bright", "TARGET_SECONDS=30"):
            self.assertIn(want, a)
        self.assertEqual(a[a.index("--voice-engine") + 1], "none")            # captions + music, no voice by default
        self.assertEqual(a[a.index("-c") + 1], "bold")                       # the vibe's caption style
        self.assertIn("--no-outro", a)
        self.assertEqual(j["title"], "Hype edit · 3 videos")
        b = config.load_brand(self.root, "my-edits")
        self.assertEqual((b.VOICE_STYLE, b.CTA_TEXT, b.INTRO, b.OUTRO, b.LOGO), ("edit", "", "off", "off", ""))
        c, j, _, _ = self.render("mahir", {"mode": "edit", "voiceover": True, "clips": clips})
        self.assertEqual(j["argv"][j["argv"].index("--voice-engine") + 1], "kokoro")

    def test_customers_each_get_their_own_edits(self):
        workspace.save_drive_session(self.root, "cara", "abcdefabcdef", [{"id": "vid1abcdefghij", "name": "a.mp4", "size": 1}])
        c, j, _, _ = self.render("cara", {"mode": "edit", "drive": "abcdefabcdef"})
        self.assertEqual((c, j["brand"]), (200, "edits-cara"))
        self.assertNotIn("argv", j)
        self.assertEqual(workspace.owners(self.root)["edits-cara"], "cara")
        _, st, _, _ = self.req("GET", "/api/state", cookie=self.ck["dev"])
        self.assertNotIn("edits-cara", st["brands"])                         # nobody else sees it
        self.assertEqual(self.req("GET", "/api/brands/edits-cara", cookie=self.ck["dev"])[0], 404)
        c, r, _, _ = self.req("POST", "/api/brands/new", {"name": "edits-dev"}, cookie=self.ck["dev"])
        self.assertEqual(c, 400)                                             # can't squat someone's edits space

    def test_set_overrides_one_render(self):
        clips = os.path.join(self.root, "clips"); os.makedirs(clips)
        self.render("mahir", {"mode": "edit", "clips": clips})
        from vstudio import cli
        args = mock.Mock(captions=None, no_intro=False, no_outro=False, voice_engine=None, packs=None, post_dir=None, look=None,
                         vfx=None, lang=None, sfx=None, formats=None, set=["music_mood=dark", "TARGET_SECONDS=15"])
        with mock.patch.object(cli, "ROOT", self.root):
            b = cli._brand("my-edits", args)
        self.assertEqual((b.MUSIC_MOOD, b.TARGET_SECONDS), ("dark", 15.0))
        args.set = ["POST_DIR=/tmp"]
        with mock.patch.object(cli, "ROOT", self.root), self.assertRaises(SystemExit):
            cli._brand("my-edits", args)


class EditCaptions(unittest.TestCase):
    def test_edit_style_writes_captions_not_ads(self):
        llm = mock.Mock(up=lambda: True)
        llm.chat.return_value = "golden hour on the roof\nwe stayed out way too late\nbest night of the summer"
        brand = mock.Mock(ANGLES="the moment", TARGET_SECONDS=15, INTRO="off", OUTRO="off", INTRO_SECONDS=0, OUTRO_SECONDS=0,
                          VOICE_SPEED=0.92, LINE_PAUSE=0.45, LABELS=0, VOICE_STYLE="edit", SCRIPT_PROMPT="", SPELLING="British",
                          root="/nonexistent", name="my-edits")
        out = scripts.write_scripts(llm, brand, "my own footage", 1, quiet=True)
        system = llm.chat.call_args[0][0]
        self.assertIn("captions for people's own short videos", system)
        self.assertIn("not an advert", system)
        self.assertNotIn("call to action", system.replace("no calls to action", ""))
        self.assertEqual(out[0].splitlines()[0], "golden hour on the roof")


if __name__ == "__main__":
    unittest.main()
