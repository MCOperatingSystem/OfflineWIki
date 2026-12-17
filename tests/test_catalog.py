# SPDX-License-Identifier: GPL-3.0-or-later
"""The catalog reader and the resumable download, against a small local web server."""
import hashlib
import http.server
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from offline_wiki import catalog  # noqa: E402

FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/">
 <entry><name>wikipedia_en_all</name><flavour>nopic</flavour>
  <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
   href="https://lb.download.kiwix.org/zim/wikipedia/wikipedia_en_all_nopic_2026-06.zim.meta4" length="52690707456"/></entry>
 <entry><name>wikipedia_en_all</name><flavour>nopic</flavour>
  <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
   href="https://lb.download.kiwix.org/zim/wikipedia/wikipedia_en_all_nopic_2025-12.zim.meta4" length="50000000000"/></entry>
 <entry><name>wikipedia_en_all</name><flavour>mini</flavour>
  <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
   href="https://lb.download.kiwix.org/zim/wikipedia/wikipedia_en_all_mini_2026-09.zim.meta4" length="14386799616"/></entry>
</feed>"""

DATA = os.urandom(3 * 1024 * 1024 + 123)


class Server(http.server.BaseHTTPRequestHandler):
    cut_after = None  # stop the first answer early, like a dropped connection
    meta4_size = True  # put the file's size in the .meta4

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.endswith(".meta4"):
            sha = hashlib.sha256(DATA).hexdigest()
            body = (f'<?xml version="1.0"?><metalink xmlns="urn:ietf:params:xml:ns:metalink">'
                    f'<file name="x.zim">{f"<size>{len(DATA)}</size>" if Server.meta4_size else ""}<hash type="sha-256">{sha}</hash>'
                    f'<url priority="1">https://mirror.example/x.zim</url></file></metalink>').encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        start = 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(DATA):  # like real servers: nothing left to send
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(DATA)}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
        else:
            self.send_response(200)
        body = DATA[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if Server.cut_after:
            n, Server.cut_after = Server.cut_after, None
            self.wfile.write(body[:n])
            self.wfile.flush()
            self.connection.shutdown(2)
            return
        self.wfile.write(body)


class Catalog(unittest.TestCase):
    def test_newest_per_edition(self):
        offers = catalog.parse_catalog(FEED)
        self.assertEqual(offers["nopic"].date, "2026-06")
        self.assertEqual(offers["nopic"].size, 52690707456)
        self.assertEqual(offers["nopic"].filename, "wikipedia_en_all_nopic_2026-06.zim")
        self.assertEqual(offers["nopic"].url,
                         "https://download.kiwix.org/zim/wikipedia/wikipedia_en_all_nopic_2026-06.zim")
        self.assertEqual(offers["mini"].date, "2026-09")

    def test_date_of(self):
        self.assertEqual(catalog.date_of("/x/wikipedia_en_all_nopic_2026-06.zim"), "2026-06")
        self.assertIsNone(catalog.date_of("/x/mine.zim"))

    def test_space(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(catalog.space_problem(d, 1000))
            self.assertIn("Not enough room", catalog.space_problem(d, 1 << 60))
            # a folder that doesn't exist yet is measured on its drive
            self.assertIsNone(catalog.space_problem(os.path.join(d, "a", "b"), 1000))


class Downloading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def tearDown(self):
        Server.meta4_size = True

    def offer(self, size=len(DATA)):
        return catalog.Offer("nopic", "2026-06", size, self.base + "wikipedia_en_all_nopic_2026-06.zim.meta4")

    def run_download(self, folder, size=len(DATA), **kw):
        def no_endless_retry(job, *a):
            raise AssertionError("waited to retry: " + a[-1])
        with mock.patch.object(catalog, "DIRECT", self.base), \
             mock.patch.object(catalog.Download, "_sleep", no_endless_retry if kw.pop("strict", False)
                               else lambda *a: None):
            return catalog.Download(self.offer(size), folder, **kw).run()

    def part_with(self, folder, data):
        with open(os.path.join(folder, "wikipedia_en_all_nopic_2026-06.zim.part"), "wb") as f:
            f.write(data)

    def test_catalog_size_too_big(self):
        """Kiwix's catalog size is rounded: the real file is a little smaller (stuck at 99%)."""
        for meta4_size in (True, False):
            Server.meta4_size = meta4_size
            with tempfile.TemporaryDirectory() as d:
                path = self.run_download(d, size=len(DATA) + 4096, strict=True)
                self.assertEqual(open(path, "rb").read(), DATA)

    def test_catalog_size_too_small(self):
        Server.meta4_size = False
        with tempfile.TemporaryDirectory() as d:
            path = self.run_download(d, size=len(DATA) - 4096, strict=True)
            self.assertEqual(open(path, "rb").read(), DATA)

    def test_whole_file_already_in_part(self):
        """A .part that already holds everything finishes (the server answers 416)."""
        Server.meta4_size = False
        with tempfile.TemporaryDirectory() as d:
            self.part_with(d, DATA)
            path = self.run_download(d, size=len(DATA) + 4096, strict=True)
            self.assertEqual(open(path, "rb").read(), DATA)

    def test_download_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.run_download(d)
            self.assertEqual(open(path, "rb").read(), DATA)
            self.assertFalse(os.path.exists(path + ".part"))

    def test_resumes_after_a_dropped_connection(self):
        Server.cut_after = 1024 * 1024
        with tempfile.TemporaryDirectory() as d:
            path = self.run_download(d)
            self.assertEqual(open(path, "rb").read(), DATA)

    def test_resumes_a_part_file(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "wikipedia_en_all_nopic_2026-06.zim.part"), "wb") as f:
                f.write(DATA[:777777])
            path = self.run_download(d)
            self.assertEqual(open(path, "rb").read(), DATA)

    def test_damaged_download_is_thrown_away(self):
        with tempfile.TemporaryDirectory() as d:
            part = os.path.join(d, "wikipedia_en_all_nopic_2026-06.zim.part")
            with open(part, "wb") as f:
                f.write(b"x" * 1000)  # wrong bytes from an earlier try
            with self.assertRaises(OSError) as e:
                self.run_download(d)
            self.assertIn("damaged", str(e.exception))
            self.assertFalse(os.path.exists(part))

    def test_stop(self):
        with tempfile.TemporaryDirectory() as d:
            job = catalog.Download(self.offer(), d)
            job.stop = True
            with mock.patch.object(catalog, "DIRECT", self.base), self.assertRaises(catalog.Stopped):
                job.run()


if __name__ == "__main__":
    unittest.main()
