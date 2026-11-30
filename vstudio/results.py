"""Results loop: what you posted and how it did → which hooks, angles and styles actually win.

Stored locally in .studio/results.jsonl (one line per post, append-only; the latest entry per
post id wins, so corrections are just new lines). Each entry carries a snapshot of what made that
video (angle, opening line, caption mode, language, format, hook score), so insights stay right even
after the run folder is deleted.
"""
import json
import os
import time
import uuid

METRICS = ("views", "likes", "saves", "shares", "comments", "orders")
PLATFORMS = ("tiktok", "instagram", "youtube", "facebook", "other")


def path(root):
    return os.path.join(root, ".studio", "results.jsonl")


def load(root, brand=None):
    """Latest entry per id (corrections overwrite), deleted ones dropped."""
    p = path(root)
    if not os.path.exists(p):
        return []
    latest = {}
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            latest[e["id"]] = e
    out = [e for e in latest.values() if not e.get("deleted")]
    if brand:
        out = [e for e in out if e.get("brand") == brand]
    return sorted(out, key=lambda e: e.get("posted") or e.get("t", 0), reverse=True)


def _num(v):
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return 0


def record(root, entry):
    """Validate + append. Returns the stored entry."""
    e = {k: entry.get(k) for k in ("id", "brand", "run", "variation", "platform", "posted", "url", "note",
                                   "angle", "opening", "caption_mode", "lang", "format", "hook_score", "file")}
    if not e["brand"] or not e["run"] or not e["variation"]:
        raise ValueError("brand, run and variation are required")
    e["platform"] = e["platform"] if e["platform"] in PLATFORMS else "other"
    for m in METRICS:
        e[m] = _num(entry.get(m))
    e["id"] = e["id"] or uuid.uuid4().hex[:10]
    e["t"] = time.time()
    if entry.get("deleted"):
        e["deleted"] = True
    os.makedirs(os.path.dirname(path(root)), exist_ok=True)
    with open(path(root), "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return e


def engagement(e):
    """Saves and shares say more than likes; orders most of all. Per 1k views."""
    v = max(e.get("views", 0), 1)
    return round(1000 * (e.get("likes", 0) + 3 * e.get("saves", 0) + 4 * e.get("shares", 0)
                         + 2 * e.get("comments", 0) + 25 * e.get("orders", 0)) / v, 1)


def _bucket(score):
    if score is None:
        return "no tournament"
    s = float(score)
    return "8+" if s >= 8 else "6–8" if s >= 6 else "<6"


def insights(entries, min_posts=1):
    """{dimension: [{key, posts, views (median), engagement (mean)}]} best first, plus top openings."""
    dims = {"angle": lambda e: e.get("angle") or "your script",
            "caption_mode": lambda e: e.get("caption_mode") or "-",
            "lang": lambda e: e.get("lang") or "en",
            "format": lambda e: e.get("format") or "9:16",
            "platform": lambda e: e.get("platform"),
            "hook_score": lambda e: _bucket(e.get("hook_score"))}
    out = {}
    for name, key in dims.items():
        groups = {}
        for e in entries:
            groups.setdefault(key(e), []).append(e)
        rows = []
        for k, es in groups.items():
            if len(es) < min_posts:
                continue
            views = sorted(x["views"] for x in es)
            rows.append({"key": k, "posts": len(es), "views": views[len(views) // 2],
                         "engagement": round(sum(engagement(x) for x in es) / len(es), 1),
                         "orders": sum(x.get("orders", 0) for x in es)})
        out[name] = sorted(rows, key=lambda r: (-r["views"], -r["engagement"]))
    ranked = sorted(entries, key=lambda e: (-e["views"], -engagement(e)))
    out["top"] = [{"opening": e.get("opening"), "views": e["views"], "engagement": engagement(e),
                   "angle": e.get("angle"), "platform": e.get("platform"), "run": e.get("run"), "brand": e.get("brand"),
                   "variation": e.get("variation")} for e in ranked[:8] if e.get("opening")]
    total = {m: sum(e.get(m, 0) for e in entries) for m in METRICS}
    total["posts"] = len(entries)
    out["total"] = total
    return out


def proven_openings(root, brand, n=3, min_views=1):
    """Openings of this brand's best-performing posts — fed to the script writer as examples."""
    es = [e for e in load(root, brand) if e.get("opening") and e.get("views", 0) >= min_views]
    es.sort(key=lambda e: (-e["views"], -engagement(e)))
    seen, out = set(), []
    for e in es:
        if e["opening"] not in seen:
            seen.add(e["opening"]); out.append(e["opening"])
        if len(out) == n:
            break
    return out
