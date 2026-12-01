"""Trash for the dashboard: delete is a move, undo is a move back, and nothing is gone until it's emptied.

    .studio/trash/<id>/item.json   what it was, where it came from, when, how big
    .studio/trash/<id>/data/       the run folder (whole-run delete) or the variation's files (relative paths kept)

Items older than KEEP_DAYS are emptied automatically. Moves stay inside the same disk when they can, so
deleting even a big run is instant; a run in another library (e.g. a Google Drive folder) is copied then removed.
"""
import json
import os
import re
import shutil
import time
import uuid

KEEP_DAYS = 30


def _dir(root):
    return os.path.join(root, ".studio", "trash")


def _size(p):
    if os.path.isfile(p):
        return os.path.getsize(p)
    n = 0
    for dp, _, fn in os.walk(p):
        for f in fn:
            try:
                n += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return n


def _new(root, item):
    tid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = os.path.join(_dir(root), tid)
    os.makedirs(os.path.join(d, "data"))
    item.update(id=tid, trashed=time.time())
    return tid, d


def _save(d, item):
    tmp = os.path.join(d, f".item.{uuid.uuid4().hex[:6]}")
    with open(tmp, "w") as f:
        json.dump(item, f, indent=1)
    os.replace(tmp, os.path.join(d, "item.json"))


def trash_run(root, run_dir, brand, run, why=""):
    item = {"kind": "run", "brand": brand, "run": run, "origin": os.path.abspath(run_dir), "bytes": _size(run_dir), "why": why}
    tid, d = _new(root, item)
    shutil.move(run_dir, os.path.join(d, "data", run))
    _save(d, item)
    return item


def trash_path(root, path, kind, label, why=""):
    """Any folder or file (an old upload, a plan-only folder): moved whole, restored to the same place."""
    item = {"kind": kind, "brand": kind, "run": label, "origin": os.path.abspath(path), "bytes": _size(path), "why": why}
    tid, d = _new(root, item)
    shutil.move(path, os.path.join(d, "data", os.path.basename(path.rstrip(os.sep))))
    _save(d, item)
    return item


def variation_files(run_dir, v):
    """Every file and folder that belongs to one variation (paths relative to the run folder)."""
    n = str(v.get("variation", "")).lstrip("v")
    if not n.isdigit():
        raise ValueError(f"bad variation {v.get('variation')!r}")
    out = set()
    for key in ("file", "cover"):
        if v.get(key):
            out.add(v[key])
    for f in v.get("formats") or []:
        if f.get("file"):
            out.add(f["file"])
    if isinstance(v.get("pack"), dict) and v["pack"].get("dir"):
        out.add(v["pack"]["dir"])
    pat = re.compile(rf"(^|[-_]){re.escape('v' + n)}([._-]|$)")
    for name in os.listdir(run_dir):                       # plan-v2.json, arabic-v2.txt, cover-v2.jpg, brand-…-v2-4x5.mp4
        if pat.search(os.path.splitext(name)[0]) and os.path.isfile(os.path.join(run_dir, name)):
            out.add(name)
    for sub in ("scripts", "voice"):                         # scripts/v2.txt, voice/v2.wav, voice/v2.words.json
        sd = os.path.join(run_dir, sub)
        if os.path.isdir(sd):
            out |= {f"{sub}/{f}" for f in os.listdir(sd) if f.split(".")[0] == f"v{n}"}
    real = os.path.realpath(run_dir) + os.sep
    return sorted(p for p in out if os.path.exists(os.path.join(run_dir, p))
                  and os.path.realpath(os.path.join(run_dir, p)).startswith(real))


def trash_variation(root, run_dir, brand, run, variation, manifest_path):
    m = json.load(open(manifest_path))
    vs = m.get("variations") or []
    v = next((x for x in vs if x.get("variation") == variation), None)
    if v is None:
        raise KeyError(variation)
    files = variation_files(run_dir, v)
    item = {"kind": "variation", "brand": brand, "run": run, "variation": variation, "origin": os.path.abspath(run_dir),
            "files": files, "entry": v, "index": vs.index(v), "bytes": sum(_size(os.path.join(run_dir, p)) for p in files)}
    tid, d = _new(root, item)
    for p in files:
        dst = os.path.join(d, "data", p)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(os.path.join(run_dir, p), dst)
    m["variations"] = [x for x in vs if x is not v]
    tmp = manifest_path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(m, f, indent=1)
    os.replace(tmp, manifest_path)
    _save(d, item)
    return item


def items(root):
    out = []
    td = _dir(root)
    if not os.path.isdir(td):
        return out
    for tid in sorted(os.listdir(td), reverse=True):
        try:
            it = json.load(open(os.path.join(td, tid, "item.json")))
        except (OSError, ValueError):
            continue                                         # half-written: purge() cleans it up
        out.append(it)
    return out


def restore(root, tid):
    if not re.fullmatch(r"[\w-]+", tid or ""):
        raise KeyError(tid)
    d = os.path.join(_dir(root), tid)
    try:
        it = json.load(open(os.path.join(d, "item.json")))
    except (OSError, ValueError):
        raise KeyError(f"trash item {tid}") from None
    origin = it["origin"]
    if it["kind"] not in ("run", "variation"):              # a whole folder or file, back where it was
        if os.path.exists(origin):
            raise ValueError(f"something already exists at {origin}")
        os.makedirs(os.path.dirname(origin), exist_ok=True)
        shutil.move(os.path.join(d, "data", os.path.basename(origin.rstrip(os.sep))), origin)
    elif it["kind"] == "run":
        if os.path.exists(origin):
            raise ValueError(f"something already exists at {origin}")
        os.makedirs(os.path.dirname(origin), exist_ok=True)
        shutil.move(os.path.join(d, "data", it["run"]), origin)
    else:
        mp = os.path.join(origin, "manifest.json")
        if not os.path.isfile(mp):
            raise ValueError("the run this video came from is gone (deleted?) — restore the run first")
        clash = [p for p in it["files"] if os.path.exists(os.path.join(origin, p))]
        if clash:
            raise ValueError(f"would overwrite {clash[0]}")
        for p in it["files"]:
            dst = os.path.join(origin, p)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(os.path.join(d, "data", p), dst)
        m = json.load(open(mp))
        vs = [x for x in m.get("variations") or [] if x.get("variation") != it["variation"]]
        vs.insert(min(it.get("index", len(vs)), len(vs)), it["entry"])
        m["variations"] = vs
        with open(mp + ".tmp", "w") as f:
            json.dump(m, f, indent=1)
        os.replace(mp + ".tmp", mp)
    shutil.rmtree(d, ignore_errors=True)
    return it


def oldest_first(root):
    return sorted(items(root), key=lambda i: float(i.get("trashed", 0)))


def purge(root, older_than_days=None, tid=None):
    """Delete for good: one item, everything older than N days, or (both None) everything. Returns bytes freed."""
    td = _dir(root)
    if not os.path.isdir(td):
        return 0
    freed, now = 0, time.time()
    for name in os.listdir(td):
        if tid is not None and name != tid:
            continue
        d = os.path.join(td, name)
        try:
            it = json.load(open(os.path.join(d, "item.json")))
            age = now - float(it.get("trashed", 0))
        except (OSError, ValueError):
            it, age = {}, now - os.path.getmtime(d)          # orphan from an interrupted move: age by mtime
        if older_than_days is not None and age < older_than_days * 86400:
            continue
        freed += it.get("bytes") or _size(d)
        shutil.rmtree(d, ignore_errors=True)
    return freed
