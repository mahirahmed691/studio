"""Review pages: a polished gallery per run, and an index of every run for a brand.

Self-contained HTML (no network, no external fonts) that works opened straight from disk. Picks are kept in
the browser's localStorage for that run only.
"""
import html
import json
import os
import time

E = html.escape

CSS = r"""
:root{--bg:#0c0b0a;--panel:#151311;--panel2:#1b1916;--line:#2a2622;--ink:#efe9df;--mute:#a39a8c;--faint:#6f685e;
--gold:#e3bb6e;--gold2:#b8873a;--ok:#7fc58b;--warn:#e0a85a;--bad:#e07a6a;--r:18px}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--ink)}
body{font:14.5px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Inter,system-ui,sans-serif;-webkit-font-smoothing:antialiased}
.serif{font-family:"New York","Iowan Old Style",Georgia,"Times New Roman",serif}
a{color:var(--gold);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1360px;margin:0 auto;padding:0 32px 64px}
header{position:sticky;top:0;z-index:5;background:rgba(12,11,10,.92);backdrop-filter:blur(10px);border-bottom:1px solid #1d1a17;margin-bottom:18px}
.top{display:flex;align-items:center;gap:22px;padding:18px 0}header .wrap{padding-bottom:0}
.logo{height:42px;width:auto;opacity:.95}
.mark{width:42px;height:42px;border-radius:12px;background:radial-gradient(circle at 30% 30%,var(--gold),var(--gold2));display:grid;place-items:center;color:#2a1d08;font-weight:700}
.title h1{margin:0;font-size:26px;font-weight:600;letter-spacing:.2px}
.title .sub{color:var(--mute);font-size:13.5px;margin-top:2px}
.badge{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:12px;border:1px solid var(--line);color:var(--mute);background:var(--panel)}
.badge.gold{color:#2a1d08;background:var(--gold);border-color:var(--gold)}
.spacer{flex:1}
.btn{appearance:none;border:1px solid var(--line);background:var(--panel2);color:var(--ink);padding:8px 14px;border-radius:10px;font:inherit;font-size:13px;cursor:pointer;display:inline-flex;gap:8px;align-items:center}
.btn:hover{border-color:#3b352f;background:#211e1a}.btn.primary{background:var(--gold);color:#241806;border-color:var(--gold);font-weight:600}
.stats{display:flex;flex-wrap:wrap;gap:10px;padding:0 0 18px;margin-top:-6px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:10px 14px;min-width:120px}
.stat b{display:block;font-size:18px;font-weight:600}.stat span{color:var(--mute);font-size:12px}
.caption{display:flex;gap:16px;align-items:flex-start;background:var(--panel);border:1px solid var(--line);border-radius:var(--r);padding:16px 18px;margin:6px 0 26px}
.caption .txt{flex:1;white-space:pre-wrap;color:#ddd5c8}.caption .lab{color:var(--faint);font-size:12px;text-transform:uppercase;letter-spacing:.12em;margin-bottom:4px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:26px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:24px;padding:16px;display:flex;flex-direction:column;gap:14px;transition:border-color .2s,transform .2s}
.card:hover{border-color:#3a342d}.card.picked{border-color:var(--gold);box-shadow:0 0 0 1px var(--gold),0 20px 60px -30px rgba(227,187,110,.35)}
.phone{position:relative;border-radius:30px;padding:8px;background:linear-gradient(160deg,#2a2723,#121110);box-shadow:inset 0 0 0 1px #34302b,0 30px 60px -35px #000}
.phone video{display:block;width:100%;aspect-ratio:9/16;border-radius:23px;background:#000;object-fit:cover}
.phone .notch{position:absolute;top:16px;left:50%;transform:translateX(-50%);width:28%;height:18px;border-radius:12px;background:#000;opacity:.85;pointer-events:none}
.head{display:flex;align-items:center;gap:10px}
.vname{font-size:20px;font-weight:600}.len{color:var(--mute);font-size:13px}
.star{margin-left:auto;font-size:20px;line-height:1;background:none;border:0;color:var(--faint);cursor:pointer;padding:4px}
.star.on{color:var(--gold)}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{font-size:12px;padding:3px 9px;border-radius:999px;background:var(--panel2);border:1px solid var(--line);color:#cfc6b8}
.chip.t{border-color:#4a3b22;color:var(--gold)}.chip.l{background:#2b2214;border-color:#4a3b22;color:#f1d39a}
.chip.ok{color:var(--ok);border-color:#2c4430}.chip.w{color:var(--warn);border-color:#4b3a22}
.tl{display:flex;height:30px;border-radius:9px;overflow:hidden;border:1px solid var(--line);background:#100f0d}
.tl i{display:block;height:100%;position:relative;border-right:1px solid rgba(0,0,0,.55)}
.tl i.sh{background:linear-gradient(180deg,#3a3229,#2a241d)}.tl i.sh:nth-child(odd){background:linear-gradient(180deg,#463b2e,#30281f)}
.tl i.r{background:linear-gradient(180deg,#a87a2f,#6d4b1b)}
.tl i.io{background:repeating-linear-gradient(135deg,#1a1815 0 6px,#211e1a 6px 12px)}
.tl i:hover{filter:brightness(1.35)}.tl i span{position:absolute;inset:auto 0 3px 0;text-align:center;font-size:10px;color:#e8dcc8;opacity:.85}
.legend{display:flex;gap:14px;color:var(--faint);font-size:11.5px}.legend b{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}
details{border-top:1px solid var(--line);padding-top:10px}summary{cursor:pointer;color:var(--mute);font-size:13px;list-style:none}
summary::-webkit-details-marker{display:none}summary:before{content:"›";display:inline-block;margin-right:8px;transition:transform .15s}
details[open] summary:before{transform:rotate(90deg)}
.script{margin:10px 0 0;padding:0;list-style:none;display:grid;gap:6px}
.script .ar{display:block;color:#b9ad9b;font-size:15px;margin-top:2px;text-align:right;font-family:'Geeza Pro','Noto Naskh Arabic','Amiri',serif}
.script li{display:grid;grid-template-columns:18px 1fr;gap:8px;color:#ddd4c6}.script li em{font-style:normal;color:var(--faint);font-variant-numeric:tabular-nums;font-size:12px;padding-top:2px}
.notes{margin:8px 0 0;padding-left:18px;color:#d7cdbf}.notes li{margin:3px 0}.notes .fx{color:var(--ok)}.notes .cv{color:var(--warn)}
.shots{width:100%;border-collapse:collapse;margin-top:8px;font-size:12.5px}.shots td{padding:5px 6px;border-top:1px solid var(--line);vertical-align:top;color:#cfc6b8}
.shots td:first-child{color:var(--faint);font-variant-numeric:tabular-nums;white-space:nowrap}.shots .rp{color:var(--gold)}
.actions{display:flex;flex-wrap:wrap;gap:8px}
.fmts{display:flex;flex-wrap:wrap;gap:6px;align-items:center}.fmts .lbl{font-size:12px;color:var(--faint);margin-right:2px}
.fmt{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--line);background:var(--panel2);border-radius:10px;padding:5px 6px 5px 9px;font-size:12px;color:#cfc6b8;cursor:pointer}
.fmt.on{border-color:#4a3b22;color:var(--gold)}.fmt i{display:block;height:14px;border:1.5px solid currentColor;border-radius:2px}
.fmt a{color:inherit;text-decoration:none;padding:0 4px;border-left:1px solid var(--line);margin-left:2px}
.phone video.wide{object-fit:contain}
.fail{color:var(--bad)}
.toast{position:fixed;bottom:24px;left:50%;transform:translate(-50%,20px);background:var(--gold);color:#241806;padding:10px 16px;border-radius:12px;font-weight:600;opacity:0;transition:.25s;pointer-events:none}
.toast.on{opacity:1;transform:translate(-50%,0)}
.foot{margin-top:40px;color:var(--faint);font-size:12px;display:flex;flex-wrap:wrap;gap:14px}
.runs{display:grid;gap:12px;margin-top:10px}
.run{display:grid;grid-template-columns:120px 1fr auto;gap:18px;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:12px;color:var(--ink)}
.run:hover{border-color:#3a342d;text-decoration:none}.run img{width:120px;aspect-ratio:9/16;object-fit:cover;border-radius:10px;background:#000;height:auto;max-height:160px}
.run .meta{color:var(--mute);font-size:13px}
kbd{font:12px ui-monospace,Menlo,monospace;background:var(--panel2);border:1px solid var(--line);border-bottom-width:2px;border-radius:6px;padding:1px 6px;color:var(--mute)}
@media (max-width:640px){.wrap{padding:0 16px 48px}.run{grid-template-columns:80px 1fr}.run .go{display:none}}
"""

JS = r"""
const RUN = document.body.dataset.run;
const key = 'studio-picks-' + RUN;
let picks = {}; try { picks = JSON.parse(localStorage.getItem(key) || '{}'); } catch (e) {}
function save(){ try { localStorage.setItem(key, JSON.stringify(picks)); } catch (e) {} }
function toast(t){ const el=document.querySelector('.toast'); el.textContent=t; el.classList.add('on'); setTimeout(()=>el.classList.remove('on'),1500); }
async function copy(text, label){ try { await navigator.clipboard.writeText(text); toast(label || 'Copied'); }
  catch(e){ const ta=document.createElement('textarea'); ta.value=text; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast(label||'Copied'); } }
document.querySelectorAll('.fmt').forEach(b=>b.addEventListener('click',ev=>{if(ev.target.tagName==='A')return;
  const c=b.closest('.card'),vd=c.querySelector('video'),t=vd.currentTime;c.querySelectorAll('.fmt').forEach(x=>x.classList.toggle('on',x===b));
  vd.src=b.dataset.src;vd.classList.toggle('wide',b.dataset.fmt!=='9:16');vd.currentTime=t;}));
document.querySelectorAll('[data-copy]').forEach(b=>b.addEventListener('click',()=>copy(b.dataset.copy,b.dataset.label)));
document.querySelectorAll('.card[data-v]').forEach(card=>{
  const v=card.dataset.v, star=card.querySelector('.star');
  const paint=()=>{ card.classList.toggle('picked',!!picks[v]); if(star){ star.classList.toggle('on',!!picks[v]); star.textContent=picks[v]?'★':'☆'; } };
  if(star) star.addEventListener('click',()=>{ picks[v]=!picks[v]; save(); paint(); toast(picks[v]?v+' picked':v+' unpicked'); });
  paint();
  card.querySelectorAll('.tl i[data-t]').forEach(seg=>seg.addEventListener('click',()=>{ const vid=card.querySelector('video'); vid.currentTime=+seg.dataset.t; vid.play(); }));
});
const vids=[...document.querySelectorAll('video')];
vids.forEach(v=>v.addEventListener('play',()=>{ if(!document.body.classList.contains('sync')) vids.forEach(o=>{ if(o!==v) o.pause(); }); }));
const all=document.querySelector('#playall');
if(all) all.addEventListener('click',()=>{ const on=!document.body.classList.contains('sync'); document.body.classList.toggle('sync',on);
  vids.forEach(v=>{ v.currentTime=0; v.muted=on && v!==vids[0]; on?v.play():v.pause(); }); all.textContent=on?'Stop':'▶ Play all side by side'; });
document.addEventListener('keydown',e=>{ if(e.target.closest('input,textarea')) return;
  const n=parseInt(e.key,10); if(n>=1&&n<=vids.length){ vids.forEach(v=>v.pause()); vids[n-1].scrollIntoView({behavior:'smooth',block:'center'}); vids[n-1].play(); }
  if(e.key===' '){ e.preventDefault(); const p=vids.find(v=>!v.paused); if(p) p.pause(); else if(vids[0]) vids[0].play(); }
  if(e.key==='p'){ const p=vids.find(v=>!v.paused)||vids[0]; const card=p&&p.closest('.card'); card&&card.querySelector('.star').click(); } });
"""


def _fmt(t):
    return f"{int(t // 60)}:{int(round(t % 60)):02d}"


def _timeline(var):
    t = var.get("timing") or {}
    segs = []
    if t.get("intro"):
        segs.append(f'<i class="io" style="flex:{t["intro"]:.3f}" title="logo intro · {t["intro"]:.1f}s"></i>')
    off = t.get("intro", 0)
    for k, s in enumerate(var.get("shots", []), 1):
        d = max(0.05, s["end"] - s["start"])
        cls = "r" if s.get("ramp") else "sh"
        tip = f'{k} · {s["clip"]} · {s["start"]:.1f}–{s["end"]:.1f}s' + (" · speed ramp" if s.get("ramp") else "") + \
              (f' · {s["desc"]}' if s.get("desc") else "")
        segs.append(f'<i class="{cls}" style="flex:{d:.3f}" data-t="{off + s["start"]:.2f}" title="{E(tip)}">'
                    f'{"<span>⟢</span>" if s.get("ramp") else ""}</i>')
    if t.get("outro"):
        segs.append(f'<i class="io" style="flex:{t["outro"]:.3f}" title="end card · {t["outro"]:.1f}s"></i>')
    return f'<div class="tl">{"".join(segs)}</div>'


def _card(var, manifest, out_dir):
    v = var["variation"]
    if not var.get("file"):
        return (f'<div class="card"><div class="head"><span class="vname serif">{E(v)}</span></div>'
                f'<div class="fail">Render failed: {E(var.get("error", ""))}</div></div>')
    chips = []
    if var.get("hook_score") is not None:
        chips.append(f'<span class="chip ok" title="hook tournament score (see tournament.json)">Hook {var["hook_score"]:.1f}/10</span>')
    if var.get("arabic"):
        chips.append('<span class="chip">عربي · Arabic captions</span>')
    if var.get("title"):
        chips.append(f'<span class="chip t">Title · {E(var["title"])}</span>')
    for l in var.get("labels") or []:
        chips.append(f'<span class="chip l">{E(l)}</span>')
    if var.get("angle"):
        chips.append(f'<span class="chip">{E(var["angle"])}</span>')
    d = var.get("director")
    if d is not None:
        n, k = len(d.get("fixes", [])), len(d.get("notes", []))
        if n:
            chips.append(f'<span class="chip ok">Director fixed {n} shot{"s" if n != 1 else ""}</span>')
        elif k:
            chips.append(f'<span class="chip">Director · {k} note{"s" if k != 1 else ""}</span>')
        else:
            chips.append('<span class="chip ok">Director · all clear</span>')
    if var.get("coverage"):
        chips.append(f'<span class="chip w">{len(var["coverage"])} footage gap{"s" if len(var["coverage"]) != 1 else ""}</span>')
    ramps = sum(1 for s in var.get("shots", []) if s.get("ramp"))
    lines = [l for l in (var.get("script") or "").splitlines() if l.strip()]
    ar = var.get("arabic") or []
    script = "".join(f"<li><em>{i + 1}</em><span>{E(l)}" +
                     (f'<span class="ar" dir="rtl" lang="ar">{E(ar[i])}</span>' if i < len(ar) else "") +
                     "</span></li>" for i, l in enumerate(lines))
    notes = "".join(f"<li>{E(n)}</li>" for n in (d or {}).get("notes", [])) + \
        "".join(f'<li class="fx">✓ {E(f)}</li>' for f in (d or {}).get("fixes", [])) + \
        "".join(f'<li class="cv">{E(c)}</li>' for c in var.get("coverage") or [])
    shots = "".join(f'<tr><td>{s["start"]:.1f}s</td><td>{E(s["clip"])}{" <span class=rp>· ramp</span>" if s.get("ramp") else ""}'
                    f'<br><span style="color:var(--faint)">{E(s.get("desc") or "")}</span></td></tr>' for s in var.get("shots", []))
    plan = os.path.join(out_dir, f"plan-{v}.json")
    cmd = f'./studio render {manifest["brand"]} "{manifest.get("clips_dir", "")}" --use-plan "{plan}"'
    cover = f' poster="{E(var["cover"])}"' if var.get("cover") else ""
    return f"""<div class="card" data-v="{E(v)}">
  <div class="phone"><div class="notch"></div><video controls playsinline preload="metadata" src="{E(var['file'])}"{cover}></video></div>
  <div class="head"><span class="vname serif">{E(v)}</span><span class="len">{_fmt(var.get('duration', 0))} · {len(var.get('shots', []))} shots · {ramps} ramp{'s' if ramps != 1 else ''}</span>
    <button class="star" title="Pick this one (P)">☆</button></div>
  <div class="chips">{''.join(chips)}</div>
  {_timeline(var)}
  <div class="legend"><span><b style="background:#463b2e"></b>shot</span><span><b style="background:#a87a2f"></b>speed ramp</span><span><b style="background:#211e1a"></b>intro / end card</span><span>click a shot to jump</span></div>
  {_formats(var)}
  <div class="actions"><a class="btn" href="{E(var['file'])}" download>⤓ Download</a>
    <button class="btn" data-copy="{E(cmd)}" data-label="Re-render command copied">⧉ Re-render cmd</button>
    <a class="btn" href="{E(os.path.basename(plan))}">Edit plan</a></div>
  <details open><summary>Script</summary><ul class="script">{script}</ul></details>
  {f'<details><summary>Director & footage notes</summary><ul class="notes">{notes}</ul></details>' if notes else ''}
  <details><summary>Shot list</summary><table class="shots">{shots}</table></details>
</div>"""


def _formats(var):
    fs = var.get("formats") or []
    if len(fs) < 2:
        return ""
    pills = []
    for f in fs:
        w, h = (int(x) for x in f["fmt"].split(":"))
        pills.append(f'<span class="fmt{" on" if f["fmt"] == "9:16" else ""}" data-src="{E(f["file"])}" data-fmt="{E(f["fmt"])}" '
                     f'title="{E(f.get("use", ""))} — click to preview"><i style="width:{14 * w / h:.1f}px"></i>{E(f["fmt"])}'
                     f'<a href="{E(f["file"])}" download title="Download {E(f["fmt"])}">⤓</a></span>')
    return '<div class="fmts"><span class="lbl">Formats</span>' + "".join(pills) + "</div>"


def run_page(out_dir, manifest):
    ok = [v for v in manifest["variations"] if v.get("file")]
    logo = '<div class="mark serif">' + E(manifest["brand"][:1].upper()) + "</div>"
    if os.path.exists(os.path.join(out_dir, "logo.png")):
        logo = '<img class="logo" src="logo.png" alt="">'
    s = manifest.get("settings", {})
    stats = [(str(len(ok)), "videos"), (f"{manifest.get('elapsed_seconds', 0)}s", "render time"),
             (manifest.get("captions", "–"), "captions"), (s.get("GRADE", "–"), "grade"),
             ("auto bed" if s.get("MUSIC_AUTO") and not s.get("MUSIC") else (os.path.basename(s.get("MUSIC", "")) or "–"), "music"),
             (s.get("KOKORO_VOICE", "–") if s.get("VOICE_ENGINE") == "kokoro" else "your voice", "voice")]
    stat_html = "".join(f'<div class="stat"><b>{E(str(a))}</b><span>{E(b)}</span></div>' for a, b in stats)
    cap = manifest.get("caption")
    cap_html = (f'<div class="caption"><div style="flex:1"><div class="lab">Post caption</div><div class="txt">{E(cap)}</div></div>'
                f'<button class="btn" data-copy="{E(cap)}" data-label="Caption copied">⧉ Copy</button></div>') if cap else ""
    when = time.strftime("%a %d %b %Y, %H:%M", time.strptime(manifest["run"][:15], "%Y%m%d-%H%M%S")) if manifest["run"][:8].isdigit() else manifest["run"]
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(manifest['brand'])} · {E(manifest['run'])}</title><style>{CSS}</style></head>
<body data-run="{E(manifest['run'])}"><header><div class="wrap"><div class="top">{logo}
<div class="title"><h1 class="serif">{E(manifest['brand'].capitalize())} <span style="color:var(--mute);font-weight:400">· review</span></h1>
<div class="sub">{E(manifest['subject'])} · {E(when)}</div></div>
{'<span class="badge gold">Draft 540p</span>' if manifest.get('draft') else '<span class="badge">Full quality</span>'}
<div class="spacer"></div>{'<button class="btn primary" id="playall">▶ Play all side by side</button>' if len(ok) > 1 else ''}
<a class="btn" href="../index.html">All runs</a></div></div></header>
<main class="wrap"><div class="stats">{stat_html}</div>{cap_html}
<div class="grid">{''.join(_card(v, manifest, out_dir) for v in manifest['variations'])}</div>
<div class="foot"><span><kbd>1</kbd>–<kbd>{max(1, len(ok))}</kbd> play a variation</span><span><kbd>space</kbd> play / pause</span>
<span><kbd>P</kbd> pick the playing one</span><span>Picks are saved in this browser.</span>
<span style="margin-left:auto">studio · {E(manifest.get('llm_model') or '')}{' · ' + E(manifest['vision_model']) if manifest.get('vision_model') else ''}</span></div>
</main><div class="toast"></div><script>{JS}</script></body></html>"""
    p = os.path.join(out_dir, "review.html")
    open(p, "w", encoding="utf-8").write(page)
    return p


def _when(stamp):
    try:
        return time.strftime("%a %d %b · %H:%M", time.strptime(stamp[:15], "%Y%m%d-%H%M%S"))
    except ValueError:
        return stamp


def brand_index(brand_dir, brand):
    rows, logo_src = [], None
    for r in sorted(os.listdir(brand_dir), reverse=True):
        m = os.path.join(brand_dir, r, "manifest.json")
        if not os.path.exists(m):
            continue
        d = json.load(open(m))
        ok = [v for v in d["variations"] if v.get("file")]
        cover = next((v.get("cover") for v in ok if v.get("cover")), None)
        img = f'<img src="{E(r)}/{E(cover)}" alt="">' if cover else '<img alt="">'
        titles = ", ".join(sorted({v.get("title") for v in ok if v.get("title")}))
        if logo_src is None and os.path.exists(os.path.join(brand_dir, r, "logo.png")):
            logo_src = f"{r}/logo.png"
        dur = sum(v.get("duration", 0) for v in ok) / max(1, len(ok))
        rows.append(f'<a class="run" href="{E(r)}/review.html">{img}<div><div class="serif" style="font-size:19px">{E(_when(r))}'
                    f'{" <span class=badge>draft</span>" if d.get("draft") else ""}</div>'
                    f'<div class="meta">{len(ok)} video{"s" if len(ok) != 1 else ""} · ~{dur:.0f}s · {E(d.get("subject", ""))}'
                    f'{" · " + E(titles) if titles else ""}</div><div class="meta" style="color:var(--faint);font-size:12px">{E(r)}</div>'
                    f'</div><span class="btn go">Open ›</span></a>')
    mark = (f'<img class="logo" src="{E(logo_src)}" alt="">' if logo_src
            else f'<div class="mark serif">{E(brand[:1].upper())}</div>')
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{E(brand)} · all runs</title><style>{CSS}</style></head><body data-run="index"><header><div class="wrap"><div class="top">'
            + mark +
            f'<div class="title"><h1 class="serif">{E(brand.capitalize())} <span style="color:var(--mute);font-weight:400">· all runs</span></h1>'
            f'<div class="sub">{len(rows)} runs, newest first</div></div></div></div></header>'
            f'<main class="wrap"><div class="runs">{"".join(rows)}</div></main></body></html>')
    p = os.path.join(brand_dir, "index.html")
    open(p, "w", encoding="utf-8").write(page)
    return p
