"""Brand from a website: paste a URL, get a brand file — logo, colours, fonts, products, tone, true facts.

    ./studio init my-cafe --from-site https://mycafe.co.uk

What it reads: the home page plus a few likely pages (about, products), Shopify's /products.json and
WooCommerce's public Store API when the shop has them, JSON-LD, meta tags and the site's CSS. The local model
then writes the brand profile from that text only, and every "fact" it returns is checked against the text
(dropped if it isn't there), so scripts never claim something the brand didn't say.
"""
import colorsys
import contextvars
import html
import ipaddress
import socket
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from html.parser import HTMLParser

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15 studio-brandscan"
MAX_PAGE = 3 * 1024 * 1024
MAX_IMG = 6 * 1024 * 1024
NICHE_LOOK = {"food": ("golden-feast", "golden"), "fashion": ("editorial-cool", "luxe"), "beauty": ("skin-glow", "natural"),
              "fitness": ("clean-coach", "print"), "other": (None, "natural")}
STOP = set("the a an and or of to in on for with from our your we you is are be at by it this that as".split())


class ScanError(ValueError):
    pass


_PUBLIC_ONLY = contextvars.ContextVar("public_only", default=False)   # on for customers' scans


def _public(url):
    """For a customer's scan: the address must be on the public internet, never this Mac or your home network."""
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        raise ScanError(f"couldn't find {host}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise ScanError(f"{host} isn't a public website")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).scheme not in ("http", "https"):
            raise ScanError("only http(s) links")
        if _PUBLIC_ONLY.get():
            _public(newurl)                                     # every hop, not just the first
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_Redirects)


def fetch(url, limit=MAX_PAGE, timeout=15):
    """(bytes, final url, content type). http(s) only."""
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        raise ScanError("only http(s) links")
    if _PUBLIC_ONLY.get():
        _public(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json,*/*"})
    try:
        with _opener.open(req, timeout=timeout) as r:
            data = r.read(limit + 1)
            if len(data) > limit:
                data = data[:limit]
            return data, r.geturl(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise ScanError(f"{url}: the site answered {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise ScanError(f"couldn't reach {url}: {getattr(e, 'reason', e)}") from None


def _text(b):
    return b.decode("utf-8", "replace")


class Page(HTMLParser):
    """Everything useful from one HTML page."""
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.meta, self.links, self.css, self.imgs, self.jsonld, self.text = {}, [], [], [], [], []
        self.title, self._in_title, self._skip, self._ld, self._style = "", False, 0, None, None
        self.fonts = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in self.SKIP:
            self._skip += 1
            if tag == "script" and "ld+json" in a.get("type", ""):
                self._ld = []
            if tag == "style":
                self._style = []
            return
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k and a.get("content"):
                self.meta[k] = a["content"]
        elif tag == "link":
            rel = a.get("rel", "").lower()
            href = urllib.parse.urljoin(self.base, a.get("href", ""))
            if "stylesheet" in rel:
                self.css.append(href)
                m = re.search(r"fonts\.googleapis\.com/css2?\?(.*)", href)
                if m:
                    for fam in urllib.parse.parse_qs(m.group(1)).get("family", []):
                        for f in fam.split("|"):
                            self.fonts.append(f.split(":")[0].replace("+", " "))
            if "icon" in rel:
                self.links.append((rel, href, a.get("sizes", "")))
        elif tag == "img":
            src = a.get("src") or a.get("data-src") or (a.get("srcset", "").split(" ")[0])
            if src:
                hint = " ".join([a.get("alt", ""), a.get("class", ""), a.get("id", ""), src]).lower()
                self.imgs.append((urllib.parse.urljoin(self.base, src), hint))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
            if tag == "script" and self._ld is not None:
                try:
                    self.jsonld.append(json.loads("".join(self._ld)))
                except ValueError:
                    pass
                self._ld = None
            if tag == "style" and self._style is not None:
                self.css.append(("inline", "".join(self._style)))
                self._style = None
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
        elif self._style is not None:
            self._style.append(data)
        elif self._in_title:
            self.title += data
        elif not self._skip:
            t = " ".join(data.split())
            if len(t) > 1:
                self.text.append(t)


def _ld_items(objs):
    out = []
    stack = list(objs)
    while stack:
        o = stack.pop()
        if isinstance(o, list):
            stack += o
        elif isinstance(o, dict):
            out.append(o)
            stack += [v for k, v in o.items() if k in ("@graph", "itemListElement", "item", "offers", "hasVariant")]
    return out


# ── colours ─────────────────────────────────────────────────────────────────────────────────────────────────
HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})")


def _hex(r, g, b):
    return f"#{r:02X}{g:02X}{b:02X}"


def colours(css_texts, theme=None):
    """Brand colours by use in the CSS: saturated, mid-light colours first (white/black/greys are layout)."""
    count = Counter()
    for t in css_texts:
        for m in HEX.finditer(t):
            h = m.group(1)
            if len(h) == 3:
                h = "".join(c * 2 for c in h)
            count[h.upper()] += 1
        for m in RGB.finditer(t):
            r, g, b = (min(255, int(x)) for x in m.groups())
            count[_hex(r, g, b)[1:]] += 1
    if theme and HEX.fullmatch(theme.strip()):
        count[theme.strip().lstrip("#").upper()] += 25          # the site's declared theme colour
    ranked = []
    for h, n in count.most_common(60):
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        hue, light, sat = colorsys.rgb_to_hls(r, g, b)
        if sat < 0.3 or light < 0.15 or light > 0.88:
            continue
        ranked.append((n * (0.5 + sat), "#" + h))
    seen, out = set(), []
    for _, c in sorted(ranked, reverse=True):
        key = c[1:3] + c[3:5][:1] + c[5:7][:1]                 # near-duplicates collapse
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out[:5]


# ── logo ────────────────────────────────────────────────────────────────────────────────────────────────────
def logo_candidates(page, items):
    out = []
    for o in items:
        lg = o.get("logo")
        if isinstance(lg, dict):
            lg = lg.get("url")
        if isinstance(lg, str) and lg:
            out.append(urllib.parse.urljoin(page.base, lg))
    out += [u for u, hint in page.imgs if "logo" in hint and not u.lower().endswith(".svg")]
    icons = sorted(page.links, key=lambda x: -max([int(s) for s in re.findall(r"\d+", x[2])] or [0]))
    out += [u for rel, u, _ in icons if "apple-touch-icon" in rel] + [u for rel, u, _ in icons if "apple" not in rel]
    seen, uniq = set(), []
    for u in out:
        if u not in seen and not u.startswith("data:"):
            seen.add(u)
            uniq.append(u)
    return uniq


def save_logo(urls, dst):
    """Download the first usable logo (raster, ≥96 px) and save it as PNG. Returns the source URL or None."""
    from PIL import Image
    for u in urls[:6]:
        try:
            data, _, ctype = fetch(u, MAX_IMG)
            if "svg" in ctype or u.lower().split("?")[0].endswith(".svg"):
                continue
            im = Image.open(io.BytesIO(data))
            im.load()
            if max(im.size) < 96:
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            im.convert("RGBA").save(dst)
            return u
        except Exception:                                       # noqa: BLE001 — any bad image: try the next one
            continue
    return None


# ── scanning ────────────────────────────────────────────────────────────────────────────────────────────────
def scan(url, log=None):
    """Read a site. Returns {name, description, text, products, colours, fonts, logo_urls, pages}."""
    say = log or (lambda *_: None)
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    data, final, _ = fetch(url)
    home = Page(final)
    home.feed(_text(data))
    pages = [final]
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(final))
    text = home.text[:]
    for path in ("/pages/about", "/pages/about-us", "/about", "/about-us", "/our-story"):     # Shopify, Woo, generic
        try:
            d, f, ct = fetch(base + path, timeout=8)
        except ScanError:
            continue
        if "html" in ct or d.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
            p = Page(f)
            p.feed(_text(d))
            text += ["—"] + p.text
            pages.append(f)
            break
    products = []
    for path, kind in (("/products.json?limit=30", "shopify"), ("/wp-json/wc/store/v1/products?per_page=30", "woo")):
        try:
            d, _, ct = fetch(base + path, timeout=8)
            j = json.loads(d)
        except (ScanError, ValueError):
            continue
        items = j.get("products", []) if kind == "shopify" and isinstance(j, dict) else j if isinstance(j, list) else []
        for it in items[:30]:
            name = html.unescape(str(it.get("title") or it.get("name") or "")).strip()
            price = ""
            if kind == "shopify":
                v = (it.get("variants") or [{}])[0]
                price = v.get("price", "")
                cur = "£"
            else:
                pr = it.get("prices") or {}
                if pr.get("price"):
                    minor = int(pr.get("currency_minor_unit", 2))
                    price = f"{int(pr['price']) / 10 ** minor:.2f}"
                cur = pr.get("currency_symbol", "£")
            if name:
                products.append(f"{name}" + (f" ({cur}{price})" if price else ""))
        if products:
            say(f"found {len(products)} products ({kind})")
            break
    items = _ld_items(home.jsonld)
    for o in items:                                             # JSON-LD products and descriptions
        t = o.get("@type")
        if t == "Product" and o.get("name") and len(products) < 30:
            off = o.get("offers") if isinstance(o.get("offers"), dict) else {}
            p = f"{o['name']}" + (f" (£{off['price']})" if off.get("price") else "")
            if p not in products:
                products.append(p)
        if isinstance(o.get("description"), str):
            text.append(o["description"])
    css_texts = [c[1] for c in home.css if isinstance(c, tuple)]
    for href in [c for c in home.css if isinstance(c, str)][:4]:
        try:
            d, _, _ = fetch(href, 1024 * 1024, timeout=8)
            css_texts.append(_text(d))
        except ScanError:
            continue
    fonts = list(dict.fromkeys(home.fonts))
    for t in css_texts:                                         # font-family: "Playfair Display", serif
        for m in re.finditer(r"font-family\s*:\s*([^;}{]+)", t):
            first = m.group(1).split(",")[0].strip().strip("'\"")
            if first and not first.startswith(("var(", "-apple", "system", "inherit", "initial")) and \
                    first.lower() not in ("serif", "sans-serif", "monospace", "arial", "helvetica", "helvetica neue", "times new roman"):
                fonts.append(first)
    fonts = [f for f, _ in Counter(fonts).most_common(4)]
    org = next((o for o in items if o.get("@type") in ("Organization", "Store", "LocalBusiness", "Restaurant", "Bakery")), {})
    name = (home.meta.get("og:site_name") or org.get("name") or home.title.split("|")[0].split("–")[0].split(" - ")[0]).strip()
    seen, lines = set(), []
    for t in text:                                              # unique lines, in order
        if t not in seen and len(t) > 2:
            seen.add(t)
            lines.append(t)
    return {"url": final, "name": html.unescape(name)[:60], "description": home.meta.get("description") or home.meta.get("og:description", ""),
            "text": "\n".join(lines)[:9000], "products": products[:30],
            "colours": colours(css_texts, home.meta.get("theme-color")), "fonts": fonts,
            "logo_urls": logo_candidates(home, items), "pages": pages}


# ── the profile ─────────────────────────────────────────────────────────────────────────────────────────────
PROFILE = ("You set up a brand profile for a short-form video tool, from a brand's own website text. "
           "Use ONLY what the text says; never invent claims, awards, origins or prices. Reply with JSON only: "
           '{"business_name": "...", "subject": "what they sell, max 10 words", '
           '"niche": "food|fashion|beauty|fitness|other", "tone": "how the brand talks, max 15 words", '
           '"audience": "who buys, max 12 words", "tagline": "three short words like Word · Word · Word", '
           '"cta": "call to action, max 5 words", "angles": ["6 video ideas, max 8 words each"], '
           '"facts": ["up to 8 short claims copied from the text: origin, ingredients/materials, process, delivery, prices"], '
           '"hashtags": ["5 hashtags without #"]}')


def _words(s):
    return [w for w in re.findall(r"[a-z0-9£$€%.]+", s.lower()) if len(w) >= 3 and w not in STOP]


def grounded(fact, source):
    """True when most of a fact's words really are in the site text (so it wasn't invented)."""
    ws = _words(fact)
    if not ws:
        return False
    src = source.lower()
    return sum(1 for w in ws if w.strip(".") in src) / len(ws) >= 0.7


def profile(site, llm=None, log=None):
    """The brand profile from a scan: the model's writing, checked against the site; heuristics without a model."""
    say = log or (lambda *_: None)
    source = "\n".join([site["name"], site["description"], site["text"], "Products: " + "; ".join(site["products"])])
    p = {}
    if llm is not None:
        try:
            raw = llm.chat(PROFILE, source[:7000], temperature=0.3)
            m = re.search(r"\{.*\}", raw, re.S)
            p = json.loads(m.group(0)) if m else {}
        except Exception as e:                                  # noqa: BLE001 — no model, or bad JSON: heuristics only
            say(f"the language model couldn't write the profile ({type(e).__name__}); using the basics")
            p = {}
    facts = [f.strip() for f in p.get("facts", []) if isinstance(f, str)]
    kept = [f for f in facts if grounded(f, source)][:8]
    if len(kept) < len(facts):
        say(f"dropped {len(facts) - len(kept)} claim(s) the site doesn't actually make")
    niche = p.get("niche") if p.get("niche") in NICHE_LOOK else guess_niche(source)
    tagline = p.get("tagline") or ""
    if tagline and "·" not in tagline:
        tagline = " · ".join(tagline.replace(",", " ").replace(".", " ").split()[:3])
    return {
        "name": (p.get("business_name") or site["name"] or "").strip()[:60],
        "subject": (p.get("subject") or site["description"] or site["name"])[:90],
        "niche": niche, "tone": (p.get("tone") or "warm, friendly and specific")[:120],
        "audience": (p.get("audience") or "")[:100], "tagline": tagline[:40],
        "cta": (p.get("cta") or "Shop now")[:40],
        "angles": [a.strip()[:60] for a in p.get("angles", []) if isinstance(a, str) and a.strip()][:6],
        "facts": kept, "hashtags": [re.sub(r"[^a-z0-9]", "", h.lower()) for h in p.get("hashtags", []) if isinstance(h, str)][:5],
    }


def guess_niche(text):
    t = text.lower()
    scores = {"food": ("bake", "cake", "coffee", "honey", "food", "menu", "dessert", "chocolate", "cafe", "café", "restaurant", "recipe", "taste"),
              "fashion": ("clothing", "wear", "dress", "hoodie", "abaya", "fashion", "collection", "fit", "fabric", "streetwear", "cap"),
              "beauty": ("skin", "beauty", "serum", "makeup", "salon", "hair", "nails", "spa", "lash", "glow"),
              "fitness": ("gym", "fitness", "training", "coach", "workout", "protein", "yoga", "pilates", "strength")}
    best = max(scores, key=lambda k: sum(t.count(w) for w in scores[k]))
    return best if sum(t.count(w) for w in scores[best]) >= 2 else "other"


def values(prof, site, root, brand, logo_rel=None):
    """Brand-file values for a profile."""
    from . import extras
    from .fonts import resolve
    name = prof["name"] or brand
    pack_look, built_in = NICHE_LOOK.get(prof["niche"], NICHE_LOOK["other"])
    grade = pack_look if pack_look and pack_look in extras.looks(root) else built_in
    v = {"SUBJECT": prof["subject"],
         "SCRIPT_PROMPT": (f"Write a 20-25 second TikTok voiceover for {name}: {prof['subject']}. Line 1 is a curiosity hook "
                           f"under 10 words. Brand voice: {prof['tone']}." + (f" Audience: {prof['audience']}." if prof["audience"] else "")
                           + " Talk like the founder, specific and sensory. End with a direct call to action."),
         "CAPTION_PROMPT": f"{prof['tone'][:1].upper()}{prof['tone'][1:]}. British English.",
         "GRADE": grade, "CTA_TEXT": prof["cta"]}
    if prof["angles"]:
        v["ANGLES"] = "|".join(a.replace("|", " ") for a in prof["angles"])
    if prof["facts"]:
        v["FACTS"] = "|".join(f.replace("|", " ") for f in prof["facts"])
    if prof["tagline"]:
        v["INTRO_TAGLINE"] = prof["tagline"]
    if prof["hashtags"]:
        v["HASHTAGS"] = ", ".join(prof["hashtags"])
    if site["colours"]:
        v["CAPTION_HIGHLIGHT"] = site["colours"][0]
        v["ACCENT"] = site["colours"][0]
    if logo_rel:
        v["LOGO"] = logo_rel
    for fam in site["fonts"]:                                    # only fonts this Mac really has
        if resolve(f"{fam} SemiBold") or resolve(fam):
            v["CAPTION_FONT"] = f"{fam} SemiBold" if resolve(f"{fam} SemiBold") else fam
            heavy = next((f"{fam} {w}" for w in ("Black", "ExtraBold", "Bold") if resolve(f"{fam} {w}")), None)
            if heavy:
                v["CAPTION_FONT_HEAVY"] = heavy
            break
    return v


def make_brand(root, brand, url, kit=None, subject=None, log=None, public_only=False):
    """Scan the site, write brands/<brand>.env (from the example or a kit) and save the logo. Returns a report.
    public_only: refuse anything but public internet addresses (a customer's scan runs on this Mac)."""
    tok = _PUBLIC_ONLY.set(bool(public_only))
    try:
        return _make_brand(root, brand, url, kit, subject, log)
    finally:
        _PUBLIC_ONLY.reset(tok)


def _make_brand(root, brand, url, kit=None, subject=None, log=None):
    import shutil
    from . import extras
    from .config import write_values
    from .llm import Ollama
    say = log or (lambda *_: None)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", brand or ""):
        raise ScanError("brand names are lowercase letters, numbers, - and _ (e.g. my-cafe)")
    dst = os.path.join(root, "brands", f"{brand}.env")
    if os.path.exists(dst):
        raise ScanError(f"brands/{brand}.env already exists")
    say(f"reading {url}")
    site = scan(url, say)
    say(f"{site['name'] or 'site'} · {len(site['text'])} characters of text · {len(site['products'])} products · "
        f"{len(site['colours'])} brand colours · {len(site['logo_urls'])} logo candidates")
    llm = Ollama(root)
    from . import gemini
    if gemini.enabled(root) and not _PUBLIC_ONLY.get():       # your own scans: Gemini; customers' stay local
        llm = gemini.Brain(root, llm, say=say)
    if not llm.up():
        say("Ollama isn't running: the logo, colours and fonts still come over; start Ollama for the words")
        llm = None
    else:
        say("writing the brand profile from the site's own words…")
    prof = profile(site, llm, say)
    if subject:
        prof["subject"] = subject
    logo_rel = None
    if site["logo_urls"]:
        got = save_logo(site["logo_urls"], os.path.join(root, "brands", "assets", f"{brand}-logo.png"))
        if got:
            logo_rel = f"assets/{brand}-logo.png"
            say(f"logo from {got}")
    v = values(prof, site, root, brand, logo_rel)
    src = extras.kits(root).get(kit) if kit else os.path.join(root, "brands", "example.env")
    if not src or not os.path.exists(src):
        raise ScanError(f"no kit called {kit!r}" if kit else "brands/example.env is missing")
    shutil.copy(src, dst)
    write_values(dst, v)
    with open(dst, encoding="utf-8") as f:
        body = f.read().split("\n", 2)
    with open(dst, "w", encoding="utf-8") as f:
        f.write(f"# {prof['name'] or brand}: set up from {site['url']} by ./studio init --from-site. Check FACTS before posting.\n"
                + (body[2] if len(body) > 2 else ""))
    return {"brand": brand, "name": prof["name"], "subject": prof["subject"], "niche": prof["niche"], "tone": prof["tone"],
            "tagline": prof["tagline"], "cta": prof["cta"], "facts": prof["facts"], "angles": prof["angles"],
            "colours": site["colours"], "fonts": site["fonts"], "font_used": v.get("CAPTION_FONT", ""),
            "logo": logo_rel, "grade": v["GRADE"], "products": site["products"][:8], "used_model": llm is not None,
            "pages": site["pages"]}
