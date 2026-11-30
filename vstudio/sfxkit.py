"""A small sound-design kit synthesised with numpy: no downloads, no licences, cached as 48 kHz stereo WAVs.

boom     sub impact for title/end-card landings      riser   tension build into the end card
shimmer  airy sparkle for the gold word               tick    crisp UI tick for label pops
drip     a glossy 'plip' for the peak of a ramp       whoosh  stereo air movement into a ramp
air      quiet room tone under the whole video
"""
import os
import wave

import numpy as np

SR = 48000
VERSION = 3


def _env(n, attack, release, sustain=0.0):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    r = np.exp(-np.maximum(t - attack - sustain, 0) / max(release, 1e-4))
    return a * r


def _lowpass(x, cutoff):
    """One-pole low-pass; cutoff may be a per-sample array."""
    cutoff = np.broadcast_to(np.asarray(cutoff, float), x.shape)
    alpha = 1 - np.exp(-2 * np.pi * cutoff / SR)
    y, s = np.empty_like(x), 0.0
    for i in range(len(x)):
        s += alpha[i] * (x[i] - s)
        y[i] = s
    return y


def _highpass(x, cutoff):
    return x - _lowpass(x, cutoff)


def _reverb(x, mix=0.25, decay=0.45):
    """Tiny Schroeder-style tail: four combs in parallel, enough for 'room' on synth hits."""
    out = np.zeros(len(x) + int(SR * 1.2))
    out[:len(x)] += x
    wet = np.zeros_like(out)
    for d_ms, g in ((29.7, decay), (37.1, decay * 0.95), (41.1, decay * 0.9), (43.7, decay * 0.85)):
        d = int(SR * d_ms / 1000)
        buf = np.zeros_like(out)
        buf[:len(x)] = x
        for i in range(d, len(buf)):
            buf[i] += g * buf[i - d]
        wet += buf
    return out * (1 - mix) + _lowpass(wet / 4, 6000) * mix


def _stereo(left, right=None, width=0.0):
    right = left if right is None else right
    if width:
        d = int(SR * 0.012 * width)                         # Haas widening
        right = np.concatenate([np.zeros(d), right])[:len(left)]
    return np.stack([left, right], axis=1)


def _norm(x, peak=0.89):
    m = np.abs(x).max() or 1.0
    return x / m * peak


def boom(seed=1):
    n = int(SR * 1.6)
    t = np.arange(n) / SR
    f = 38 + 62 * np.exp(-t * 7)                            # 100 Hz → 38 Hz drop
    sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.004, 0.55)
    rng = np.random.default_rng(seed)
    click = _lowpass(rng.standard_normal(n), 1800) * _env(n, 0.001, 0.012)
    body = _lowpass(rng.standard_normal(n), 220) * _env(n, 0.002, 0.16) * 0.7
    x = np.tanh(1.3 * (sub + body)) + 0.18 * click          # saturate the low end only; keep the click small
    x = _lowpass(_reverb(x, mix=0.12), 900)
    return _stereo(_norm(x))


def riser(seconds=1.8, seed=2):
    n = int(SR * seconds)
    t = np.linspace(0, 1, n)
    rng = np.random.default_rng(seed)
    noise = _lowpass(_lowpass(rng.standard_normal(n), 200 + 3200 * t ** 2), 4500) * 0.6
    tone = np.sin(2 * np.pi * np.cumsum(140 + 520 * t ** 1.5) / SR) * 0.5
    tone2 = np.sin(2 * np.pi * np.cumsum((140 + 520 * t ** 1.5) * 1.5) / SR) * 0.2
    env = t ** 2.2
    x = (_highpass(noise, 150) + tone + tone2) * env
    l, r = x, np.roll(x, int(SR * 0.008))
    pan = np.sin(np.pi * t * 3) * 0.3                       # gentle movement
    return _norm(_stereo(l * (1 - pan), r * (1 + pan)))


def shimmer(seed=3):
    n = int(SR * 1.6)
    rng = np.random.default_rng(seed)
    notes = [2093.0, 2349.3, 2637.0, 3136.0, 3520.0, 4186.0]   # C7 major pentatonic-ish sparkle
    l, r = np.zeros(n), np.zeros(n)
    for k in range(14):
        f = rng.choice(notes) * (1 + rng.normal(0, 0.003))
        start = int(rng.uniform(0, 0.55) * SR)
        m = n - start
        partial = np.sin(2 * np.pi * f * np.arange(m) / SR) * _env(m, 0.003, rng.uniform(0.15, 0.45))
        p = rng.uniform(0.15, 0.85)
        l[start:] += partial * (1 - p); r[start:] += partial * p
    x = np.stack([l, r], 1)
    x = np.stack([_reverb(x[:, 0], 0.4)[:n], _reverb(x[:, 1], 0.4)[:n]], 1)
    return _norm(x, 0.8)


def tick(seed=4):
    n = int(SR * 0.25)
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    click = _lowpass(_highpass(rng.standard_normal(n), 1500), 7000) * _env(n, 0.0005, 0.004)
    tone = np.sin(2 * np.pi * 1800 * t) * _env(n, 0.001, 0.04) * 0.6
    return _stereo(_norm(click + tone, 0.8), width=0.3)


def drip(seed=5):
    n = int(SR * 0.9)
    t = np.arange(n) / SR
    f = 380 + 1100 * np.exp(-t * 45)                        # quick downward glide = 'plip'
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.002, 0.09)
    f2 = 520 + 700 * np.exp(-(t - 0.11).clip(0) * 60)
    x2 = np.sin(2 * np.pi * np.cumsum(f2) / SR) * _env(n, 0.002, 0.06) * (t > 0.11) * 0.45
    return _stereo(_norm(_reverb(x + x2, 0.3)[:n], 0.8), width=0.4)


def whoosh(seed=6):
    n = int(SR * 0.8)
    t = np.linspace(0, 1, n)
    rng = np.random.default_rng(seed)
    x = _lowpass(_lowpass(rng.standard_normal(n), 180 + 2200 * np.sin(np.pi * t) ** 2), 3500)
    env = np.sin(np.pi * np.clip(t * 1.1, 0, 1)) ** 2
    x = _highpass(x, 100) * env
    pan = t                                                  # sweeps left → right
    return _norm(np.stack([x * (1 - pan * 0.8), x * (0.2 + pan * 0.8)], 1), 0.8)


def air(seconds, seed=7):
    n = int(SR * max(1.0, seconds))
    rng = np.random.default_rng(seed)
    w = rng.standard_normal((n, 2))
    b = np.cumsum(w, axis=0)                                 # brown-ish, then tame lows and highs
    b -= np.convolve(b[:, 0], np.ones(4800) / 4800, mode="same")[:, None]
    x = np.stack([_lowpass(_highpass(b[:, c], 80), 2500) for c in (0, 1)], 1)
    return _norm(x, 0.5)


KIT = {"boom": boom, "riser": riser, "shimmer": shimmer, "tick": tick, "drip": drip, "whoosh": whoosh}


def write(path, x):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    x = np.clip(x, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(x.shape[1] if x.ndim == 2 else 1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return path


def get(name, cache_dir, **kw):
    suffix = "-".join(f"{k}{v}" for k, v in sorted(kw.items()))
    path = os.path.join(cache_dir, "sfxkit", f"v{VERSION}", f"{name}{('-' + suffix) if suffix else ''}.wav")
    if not os.path.exists(path):
        fn = air if name == "air" else KIT[name]
        write(path, fn(**kw))
    return path
