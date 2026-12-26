# SPDX-License-Identifier: GPL-3.0-or-later
"""A small reader for Kiwix .zim files (https://wiki.openzim.org/wiki/ZIM_file_format).

Only reads: entries by path, by title prefix, the main page, metadata, and the built-in
full-text index (needs the xapian Python module, or libzim where there's no xapian, like on
Windows; optional).
"""
import bisect
import gc
import json
import lzma
import os
import random
import struct
import subprocess
import sys
import threading
from collections import OrderedDict, namedtuple

try:  # Python 3.14+
    from compression import zstd as _zstd

    def _unzstd(data):
        return _zstd.decompress(data)
except ImportError:  # older Python: the zstandard module
    try:
        import zstandard as _zstandard

        def _unzstd(data):
            out = []
            reader = _zstandard.ZstdDecompressor().stream_reader(data)
            while chunk := reader.read(1 << 20):
                out.append(chunk)
            return b"".join(out)
    except ImportError:
        _unzstd = None

MAGIC = 72173914
REDIRECT = 0xFFFF
LINK_TARGET = 0xFFFE
DELETED = 0xFFFD
NO_PAGE = 0xFFFFFFFF

Entry = namedtuple("Entry", "index ns path title mimetype cluster blob redirect")


class _Helper:
    """Searches with libzim in another program. libzim isn't made for Windows on ARM, so there the app
    brings the Intel/AMD Python and libzim, which Windows runs too (packaging/windows/build.ps1)."""
    folder = os.path.join(getattr(sys, "_MEIPASS", ""), "x64")

    def __init__(self, path):
        self.path = path

    @classmethod
    def open(cls, path):
        """The helper for this file, or None when it isn't here or the file has no index."""
        if not os.path.exists(os.path.join(cls.folder, "python.exe")):
            return None
        helper = cls(path)
        return helper if helper._ask() else None

    def _ask(self, *args):
        try:
            said = subprocess.run([os.path.join(self.folder, "python.exe"), os.path.join(self.folder, "fulltext.py"),
                                   self.path, *args], capture_output=True, timeout=60).stdout
            return json.loads(said)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def search(self, text, limit):
        return self._ask(str(limit), text) or []


class ZimError(Exception):
    """The file isn't a .zim file we can read (message is plain English)."""


class _LRU(OrderedDict):
    def __init__(self, size):
        super().__init__()
        self.size = size

    def get(self, key):
        if key in self:
            self.move_to_end(key)
            return self[key]
        return None

    def put(self, key, value):
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.size:
            self.popitem(last=False)


class ZimFile:
    def __init__(self, path):
        self.path = path
        try:
            self._f = open(path, "rb")
        except OSError as e:
            raise ZimError(f"Can't open the file: {e.strerror}.") from e
        self._lock = threading.Lock()
        self.size = os.fstat(self._f.fileno()).st_size
        head = self._read(0, 80)
        if len(head) < 80:
            raise ZimError("This file is too small to be a Wikipedia file. It may not have finished downloading.")
        (magic, self.major, self.minor, self.uuid, self.count, self.cluster_count,
         self._path_ptr, self._title_ptr, self._cluster_ptr, mime_pos, self.main_index,
         _layout, self._checksum_pos) = struct.unpack("<IHH16sIIQQQQIIQ", head)
        if magic != MAGIC:
            raise ZimError("This isn't a .zim file.")
        if self.major not in (5, 6):
            raise ZimError("This .zim file is too new for this app. Update Offline Wikipedia.")
        end = self._checksum_pos or self.size
        has_title_list = self._title_ptr != 0xFFFFFFFFFFFFFFFF
        for pos, n in ((self._path_ptr, 8 * self.count), (self._cluster_ptr, 8 * self.cluster_count),
                       (self._title_ptr if has_title_list else 0, 4 * self.count if has_title_list else 0)):
            if pos + n > self.size:
                raise ZimError("This .zim file is cut short or damaged. Download it again.")
        if end > self.size:
            raise ZimError("This .zim file is cut short. It may not have finished downloading.")
        # new layout (6.1+): every page, style and script is in namespace C
        self.new_layout = self.major == 6 and self.minor >= 1
        self.content_ns = "C" if self.new_layout else "A"
        self.mimetypes = []
        data = self._read(mime_pos, min(65536, self._path_ptr - mime_pos if self._path_ptr > mime_pos else 65536))
        for name in data.split(b"\0"):
            if not name:
                break
            self.mimetypes.append(name.decode("utf-8", "replace"))
        self._path_ptrs = self._read(self._path_ptr, 8 * self.count)
        self._cluster_ptrs = self._read(self._cluster_ptr, 8 * self.cluster_count)
        self._entries = _LRU(4096)
        self._clusters = _LRU(8)
        self._front = None
        self._xapian = {}
        # Titles sorted A-Z (entry numbers). Older files have them in the header; newer
        # ones (6.3+) keep them in X/listing/titleOrdered/v0, or v1 (articles only).
        if has_title_list:
            self._title_ptrs = self._read(self._title_ptr, 4 * self.count)
        else:
            self._title_ptrs = b""
            for name in ("listing/titleOrdered/v0", "listing/titleOrdered/v1"):
                e = self.find("X", name)
                data = self.content(e) if e else None
                if data:
                    self._title_ptrs = data[:len(data) // 4 * 4]
                    break
        self.title_count = len(self._title_ptrs) // 4

    def close(self):
        with self._lock:
            self._f.close()
        self._xapian = {"db": None}
        gc.collect()  # libzim lets go of the file too: Windows can't delete one that's open

    # --- low level -----------------------------------------------------------------------

    def _read(self, pos, n):
        with self._lock:
            self._f.seek(pos)
            return self._f.read(n)

    def entry(self, index):
        hit = self._entries.get(index)
        if hit is not None:
            return hit
        if not 0 <= index < self.count:
            raise ZimError("This .zim file is damaged (bad entry number).")
        (pos,) = struct.unpack_from("<Q", self._path_ptrs, 8 * index)
        data = self._read(pos, 512)
        mime, _param_len, ns = struct.unpack_from("<HBc", data)
        cluster = blob = redirect = None
        if mime == REDIRECT:
            (redirect,) = struct.unpack_from("<I", data, 8)
            off = 12
        elif mime in (LINK_TARGET, DELETED):
            off = 8
        else:
            cluster, blob = struct.unpack_from("<II", data, 8)
            off = 16
        while data.count(b"\0", off) < 2 and len(data) < 65536:
            more = self._read(pos + len(data), 4096)
            if not more:
                break
            data += more
        end = data.index(b"\0", off)
        path = data[off:end].decode("utf-8", "replace")
        tend = data.index(b"\0", end + 1)
        title = data[end + 1:tend].decode("utf-8", "replace") or path
        mimetype = self.mimetypes[mime] if mime < len(self.mimetypes) else ""
        e = Entry(index, ns.decode("latin-1"), path, title, mimetype, cluster, blob, redirect)
        self._entries.put(index, e)
        return e

    def _cluster_range(self, n):
        if not 0 <= n < self.cluster_count:
            raise ZimError("This .zim file is damaged (bad cluster number).")
        (start,) = struct.unpack_from("<Q", self._cluster_ptrs, 8 * n)
        if n + 1 < self.cluster_count:
            (end,) = struct.unpack_from("<Q", self._cluster_ptrs, 8 * (n + 1))
        else:
            end = self._checksum_pos or self.size
        return start, end

    def _cluster(self, n):
        hit = self._clusters.get(n)
        if hit is not None:
            return hit
        start, end = self._cluster_range(n)
        raw = self._read(start, end - start)
        info = raw[0]
        kind = info & 0x0F
        if kind in (0, 1):
            data = raw[1:]
        elif kind == 4:
            data = lzma.decompress(raw[1:])
        elif kind == 5:
            if _unzstd is None:
                raise ZimError("Python's zstandard module is missing. Reinstall Offline Wikipedia.")
            data = _unzstd(raw[1:])
        else:
            raise ZimError("This .zim file uses a packing this app doesn't know.")
        size = 8 if info & 0x10 else 4
        fmt = "<Q" if size == 8 else "<I"
        (first,) = struct.unpack_from(fmt, data, 0)
        offsets = struct.unpack_from("<%d%s" % (first // size, fmt[1]), data, 0)
        result = (data, offsets)
        self._clusters.put(n, result)
        return result

    def _blob_file_offset(self, cluster, blob):
        """Where an uncompressed blob sits in the file (for the xapian index), or None."""
        start, _ = self._cluster_range(cluster)
        head = self._read(start, 1)
        if not head or head[0] & 0x0F not in (0, 1):
            return None
        size = 8 if head[0] & 0x10 else 4
        fmt = "<Q" if size == 8 else "<I"
        (off,) = struct.unpack(fmt, self._read(start + 1 + size * blob, size))
        return start + 1 + off

    def blob(self, cluster, blob):
        data, offsets = self._cluster(cluster)
        if not 0 <= blob < len(offsets) - 1:
            raise ZimError("This .zim file is damaged (bad blob number).")
        return data[offsets[blob]:offsets[blob + 1]]

    # --- lookups ---------------------------------------------------------------------------

    def _path_key(self, i):
        e = self.entry(i)
        return (e.ns, e.path.encode("utf-8"))

    def _title_key(self, i):
        (idx,) = struct.unpack_from("<I", self._title_ptrs, 4 * i)
        e = self.entry(idx)
        return (e.ns, e.title.encode("utf-8"))

    def _bisect(self, key_fn, target, hi=None):
        lo, hi = 0, self.count if hi is None else hi
        while lo < hi:
            mid = (lo + hi) // 2
            if key_fn(mid) < target:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def find(self, ns, path):
        """Entry with exactly this namespace and path, or None."""
        target = (ns, path.encode("utf-8"))
        i = self._bisect(self._path_key, target)
        if i < self.count and self._path_key(i) == target:
            return self.entry(i)
        return None

    def resolve(self, e, limit=50):
        """Follows redirects. Returns the final entry, or None if it goes nowhere."""
        while e is not None and e.redirect is not None and limit:
            e = self.entry(e.redirect)
            limit -= 1
        if e is None or e.cluster is None:
            return None
        return e

    def content(self, e):
        e = self.resolve(e)
        if e is None:
            return None
        return self.blob(e.cluster, e.blob)

    def get(self, ns, path):
        """(mimetype, bytes) of the entry at ns/path after redirects, or None."""
        e = self.resolve(self.find(ns, path))
        if e is None:
            return None
        return e.mimetype, self.blob(e.cluster, e.blob)

    def metadata(self, name):
        e = self.find("M", name)
        if e is None:
            return None
        data = self.content(e)
        return data.decode("utf-8", "replace") if data is not None else None

    def main_page(self):
        """The front page entry (after redirects), or None."""
        if self.main_index != NO_PAGE and self.main_index < self.count:
            e = self.resolve(self.entry(self.main_index))
            if e is not None:
                return e
        e = self.find(self.content_ns, "index") or self.find(self.content_ns, "Main_Page")
        return self.resolve(e)

    def is_article(self, e):
        if e.ns != self.content_ns:
            return False
        target = self.resolve(e)
        return target is not None and target.mimetype.startswith("text/html")

    def title_search(self, text, limit=20):
        """Articles whose title starts with the text. Tries the usual capitalisations, since
        Wikipedia titles are case-sensitive."""
        text = text.strip()
        if not text:
            return []
        tries = [text, text[:1].upper() + text[1:], text.title(), text.lower(),
                 text[:1].upper() + text[1:].lower(), text.upper()]
        seen, out = set(), []
        for t in dict.fromkeys(tries):
            prefix = t.encode("utf-8")
            i = self._bisect(self._title_key, (self.content_ns, prefix), self.title_count)
            checked = 0
            while i < self.title_count and len(out) < limit and checked < limit * 4:
                ns, title = self._title_key(i)
                if ns != self.content_ns or not title.startswith(prefix):
                    break
                (idx,) = struct.unpack_from("<I", self._title_ptrs, 4 * i)
                e = self.entry(idx)
                i += 1
                checked += 1
                if not self.is_article(e):
                    continue
                key = e.title.lower()
                if key in seen:
                    # same title in other capitals ("Greenhouse Gas"): keep the real article
                    if e.redirect is None:
                        out = [e if o.title.lower() == key else o for o in out]
                    continue
                seen.add(key)
                out.append(e)
            if len(out) >= limit:
                break
        # exact matches first, then shorter titles
        low = text.lower()
        out.sort(key=lambda e: (e.title.lower() != low, len(e.title)))
        return out[:limit]

    def random_article(self):
        if self._front is None:
            listing = self.find("X", "listing/titleOrdered/v1") if self.new_layout else None
            data = self.content(listing) if listing else None
            self._front = (struct.unpack("<%dI" % (len(data) // 4), data[:len(data) // 4 * 4])
                           if data else ())
        for _ in range(200):
            if self._front:
                e = self.entry(random.choice(self._front))
            else:
                e = self.entry(random.randrange(self.count))
            if self.is_article(e):
                return self.resolve(e)
        return self.main_page()

    # --- full text ---------------------------------------------------------------------------

    def has_fulltext(self):
        return self._fulltext_db() is not None or self._libzim() is not None

    def _libzim(self):
        """The file opened with libzim, if that's here and the file has an index."""
        if "libzim" not in self._xapian:
            archive = None
            try:
                from libzim.reader import Archive
                archive = Archive(self.path)
                if not archive.has_fulltext_index:
                    archive = None
            except ImportError:
                archive = _Helper.open(self.path)
            except RuntimeError:
                pass
            self._xapian["libzim"] = archive
        return self._xapian["libzim"]

    def _libzim_search(self, text, limit):
        archive = self._libzim()
        if archive is None:
            return []
        if isinstance(archive, _Helper):
            hits = archive.search(text, limit)
        else:
            from libzim.search import Query, Searcher
            hits = Searcher(archive).search(Query().set_query(text)).get_results(0, limit)
        out = []
        for hit in hits:
            path = getattr(hit, "path", hit)  # before libzim 4 it was just the path
            e = self.find(self.content_ns, path)
            if e is None and path[1:2] == "/":  # old files: "A/Minecraft"
                e = self.find(path[0], path[2:])
            if e is not None:
                out.append(e)
        return out

    def _fulltext_db(self):
        if "db" in self._xapian:
            return self._xapian["db"]
        db = None
        try:
            import xapian
        except ImportError:
            xapian = None
        if xapian is not None:
            e = self.find("X", "fulltext/xapian") or self.find("Z", "/fulltextIndex/xapian")
            e = self.resolve(e) if e else None
            off = self._blob_file_offset(e.cluster, e.blob) if e else None
            if off is not None:
                fd = os.open(self.path, os.O_RDONLY)
                os.lseek(fd, off, os.SEEK_SET)
                try:
                    db = xapian.Database(fd)  # xapian keeps and closes the fd
                except Exception:
                    os.close(fd)
                    db = None
        self._xapian["db"] = db
        return db

    def fulltext_search(self, text, limit=30):
        """Articles that mention the words. [] if this file has no index or nothing here reads it."""
        db = self._fulltext_db()
        if not text.strip():
            return []
        if db is None:
            return self._libzim_search(text, limit)
        import xapian
        qp = xapian.QueryParser()
        lang = db.get_metadata("language").decode() if db.get_metadata("language") else ""
        for name in (lang, lang[:2], "english"):  # "eng" isn't a name xapian knows, "en" is
            try:
                qp.set_stemmer(xapian.Stem(name))
                qp.set_stemming_strategy(xapian.QueryParser.STEM_ALL)  # how libzim indexes
                break
            except Exception:
                continue
        qp.set_database(db)
        query = qp.parse_query(text, xapian.QueryParser.FLAG_DEFAULT | xapian.QueryParser.FLAG_PARTIAL)
        enquire = xapian.Enquire(db)
        enquire.set_query(query)
        out = []
        for m in enquire.get_mset(0, limit):
            path = m.document.get_data().decode("utf-8", "replace")
            if len(path) > 2 and path[1] == "/":  # "C/Minecraft" or old "A/Minecraft"
                e = self.find(path[0], path[2:])
            else:
                e = self.find(self.content_ns, path)
            if e is not None:
                out.append(e)
        return out
