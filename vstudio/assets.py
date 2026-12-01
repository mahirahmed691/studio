"""Find usable footage: walk the folder, convert HEIC, reject what would hurt the edit."""
import os
import shutil
from dataclasses import dataclass, field

from .util import ffmpeg, probe, run, warn

VIDEO = {".mp4", ".mov", ".m4v"}
PHOTO = {".jpg", ".jpeg", ".png", ".heic", ".heif"}


@dataclass
class Clip:
    path: str                 # usable file (HEIC already converted)
    name: str                 # original filename
    kind: str                 # video | photo
    hero: bool
    duration: float           # source seconds (photos: PHOTO_SECONDS)
    width: int
    height: int
    fps: float
    id: str = ""
    analysis: dict = field(default_factory=dict)
    description: str = ""
    quality: float = 0.5      # 0..1, relative within this folder
    transfer: str = ""        # colour transfer, e.g. arib-std-b67 = HLG HDR (tone-mapped to SDR when rendered)
    generated: str = ""       # scenes: what made the background (fastmetal-1.3b, backdrop, your clip); "" = real footage


def is_hero(name):
    """Only hero-* files are heroes (open the video, get ramps). Numbered names are just for ordering."""
    return name.lower().startswith("hero")


def scan(folder, stage_dir, brand, log):
    clips, skipped = [], []
    files = []
    for dp, dn, fn in os.walk(folder):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for f in fn:
            if not f.startswith(".") and os.path.splitext(f)[1].lower() in VIDEO | PHOTO:
                files.append(os.path.join(dp, f))
    for f in sorted(files, key=lambda p: os.path.basename(p).lower()):
        name = os.path.basename(f)
        ext = os.path.splitext(f)[1].lower()
        path = f
        if ext in (".heic", ".heif"):
            out = os.path.join(stage_dir, os.path.splitext(name)[0] + ".jpg")
            try:
                if shutil.which("sips"):
                    run(["sips", "-s", "format", "jpeg", f, "--out", out], log, "sips")
                else:
                    ffmpeg(["-i", f, out], log)
                path = out
            except Exception:
                skipped.append((name, "couldn't convert HEIC")); continue
        p = probe(path)
        if not p or not p["has_video"] or not p["width"]:
            skipped.append((name, "unreadable — still in iCloud?")); continue
        if min(p["width"], p["height"]) < 480:
            skipped.append((name, f"under 480px ({p['width']}x{p['height']})")); continue
        kind = "video" if ext in VIDEO else "photo"
        dur = p["duration"] if kind == "video" else brand.PHOTO_SECONDS
        if kind == "video" and dur < brand.MIN_CLIP_SECONDS:
            skipped.append((name, f"shorter than {brand.MIN_CLIP_SECONDS}s")); continue
        clips.append(Clip(path=path, name=name, kind=kind, hero=is_hero(name), duration=dur,
                          width=p["width"], height=p["height"], fps=p["fps"] or 30.0, transfer=p.get("transfer", "")))
    for i, c in enumerate(clips, 1):
        c.id = f"c{i}"
    for name, why in skipped:
        warn(f"skip {name}: {why}")
    return clips, skipped
