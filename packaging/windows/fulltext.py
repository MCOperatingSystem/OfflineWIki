"""Searches inside a .zim file's articles for the ARM build (see _Helper in offline_wiki/zim.py).
fulltext.py FILE: true if the file can be searched. fulltext.py FILE LIMIT WORDS: the paths found."""
import json
import sys

from libzim.reader import Archive
from libzim.search import Query, Searcher

archive = Archive(sys.argv[1])
if len(sys.argv) < 4:
    print(json.dumps(archive.has_fulltext_index))
else:
    hits = Searcher(archive).search(Query().set_query(sys.argv[3])).get_results(0, int(sys.argv[2]))
    print(json.dumps([getattr(h, "path", h) for h in hits]))
