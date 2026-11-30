"""Beat grid of a music track (numpy only): spectral-flux onsets → tempo by autocorrelation → phase-locked grid.

Good enough to put cuts on the beat for the steady-tempo tracks used under product videos. Cached per file.
"""
import json
import os
import subprocess

import numpy as np

from .util import file_key

SR, N_FFT, HOP = 22050, 1024, 512


def _onset_envelope(path, max_seconds=180):
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-t", str(max_seconds),
                          "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         stdin=subprocess.DEVNULL, capture_output=True).stdout
    y = np.frombuffer(raw, np.float32)
    if len(y) < SR * 4:
        return None
    n = 1 + (len(y) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    frames = y[idx] * np.hanning(N_FFT)[None, :]
    mag = np.log1p(30 * np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(0.0, np.diff(mag, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, mode="same")         # remove slow loudness drift
    flux = np.maximum(flux, 0)
    return flux / (flux.max() or 1.0)


def detect(path, cache_dir):
    os.makedirs(cache_dir, exist_ok=True)
    cp = os.path.join(cache_dir, file_key(path, "beats2") + ".json")
    if os.path.exists(cp):
        return json.load(open(cp))
    env = _onset_envelope(path)
    if env is None:
        return {"tempo": 0, "beats": []}
    fps = SR / HOP
    # tempo: autocorrelation over 70–180 BPM, gently weighted toward ~110 BPM
    ac = np.correlate(env, env, mode="full")[len(env) - 1:]
    lags = np.arange(int(fps * 60 / 180), int(fps * 60 / 70) + 1)
    bpm = 60 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpm / 110) / 0.9) ** 2)
    period = lags[int(np.argmax(ac[lags] * weight))]
    # phase: the offset whose comb collects the most onset energy
    phases = [env[p::period].sum() for p in range(period)]
    phase = int(np.argmax(phases))
    beats, t = [], phase
    win = max(1, period // 10)
    while t < len(env):
        lo, hi = max(0, t - win), min(len(env), t + win + 1)
        beats.append(int(lo + np.argmax(env[lo:hi])))               # snap each beat to its local onset
        t = beats[-1] + period
    centre = N_FFT / 2 / SR                                           # frame index → frame centre time
    out = {"tempo": round(float(60 * fps / period), 1), "beats": [round(b / fps + centre, 3) for b in beats]}
    json.dump(out, open(cp, "w"))
    return out


def snap_cuts(shots, beats, offset, tolerance=0.22, min_shot=0.8):
    """Move internal cuts onto the nearest beat (beats are music time; offset = intro length).
    Returns how many cuts landed on a beat."""
    if not beats or len(shots) < 2:
        return 0
    b = np.array(beats) - offset
    b = b[b > 0]
    snapped = 0
    for i in range(1, len(shots)):
        cut = shots[i].start
        j = int(np.argmin(np.abs(b - cut))) if len(b) else -1
        if j < 0 or abs(b[j] - cut) > tolerance:
            continue
        t = float(b[j])
        if t - shots[i - 1].start < min_shot or shots[i].end - t < min_shot:
            continue
        shots[i - 1].end = shots[i].start = round(t, 3)
        snapped += 1
    return snapped
