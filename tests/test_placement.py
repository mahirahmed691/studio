"""Captions and the call-to-action placed off the product: the coverage map, the band chooser, CTA spots, and the
rules for when a position may move."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import caplooks, finish, subject                # noqa: E402
from vstudio.cli import Ctx                                  # noqa: E402
from vstudio.config import load_brand                        # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None
TABLE = {"low": 0.70, "midlow": 0.62, "mid": 0.50, "high": 0.24}


def rows_with_product(top, bot, frames=4, n=64, cover=0.6):
    """Per-row coverage: the product fills [top, bot) of the height."""
    r = [cover if top <= i / n < bot else 0.0 for i in range(n)]
    return [list(r) for _ in range(frames)]


def brand(extra=""):
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "brands"))
    open(os.path.join(d, "brands", "t.env"), "w").write('SUBJECT="x"\n' + extra)
    return load_brand(d, "t"), Ctx(ROOT, os.path.join(d, "out"), draft=False)


class Chooser(unittest.TestCase):
    def test_moves_off_a_product_in_the_lower_middle(self):
        rows = rows_with_product(0.40, 0.80)
        pos, cover = subject.clear_position(rows, TABLE, 1.0, "low")
        self.assertEqual(pos, "high")
        self.assertGreater(cover["low"], 0.3)
        self.assertEqual(cover["high"], 0.0)

    def test_keeps_the_looks_position_when_it_is_clear(self):
        rows = rows_with_product(0.30, 0.55)
        self.assertEqual(subject.clear_position(rows, TABLE, 1.0, "low")[0], "low")

    def test_keeps_it_when_nearly_as_clear_as_the_best(self):
        rows = [[0.12] * 64 for _ in range(3)]               # busy everywhere: moving gains nothing
        self.assertEqual(subject.clear_position(rows, TABLE, 1.0, "mid")[0], "mid")

    def test_no_map_no_change(self):
        self.assertEqual(subject.clear_position([], TABLE, 1.0, "midlow"), ("midlow", {}))

    def test_band_cover_is_an_average_over_frames(self):
        rows = [[1.0] * 10, [0.0] * 10]
        self.assertAlmostEqual(subject.band_cover(rows, (0.2, 0.6)), 0.5)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class PictureMap(unittest.TestCase):
    def test_finds_a_bright_product_on_a_dark_backdrop(self):
        d = tempfile.mkdtemp(); v = os.path.join(d, "p.mp4")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x141418:s=360x640:d=1:r=12",
                        "-vf", "drawbox=x=110:y=300:w=140:h=220:color=0xd08a2a:t=fill", "-pix_fmt", "yuv420p", v], check=True)
        rows = subject.busy_rows(v, n=4)
        self.assertTrue(rows)
        self.assertEqual(subject.clear_position(rows, TABLE, 1.0, "low")[0], "high")


class Rules(unittest.TestCase):
    def test_a_looks_position_may_move_a_chosen_one_may_not(self):
        b, _ = brand()
        caplooks.apply(b, "editorial")
        self.assertTrue(b.caption_pos_auto)
        caplooks.apply(b, "editorial", position="low")
        self.assertFalse(b.caption_pos_auto)

    def test_pinned_and_switched_off_are_left_alone(self):
        b, ctx = brand('CAPTION_POSITION="low"\n')
        self.assertIsNone(finish.place_captions("/nonexistent.mp4", b, ctx))
        b2, ctx2 = brand("CAPTION_AUTOPLACE=0\n")
        self.assertIsNone(finish.place_captions("/nonexistent.mp4", b2, ctx2))

    def test_cta_takes_the_clearest_spot_away_from_the_captions(self):
        b, ctx = brand()
        caplooks.apply(b, "editorial"); b.values["CAPTION_POSITION"] = "high"
        ctx.cover_rows = rows_with_product(0.45, 0.74)
        top = finish.cta_y(b, ctx, 0.05)
        self.assertTrue(top + 0.05 <= 0.45 or top >= 0.74, top)   # beside the product, never on its label
        cy = finish._caption_y(b, ctx)
        self.assertTrue(top > cy + 0.1)


if __name__ == "__main__":
    unittest.main()
