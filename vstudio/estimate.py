"""How long will this take? From your own recent runs (every manifest records its elapsed time), not a guess."""
import json
import os
import statistics


def history(output_root, brand=None, draft=None, limit=12):
    """Seconds per finished video in recent runs, newest first. Filters by brand and draft/final when given."""
    rows = []
    if not os.path.isdir(output_root):
        return rows
    for b in os.listdir(output_root):
        if brand and b != brand:
            continue
        bd = os.path.join(output_root, b)
        if not os.path.isdir(bd):
            continue
        for run in os.listdir(bd):
            mp = os.path.join(bd, run, "manifest.json")
            try:
                m = json.load(open(mp))
            except (OSError, ValueError):
                continue
            el = m.get("elapsed_seconds")
            ok = [v for v in m.get("variations") or [] if v.get("file") and not v.get("error")]
            if not el or not ok:
                continue
            is_draft = bool(m.get("draft")) or run.endswith("-draft")
            if draft is not None and is_draft != draft:
                continue
            rows.append((os.path.getmtime(mp), el / len(ok)))
    return [s for _, s in sorted(rows, reverse=True)[:limit]]


def per_video(output_root, brand, draft):
    """Median seconds per video: this brand's runs of the same kind first, then any brand's. None if no history."""
    for b in (brand, None):
        h = history(output_root, b, draft)
        if len(h) >= 2 or (h and b is None):
            return statistics.median(h), len(h), b is not None
    return None, 0, False


def say(seconds):
    if seconds < 90:
        return f"about {max(10, round(seconds / 10) * 10)} s"
    m = seconds / 60
    return f"about {round(m)} min" if m < 15 else f"about {round(m / 5) * 5} min"
