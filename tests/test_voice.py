"""Voiceover: cached reads (no second Kokoro run for the same words) and dead-air tightening."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vstudio import voice                    # noqa: E402
from vstudio.config import load_brand        # noqa: E402
from vstudio.util import Log, probe          # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None

FAKE_TTS = r'''#!/bin/sh
# stand-in for Kokoro: counts calls, writes a 1 s wav + timings
echo x >> "$(dirname "$0")/calls"
while [ $# -gt 0 ]; do case "$1" in --out) out="$2";; --timings-out) wj="$2";; --lines-out) lj="$2";; esac; shift; done
mkdir -p "$(dirname "$out")"
ffmpeg -nostdin -loglevel error -y -f lavfi -i "sine=f=220:d=1" "$out"
echo '[{"text":"Hello","start":0.0,"end":0.4},{"text":"there.","start":0.45,"end":0.9}]' > "$wj"
echo '[{"text":"Hello there.","start":0.0,"end":0.9}]' > "$lj"
'''


def root_with_fake_kokoro():
    r = tempfile.mkdtemp()
    os.makedirs(os.path.join(r, "brands"))
    open(os.path.join(r, "brands", "t.env"), "w").write('SUBJECT="s"\n')
    os.makedirs(os.path.join(r, ".venv-tts", "bin"))
    py = os.path.join(r, ".venv-tts", "bin", "python")
    open(py, "w").write(FAKE_TTS)
    os.chmod(py, os.stat(py).st_mode | stat.S_IEXEC)
    os.makedirs(os.path.join(r, "tools"))
    open(os.path.join(r, "tools", "tts.py"), "w").write("# tts\n")
    stage = os.path.join(r, "stage")
    os.makedirs(stage)
    ctx = types.SimpleNamespace(root=r, stage=stage, log=Log(os.path.join(r, "log")))
    return r, ctx


@unittest.skipUnless(FFMPEG, "ffmpeg missing")
class KokoroCache(unittest.TestCase):
    def test_same_words_same_voice_is_read_once(self):
        r, ctx = root_with_fake_kokoro()
        b = load_brand(r, "t")
        calls = lambda: len(open(os.path.join(r, ".venv-tts", "bin", "calls")).read().split())   # noqa: E731
        out1, out2 = os.path.join(r, "run1", "voice"), os.path.join(r, "run2", "voice")
        wav, words, lines, total = voice.kokoro("Hello there.", out1, 1, b, ctx)
        self.assertEqual(calls(), 1)
        wav2, words2, _, total2 = voice.kokoro("Hello there.", out2, 1, b, ctx)        # draft → final
        self.assertEqual(calls(), 1)                                                    # not synthesised again
        self.assertTrue(os.path.exists(wav2))
        self.assertEqual(words2, words)
        self.assertAlmostEqual(total2, total, places=2)
        voice.kokoro("Hello there.", out2, 1, b, ctx)                                   # re-render into the same run
        self.assertEqual(calls(), 1)
        voice.kokoro("Something else.", out2, 1, b, ctx)                                # new words: a new read
        self.assertEqual(calls(), 2)
        b.values["VOICE_SPEED"] = 1.05                                                  # new pace: a new read
        voice.kokoro("Hello there.", out2, 1, b, ctx)
        self.assertEqual(calls(), 3)


class DeadAir(unittest.TestCase):
    def test_cut_plan(self):
        total = 10.0
        gaps = [(0.0, 1.2), (3.0, 3.4), (5.0, 6.5), (9.2, 10.0)]
        cuts = voice.dead_air(gaps, total, max_pause=0.6)
        self.assertEqual(cuts[0], (0.0, 1.05))                     # leading silence down to 0.15 s
        self.assertNotIn((3.15, 3.25), cuts)                      # a short, natural pause is left alone
        self.assertIn((5.15, 6.35), cuts)                         # 1.5 s pause → 0.3 s
        self.assertEqual(cuts[-1], (9.35, 10.0))                  # trailing silence down to 0.15 s
        self.assertEqual(voice.dead_air([(2.0, 2.5)], 5.0, 0.6), [])

    @unittest.skipUnless(FFMPEG, "ffmpeg missing")
    def test_tighten_shortens_a_recording_and_leaves_tight_ones(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "vo.wav")
        # speech-like tone, 2 s silence, tone, 0.3 s silence, tone
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "sine=f=300:d=1.5[a];anullsrc=r=48000:cl=mono:d=2[s];sine=f=300:d=1.5[b];"
                        "anullsrc=r=48000:cl=mono:d=0.3[t];sine=f=300:d=1[c];[a][s][b][t][c]concat=n=5:v=0:a=1",
                        "-ar", "48000", "-ac", "1", src], check=True)
        before = probe(src)["duration"]
        b = types.SimpleNamespace(DEAD_AIR=0.6)
        out = os.path.join(d, "tight.wav")
        cut = voice.tighten(src, out, b, Log(os.path.join(d, "log")))
        after = probe(out)["duration"]
        self.assertGreater(cut, 1.4)                               # the 2 s pause lost ~1.7 s
        self.assertAlmostEqual(before - after, cut, delta=0.12)
        self.assertGreater(after, 4.4)                             # all the speech is still there
        b.DEAD_AIR = 0                                             # off: untouched
        self.assertEqual(voice.tighten(src, os.path.join(d, "same.wav"), b, Log(os.path.join(d, "log"))), 0.0)


@unittest.skipUnless(FFMPEG, "ffmpeg missing")
class Mastering(unittest.TestCase):
    def test_quiet_and_loud_files_both_land_on_target_and_video_is_untouched(self):
        from vstudio import sound
        d = tempfile.mkdtemp()
        log = Log(os.path.join(d, "log"))
        for vol, name in (("-30dB", "quiet"), ("0dB", "loud")):
            p = os.path.join(d, f"{name}.mp4")
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x284:r=24:d=4",
                            "-f", "lavfi", "-i", "anoisesrc=d=4:c=pink:a=0.5:seed=7", "-af", f"volume={vol}", "-c:v", "libx264",
                            "-c:a", "aac", "-shortest", p], check=True)
            vbefore = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_name,nb_frames",
                                      "-of", "csv=p=0", p], capture_output=True, text=True).stdout
            r = sound.master(p, -14.0, log)
            self.assertTrue(r["corrected"], name)
            self.assertAlmostEqual(r["lufs"], -14.0, delta=1.5)
            self.assertLessEqual(r["tp"], -1.0)
            vafter = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_name,nb_frames",
                                     "-of", "csv=p=0", p], capture_output=True, text=True).stdout
            self.assertEqual(vbefore, vafter)                                   # picture copied, not re-encoded
            if abs(r["lufs"] + 14) <= 0.5:
                self.assertFalse(sound.master(p, -14.0, log)["corrected"])     # in spec: left alone
        silent = os.path.join(d, "silent.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x284:r=24:d=2",
                        "-f", "lavfi", "-i", "anullsrc=d=2", "-c:v", "libx264", "-c:a", "aac", "-shortest", silent], check=True)
        self.assertIsNone(sound.master(silent, -14.0, log))


class Encoder(unittest.TestCase):
    def test_modes(self):
        from vstudio import util
        old = os.environ.get("STUDIO_ENCODER"), util._HW
        try:
            util._HW = True                                                    # pretend: an M1
            os.environ["STUDIO_ENCODER"] = "auto"
            self.assertEqual(util.venc("inter")[1], "h264_videotoolbox")
            self.assertEqual(util.venc("final")[1], "libx264")                  # finals stay x264 in auto
            self.assertEqual(util.venc("final", draft=True)[1], "h264_videotoolbox")
            os.environ["STUDIO_ENCODER"] = "hardware"
            self.assertEqual(util.venc("final")[1], "h264_videotoolbox")
            os.environ["STUDIO_ENCODER"] = "software"
            self.assertEqual(util.venc("inter")[1], "libx264")
            util._HW = False                                                   # no VideoToolbox: always x264
            os.environ["STUDIO_ENCODER"] = "hardware"
            self.assertEqual(util.venc("inter")[1], "libx264")
            util._HW = True
            os.environ["STUDIO_ENCODER"] = "auto"
            hi, lo = util.venc("inter"), util.venc("inter", W=540, H=960, draft=True)
            self.assertGreater(int(hi[3][:-1]), int(lo[3][:-1]))               # bitrate scales with size and quality
        finally:
            if old[0] is None:
                os.environ.pop("STUDIO_ENCODER", None)
            else:
                os.environ["STUDIO_ENCODER"] = old[0]
            util._HW = old[1]


class Estimate(unittest.TestCase):
    def test_median_per_video_from_history(self):
        import json
        from vstudio import estimate
        out = tempfile.mkdtemp()
        def run(brand, name, elapsed, n, draft):
            d = os.path.join(out, brand, name); os.makedirs(d)
            json.dump({"draft": draft, "elapsed_seconds": elapsed,
                       "variations": [{"variation": f"v{i}", "file": "x.mp4"} for i in range(n)]}, open(os.path.join(d, "manifest.json"), "w"))
        run("honey", "a-draft", 60, 2, True); run("honey", "b-draft", 90, 3, True); run("honey", "c-draft", 300, 1, True)
        run("honey", "d", 600, 2, False)
        per, n, same = estimate.per_video(out, "honey", True)
        self.assertEqual((per, n, same), (30.0, 3, True))             # 30, 30, 300 s/video → median 30
        per, n, same = estimate.per_video(out, "other-brand", True)    # no history for it: any brand
        self.assertEqual((per, same), (30.0, False))
        self.assertEqual(estimate.per_video(out, "honey", False)[0], 300.0)
        self.assertEqual(estimate.per_video(os.path.join(out, "nope"), "honey", True)[0], None)
        self.assertEqual(estimate.say(30 * 3), "about 2 min")
        self.assertEqual(estimate.say(42), "about 40 s")


if __name__ == "__main__":
    unittest.main()
