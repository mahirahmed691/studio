"""A procedural music bed for when no track is set: warm pad + sub + soft pulse, sized to the video.

Honest about what it is: a tasteful, royalty-free placeholder (think 'ambient product film'), not a
composed track. Because we write it, its beat grid is exact, so cuts land on it perfectly.
Structure: pad only under the intro → pulse joins with the voice → lifts for the last line → swells into
the end card.
"""
import json
import os

import numpy as np

from .sfxkit import SR, _lowpass, _reverb, write

MOODS = {
    #        bpm  root(Hz)  chord degrees (semitones from root) per bar
    "warm":   (92, 146.83, [[0, 4, 7, 11], [9, 12, 16, 19], [5, 9, 12, 16], [7, 11, 14, 17]]),    # Dmaj7 Bm7 Gmaj7 A
    "bright": (100, 164.81, [[0, 4, 7, 14], [7, 11, 14, 19], [9, 12, 16, 21], [5, 9, 12, 17]]),   # E add9 B C#m A
    "dark":   (84, 130.81, [[0, 3, 7, 10], [8, 12, 15, 19], [3, 7, 10, 14], [10, 14, 17, 21]]),   # Cm7 Abmaj7 Eb Bb
}


def _saw(freq, n, harmonics=7):
    t = np.arange(n) / SR
    return sum(np.sin(2 * np.pi * freq * h * t) / h for h in range(1, harmonics + 1))


def make(seconds, cache_dir, mood="warm", seed=0, intro=0.0, lift_at=None):
    bpm, root, prog = MOODS.get(mood, MOODS["warm"])
    key = f"{mood}-{seconds:.2f}-{seed}-{intro:.2f}-{lift_at or 0:.2f}-v2"
    path = os.path.join(cache_dir, "musicbed", key + ".wav")
    meta = path.replace(".wav", ".json")
    if os.path.exists(path) and os.path.exists(meta):
        return path, json.load(open(meta))["beats"]
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    bar = 4 * beat
    n = int(SR * (seconds + 1.0))
    t = np.arange(n) / SR
    L, Rch = np.zeros(n), np.zeros(n)

    # pad: detuned saws per chord, crossfaded bar to bar, low-passed and slow-swelled
    pad = np.zeros(n)
    nbars = int(np.ceil(n / (SR * bar)))
    xf = int(SR * 0.35)
    for b in range(nbars):
        chord = prog[b % len(prog)]
        s0 = int(b * bar * SR); s1 = min(n, int((b + 1) * bar * SR) + xf)
        m = s1 - s0
        seg = sum(_saw(root * 2 ** (d / 12) * (1 + rng.normal(0, 0.0015)), m, 6) +
                  _saw(root * 2 ** (d / 12) * (1 + 0.004), m, 6) for d in chord) / (2 * len(chord))
        env = np.minimum(1, np.minimum(np.arange(m) / xf, (m - np.arange(m)) / xf))
        pad[s0:s1] += seg * env
    pad = _lowpass(pad, 900 + 500 * np.sin(2 * np.pi * t / (bar * 4)) ** 2)   # slow filter breathing
    # sub: chord root an octave down, sustained per bar
    sub = np.zeros(n)
    for b in range(nbars):
        f = root / 2 * 2 ** (prog[b % len(prog)][0] / 12)
        s0 = int(b * bar * SR); s1 = min(n, int((b + 1) * bar * SR))
        tt = np.arange(s1 - s0) / SR
        sub[s0:s1] = np.sin(2 * np.pi * f * tt) * np.minimum(1, tt / 0.08) * np.exp(-tt / (bar * 0.9))
    # pulse: soft kick on 1 & 3, shaker on 8ths, starting once the voice comes in
    pulse_from = intro + 0.2
    kick, shaker = np.zeros(n), np.zeros(n)
    beats = []
    k = 0
    while k * beat < seconds + 1.0:
        tb = k * beat
        beats.append(round(tb, 4))
        if tb >= pulse_from:
            s0 = int(tb * SR)
            if k % 2 == 0:
                m = min(n - s0, int(SR * 0.4)); tt = np.arange(m) / SR
                kick[s0:s0 + m] += np.sin(2 * np.pi * np.cumsum(48 + 70 * np.exp(-tt * 30)) / SR) * np.exp(-tt * 9)
            for half in (0, 0.5):
                s = int((tb + half * beat) * SR)
                m = min(n - s, int(SR * 0.06))
                if m > 0:
                    sh = rng.standard_normal(m) * np.exp(-np.arange(m) / (SR * 0.012))
                    shaker[s:s + m] += (sh - _lowpass(sh, 5000)) * (0.6 if half else 0.35)
        k += 1
    # arrangement: pad alone under the intro, pulse in with the voice, lift for the last line, swell at the end
    arr = np.ones(n)
    if lift_at:
        arr += 0.25 * np.clip((t - lift_at) / 1.0, 0, 1)
    swell = np.clip((t - (seconds - 2.5)) / 2.5, 0, 1)
    mix = 0.55 * pad * (1 + 0.6 * swell) + 0.5 * sub + 0.32 * kick * arr + 0.10 * shaker * arr
    mix *= np.minimum(1, t / 1.2)                                         # fade in
    mix *= np.clip((seconds + 0.6 - t) / 0.6, 0, 1)                       # tail out
    wet = _reverb(mix, mix=0.22, decay=0.5)[:n]
    L = wet + 0.004 * np.roll(wet, 37); Rch = np.roll(wet, int(SR * 0.011))  # gentle width
    out = np.stack([L, Rch], 1)
    out = out / (np.abs(out).max() or 1) * 0.85
    write(path, out[: int(SR * seconds)])
    json.dump({"bpm": bpm, "beats": [b for b in beats if b < seconds]}, open(meta, "w"))
    return path, [b for b in beats if b < seconds]
