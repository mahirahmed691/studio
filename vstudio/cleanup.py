"""Smart clean-up: what can go, why, and whether it comes back.

Two kinds of things take space:
  yours      renders, footage you uploaded: never deleted here, only moved to the Trash (restorable for 30 days)
  rebuilt    caches, previews, half-finished temp folders: deleted, because studio makes them again when needed

What it looks for:
  failed     render folders with no finished video (a crash, a stopped job), at least 6 h old       → Trash  · auto
  plans      plan-only and script-only folders (render --plan, ./studio scripts) older than 14 days                                  → Trash  · auto
  temp       leftover .staging folders from renders that stopped, a day or more old                → delete · auto
  cache      .cache over its size cap (oldest first, nothing used in the last 2 days), and
             anything in it untouched for 60 days                                                   → delete · auto
  previews   cut-out previews older than 7 days, finished jobs' logs older than 60 days            → delete · auto
  drafts     drafts whose videos have all been made final (the finals are separate runs)          → Trash  · suggested
  uploads    footage uploaded to this Mac 21+ days ago that no render in the library still uses   → Trash  · suggested
             (a re-cut needs its footage, so anything a run's plan points at is kept)
  trash      Trash items over 7 days old — only offered when the disk is low                       → delete · suggested
  downloads  installers' leftovers outside studio: pip / uv / Homebrew caches, the Hugging Face chunk cache,
             and an old separate AI environment now covered by the shared one                       → delete · suggested

`auto` runs every day in the dashboard and before a render when the disk is low; `suggested` waits for you
(System → Storage, or ./studio clean --all). Anything touched in the last 6 hours is left alone.
"""
import json
import os
import shutil
import time

from . import trash

CACHE_GB = 2.0
LOW_GB, CRITICAL_GB = 5.0, 1.5
HOUR, DAY = 3600, 86400
AUTO = ("failed", "plans", "temp", "cache", "previews")
SUGGESTED = ("drafts", "uploads", "trash", "downloads")
LABELS = {"failed": "Failed renders", "plans": "Old plan-only folders", "temp": "Leftover temp folders",
          "cache": "Cache over its size cap", "previews": "Old previews and job logs", "drafts": "Drafts already made final",
          "uploads": "Old uploads no video uses", "trash": "Trash older than 7 days",
          "downloads": "Installer caches and duplicates"}


def tool_caches(root):
    """Download caches installers leave behind (safe: only used to install faster), and AI environments the
    shared one has replaced. [(path, why)]"""
    from . import mlenv
    h = os.path.expanduser("~")
    out = [(os.path.join(h, "Library", "Caches", "pip"), "pip's download cache"),
           (os.path.join(h, ".cache", "pip"), "pip's download cache"),
           (os.path.join(h, ".cache", "uv"), "uv's download cache"),
           (os.path.join(h, "Library", "Caches", "Homebrew"), "Homebrew's download cache"),
           (os.path.join(h, ".cache", "huggingface", "xet"), "Hugging Face's chunk cache (models live in studio/models)")]
    for pkg, env in mlenv.OWN.items():
        d = os.path.join(root, env)
        shared = mlenv.python_for(root, pkg)
        if os.path.isdir(d) and shared and not shared.startswith(d + os.sep):
            out.append((d, f"old {env}: the shared .venv-ml has it now"))
    return [(p, w) for p, w in out if os.path.isdir(p)]


def _size(p):
    try:
        if os.path.isfile(p):
            return os.path.getsize(p)
    except OSError:
        return 0
    n = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try:
                n += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return n


def _age(p, now):
    """Seconds since anything inside was last changed (a folder is as young as its newest file)."""
    try:
        t = os.path.getmtime(p)
    except OSError:
        return 0.0
    if os.path.isdir(p):
        for dp, dn, fs in os.walk(p):
            for f in fs:
                try:
                    t = max(t, os.path.getmtime(os.path.join(dp, f)))
                except OSError:
                    pass
    return now - t


def free_gb(path):
    try:
        return shutil.disk_usage(path).free / 1e9
    except OSError:
        return 0.0


def _read(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _libraries(root):
    try:
        from .server import library_roots
        return library_roots(root)
    except Exception:                                        # noqa: BLE001
        return [os.path.join(root, "output")]


def _runs(root):
    """(lib, brand, run, path) for every run folder in the libraries."""
    for lib in _libraries(root):
        if not os.path.isdir(lib):
            continue
        for brand in sorted(os.listdir(lib)):
            bd = os.path.join(lib, brand)
            if not os.path.isdir(bd) or brand.startswith("."):
                continue
            for run in sorted(os.listdir(bd)):
                rd = os.path.join(bd, run)
                if os.path.isdir(rd) and not run.startswith("."):
                    yield lib, brand, run, rd


def _finished(rd, m):
    return any(v.get("file") and os.path.isfile(os.path.join(rd, v["file"])) for v in (m or {}).get("variations") or [])


def _jobs(root):
    jd = os.path.join(root, ".studio", "jobs")
    out = []
    if os.path.isdir(jd):
        for jid in os.listdir(jd):
            j = _read(os.path.join(jd, jid, "job.json"))
            if isinstance(j, dict):
                out.append((jid, j))
    return out


def plan(root, now=None, cache_gb=CACHE_GB):
    """Everything that could go: {"free_gb", "low", "items": [...], "totals": {kind: bytes}}. Changes nothing."""
    now = now or time.time()
    items = []
    add = lambda kind, path, why, **kw: items.append(                        # noqa: E731
        {"kind": kind, "path": path, "why": why, "bytes": kw.pop("bytes", None) or _size(path),
         "action": "trash" if kind in ("failed", "plans", "drafts", "uploads") else "delete", "auto": kind in AUTO, **kw})
    jobs = _jobs(root)
    running = {(j.get("result") or {}).get("out_dir") for _, j in jobs if j.get("state") in ("running", "queued")}
    finals = {}                                                             # "brand/run" → variations made final
    for _, j in jobs:
        if j.get("kind") == "final" and j.get("state") == "done":
            src = (j.get("meta") or {}).get("from")
            if src:
                finals.setdefault(src, set()).update((j.get("meta") or {}).get("variations") or [])
    used_clips = set()
    for lib, brand, run, rd in _runs(root):
        m = _read(os.path.join(rd, "manifest.json"))
        age = _age(rd, now)
        for f in os.listdir(rd):                                            # footage folders a re-cut would need
            if f.startswith("plan-v") and f.endswith(".json"):
                cd = (_read(os.path.join(rd, f)) or {}).get("clips_dir")
                if cd:
                    used_clips.add(os.path.realpath(cd))
        st = os.path.join(rd, ".staging")
        if os.path.isdir(st) and _age(st, now) > DAY and rd not in running:
            add("temp", st, "temp files from a render that stopped", brand=brand, run=run)
        if rd in running or age < 6 * HOUR:
            continue
        if run.startswith(("plans-", "scripts-")):          # plans / scripts written for review: no video expected
            if age > 14 * DAY:
                add("plans", rd, f"{run.split('-')[0][:-1]}-only folder, 14+ days old", brand=brand, run=run)
            continue
        if not _finished(rd, m):
            errs = [v.get("error") for v in (m or {}).get("variations") or [] if v.get("error")]
            add("failed", rd, f"no finished video ({errs[0][:80]})" if errs else "no finished video", brand=brand, run=run)
            continue
        done = finals.get(f"{brand}/{run}")
        if done and ((m or {}).get("draft") or run.endswith("-draft")):
            vs = {v.get("variation") for v in (m or {}).get("variations") or [] if v.get("file")}
            if vs and vs <= done:
                add("drafts", rd, "every video in this draft has been made final", brand=brand, run=run)
    # uploads kept on this Mac (cloud upload folders are yours to manage there)
    from . import storage
    up = storage.uploads_dir(root)
    if os.path.realpath(up).startswith(os.path.realpath(os.path.join(root, ".studio"))) and os.path.isdir(up):
        for n in sorted(os.listdir(up)):
            d = os.path.join(up, n)
            if os.path.isdir(d) and _age(d, now) > 21 * DAY and os.path.realpath(d) not in used_clips:
                add("uploads", d, "uploaded 21+ days ago; no video in the library uses it", run=n)
    # cache: everything untouched for 60 days, then oldest first down to the cap (sparing the last 2 days)
    cache = os.path.join(root, ".cache")
    if os.path.isdir(cache):
        files = []
        for dp, _, fs in os.walk(cache):
            for f in fs:
                p = os.path.join(dp, f)
                try:
                    stt = os.stat(p)
                except OSError:
                    continue
                files.append((max(stt.st_mtime, stt.st_atime), stt.st_size, p))
        total = sum(s for _, s, _ in files)
        drop, over = [], total - cache_gb * 1e9
        for t, s, p in sorted(files):
            old = now - t > 60 * DAY
            if old or (over > 0 and now - t > 2 * DAY):
                drop.append(p); over -= s
        if drop:
            add("cache", cache, f"{len(drop)} cached file(s): studio makes them again if needed (cache {total / 1e9:.1f} GB, cap {cache_gb:g} GB)",
                bytes=sum(os.path.getsize(p) for p in drop if os.path.exists(p)), files=drop)
    # previews and job logs
    drop = []
    sc = os.path.join(root, ".studio", "scenecut")
    if os.path.isdir(sc):
        drop += [os.path.join(sc, f) for f in os.listdir(sc) if now - os.path.getmtime(os.path.join(sc, f)) > 7 * DAY]
    for jid, j in jobs:
        jd = os.path.join(root, ".studio", "jobs", jid)
        if j.get("state") in ("done", "failed", "cancelled") and _age(jd, now) > 60 * DAY:
            drop.append(jd)
    if drop:
        add("previews", os.path.join(root, ".studio"), f"{len(drop)} old preview(s) and job log(s)",
            bytes=sum(_size(p) for p in drop), files=drop)
    # the trash itself, only when space is short
    fg = free_gb(root)
    if fg < LOW_GB:
        old = [i for i in trash.items(root) if now - float(i.get("trashed", 0)) > 7 * DAY]
        if old:
            add("trash", os.path.join(root, ".studio", "trash"), f"{len(old)} item(s) deleted 7+ days ago (the disk is low)",
                bytes=sum(i.get("bytes") or 0 for i in old), ids=[i["id"] for i in old])
    for path, why in tool_caches(root):
        b = _size(path)
        if b > 50e6:
            add("downloads", path, why, bytes=b, run=os.path.basename(path))
    totals = {}
    for it in items:
        totals[it["kind"]] = totals.get(it["kind"], 0) + it["bytes"]
    return {"free_gb": round(fg, 2), "low": fg < LOW_GB, "critical": fg < CRITICAL_GB, "items": items, "totals": totals,
            "auto_bytes": sum(it["bytes"] for it in items if it["auto"]),
            "suggested_bytes": sum(it["bytes"] for it in items if not it["auto"])}


def apply(root, kinds=AUTO, now=None, cache_gb=CACHE_GB, log=None):
    """Do the clean-up for these kinds. → {"freed", "trashed", "deleted", "done": [labels]}"""
    p = plan(root, now, cache_gb)
    freed = trashed = deleted = 0
    done = []
    for it in p["items"]:
        if it["kind"] not in kinds:
            continue
        try:
            if it["kind"] in ("failed", "drafts"):
                trash.trash_run(root, it["path"], it.get("brand", ""), it.get("run", ""), why=it["why"])
                trashed += 1
            elif it["kind"] in ("plans", "uploads"):
                trash.trash_path(root, it["path"], "plans" if it["kind"] == "plans" else "upload",
                                 f"{it.get('brand', '')} {it.get('run', '')}".strip(), why=it["why"])
                trashed += 1
            elif it["kind"] == "downloads":
                shutil.rmtree(it["path"], ignore_errors=True); deleted += 1
            elif it["kind"] == "temp":
                shutil.rmtree(it["path"], ignore_errors=True); deleted += 1
            elif it["kind"] in ("cache", "previews"):
                for f in it.get("files") or []:
                    if os.path.isdir(f):
                        shutil.rmtree(f, ignore_errors=True)
                    else:
                        try:
                            os.remove(f)
                        except OSError:
                            pass
                    deleted += 1
            elif it["kind"] == "trash":
                for tid in it.get("ids") or []:
                    trash.purge(root, tid=tid)
                deleted += len(it.get("ids") or [])
            freed += it["bytes"] if it["action"] == "delete" else 0
            done.append(f"{LABELS[it['kind']]}: {it.get('brand', '')} {it.get('run', '')}".strip(": "))
        except (OSError, ValueError) as e:
            if log:
                log(f"clean-up: {it['kind']} {it['path']}: {e}")
    _prune_empty(root)
    res = {"freed": freed, "trashed": trashed, "deleted": deleted, "done": done, "at": time.time(),
           "moved_bytes": sum(it["bytes"] for it in p["items"] if it["kind"] in kinds and it["action"] == "trash")}
    try:
        os.makedirs(os.path.join(root, ".studio"), exist_ok=True)
        json.dump(res, open(os.path.join(root, ".studio", "cleanup.json"), "w"))
    except OSError:
        pass
    return res


def _prune_empty(root):
    cache = os.path.join(root, ".cache")
    for dp, dn, fs in sorted(os.walk(cache), key=lambda x: -len(x[0])) if os.path.isdir(cache) else []:
        if dp != cache and not dn and not fs:
            try:
                os.rmdir(dp)
            except OSError:
                pass


def last(root):
    return _read(os.path.join(root, ".studio", "cleanup.json")) or {}


def need_gb(draft=False, plan=False):
    """Working space a render needs before it starts: shot intermediates, the master and the finished files.
    A 540p draft is about a quarter of the pixels of a full 1080p render; a plan-only run writes almost nothing."""
    return 0.1 if plan else (0.5 if draft else 1.0)


def guard(root, say=None):
    """Before a render: when the disk is low, clean up the automatic kinds (and old trash if it's critical).
    Returns free GB after. Never deletes anything of yours outright."""
    fg = free_gb(root)
    if fg >= LOW_GB:
        return fg
    kinds = AUTO + (("trash",) if fg < CRITICAL_GB * 2 else ())
    r = apply(root, kinds)
    after = free_gb(root)
    if say and (r["freed"] or r["trashed"]):
        say(f"disk was low ({fg:.1f} GB free): cleaned up {r['freed'] / 1e9:.1f} GB of cache and temp files"
            + (f", moved {r['trashed']} failed render(s) to the Trash" if r["trashed"] else "") + f" → {after:.1f} GB free")
    return after
