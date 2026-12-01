"""Brand from a website: logo, colours, fonts, products, and only claims the site really makes."""
import functools
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vstudio import brandscan                # noqa: E402
from vstudio.config import load_brand        # noqa: E402

HOME = """<!doctype html><html><head><title>Hive &amp; Crumb | Raw Wildflower Honey</title>
<meta name="description" content="Raw wildflower honey from our own hives in Cheshire.">
<meta property="og:site_name" content="Hive &amp; Crumb"><meta name="theme-color" content="#D9952A">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@600&family=Inter">
<link rel="stylesheet" href="/theme.css"><link rel="apple-touch-icon" sizes="180x180" href="/icon.png">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"Hive & Crumb","logo":"/logo.png"}</script>
<style>.btn{background:#D9952A;color:#fff}.hero{color:#1a1a1a}</style></head>
<body><nav>Shop About</nav><h1>Honey the way bees make it</h1>
<p>Raw and unfiltered, never heated above hive temperature.</p><p>Free UK delivery over £30.</p>
<script>var tracking = "ignore me";</script></body></html>"""
ABOUT = "<html><body><h1>Our story</h1><p>We keep 40 hives on a family farm in Cheshire and jar every batch by hand.</p></body></html>"
CSS = ".price{color:#D9952A}.link{color:#2E5E4E}.a{border-color:#d9952a}.b{background:#eeeeee}.c{color:#000}"
PRODUCTS = {"products": [{"title": "Wildflower Honey 340g", "variants": [{"price": "12.00"}]},
                         {"title": "Heather Honey 227g", "variants": [{"price": "14.50"}]}]}


class FakeLLM:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, system, user, temperature=0.3):
        assert "Raw and unfiltered" in user and "Wildflower Honey 340g" in user      # the model sees the real text
        return self.reply


def serve_site(d):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=d)
    handler.func.log_message = lambda *a: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def fixture_site():
    from PIL import Image
    d = tempfile.mkdtemp()
    open(os.path.join(d, "index.html"), "w").write(HOME)
    os.makedirs(os.path.join(d, "pages", "about"))
    open(os.path.join(d, "pages", "about", "index.html"), "w").write(ABOUT)       # /pages/about → /pages/about/
    open(os.path.join(d, "theme.css"), "w").write(CSS)
    open(os.path.join(d, "products.json"), "w").write(json.dumps(PRODUCTS))
    Image.new("RGBA", (240, 120), (217, 149, 42, 255)).save(os.path.join(d, "logo.png"))
    Image.new("RGBA", (180, 180), (0, 0, 0, 255)).save(os.path.join(d, "icon.png"))
    return d


class Scan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
        cls.httpd = serve_site(fixture_site())
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def test_scan_reads_name_text_products_colours_fonts_logo(self):
        s = brandscan.scan(self.url)
        self.assertEqual(s["name"], "Hive & Crumb")
        self.assertIn("Raw and unfiltered", s["text"])
        self.assertIn("40 hives", s["text"])                                   # about page too
        self.assertNotIn("tracking", s["text"])                                # never script contents
        self.assertIn("Wildflower Honey 340g (£12.00)", s["products"])
        self.assertEqual(s["colours"][0], "#D9952A")                           # brand colour, not black/white/grey
        self.assertNotIn("#EEEEEE", s["colours"])
        self.assertEqual(s["fonts"][:2], ["Playfair Display", "Inter"])
        self.assertTrue(s["logo_urls"][0].endswith("/logo.png"))               # JSON-LD logo beats the icon

    def test_invented_claims_are_dropped(self):
        reply = json.dumps({"business_name": "Hive & Crumb", "subject": "Raw wildflower honey from Cheshire hives",
                            "niche": "food", "tone": "warm, proud and down to earth", "tagline": "Raw · Local · Real",
                            "cta": "Order a jar", "angles": ["jarring day", "a spoonful in slow motion"],
                            "facts": ["raw and unfiltered", "never heated above hive temperature", "free UK delivery over £30",
                                      "40 hives on a family farm in Cheshire", "award-winning Great Taste gold 2024",
                                      "certified organic by the Soil Association"],
                            "hashtags": ["#RawHoney", "cheshire"]})
        p = brandscan.profile(brandscan.scan(self.url), FakeLLM(reply))
        self.assertIn("never heated above hive temperature", p["facts"])
        self.assertIn("40 hives on a family farm in Cheshire", p["facts"])
        self.assertFalse([f for f in p["facts"] if "award" in f or "organic" in f])   # not on the site: gone
        self.assertEqual(p["hashtags"], ["rawhoney", "cheshire"])

    def test_without_a_model_it_still_sets_up_the_brand(self):
        p = brandscan.profile(brandscan.scan(self.url), None)
        self.assertEqual(p["niche"], "food")                                   # guessed from the words
        self.assertEqual(p["facts"], [])                                       # no model, no claims
        self.assertEqual(p["name"], "Hive & Crumb")

    def test_make_brand_writes_a_valid_brand_file_and_logo(self):
        r = tempfile.mkdtemp()
        os.makedirs(os.path.join(r, "brands"))
        shutil.copy(os.path.join(ROOT, "brands", "example.env"), os.path.join(r, "brands"))
        from unittest import mock
        reply = json.dumps({"business_name": "Hive & Crumb", "subject": "Raw wildflower honey", "niche": "food",
                            "tone": "warm and proud", "tagline": "Raw · Local · Real", "cta": "Order a jar",
                            "facts": ["raw and unfiltered"], "angles": ["jarring day"], "hashtags": ["rawhoney"]})
        with mock.patch("vstudio.llm.Ollama.up", return_value=True), mock.patch("vstudio.llm.Ollama.chat", return_value=reply):
            rep = brandscan.make_brand(r, "hive", self.url)
        b = load_brand(r, "hive")
        self.assertEqual(b.SUBJECT, "Raw wildflower honey")
        self.assertEqual(b.FACTS, "raw and unfiltered")
        self.assertEqual(b.INTRO_TAGLINE, "Raw · Local · Real")
        self.assertEqual(b.CAPTION_HIGHLIGHT, "#D9952A")
        self.assertEqual(b.GRADE, "golden")                                    # food, no packs installed → built-in look
        self.assertTrue(os.path.exists(os.path.join(r, "brands", "assets", "hive-logo.png")))
        self.assertEqual(rep["logo"], "assets/hive-logo.png")
        with self.assertRaises(brandscan.ScanError):
            brandscan.make_brand(r, "hive", self.url)                          # never overwrites
        with self.assertRaises(brandscan.ScanError):
            brandscan.make_brand(r, "x", "file:///etc/passwd")                 # web links only


if __name__ == "__main__":
    unittest.main()
