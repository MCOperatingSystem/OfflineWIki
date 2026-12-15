# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes tests/data/tiny.zim (needs: pip install libzim). The packaged app's smoke test opens it."""
import sys

from libzim.writer import Creator, Hint, Item, StringProvider


class Page(Item):
    def __init__(self, path, title, body, mime="text/html"):
        super().__init__()
        self.p, self.t, self.b, self.m = path, title, body, mime

    def get_path(self):
        return self.p

    def get_title(self):
        return self.t

    def get_mimetype(self):
        return self.m

    def get_contentprovider(self):
        return StringProvider(self.b)

    def get_hints(self):
        return {Hint.FRONT_ARTICLE: self.m == "text/html"}


def page(title, text):
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>" + title +
            "</title><link rel='stylesheet' href='_mw_/style.css'></head><body><h1>" + title +
            "</h1><p>" + text + "</p></body></html>")


with Creator(sys.argv[1] if len(sys.argv) > 1 else "tests/data/tiny.zim").config_indexing(True, "eng") as c:
    c.set_mainpath("Main_Page")
    for k, v in {"Title": "Tiny Wikipedia", "Language": "eng", "Name": "tiny",
                 "Description": "Test file", "Creator": "MC OS", "Publisher": "MC OS",
                 "Date": "2026-12-15"}.items():
        c.add_metadata(k, v)
    c.add_item(Page("Main_Page", "Main Page", page("Main Page", "<a href='Minecraft'>Minecraft</a>")))
    c.add_item(Page("Minecraft", "Minecraft", page("Minecraft", "A game about placing blocks. Creepers explode.")))
    c.add_item(Page("_mw_/style.css", "", "h1 { color: #224; }", "text/css"))
    c.add_redirection("MC", "MC", "Minecraft", {Hint.FRONT_ARTICLE: True})
