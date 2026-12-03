"""Tests for formats, Arabic captions, sound levels, the hook tournament and the drop-folder watcher."""
import os
import plistlib
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import arabic_text as A                                   # noqa: E402
import captions                                           # noqa: E402
from vstudio import arabic, formats, sound, tournament, watch   # noqa: E402
from vstudio.config import ConfigError, load_brand        # noqa: E402


def brand_root(env_text):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "brands"))
    with open(os.path.join(d, "brands", "t.env"), "w") as f:
        f.write(env_text)
    return d


class FormatTests(unittest.TestCase):
    def test_parse_sizes_and_safe_zones(self):
        self.assertEqual(formats.parse("4x5, 16-9"), ["9:16", "4:5", "16:9"])
        self.assertEqual(formats.parse("all"), ["9:16", "4:5", "1:1", "16:9"])
        with self.assertRaises(ValueError):
            formats.parse("21:9")
        for f in formats.SIZES:
            w, h = formats.size(f, draft=True)
            self.assertEqual((w % 2, h % 2), (0, 0), f)          # x264 needs even sizes
        self.assertEqual(formats.tag("4:5"), "-4x5")
        self.assertEqual(formats.tag("9:16"), "")
        # TikTok/Reels UI covers the bottom ~20%: low captions sit above it
        self.assertLessEqual(captions.SAFE["9:16"]["low"], 0.72)
        self.assertEqual(captions.SAFE, formats.SAFE)              # tool and package agree
        self.assertIn("overlay", formats.reframe_filter("16:9", 1920, 1080))
        self.assertIn("crop=1080:1350", formats.reframe_filter("4:5", 1080, 1350))

    def test_bad_formats_setting_fails_fast(self):
        with self.assertRaises(ConfigError):
            load_brand(brand_root('SUBJECT="s"\nFORMATS="9:16,3:2"\n'), "t")

    def test_ctx_clone_does_not_touch_master(self):
        class C:
            draft, W, H, fmt, tag = False, 1080, 1920, "9:16", ""
        c = C()
        f = formats.ctx_for(c, "16:9")
        self.assertEqual((f.W, f.H, f.tag), (1920, 1080, "-16x9"))
        self.assertEqual((c.W, c.H, c.tag), (1080, 1920, ""))


class ArabicTests(unittest.TestCase):
    def test_contextual_forms_and_lam_alef(self):
        self.assertEqual(A.shape("بيت"), "ﺑﻴﺖ")      # initial, medial, final
        self.assertEqual(A.shape("لا"), "ﻻ")                   # lam-alef ligature
        self.assertEqual(A.shape("بلا"), "ﺑﻼ")            # …final form after a joining letter
        self.assertEqual(A.shape("اب"), "ﺍﺏ")             # alef never joins forward
        self.assertEqual(A.shape("بَيت"), A.shape("بيت"))            # harakat dropped

    def test_visual_order_keeps_numbers_and_latin_ltr(self):
        v = A.visual("عسل ١٠٠٪ Acme")
        self.assertIn("١٠٠", v)                                     # digits not reversed
        self.assertTrue(v.startswith("Acme"))                     # last logical word is leftmost
        self.assertEqual(A.visual("(من)")[0], "(")                  # brackets mirrored in RTL

    def test_both_engines_draw_connected_text(self):
        from PIL import Image, ImageDraw
        widths = []
        try:
            for mode in ("", "builtin"):
                os.environ["STUDIO_ARABIC_SHAPER"] = mode
                try:
                    f, raqm = A.load("", 64)
                except RuntimeError:
                    self.skipTest("no Arabic-capable font on this machine")
                T = A.Text(f, raqm)
                im = Image.new("L", (900, 120))
                T.draw(ImageDraw.Draw(im), (10, 10), "عسل البدري", fill=255)
                self.assertIsNotNone(im.getbbox())
                widths.append(T.length("عسل البدري"))
        finally:
            os.environ.pop("STUDIO_ARABIC_SHAPER", None)
        if A.raqm_ok():
            self.assertAlmostEqual(widths[0], widths[1], delta=widths[0] * 0.08)   # same shaping either way

    def test_merge_timeline_and_glossary(self):
        en = [[0.0, 1.0, ["HI"], None, 1.0], [1.0, 2.0, ["THERE"], None, 1.0]]
        out = captions.merge_arabic(en, [(0.5, 2.5, "مرحبا")], 3.0)
        self.assertEqual([(round(r[0], 2), round(r[1], 2), r[-1]) for r in out],
                         [(0.0, 0.5, ""), (0.5, 1.0, "مرحبا"), (1.0, 2.0, "مرحبا"), (2.0, 2.5, "مرحبا")])
        self.assertEqual(out[3][2], [])                              # Arabic stays after the English ends
        b = load_brand(brand_root('SUBJECT="s"\nARABIC_GLOSSARY="Acme=أكمي|bad"\nCAPTION_LANG="en+ar"\n'), "t")
        self.assertEqual(arabic.glossary(b), {"Acme": "أكمي"})
        self.assertFalse(arabic._valid(["a", "b"], ["مرحبا"]))       # wrong count is rejected
        self.assertFalse(arabic._valid(["a"], ["hello"]))            # untranslated is rejected

    def test_hand_edits_win_when_line_count_matches(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "arabic-v1.txt")
        arabic.save_text(p, ["واحد", "اثنان"])
        self.assertEqual(arabic.load_text(p, 2), ["واحد", "اثنان"])
        self.assertIsNone(arabic.load_text(p, 3))                    # script changed: don't misalign


class SoundLevelTests(unittest.TestCase):
    EV = [("boom.wav", 0.0, 0.7), ("shimmer.wav", 0.3, 0.35), ("pour-1.wav", 2.0, 0.6), ("whoosh.wav", 2.5, 0.4),
          ("tick.wav", 4.0, 0.45), ("drip.wav", 6.0, 0.4), ("riser.wav", 8.0, 0.45), ("boom.wav", 9.8, 0.65),
          ("air-seconds12.wav", -1.0, 0.06)]

    def test_levels_thin_cues_but_keep_room_tone(self):
        n = {lvl: len(sound.thin(self.EV, lvl)) for lvl in ("off", "subtle", "balanced", "full")}
        self.assertEqual(n["off"], 0)
        self.assertEqual(n["full"], len(self.EV))
        self.assertLess(n["subtle"], n["balanced"])
        self.assertLess(n["balanced"], n["full"])
        for lvl in ("subtle", "balanced"):
            kept = sound.thin(self.EV, lvl)
            self.assertTrue(any(f.startswith("air") for f, *_ in kept))
            cues = [t for f, t, _ in kept if not f.startswith("air")]
            gap = sound.LEVELS[lvl]["gap"]
            self.assertTrue(all(b - a >= gap - 1e-6 for a, b in zip(cues, cues[1:])), (lvl, cues))
        self.assertIn(("boom.wav", 0.0), [(f, t) for f, t, _ in sound.thin(self.EV, "subtle")])  # big hits win

    def test_bad_level_fails_fast(self):
        with self.assertRaises(ConfigError):
            load_brand(brand_root('SUBJECT="s"\nSFX="loads"\n'), "t")


class TournamentTests(unittest.TestCase):
    def test_penalties(self):
        b = load_brand(brand_root('SUBJECT="s"\nBANNED_WORDS="liquid gold"\n'), "t")
        pens = tournament.penalties("This liquid gold is the best thing you will ever taste in your whole life.\nBuy.", b)
        reasons = " ".join(r for _, r in pens)
        self.assertIn("liquid gold", reasons)
        self.assertIn("first line", reasons)

    def test_distinct_winners_and_never_short(self):
        e = lambda n, sc, op: {"n": n, "score": sc, "opening": op, "script": op}
        winners, ranked = tournament.rank([e(1, 9, "a b"), e(2, 8.9, "a b"), e(3, 7, "c d"), e(4, 6, "e f")], 2)
        self.assertEqual([w["n"] for w in winners], [1, 3])          # a second "a b" loses to a new opening
        self.assertEqual([r["won"] for r in ranked], [True, False, True, False])
        winners, _ = tournament.rank([e(1, 9, "x"), e(2, 8, "x")], 2)
        self.assertEqual(len(winners), 2)


class WatchTests(unittest.TestCase):
    def test_settle_claim_and_crash_recovery(self):
        d = tempfile.mkdtemp()
        ib = watch.Inbox(d, settle=5)
        job = os.path.join(d, "shoot")
        os.makedirs(job)
        old = 1.0
        with open(os.path.join(job, "a.mov"), "wb") as f:
            f.write(b"x" * 10)
        os.utime(os.path.join(job, "a.mov"), (old, old))
        os.makedirs(os.path.join(d, "notes"))
        with open(os.path.join(d, "notes", "x.txt"), "w") as f:
            f.write("no media")                                      # never a job
        self.assertEqual(ib.ready(now=1000), [])                     # first sight
        self.assertEqual(ib.ready(now=1002), [])                     # not settled
        with open(os.path.join(job, "b.mov"), "wb") as f:
            f.write(b"y")                                            # still copying → clock restarts
        os.utime(os.path.join(job, "b.mov"), (old, old))
        self.assertEqual(ib.ready(now=1006), [])
        self.assertEqual(ib.ready(now=1012), ["shoot"])
        self.assertTrue(ib.claim("shoot").endswith(os.path.join(".processing", "shoot")))
        ib.recover()
        self.assertTrue(os.path.isdir(job))                          # retried once…
        ib.claim("shoot"); ib.recover()
        self.assertEqual(len(os.listdir(os.path.join(d, "failed"))), 1)   # …then given up
        lp = ib.lock()
        with open(lp) as f:
            self.assertEqual(f.read(), str(os.getpid()))

    def test_job_args_and_launchd_plist(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "job.txt"), "w") as f:
            f.write("# notes\n-n 2 --formats all\n--brand other-brand\n")
        with open(os.path.join(d, "script.txt"), "w") as f:
            f.write("Line.\n")
        brand, extra = watch.job_args(d)
        self.assertEqual(brand, "other-brand")
        self.assertEqual(extra, ["-n", "2", "--formats", "all", "-t", os.path.join(d, "script.txt")])
        pl = plistlib.loads(plistlib.dumps(watch.plist("/opt/studio", "honey", d, ["--draft"])))
        self.assertEqual(pl["ProgramArguments"], ["/opt/studio/studio", "watch", "honey", d, "--draft"])
        self.assertIn("/opt/homebrew/bin", pl["EnvironmentVariables"]["PATH"])   # ffmpeg/ollama under launchd
        self.assertEqual(pl["KeepAlive"], {"SuccessfulExit": False})


if __name__ == "__main__":
    unittest.main()


class HookTitleTests(unittest.TestCase):
    """The opening title card: personal edits get none; long titles are cut on a word."""
    class LLM:
        def __init__(self, reply):
            self.reply, self.calls = reply, 0

        def up(self):
            return True

        def chat(self, *a, **k):
            self.calls += 1
            return self.reply

    def test_personal_edit_has_no_auto_title(self):
        from vstudio import titles
        b = load_brand(brand_root('SUBJECT="my own footage: a personal edit, not an advert"\nVOICE_STYLE="edit"\n'), "t")
        llm = self.LLM("MY OWN FOOTAGE: A PERSONAL")
        self.assertEqual(titles.hook_title(llm, b, "We walked to the pier.", tempfile.mkdtemp()), "")
        self.assertEqual(llm.calls, 0)

    def test_edit_template_turns_titles_off(self):
        tpl = os.path.join(ROOT, "vstudio", "templates", "edit.env")
        self.assertIn('TITLE_MODE="off"', open(tpl).read())

    def test_long_title_cut_on_a_word(self):
        from vstudio import titles
        b = load_brand(brand_root('SUBJECT="raw honey"\n'), "t")
        t = titles.hook_title(self.LLM("unbelievably extraordinary wildflower honeycomb harvest"), b, "x", tempfile.mkdtemp())
        self.assertLessEqual(len(t), 32)
        self.assertTrue(all(w in "UNBELIEVABLY EXTRAORDINARY WILDFLOWER HONEYCOMB HARVEST".split() for w in t.split()), t)
