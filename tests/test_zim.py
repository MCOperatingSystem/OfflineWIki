# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads .zim files made with the official libzim (pip install libzim), in both layouts."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from offline_wiki.zim import ZimError, ZimFile  # noqa: E402

try:
    from libzim.writer import Creator, Hint, Item, StringProvider

    class Page(Item):
        def __init__(self, path, title, html, mime="text/html", front=True):
            super().__init__()
            self.p, self.t, self.h, self.m, self.f = path, title, html, mime, front

        def get_path(self):
            return self.p

        def get_title(self):
            return self.t

        def get_mimetype(self):
            return self.m

        def get_contentprovider(self):
            return StringProvider(self.h)

        def get_hints(self):
            return {Hint.FRONT_ARTICLE: self.f, Hint.COMPRESS: True}
except ImportError:
    Creator = None

WORDS = "lava creeper redstone obsidian beacon nether elytra trident".split()


@unittest.skipIf(Creator is None, "needs: pip install libzim")
class MadeZim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.dir.name, "wikipedia_en_all_nopic_2026-06.zim")
        with Creator(cls.path).config_indexing(True, "eng") as c:
            c.set_mainpath("Main_Page")
            c.add_metadata("Title", "Test Wikipedia")
            c.add_metadata("Language", "eng")
            c.add_item(Page("Main_Page", "Main Page", "<html><head><title>Main Page</title></head>"
                            "<body><a href='Minecraft'>Minecraft</a></body></html>"))
            c.add_item(Page("Minecraft", "Minecraft", "<html><head><title>Minecraft</title></head><body>"
                            "<p>A block game with creepers and redstone.</p></body></html>"))
            c.add_item(Page("Minecraft_Dungeons", "Minecraft Dungeons", "<html><head><title>Minecraft "
                            "Dungeons</title></head><body><p>A dungeon crawler.</p></body></html>"))
            for i in range(3000):  # enough pages for several clusters
                w = WORDS[i % len(WORDS)]
                c.add_item(Page(f"Page_{i:04d}", f"Page {i:04d}",
                                f"<html><head><title>Page {i:04d}</title></head><body><p>"
                                f"{w} {w} text {i} " + "filler words here " * 30 + "</p></body></html>"))
            c.add_item(Page("_mw_/style.css", "", "body{}", mime="text/css", front=False))
            c.add_redirection("MC", "MC", "Minecraft", {Hint.FRONT_ARTICLE: True})
            c.add_redirection("MINECRAFT", "MINECRAFT", "Minecraft", {Hint.FRONT_ARTICLE: True})
        cls.zim = ZimFile(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.zim.close()
        cls.dir.cleanup()

    def test_layout(self):
        self.assertTrue(self.zim.new_layout)
        self.assertEqual(self.zim.content_ns, "C")

    def test_main_page(self):
        self.assertEqual(self.zim.main_page().path, "Main_Page")

    def test_get(self):
        mime, data = self.zim.get("C", "Minecraft")
        self.assertEqual(mime, "text/html")
        self.assertIn(b"creepers", data)
        self.assertEqual(self.zim.get("C", "_mw_/style.css"), ("text/css", b"body{}"))
        self.assertIsNone(self.zim.get("C", "Nope"))

    def test_every_page_reads(self):
        for i in range(0, 3000, 7):
            _, data = self.zim.get("C", f"Page_{i:04d}")
            self.assertIn(f"text {i} ".encode(), data)

    def test_redirect(self):
        mime, data = self.zim.get("C", "MC")
        self.assertIn(b"creepers", data)

    def test_metadata(self):
        self.assertEqual(self.zim.metadata("Title"), "Test Wikipedia")

    def test_title_search_any_case(self):
        for q in ("minecraft", "Minecraft", "MINECRAFT", "minecraft d"):
            titles = [e.title for e in self.zim.title_search(q)]
            self.assertTrue(titles, q)
            self.assertTrue(all(t.lower().startswith(q.lower()) for t in titles), titles)
        self.assertEqual(self.zim.title_search("minecraft")[0].title, "Minecraft")
        # "MINECRAFT" only differs in capitals: the real article is listed, once
        titles = [e.title for e in self.zim.title_search("mine")]
        self.assertEqual([t for t in titles if t.lower() == "minecraft"], ["Minecraft"])
        self.assertEqual(self.zim.title_search("zzz"), [])
        self.assertEqual(self.zim.title_search(""), [])

    def test_title_search_skips_styles(self):
        self.assertEqual(self.zim.title_search("_mw_"), [])

    def test_random(self):
        for _ in range(20):
            e = self.zim.random_article()
            self.assertTrue(e.mimetype.startswith("text/html"))

    def test_fulltext(self):
        try:
            import xapian  # noqa: F401
        except ImportError:
            self.skipTest("needs the xapian module")
        self.check_hits()

    def test_fulltext_with_libzim(self):
        self.zim._xapian["db"] = None  # as where there's no xapian
        try:
            self.assertTrue(self.zim.has_fulltext())
            self.check_hits()
        finally:
            self.zim._xapian.clear()

    def check_hits(self):
        hits = [e.path for e in self.zim.fulltext_search("obsidian")]
        self.assertTrue(hits)
        for p in hits:
            n = int(p.split("_")[1])
            self.assertEqual(WORDS[n % len(WORDS)], "obsidian")


class BadFiles(unittest.TestCase):
    def test_not_a_zim(self):
        with tempfile.NamedTemporaryFile(suffix=".zim") as f:
            f.write(b"hello" * 100)
            f.flush()
            with self.assertRaises(ZimError):
                ZimFile(f.name)

    def test_cut_short(self):
        with tempfile.NamedTemporaryFile(suffix=".zim") as f:
            f.write(b"ZIM\x04" + b"\0" * 20)
            f.flush()
            with self.assertRaises(ZimError):
                ZimFile(f.name)

    def test_missing(self):
        with self.assertRaises(ZimError):
            ZimFile("/nonexistent/file.zim")


if __name__ == "__main__":
    unittest.main()
