"""Backups of everything that isn't a video: accounts, sign-ins, settings, brands, presets, music library.

    ./studio backup [FOLDER]        a zip in FOLDER (remembered; default ~/Documents/studio-backups), the last 7 kept
    ./studio backup --restore ZIP   put a backup back (refuses to overwrite unless --force)

Once a folder is set, the dashboard backs up there daily. Pick a folder that syncs somewhere else (Google Drive,
iCloud) so a dead disk or a new Mac costs nothing. The zip holds keys and sign-in secrets: it's readable only by
you on this Mac, and it should stay in a private folder.

Not included (big, and either rebuildable or already elsewhere): renders (output/), uploads, Trash, caches,
scenes, previews, job logs, models and Python environments.
"""
import json
import os
import shutil
import time
import zipfile

KEEP = 7
SKIP_DIRS = {"trash", "jobs", "uploads", "scenes", "scenecut", "thumbs", "compare", "previous", "work"}
MAX_FILE = 200 * 1024 * 1024


def _cfg(root):
    try:
        return json.load(open(os.path.join(root, ".studio", "backup.json")))
    except (OSError, ValueError):
        return {}


def folder(root):
    return _cfg(root).get("dir") or ""


def files(root):
    """(path on disk, path in the zip) for everything worth keeping."""
    out = []
    for name in ("studio.toml", "config.toml"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            out.append((p, name))
    for base in ("brands", ".studio"):
        top = os.path.join(root, base)
        for dp, dn, fs in os.walk(top):
            rel = os.path.relpath(dp, root)
            dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".cache")]
            for f in fs:
                p = os.path.join(dp, f)
                if f.endswith((".tmp", ".part")) or f.startswith(".worker"):
                    continue
                try:
                    if os.path.getsize(p) > MAX_FILE or os.path.islink(p):
                        continue
                except OSError:
                    continue
                out.append((p, os.path.join(rel, f)))
    return out


def run(root, dest=""):
    """Write a backup zip. Remembers dest. Returns {"path", "files", "bytes", "kept"}."""
    dest = os.path.abspath(os.path.expanduser(dest or folder(root) or "~/Documents/studio-backups"))
    os.makedirs(dest, exist_ok=True)
    name = time.strftime("studio-backup-%Y%m%d-%H%M%S.zip")
    out = os.path.join(dest, name)
    tmp = out + ".part"
    fl = files(root)
    old = os.umask(0o077)                                    # secrets inside: only you can read it
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("BACKUP.txt", f"studio backup {time.strftime('%Y-%m-%d %H:%M')}\nRestore: ./studio backup --restore {name}\n")
            for p, arc in fl:
                z.write(p, arc)
    finally:
        os.umask(old)
    os.chmod(tmp, 0o600)
    os.replace(tmp, out)
    zips = sorted(f for f in os.listdir(dest) if f.startswith("studio-backup-") and f.endswith(".zip"))
    for f in zips[:-KEEP]:
        try:
            os.remove(os.path.join(dest, f))
        except OSError:
            pass
    os.makedirs(os.path.join(root, ".studio"), exist_ok=True)
    json.dump({"dir": dest, "last": time.time(), "file": name}, open(os.path.join(root, ".studio", "backup.json"), "w"))
    return {"path": out, "files": len(fl), "bytes": os.path.getsize(out), "kept": min(len(zips), KEEP)}


def restore(root, zip_path, force=False):
    """Put a backup's files back. Refuses to overwrite existing files unless force. Returns the files written."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n != "BACKUP.txt" and not n.endswith("/")]
        for n in names:
            parts = n.replace("\\", "/").split("/")
            if n.startswith("/") or ".." in parts or parts[0] not in ("brands", ".studio", "studio.toml", "config.toml"):
                raise ValueError(f"unexpected file in the backup: {n}")
        clash = [n for n in names if os.path.exists(os.path.join(root, n))]
        if clash and not force:
            raise ValueError(f"{len(clash)} file(s) would be overwritten (e.g. {clash[0]}): add --force to replace them")
        for n in names:
            dst = os.path.join(root, n)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(n) as src, open(dst, "wb") as f:
                shutil.copyfileobj(src, f)
    return names


def due(root, every_hours=24):
    c = _cfg(root)
    return bool(c.get("dir")) and time.time() - float(c.get("last") or 0) > every_hours * 3600


def latest(root):
    d = folder(root)
    zs = sorted(f for f in os.listdir(d) if f.startswith("studio-backup-") and f.endswith(".zip")) if d and os.path.isdir(d) else []
    return os.path.join(d, zs[-1]) if zs else None


def verify(root, zip_path=None):
    """A backup is only as good as its restore: unpack it into a scratch folder and prove studio can read it —
    the zip is intact, accounts load, every brand parses, every JSON file is valid. Records .studio/restore-test.json."""
    import tempfile
    from . import auth, config
    zip_path = zip_path or latest(root)
    res = {"at": time.time(), "file": os.path.basename(zip_path or ""), "ok": False, "detail": []}
    try:
        if not zip_path:
            raise ValueError("no backup yet")
        with zipfile.ZipFile(zip_path) as z:
            bad = z.testzip()
            if bad:
                raise ValueError(f"corrupt entry: {bad}")
            if "BACKUP.txt" not in z.namelist():
                raise ValueError("not a studio backup (no BACKUP.txt)")
        with tempfile.TemporaryDirectory(prefix="studio-restore-test-") as tmp:
            names = restore(tmp, zip_path)
            res["files"] = len(names)
            for n in names:
                if n.endswith(".json"):
                    with open(os.path.join(tmp, n), encoding="utf-8") as f:
                        json.load(f)
            users = auth.Auth(tmp).users() if os.path.exists(os.path.join(tmp, ".studio", "users.json")) else {}
            res["detail"].append(f"{len(users)} account(s)")
            brands = [f[:-4] for f in os.listdir(os.path.join(tmp, "brands")) if f.endswith(".env")] if os.path.isdir(os.path.join(tmp, "brands")) else []
            for b in brands:
                config.load_brand(tmp, b)
            res["detail"].append(f"{len(brands)} brand(s)")
        res["ok"] = True
    except Exception as e:                                    # noqa: BLE001 — the result says what failed
        res["detail"].append(f"{type(e).__name__}: {e}")
    try:
        os.makedirs(os.path.join(root, ".studio"), exist_ok=True)
        with open(os.path.join(root, ".studio", "restore-test.json"), "w") as f:
            json.dump(res, f)
    except OSError:
        pass
    return res
