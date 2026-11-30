"""Build a paid extras pack from its source folder: `make packs` (or python3 packs/build.py food-drink).

Private: packs/ is in .publicignore, so pack sources never reach the public repo. Output: dist/<pack>-<version>.zip

A pack source folder has pack.json, looks/*.json, kits.json (brand kits as overrides of brands/example.env), sfx.json
(the sounds it ships, by tag),
and optional LICENSE.txt / README.txt. Sound effects are synthesised here (numpy), so they're 100% owned and
re-sellable, and every build is reproducible (fixed seeds).
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import extras                                                    # noqa: E402
from vstudio.config import write_values                                       # noqa: E402
from vstudio.sfxkit import SR, _env, _highpass, _lowpass, _norm, _reverb, _stereo, whoosh, write   # noqa: E402


# ── food & drink foley, synthesised ────────────────────────────────────────────────────────────────────────
def _lp(x, cutoff, poles=3):
    """Steeper low-pass: the one-pole filter, several times (≈6 dB/octave per pole)."""
    for _ in range(poles):
        x = _lowpass(x, cutoff)
    return x


def _bubbles(n, rng, count, f_lo, f_hi, decay_lo=0.015, decay_hi=0.05, shape=None):
    """Minnaert bubbles: each a sine that rises in pitch as it dies away, which is what liquid sounds like."""
    x = np.zeros(n)
    times = rng.random(count) if shape is None else shape(rng, count)
    for at in times:
        f0 = f_lo * (f_hi / f_lo) ** rng.random()
        d = decay_lo + (decay_hi - decay_lo) * rng.random()
        ln = int(SR * d * 5)
        i = int(at * (n - ln))
        tt = np.arange(ln) / SR
        x[i:i + ln] += np.sin(2 * np.pi * f0 * (tt + 0.06 * tt * tt / d)) * np.exp(-tt / d)   # ~12% rise while it rings * (0.3 + rng.random())
    return x


def pour(seed):
    """A thick pour: a soft low stream carrying lots of low, glossy bubbles that thin out as it settles."""
    rng = np.random.default_rng(seed)
    n = int(SR * (1.4 + 0.3 * rng.random()))
    stream = _lp(_highpass(rng.standard_normal(n), 120), 900) * 0.6
    dense = lambda r, c: np.sort(r.beta(1.2, 2.2, c))                       # noqa: E731 (busier at the start)
    bub = _bubbles(n, rng, int(140 + 60 * rng.random()), 180, 900, 0.012, 0.04, dense)
    x = (stream + bub) * _env(n, 0.06, 0.4, 1.0)
    return _stereo(_norm(_reverb(x, 0.15)[:n], 0.7), width=0.35)


def pop(seed):
    """A lid or cork pop: a low thump with a bright click on top."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.45)
    t = np.arange(n) / SR
    f = 140 + 260 * np.exp(-t * 60) * (0.8 + 0.4 * rng.random())
    thump = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.001, 0.08)
    click = _highpass(rng.standard_normal(n), 2500) * _env(n, 0.0005, 0.012) * 0.6
    return _stereo(_norm(_reverb(thump + click, 0.2)[:n], 0.85), width=0.2)


def clink(seed):
    """Glass or a spoon on a cup: a few inharmonic partials ringing out."""
    rng = np.random.default_rng(seed)
    n = int(SR * 1.1)
    t = np.arange(n) / SR
    base = 1900 + 900 * rng.random()
    x = np.zeros(n)
    for ratio, amp, decay in ((1.0, 1.0, 6), (2.32, 0.5, 9), (4.25, 0.3, 14), (6.1, 0.18, 20)):
        x += amp * np.sin(2 * np.pi * base * ratio * (1 + 0.002 * rng.standard_normal()) * t) * np.exp(-t * decay)
    x += _highpass(rng.standard_normal(n), 4000) * _env(n, 0.0003, 0.004) * 0.4
    return _stereo(_norm(_reverb(x, 0.25)[:n], 0.7), width=0.3)


def crunch(seed):
    """A bite or a knife through a crust: a burst of short, dry crackles."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.7)
    x = np.zeros(n)
    for _ in range(int(25 + 20 * rng.random())):
        at = int(rng.beta(1.5, 3) * n * 0.8)
        ln = int(SR * (0.003 + 0.012 * rng.random()))
        if at + ln < n:
            x[at:at + ln] += rng.standard_normal(ln) * np.hanning(ln) * (0.4 + rng.random())
    x = _lp(_highpass(x, 900), 6000, 2)
    return _stereo(_norm(x, 0.85), width=0.25)


def stir(seed):
    """A spoon stirring a cup: a low swirl of liquid with clear taps against the side."""
    rng = np.random.default_rng(seed)
    n = int(SR * 1.6)
    t = np.arange(n) / SR
    rate = 1.8 + 0.6 * rng.random()
    swirl = _lp(_highpass(rng.standard_normal(n), 150), 700) * (0.3 + 0.7 * np.sin(np.pi * rate * t) ** 2) * 0.5
    swirl += _bubbles(n, rng, 25, 300, 800, 0.01, 0.03) * 0.25
    taps = np.zeros(n)
    for k in range(int(1.6 * rate)):
        at = int((k + 0.35 + 0.1 * rng.random()) / rate * SR)
        ln = int(SR * 0.25)
        if at + ln < n:
            tt = np.arange(ln) / SR
            f = 2600 + 500 * rng.random()
            taps[at:at + ln] += (np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(2 * np.pi * f * 2.7 * tt)) * np.exp(-tt * 28)
    return _stereo(_norm((swirl + taps * 0.8) * _env(n, 0.05, 0.25, 1.0), 0.7), width=0.4)


def sizzle(seed):
    """Fat in a hot pan: a bright hiss full of tiny pops."""
    rng = np.random.default_rng(seed)
    n = int(SR * 2.2)
    hiss = _highpass(rng.standard_normal(n), 3000) * 0.25
    pops = (rng.random(n) < 0.004) * rng.standard_normal(n) * 3
    pops = _highpass(_lowpass(pops, 9000), 1500)
    flutter = 0.7 + 0.3 * _lowpass(rng.standard_normal(n), 6)
    x = (hiss + pops * 0.6) * flutter * _env(n, 0.15, 0.4, 1.0)
    x = np.tanh(3.0 * x / (np.percentile(np.abs(x), 99.5) + 1e-9))       # tame the pops so the hiss is heard
    x *= 10 ** (-21 / 20) / (np.sqrt(np.mean(x ** 2)) + 1e-9)               # sit at the same level as the rest
    return _stereo(np.clip(x, -0.89, 0.89), width=0.6)


def fizz(seed):
    """Bubbles rising: lots of tiny upward chirps."""
    rng = np.random.default_rng(seed)
    n = int(SR * 1.8)
    x = np.zeros(n)
    for _ in range(int(220 + 120 * rng.random())):
        at = int(rng.random() * (n - SR * 0.02))
        ln = int(SR * (0.004 + 0.01 * rng.random()))
        tt = np.arange(ln) / SR
        f0 = 2500 + 4000 * rng.random()
        x[at:at + ln] += np.sin(2 * np.pi * (f0 * tt + f0 * 8 * tt * tt)) * np.hanning(ln) * rng.random()
    x = _highpass(x, 1500) * _env(n, 0.05, 0.6, 1.0)
    return _stereo(_norm(x, 0.55), width=0.7)


def steam(seed):
    """Steam from a kettle or milk frother: a soft rising hiss."""
    rng = np.random.default_rng(seed)
    n = int(SR * 1.8)
    t = np.linspace(0, 1, n)
    x = _highpass(rng.standard_normal(n), 2000)
    x = _lowpass(x, 6000 + 3000 * rng.random()) * (np.sin(np.pi * np.clip(t * 1.15, 0, 1)) ** 1.5)
    return _stereo(_norm(x, 0.5), width=0.5)


# ── fashion ──────────────────────────────────────────────────────────────────────────────────────────────────
def cloth(seed):
    """Fabric moving: a soft rustle in uneven gusts."""
    rng = np.random.default_rng(seed)
    n = int(SR * (0.9 + 0.3 * rng.random()))
    gust = np.abs(_lp(rng.standard_normal(n), 9, 2))
    gust = (gust / (gust.max() + 1e-9)) ** 1.5
    x = _lp(_highpass(rng.standard_normal(n), 700), 5000, 2) * gust
    return _stereo(x * _env(n, 0.03, 0.2, 1.0), width=0.5)


def step(seed):
    """Footsteps on a hard floor: heel click and body, three to four steps."""
    rng = np.random.default_rng(seed)
    n = int(SR * 1.7)
    x = np.zeros(n)
    gap = 0.42 + 0.08 * rng.random()
    for k in range(4):
        at = int(SR * (0.05 + k * gap + 0.02 * rng.standard_normal()))
        ln = int(SR * 0.18)
        if 0 <= at and at + ln < n:
            tt = np.arange(ln) / SR
            body = np.sin(2 * np.pi * (90 + 40 * rng.random()) * tt) * np.exp(-tt * 40)
            heel = _highpass(rng.standard_normal(ln), 1800) * np.exp(-tt * 260) * 0.8
            x[at:at + ln] += (body + heel) * (0.7 + 0.3 * rng.random())
    return _stereo(_reverb(x, 0.22)[:n], width=0.3)


def shutter(seed):
    """A camera shutter: mirror slap, then the curtain."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.45)
    x = np.zeros(n)
    for at, amp in ((0.01, 1.0), (0.09 + 0.03 * rng.random(), 0.7)):
        i = int(SR * at)
        ln = int(SR * 0.03)
        tt = np.arange(ln) / SR
        x[i:i + ln] += (_highpass(rng.standard_normal(ln), 1500) * 0.7 + np.sin(2 * np.pi * 1100 * tt)) * np.exp(-tt * 180) * amp
    return _stereo(_reverb(x, 0.12)[:n], width=0.15)


def zip_(seed):
    """A zip pulled: a fast run of tiny clicks that speeds up."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.65)
    x = np.zeros(n)
    t, rate = 0.03, 60 + 30 * rng.random()
    for _ in range(400):                                     # bounded: the clicks speed up towards a limit
        if t >= 0.6:
            break
        i = int(SR * t)
        ln = int(SR * 0.004)
        x[i:i + ln] += _highpass(rng.standard_normal(ln), 2500) * (0.5 + 0.5 * rng.random())
        rate = min(rate * 1.012, 400)                        # speeds up, then holds (a 0.6 s pull ends)
        t += 1 / rate
    return _stereo(_lp(x, 9000, 1), width=0.2)


# ── beauty ───────────────────────────────────────────────────────────────────────────────────────────────────
def spray(seed):
    """A mist spray or perfume spritz: one or two quick airy bursts."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.9)
    x = np.zeros(n)
    for k in range(1 + int(rng.random() < 0.5)):
        i = int(SR * (0.02 + 0.35 * k))
        ln = int(SR * (0.22 + 0.08 * rng.random()))
        x[i:i + ln] += _highpass(rng.standard_normal(ln), 3000) * _env(ln, 0.004, 0.12, 1.0)
    return _stereo(_lp(x, 12000, 1), width=0.5)


def squish(seed):
    """Cream from a jar or a pump of lotion: a short, soft, wet squelch."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.6)
    wet = _bubbles(n, rng, 40, 120, 420, 0.006, 0.02, lambda r, c: r.beta(2, 5, c))
    body = _lp(rng.standard_normal(n), 600) * _env(n, 0.01, 0.2)
    return _stereo(_lp(wet + body * 0.8, 3000, 2) * _env(n, 0.005, 0.3), width=0.25)


def click(seed):
    """A compact or cap snapping shut."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.35)
    x = np.zeros(n)
    for at in (0.01, 0.01 + 0.025 + 0.02 * rng.random()):
        i = int(SR * at)
        ln = int(SR * 0.04)
        tt = np.arange(ln) / SR
        x[i:i + ln] += np.sin(2 * np.pi * (2200 + 800 * rng.random()) * tt) * np.exp(-tt * 150) + \
            _highpass(rng.standard_normal(ln), 3000) * np.exp(-tt * 400) * 0.6
    return _stereo(_reverb(x, 0.1)[:n], width=0.1)


def brush(seed):
    """A makeup brush or a soft sweep."""
    rng = np.random.default_rng(seed)
    n = int(SR * (0.5 + 0.2 * rng.random()))
    t = np.linspace(0, 1, n)
    x = _lp(_highpass(rng.standard_normal(n), 1200), 6000, 2) * np.sin(np.pi * t) ** 2
    return np.stack([x * (1 - 0.6 * t), x * (0.4 + 0.6 * t)], 1)


def drop(seed):
    from vstudio.sfxkit import drip
    return drip(seed=seed)


# ── fitness ──────────────────────────────────────────────────────────────────────────────────────────────────
def thud(seed):
    """Weights hitting the floor: a deep impact with a short metallic rattle."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.9)
    tt = np.arange(n) / SR
    body = np.sin(2 * np.pi * (48 + 20 * rng.random()) * tt + 3 * np.exp(-tt * 30)) * np.exp(-tt * 9)
    hit = _lp(rng.standard_normal(n), 400) * np.exp(-tt * 40) * 2
    ring = sum(np.sin(2 * np.pi * f * tt) * np.exp(-tt * d) for f, d in ((430 + 60 * rng.random(), 18), (910, 25), (1530, 35))) * 0.15
    return _stereo(_reverb(body + hit + ring, 0.15)[:n], width=0.2)


def squeak(seed):
    """Trainers on a court: a rubbery squeak."""
    rng = np.random.default_rng(seed)
    n = int(SR * (0.2 + 0.1 * rng.random()))
    tt = np.arange(n) / SR
    f = 1700 + 900 * tt / tt[-1] + 60 * np.sin(2 * np.pi * 35 * tt)
    ph = 2 * np.pi * np.cumsum(f) / SR
    x = (np.sin(ph) + 0.5 * np.sin(2 * ph) + 0.25 * np.sin(3 * ph)) * _env(n, 0.01, 0.06, 1.0)
    return _stereo(_reverb(x, 0.15)[:n], width=0.2)


def heartbeat(seed):
    """A heartbeat, lub-dub, under an intense moment."""
    rng = np.random.default_rng(seed)
    n = int(SR * 2.2)
    x = np.zeros(n)
    bpm = 72 + 20 * rng.random()
    t = 0.05
    while t < 2.0:
        for dt, f, a in ((0.0, 52, 1.0), (0.16, 64, 0.7)):
            i = int(SR * (t + dt))
            ln = int(SR * 0.14)
            if i + ln < n:
                tt = np.arange(ln) / SR
                x[i:i + ln] += np.sin(2 * np.pi * f * tt) * np.sin(np.pi * tt / tt[-1]) ** 2 * a
        t += 60 / bpm
    return _stereo(_lp(x, 200, 2), width=0.0)


def whistle(seed):
    """A coach's whistle: a bright tone with the pea's trill."""
    rng = np.random.default_rng(seed)
    n = int(SR * (0.5 + 0.3 * rng.random()))
    tt = np.arange(n) / SR
    f = 2900 + 100 * rng.random() + 120 * np.sin(2 * np.pi * 28 * tt)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * (0.75 + 0.25 * np.sin(2 * np.pi * 28 * tt))
    x += _highpass(rng.standard_normal(n), 4000) * 0.15
    return _stereo(x * _env(n, 0.02, 0.08, 1.0), width=0.1)


def swish(seed):
    """A fast, sharp swoosh: a punch, a swing, a skipping rope."""
    rng = np.random.default_rng(seed)
    n = int(SR * 0.32)
    t = np.linspace(0, 1, n)
    x = _lowpass(rng.standard_normal(n), 600 + 5000 * np.sin(np.pi * t) ** 4) * np.sin(np.pi * t) ** 3
    return np.stack([x * (1 - t), x * t], 1)


SFX = {"pour": pour, "pop": pop, "clink": clink, "crunch": crunch, "stir": stir, "sizzle": sizzle, "fizz": fizz,
       "steam": steam, "whoosh": lambda s: whoosh(seed=s),
       "cloth": cloth, "step": step, "shutter": shutter, "zip": zip_,
       "spray": spray, "squish": squish, "click": click, "brush": brush, "drop": drop,
       "thud": thud, "squeak": squeak, "heartbeat": heartbeat, "whistle": whistle, "swish": swish}
TAKES = 3
LEVEL_DB = -20.0                    # every sound sits at the same average level, so none jumps out or vanishes


def level(x):
    """Same average loudness for every sound, never clipping."""
    x = np.asarray(x, float)
    rms = np.sqrt(np.mean(x ** 2)) + 1e-12
    x = x * (10 ** (LEVEL_DB / 20) / rms)
    peak = np.abs(x).max()
    return x * (0.89 / peak) if peak > 0.89 else x


# ── build ────────────────────────────────────────────────────────────────────────────────────────────────────
def build(name, out_dir=None):
    src = os.path.join(HERE, name)
    meta = json.load(open(os.path.join(src, "pack.json")))
    slug = extras.slug(meta["name"])
    version = meta.get("version", "1.0")
    work = tempfile.mkdtemp()
    pk = os.path.join(work, slug)
    os.makedirs(pk)
    shutil.copy(os.path.join(src, "pack.json"), pk)
    for f in ("LICENSE.txt", "README.txt"):
        if os.path.exists(os.path.join(src, f)):
            shutil.copy(os.path.join(src, f), pk)

    os.makedirs(os.path.join(pk, "looks"))                                    # looks: validated like an install would
    for f in sorted(os.listdir(os.path.join(src, "looks"))):
        d = json.load(open(os.path.join(src, "looks", f)))
        extras.parse_look(d)
        shutil.copy(os.path.join(src, "looks", f), os.path.join(pk, "looks", f))

    kits = json.load(open(os.path.join(src, "kits.json")))                    # kits: example brand + overrides
    os.makedirs(os.path.join(pk, "kits"))
    for kit, over in kits.items():
        dst = os.path.join(pk, "kits", f"{kit}.env")
        shutil.copy(os.path.join(ROOT, "brands", "example.env"), dst)
        head = over.pop("_header", f"Kit: {kit}")
        write_values(dst, over)
        body = open(dst, encoding="utf-8").read().split("\n", 2)
        open(dst, "w", encoding="utf-8").write(f"# {head}\n# Start a brand from it: ./studio init my-brand --kit {kit}\n{body[2]}")

    os.makedirs(os.path.join(pk, "sfx"))                                       # sound: synthesised, levelled, N takes
    for tag in json.load(open(os.path.join(src, "sfx.json"))):
        for k in range(1, TAKES + 1):
            x = SFX[tag](1000 * k + len(tag) + 7 * len(name))
            write(os.path.join(pk, "sfx", f"{tag}-{k}.wav"), level(x if x.ndim == 2 else _stereo(x)))

    out_dir = out_dir or os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    zp = os.path.join(out_dir, f"{slug}-{version}.zip")
    if os.path.exists(zp):
        os.remove(zp)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, _, fs in os.walk(pk):
            for f in sorted(fs):
                p = os.path.join(dp, f)
                z.write(p, os.path.relpath(p, work))
    shutil.rmtree(work)
    return zp


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(d for d in os.listdir(HERE) if os.path.isfile(os.path.join(HERE, d, "pack.json")))
    for n in names:
        print(build(n))
