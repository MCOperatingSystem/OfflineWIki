# SPDX-License-Identifier: GPL-3.0-or-later
"""A tiny Kiwix library for test.mjs: tests/data/tiny.zim under real names. Prints its address."""
import hashlib
import http.server
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = open(os.path.join(HERE, "../tests/data/tiny.zim"), "rb").read()
SIZES = {"wikipedia_en_simple_all_nopic": len(DATA), "wikipedia_en_top_nopic": 2_100_000_000,
         "wikipedia_en_all_mini": 11_900_000_000, "wikipedia_en_all_nopic": 9_000_000_000_000}


class Kiwix(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        base = f"http://{self.headers['Host']}/"
        if "/entries" in self.path:
            name = self.path.split("name=")[1].split("&")[0]
            body = '<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(
                f'<entry><flavour>{k[len(name) + 1:]}</flavour><link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim" length="{v}" href="{base}{k}_2026-11.zim.meta4"/></entry>'
                for k, v in SIZES.items() if k.rsplit("_", 1)[0] == name) + "</feed>"
        elif self.path.endswith(".meta4"):
            body = (f'<metalink xmlns="urn:ietf:params:xml:ns:metalink"><file><size>{len(DATA)}</size>'
                    f'<hash type="sha-256">{hashlib.sha256(DATA).hexdigest()}</hash></file></metalink>')
        else:
            body = DATA
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("KIWIX", ":0").rsplit(":", 1)[1])), Kiwix)
print("ready", flush=True)
server.serve_forever()
