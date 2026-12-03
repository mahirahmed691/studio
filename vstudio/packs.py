"""Ready-to-post packs: per platform, the right file, a caption written for that platform, hashtags, and covers.

  posts/v1/tiktok/   video.mp4 (9:16) · caption.txt · cover.jpg · video-no-music.mp4 (personal edits: add a sound in-app)
  posts/v1/reels/    video.mp4 (9:16) · caption.txt · cover.jpg · cover-grid-3x4.jpg (what the profile grid shows)
  posts/v1/shorts/   video.mp4 (9:16) · title.txt (≤100, best ≤40 visible) · description.txt
  posts/v1/feed/     video.mp4 (4:5)  · caption.txt            — only when the 4:5 format was rendered
  posts/v1/youtube/  video.mp4 (16:9) · title.txt · description.txt — only when 16:9 was rendered

Videos inside the run folder are hard links (no extra disk). With POST_DIR set (e.g. a Google Drive folder),
finished packs are also copied there, so they can be posted from a phone.
"""
import json
import os
import re
import shutil
import time

from .util import hkey

PLATFORMS = {
    "tiktok": {"fmt": "9:16", "label": "TikTok"},
    "reels": {"fmt": "9:16", "label": "Instagram Reels"},
    "shorts": {"fmt": "9:16", "label": "YouTube Shorts"},
    "feed": {"fmt": "4:5", "label": "Instagram feed"},
    "youtube": {"fmt": "16:9", "label": "YouTube"},
}
SYSTEM = (
    "You write social captions for a premium brand's short video. Return JSON with keys: "
    "tiktok (1-2 short lines that sound like a person, not ad copy; the first 80 characters must hook), "
    "instagram (2-3 short lines, warmer, first 125 characters must hook, may end with a call to action), "
    "shorts_title (under 40 characters, no hashtags), shorts_description (1 line), "
    "hashtags (list of 4-6 specific hashtags without #, product and niche first, no generic ones like fyp or viral). "
    "No emojis unless the brand voice asks for them. Never invent claims that aren't in the voiceover or facts."
)

EDIT_SYSTEM = (
    "You write the post caption for someone's own short video edit (a personal post, not an advert). Return JSON "
    "with keys: tiktok (1 short line in their own voice, lowercase is fine, the first 80 characters must make people "
    "watch), instagram (1-2 short lines, a feeling or a tiny story, first 125 characters must hook), shorts_title "
    "(under 40 characters, no hashtags), shorts_description (1 line), hashtags (list of 3-5 specific hashtags "
    "without #, about the place, moment or vibe, no generic ones like fyp or viral). No selling, no brand names, "
    "no calls to action, no questions, no emojis. Never invent places, people or events that aren't in the captions."
)


def _tags(raw, extra):
    out = []
    for t in list(raw or []) + [x.strip() for x in (extra or "").replace(",", " ").split()]:
        t = re.sub(r"[^\w]", "", str(t).lstrip("#"))
        if t and t.lower() not in {x.lower() for x in out} and t.lower() not in {"fyp", "foryou", "viral", "foryoupage"}:
            out.append(t)
    return out


def _clip(text, n):
    text = " ".join(str(text or "").split()) if "\n" not in str(text or "") else str(text).strip()
    return text if len(text) <= n else text[: n - 1].rstrip(" ,.;:") + "…"


def captions(llm, brand, script, cache_dir):
    """Per-platform copy (cached per script). Falls back to the script's first line if the model is down."""
    first = next((l.strip() for l in script.splitlines() if l.strip()), brand.SUBJECT)
    edit = brand.VOICE_STYLE == "edit"
    key = hkey("packs", 2 if edit else 1, getattr(llm, "model", ""), script, brand.CAPTION_PROMPT, brand.FACTS, brand.HASHTAGS)
    p = os.path.join(cache_dir, key + ".json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    d = {}
    try:
        if llm and llm.up():
            if edit:
                d = llm.chat_json(EDIT_SYSTEM + " " + (brand.CAPTION_PROMPT or ""),
                                  f"The video's on-screen captions:\n{script}", temperature=0.7) or {}
            else:
                facts = brand.FACTS.replace("|", "; ") or "none beyond the voiceover"
                d = llm.chat_json(SYSTEM + " " + (brand.CAPTION_PROMPT or ""),
                                  f"Brand / product: {brand.SUBJECT}\nTrue facts: {facts}\n"
                                  f"Avoid these words: {brand.BANNED_WORDS or '-'}\nVoiceover:\n{script}", temperature=0.6) or {}
    except Exception:                                         # noqa: BLE001 — captions must never break a render
        d = {}
    tags = _tags(d.get("hashtags"), brand.HASHTAGS)[:6]
    hashline = " ".join("#" + t for t in tags)
    out = {
        "tiktok": _clip(d.get("tiktok") or first, 300) + ("\n\n" + hashline if hashline else ""),
        "instagram": _clip(d.get("instagram") or first, 600) + ("\n\n" + hashline if hashline else ""),
        "shorts_title": _clip(d.get("shorts_title") or first, 60),
        "shorts_description": _clip(d.get("shorts_description") or first, 300) + "\n\n"
                              + " ".join("#" + t for t in (["Shorts"] + tags)[:5]),
        "hashtags": tags,
        "source": "model" if d else "fallback",
    }
    os.makedirs(cache_dir, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


def _link(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)                                     # same disk: no extra space
    except OSError:
        shutil.copy2(src, dst)


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")


def grid_cover(cover, dst):
    """Centre 3:4 crop of a 9:16 cover: what the Instagram profile grid shows."""
    from PIL import Image
    with Image.open(cover) as im:
        w, h = im.size
        ch = min(h, round(w * 4 / 3))
        top = (h - ch) // 2
        im.crop((0, top, w, top + ch)).save(dst, quality=92)


def build(run_dir, rec, brand, llm, cache_dir, draft=False, log=None):
    """Write posts/vN/<platform>/ for one variation. Returns the pack summary for the manifest (or None)."""
    if brand.PACKS == "off" or (brand.PACKS == "final" and draft) or not rec.get("file"):
        return None
    v = rec["variation"]
    files = {f["fmt"]: f["file"] for f in (rec.get("formats") or [])} or {"9:16": rec["file"]}
    files.setdefault("9:16", rec["file"])
    want = [p.strip() for p in brand.PLATFORMS.split(",") if p.strip() in PLATFORMS]
    want += [p for p, s in PLATFORMS.items() if p not in want and s["fmt"] != "9:16" and s["fmt"] in files]
    copy = captions(llm, brand, rec.get("script") or "", os.path.join(cache_dir, "packs"))
    base = os.path.join(run_dir, "posts", v)
    cover = os.path.join(run_dir, rec["cover"]) if rec.get("cover") else ""
    summary = {"dir": os.path.relpath(base, run_dir), "platforms": {}, "hashtags": copy["hashtags"], "source": copy["source"]}
    for p in want:
        fmt = PLATFORMS[p]["fmt"]
        if fmt not in files:
            continue
        d = os.path.join(base, p)
        os.makedirs(d, exist_ok=True)
        _link(os.path.join(run_dir, files[fmt]), os.path.join(d, "video.mp4"))
        entry = {"label": PLATFORMS[p]["label"], "fmt": fmt, "video": os.path.relpath(os.path.join(d, "video.mp4"), run_dir)}
        nm = rec.get("no_music")
        if nm and p in ("tiktok", "reels") and os.path.exists(os.path.join(run_dir, nm)):
            _link(os.path.join(run_dir, nm), os.path.join(d, "video-no-music.mp4"))
            entry["no_music"] = os.path.relpath(os.path.join(d, "video-no-music.mp4"), run_dir)
        if p in ("tiktok", "reels", "feed"):
            text = copy["tiktok"] if p == "tiktok" else copy["instagram"]
            if (rec.get("music") or {}).get("credit"):        # CC BY music: the licence asks for credit
                text = text.rstrip() + "\n\n" + rec["music"]["credit"]
            _write(os.path.join(d, "caption.txt"), text)
            entry["caption"] = text
        else:
            _write(os.path.join(d, "title.txt"), copy["shorts_title"])
            _write(os.path.join(d, "description.txt"), copy["shorts_description"])
            entry["title"], entry["description"] = copy["shorts_title"], copy["shorts_description"]
        if cover and os.path.exists(cover) and fmt == "9:16":
            _link(cover, os.path.join(d, "cover.jpg"))
            entry["cover"] = os.path.relpath(os.path.join(d, "cover.jpg"), run_dir)
            if p == "reels":
                try:
                    grid_cover(cover, os.path.join(d, "cover-grid-3x4.jpg"))
                    entry["grid_cover"] = os.path.relpath(os.path.join(d, "cover-grid-3x4.jpg"), run_dir)
                except Exception:                             # noqa: BLE001
                    pass
        summary["platforms"][p] = entry
    _write(os.path.join(base, "POSTING.md"), _posting_md(brand, v, summary))
    if brand.POST_DIR:
        try:
            summary["exported"] = export(base, brand, rec)
        except OSError as e:
            if log:
                log.write(f"packs: couldn't copy to POST_DIR ({e})")
    if log:
        log.write(f"packs {v}: {', '.join(summary['platforms'])} ({copy['source']} captions)")
    return summary


def _posting_md(brand, v, s):
    lines = [f"# {brand.name} · {v} · ready to post", ""]
    for p, e in s["platforms"].items():
        lines += [f"## {e['label']}  ({p}/)", f"- video: `{p}/video.mp4` ({e['fmt']})"]
        if e.get("no_music"):
            lines.append(f"- no music: `{p}/video-no-music.mp4` (pick a trending sound in the app)")
        if e.get("cover"):
            lines.append(f"- cover: `{p}/cover.jpg`" + (" · grid preview: `reels/cover-grid-3x4.jpg`" if e.get("grid_cover") else ""))
        if "caption" in e:
            lines += ["", "```", e["caption"], "```", ""]
        else:
            lines += [f"- title: {e['title']}", "", "```", e["description"], "```", ""]
    return "\n".join(lines)


def export(base, brand, rec):
    """Copy the pack to POST_DIR/<brand>/<date> <hook> vN/ (e.g. a Google Drive folder you post from)."""
    hook = re.sub(r"[^\w\- ]+", "", (rec.get("title") or (rec.get("script") or "").split("\n")[0])).strip()[:40] or "video"
    dst = os.path.join(os.path.expanduser(brand.POST_DIR), brand.name, f"{time.strftime('%Y-%m-%d')} {hook} {rec['variation']}")
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(base, dst)                               # real copies: a cloud folder can't hold hard links
    return dst
