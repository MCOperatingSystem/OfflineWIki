# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the newest English Wikipedia .zim files in Kiwix's library and downloads them.

No Qt here, so it can be tested on its own.
"""
import hashlib
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

# (library.kiwix.org sends programs on to this address, and may lose the question on the way)
LIBRARY = "https://opds.library.kiwix.org"
CATALOG = LIBRARY + "/catalog/v2/entries?lang=eng&name=wikipedia_en_all&count=20"
DIRECT = "https://download.kiwix.org/zim/wikipedia/"
AGENT = "OfflineWikipedia/1 (MC OS)"

# What the app offers, best first. Kiwix's names for them are the "flavour".
EDITIONS = {
    "nopic": ("Full articles, no pictures",
              "Every English Wikipedia article in full, with tables and links, without pictures."),
    "mini": ("Short articles, no pictures",
             "Every article, but only its first part and info box. Much smaller."),
}

NS = {"a": "http://www.w3.org/2005/Atom", "dc": "http://purl.org/dc/terms/"}
ML = "{urn:ietf:params:xml:ns:metalink}"
FREE_SPACE_SPARE = 1 << 30  # keep 1 GB free after a download


class Offer:
    """One downloadable file from the catalog."""

    def __init__(self, flavour, date, size, meta4):
        self.flavour = flavour
        self.date = date  # "2026-06"
        self.size = size
        self.meta4 = meta4
        self.filename = meta4.rsplit("/", 1)[-1].removesuffix(".meta4")

    @property
    def url(self):
        return DIRECT + self.filename

    def __repr__(self):
        return f"Offer({self.filename}, {self.size})"


class NetError(Exception):
    """A plain-English network problem."""


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, OSError) as e:
        raise NetError("Can't reach Kiwix's library. Check that you're online.") from e


def parse_catalog(xml_bytes):
    """{flavour: Offer} from Kiwix's OPDS feed, newest per flavour."""
    root = ET.fromstring(xml_bytes)
    out = {}
    for entry in root.findall("a:entry", NS):
        flavour = (entry.findtext("a:flavour", "", NS) or "").strip()
        for link in entry.findall("a:link", NS):
            href = link.get("href", "")
            # (the address is the file's own or its list of mirrors, .meta4)
            m = re.search(r"^(.*_(\d{4}-\d{2}[a-z]?)\.zim)(\.meta4)?([?#].*)?$", href)
            if m and "acquisition" in link.get("rel", ""):
                offer = Offer(flavour, m.group(2), int(link.get("length") or 0), m.group(1) + ".meta4")
                if flavour not in out or offer.date > out[flavour].date:
                    out[flavour] = offer
    return out


def fetch_catalog():
    try:
        return parse_catalog(_get(CATALOG))
    except ET.ParseError as e:
        raise NetError("Kiwix's library sent something odd. Try again later.") from e


def parse_meta4(xml_bytes):
    """(sha256 or None, [mirror urls], size or 0) from a .meta4 file."""
    root = ET.fromstring(xml_bytes)
    sha, urls, size = None, [], 0
    for f in root.iter(ML + "file"):
        text = (f.findtext(ML + "size") or "").strip()
        if text.isdigit():
            size = int(text)
        for h in f.iter(ML + "hash"):
            if h.get("type") == "sha-256":
                sha = (h.text or "").strip().lower()
        for u in sorted(f.iter(ML + "url"), key=lambda u: int(u.get("priority") or 99)):
            if (u.text or "").startswith("https://"):
                urls.append(u.text.strip())
    return sha, urls, size


def _range_total(value):
    """N from a Content-Range header like "bytes 0-9/N" or "bytes */N", else None."""
    m = re.search(r"/(\d+)\s*$", value or "")
    return int(m.group(1)) if m else None


def date_of(path):
    """"2026-06" from a Kiwix file name, or None."""
    m = re.search(r"_(\d{4}-\d{2}[a-z]?)\.zim$", os.path.basename(path))
    return m.group(1) if m else None


def human(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("bytes", "KB") else f"{n:.1f} {unit}"
        n /= 1000


def free_space(folder):
    while folder and not os.path.isdir(folder):
        folder = os.path.dirname(folder)
    return shutil.disk_usage(folder or "/").free


def space_problem(folder, needed):
    """A plain sentence if the folder's drive can't fit `needed` more bytes, else None."""
    free = free_space(folder)
    if free - needed >= FREE_SPACE_SPARE:
        return None
    return (f"Not enough room: this needs {human(needed + FREE_SPACE_SPARE)} free "
            f"but that drive has {human(free)}. Free up space, or pick a folder on a bigger drive.")


class Stopped(Exception):
    pass


class Download:
    """Downloads one Offer into folder, resuming from FILE.part. Call run() in a thread.

    report(done, total, speed, note) is called about twice a second. note is "" or a
    plain sentence (waiting for the internet, checking the file...).
    """

    def __init__(self, offer, folder, report=lambda *a: None, check_sha=True):
        self.offer = offer
        self.folder = folder
        self.report = report
        self.check_sha = check_sha
        self.target = os.path.join(folder, offer.filename)
        self.part = self.target + ".part"
        self.stop = False
        self.total = offer.size

    def _sleep(self, seconds, note):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stop:
                raise Stopped()
            left = int(end - time.monotonic()) + 1
            self.report(self._done(), self.total, 0, note.format(left))
            time.sleep(0.25)

    def _done(self):
        try:
            return os.path.getsize(self.part)
        except OSError:
            return 0

    def run(self):
        """Returns the finished file's path. Raises Stopped, or NetError/OSError with a plain message."""
        os.makedirs(self.folder, exist_ok=True)
        sha, urls, size = None, [], 0
        tries = 0
        while True:
            try:
                sha, urls, size = parse_meta4(_get(self.offer.meta4))
                break
            except (NetError, ET.ParseError):
                tries += 1
                if tries >= 3:
                    break  # the direct link still works without the mirror list
                self._sleep(5, "Can't reach Kiwix. Trying again in {} s…")
        urls = [self.offer.url] + [u for u in urls if u != self.offer.url]
        # The catalog's size is only roughly right; the file's own size (from the .meta4
        # or the server) decides when the download is done.
        self.total = size or self.offer.size
        problem = space_problem(self.folder, max(0, self.total - self._done()))
        if problem:
            raise OSError(problem)
        wait, which = 5, 0
        while True:
            if self.stop:
                raise Stopped()
            try:
                if self._fetch(urls[which % len(urls)]):
                    break
                wait = 5
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
                    raise OSError("The drive got full while downloading. Free up space and press Resume.") from e
                which += 1
                self._sleep(wait, "No connection to the download server. Trying again in {} s…")
                wait = min(wait * 2, 60)
        if self.check_sha and sha:
            self._verify(sha, self.total)
        os.replace(self.part, self.target)
        return self.target

    def _fetch(self, url):
        """Downloads from where the .part file ends. True once the whole file is there."""
        start = self._done()
        headers = {"User-Agent": AGENT}
        if start:
            headers["Range"] = f"bytes={start}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            if e.code != 416:
                raise
            # "nothing after that point": the .part file already holds the whole file
            real = _range_total(e.headers.get("Content-Range"))
            if real is None or real == start:
                self.total = start
                return True
            if real < start:  # longer than the real file: start over
                os.remove(self.part)
            raise
        with r:
            if start and r.status != 206:
                start = 0  # server ignored the resume request: start over
            length = r.headers.get("Content-Length")
            real = (_range_total(r.headers.get("Content-Range")) if r.status == 206
                    else int(length) if length and length.isdigit() else None)
            if real:
                self.total = real
            mode = "ab" if start else "wb"
            with open(self.part, mode) as out:
                done = start
                last, last_done = time.monotonic(), done
                speed = 0
                while True:
                    if self.stop:
                        raise Stopped()
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if now - last >= 0.5:
                        step = (done - last_done) / (now - last)
                        speed = step * 0.3 + speed * 0.7 if speed else step
                        last, last_done = now, done
                        self.report(done, self.total, speed, "")
        done = self._done()
        if real is not None:
            if done > real:
                os.remove(self.part)
                raise OSError("The download came out the wrong size")
            return done == real
        # the server didn't say how big the file is: the connection ending is the end
        return done > 0

    def _verify(self, sha, total):
        h = hashlib.sha256()
        done = 0
        with open(self.part, "rb") as f:
            while chunk := f.read(8 << 20):
                if self.stop:
                    raise Stopped()
                h.update(chunk)
                done += len(chunk)
                self.report(done, total, 0, "Checking the download is complete and undamaged…")
        if h.hexdigest() != sha:
            os.remove(self.part)
            raise OSError("The download got damaged on the way. Press Download to fetch it again.")
