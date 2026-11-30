"""Extras: add-on packs of looks, brand kits, sound and music (the paid side of open core).

A pack is a zip of plain data, never code, so a pack can't run anything on your machine:

    my-pack/
      pack.json            {"name": "Golden Hour", "version": "1.0", "author": "…", "url": "…"}   (optional)
      looks/<name>.json    film looks: the same parameters as the built-in ones (vstudio/filmlook.py)
      kits/<name>.env      brand templates for `./studio init <brand> --kit <name>`
      sfx/*.wav            sound effects (named by what they're for: pour-*.wav, pop-*.wav, whoosh-*.wav …)
      music/*.mp3          music beds: MUSIC="extras/<pack>/music"
      luts/*.cube          3D LUTs: LUT="extras/<pack>/luts/<file>.cube"
      fonts/*.ttf|otf      fonts the kits refer to

Installed with `./studio extras install <pack.zip>` into extras/<pack>/ (git-ignored, so updates never touch it).
"""
import json
import os
import re
import shutil
import zipfile

DATA = {".json", ".env", ".txt", ".md", ".wav", ".mp3", ".m4a", ".aac", ".flac", ".cube", ".ttf", ".otf", ".png", ".jpg", ".jpeg"}
MAX_BYTES = 2 * 1024 ** 3                     # a pack bigger than 2 GB is a mistake
LOOK_KEYS = {"ev": (-1.0, 1.0), "con": (0.5, 2.0), "sat": (0.0, 2.0), "shi": (0.0, 1.5), "ssh": (0.0, 1.5),
             "gold": (0.0, 0.6), "matte": (0.0, 0.2)}
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def root_dir(root):
    return os.path.join(root, "extras")


def slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(s).lower())).strip("-")[:40]


def packs(root):
    """[{slug, name, version, author, url, looks, kits, sfx, music, luts, bytes}] for every installed pack."""
    out = []
    d = root_dir(root)
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        pd = os.path.join(d, name)
        if not os.path.isdir(pd) or name.startswith("."):
            continue
        meta = {}
        try:
            meta = json.load(open(os.path.join(pd, "pack.json")))
        except (OSError, ValueError):
            pass
        count = lambda sub, exts: len([f for f in os.listdir(os.path.join(pd, sub))            # noqa: E731
                                       if os.path.splitext(f)[1].lower() in exts]) if os.path.isdir(os.path.join(pd, sub)) else 0
        size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(pd) for f in fs)
        out.append({"slug": name, "name": str(meta.get("name") or name), "version": str(meta.get("version", "")),
                    "author": str(meta.get("author", "")), "url": str(meta.get("url", "")),
                    "looks": count("looks", {".json"}), "kits": count("kits", {".env"}),
                    "sfx": count("sfx", {".wav", ".mp3", ".m4a", ".aac", ".flac"}),
                    "music": count("music", {".wav", ".mp3", ".m4a", ".aac", ".flac"}), "luts": count("luts", {".cube"}),
                    "bytes": size})
    return out


def _vec(v, n=3, lo=-0.2, hi=1.5):
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise ValueError("expected a list of 3 numbers")
    return tuple(min(hi, max(lo, float(x))) for x in v)


def parse_look(d):
    """A look file → film-look parameters, validated and clamped (a bad file can't break a render)."""
    if not isinstance(d, dict):
        raise ValueError("a look file is a JSON object")
    p = {"ev": 0.0, "wb": (1.0, 1.0, 1.0), "con": 1.0, "sat": 1.0, "shi": 0.85, "ssh": 0.92, "gold": 0.0,
         "tsh": (0.0, 0.0, 0.0), "thi": (0.0, 0.0, 0.0), "matte": 0.0, "mono": False}
    for k, (lo, hi) in LOOK_KEYS.items():
        if k in d:
            p[k] = min(hi, max(lo, float(d[k])))
    if "wb" in d:
        p["wb"] = _vec(d["wb"], lo=0.5, hi=1.5)
    for k in ("tsh", "thi"):
        if k in d:
            p[k] = _vec(d[k], lo=-0.1, hi=0.1)
    p["mono"] = bool(d.get("mono", False))
    return p


def looks(root, builtin=()):
    """{name: params} from every pack. A name that clashes with a built-in look is prefixed with its pack."""
    out = {}
    for pk in packs(root):
        ld = os.path.join(root_dir(root), pk["slug"], "looks")
        if not os.path.isdir(ld):
            continue
        for f in sorted(os.listdir(ld)):
            if not f.endswith(".json"):
                continue
            name = slug(os.path.splitext(f)[0])
            if not name:
                continue
            if name in builtin or name in out:
                name = f"{pk['slug']}-{name}"
            try:
                out[name] = parse_look(json.load(open(os.path.join(ld, f))))
            except (OSError, ValueError, TypeError):
                continue                                     # skipped, never fatal
    return out


def sfx_tags(root):
    """Extra sound-effect tags from packs' pack.json: {"sfx_tags": {"sizzle": ["sizzl", "fry", "grill"]}}.

    A pack can teach studio new kinds of sound: a file named sizzle-1.wav plays on shots whose description
    mentions frying or grilling. Built-in tags can't be redefined, only added to."""
    from .sound import TAG_WORDS
    out = {}
    for pk in packs(root):
        try:
            meta = json.load(open(os.path.join(root_dir(root), pk["slug"], "pack.json")))
        except (OSError, ValueError):
            continue
        tags = meta.get("sfx_tags") if isinstance(meta, dict) else None
        if not isinstance(tags, dict):
            continue
        for tag, words in tags.items():
            tag = slug(tag).replace("-", "")
            if not tag or tag in TAG_WORDS or not isinstance(words, list):
                continue
            ws = tuple(str(w).lower()[:40] for w in words if str(w).strip())[:30]
            if ws:
                out.setdefault(tag, ws)
    return out


def pack_of_looks(root):
    """{look name: pack slug} for every look installed from a pack."""
    out = {}
    for pk in packs(root):
        ld = os.path.join(root_dir(root), pk["slug"], "looks")
        if os.path.isdir(ld):
            for f in sorted(os.listdir(ld)):
                if f.endswith(".json"):
                    n = slug(os.path.splitext(f)[0])
                    out.setdefault(n, pk["slug"])
                    out.setdefault(f"{pk['slug']}-{n}", pk["slug"])
    return out


def kits(root):
    """{kit name: path to its .env}."""
    out = {}
    for pk in packs(root):
        kd = os.path.join(root_dir(root), pk["slug"], "kits")
        if os.path.isdir(kd):
            for f in sorted(os.listdir(kd)):
                if f.endswith(".env"):
                    out.setdefault(slug(os.path.splitext(f)[0]), os.path.join(kd, f))
    return out


def dirs(root, sub):
    """Every installed pack's <sub> folder (sfx, music, luts, fonts) that exists."""
    return [os.path.join(root_dir(root), pk["slug"], sub) for pk in packs(root)
            if os.path.isdir(os.path.join(root_dir(root), pk["slug"], sub))]


def install(root, zip_path):
    """Unpack a pack zip into extras/<slug>/. Data files only, nothing outside the pack folder. Returns the pack."""
    if not zipfile.is_zipfile(zip_path):
        raise ValueError(f"{zip_path} isn't a zip file")
    with zipfile.ZipFile(zip_path) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        names = [m.filename for m in members]
        if any(n.startswith("/") or ".." in n.replace("\\", "/").split("/") for n in names):
            raise ValueError("this pack has unsafe paths in it; not installed")
        if sum(m.file_size for m in members) > MAX_BYTES:
            raise ValueError("this pack is over 2 GB; not installed")
        tops = {n.split("/")[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)            # zip of one folder, or of its contents
        meta = {}
        mj = next((n for n in names if n.split("/")[-1] == "pack.json" and n.count("/") <= 1), None)
        if mj:
            try:
                meta = json.loads(z.read(mj))
            except ValueError:
                meta = {}
        name = slug(meta.get("name") or (next(iter(tops)) if strip else os.path.splitext(os.path.basename(zip_path))[0]))
        if not SLUG.match(name or ""):
            raise ValueError("couldn't work out a name for this pack")
        dest = os.path.join(root_dir(root), name)
        tmp = dest + ".installing"
        shutil.rmtree(tmp, ignore_errors=True)
        skipped = []
        for m in members:
            rel = m.filename.split("/", 1)[1] if strip else m.filename
            if not rel or os.path.basename(rel).startswith((".", "__MACOSX")) or "__MACOSX" in rel:
                continue
            if os.path.splitext(rel)[1].lower() not in DATA:
                skipped.append(rel)                          # code, apps, anything that isn't data: never installed
                continue
            out = os.path.join(tmp, rel)
            if not os.path.realpath(out).startswith(os.path.realpath(tmp) + os.sep):
                raise ValueError("unsafe path in pack")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(m) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
    if not os.path.isdir(tmp):
        raise ValueError("nothing usable in this pack")
    shutil.rmtree(dest, ignore_errors=True)                 # reinstall = upgrade
    os.replace(tmp, dest)
    pk = next(p for p in packs(root) if p["slug"] == name)
    pk["skipped"] = skipped
    return pk


def remove(root, name):
    if not SLUG.match(name or ""):
        raise KeyError(name)
    d = os.path.join(root_dir(root), name)
    if not os.path.isdir(d):
        raise KeyError(name)
    shutil.rmtree(d)
