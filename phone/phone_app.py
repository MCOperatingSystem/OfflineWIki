# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone app's side of Offline Wikipedia: zim.py reads the file, catalog.py downloads it."""

import html
import json
import os
import re
import threading
import time
import urllib.parse

import catalog
import phone
import zim

if zim._unzstd is None:      # Python on Android has no zstd of its own: the app brings the Java one
    def _unzstd(data):
        from java import jarray, jbyte, jclass
        stream = jclass("com.github.luben.zstd.ZstdInputStream")(jclass("java.io.ByteArrayInputStream")(data))
        out, buf = [], jarray(jbyte)(1 << 18)
        try:
            while (n := stream.read(buf)) > 0:
                out.append(bytes(buf)[:n])
        finally:
            stream.close()
        return b"".join(out)
    zim._unzstd = _unzstd

# What a phone can choose, smallest first: (Kiwix's name, flavour, name, about)
BOOKS = [
    ("wikipedia_en-simple_all", "nopic", "Simple English", "Hundreds of thousands of articles in easy words. Fits any phone."),
    ("wikipedia_en_top", "nopic", "The most read articles", "The tens of thousands of articles people look up most, in full."),
    ("wikipedia_en_all", "mini", "Every article, short", "Every article's first part and info box."),
    ("wikipedia_en_all", "nopic", "Every article, in full", "All of English Wikipedia. Only for phones with a lot of room."),
]
KIWIX = os.environ.get("KIWIX", catalog.LIBRARY)
SETTINGS = os.path.join(phone.files, "settings.json")
_lock = threading.RLock()
_book, _job, _progress, _offers = None, None, None, {}
_look = {"dark": False, "text": 100}


def _load():
    try:
        with open(SETTINGS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


_settings = _load()


def _save():
    with open(SETTINGS + ".new", "w") as f:
        json.dump(_settings, f)
    os.replace(SETTINGS + ".new", SETTINGS)


# ---- where files go -------------------------------------------------------------------------

def _places():
    """{name: folder}: the phone itself, and a memory card when there's one."""
    out = {"phone": phone.files}
    if phone.android():
        for d in list(phone.android().getExternalFilesDirs(None))[1:]:
            if d is not None:
                out["card"] = d.getAbsolutePath()
    return out


def _metered():
    if not phone.android():
        return False
    return bool(phone.android().getSystemService("connectivity").isActiveNetworkMetered())


# ---- the book that's open -------------------------------------------------------------------

def _open(path):
    global _book
    book = zim.ZimFile(path)
    if book.main_page() is None and book.count == 0:
        raise zim.ZimError("This file has no pages in it.")
    old, _book = _book, book
    if old:
        old.close()
    _settings["file"] = path
    _save()


def _about():
    if _book is None:
        return None
    name = os.path.basename(_book.path)
    title = next((b[2] for b in BOOKS if name.replace("en_simple", "en-simple").startswith(f"{b[0]}_{b[1]}_")), None)
    first = _book.main_page()
    return {"file": name, "title": title or _book.metadata("Title") or name, "size": os.path.getsize(_book.path),
            "date": catalog.date_of(name), "main": f"{first.ns}/{first.path}" if first else None}


def start(dark, text):
    look(dark, text)
    if _book is None and _settings.get("file"):
        try:
            _open(_settings["file"])
        except (zim.ZimError, OSError):
            _settings.pop("file")
            _save()
    going = _settings.get("downloading")
    if going and _job is None and not _metered():
        download(**going, sure=True)
    return state()


def state():
    return {"book": _about(), "download": _progress, "places": list(_places())}


def look(dark, text):
    _look.update(dark=dark, text=text)


def search(text):
    if _book is None:
        return []
    return [{"title": e.title, "path": f"{e.ns}/{e.path}"} for e in _book.title_search(text, 40)]


def random():
    e = _book.random_article()
    return f"{e.ns}/{e.path}"


def use(path, name):
    """Opens a file the person picked (it's a copy in the cache: keep it)."""
    try:
        zim.ZimFile(path).close()
    except zim.ZimError as e:
        os.remove(path)
        raise phone.Problem(str(e)) from e
    old = _book.path if _book else None
    to = os.path.join(phone.files, name if name.endswith(".zim") else name + ".zim")
    os.replace(path, to)
    _open(to)
    _drop(old, to)
    return state()


def _drop(old, new):
    if old and os.path.abspath(old) != os.path.abspath(new) and os.path.exists(old):
        os.remove(old)


def remove():
    global _book
    if _book:
        path = _book.path
        _book.close()
        _book = None
        os.remove(path)
    _settings.pop("file", None)
    _save()
    return state()


# ---- pages ----------------------------------------------------------------------------------

STYLE = """html,body{{max-width:100%!important;margin:0!important;overflow-wrap:break-word;overflow-x:hidden}}
body{{padding:12px 16px 32px!important;font-size:{text}%!important;line-height:1.55;box-sizing:border-box;font-family:Roboto,system-ui,sans-serif!important}}
img,video{{max-width:100%;height:auto}} pre{{white-space:pre-wrap}} h1{{font-size:1.65em;line-height:1.2}}
.mcos-wide{{overflow-x:auto;max-width:100%}} a{{-webkit-tap-highlight-color:transparent}}
"""
DARK = """html{background:#f4f0eb!important;filter:invert(1) hue-rotate(180deg)} body{background:#f4f0eb!important;color:#1b1f24!important}
img,video{filter:invert(1) hue-rotate(180deg)} a{color:#1d5fae!important}
"""
# (nothing a page asks for comes from the internet, and pages run no scripts)
RULES = ("<meta http-equiv='Content-Security-Policy' content=\"default-src 'self' data:; style-src 'self' 'unsafe-inline' data:; "
         "script-src 'none'\"><style>")


def _page(body):
    style = STYLE.format(text=_look["text"]) + (DARK if _look["dark"] else "")
    head = (RULES + style + "</style>").encode()
    m = re.search(rb"</head\s*>|<body", body, re.I)
    return body[:m.start()] + head + body[m.start():] if m else head + body


def _message(title, text):
    return "text/html", _page(f"<html><head></head><body><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p></body></html>".encode())


def serve(path, query):
    kind, _, rest = path.partition("/")
    if kind != "w" or _book is None:
        return None
    ns, _, name = rest.partition("/")
    try:
        got = _book.get(ns, name)
    except zim.ZimError as e:
        return _message("This page can't be shown", str(e))
    if got is None:
        if name.endswith((".css", ".js", ".png", ".svg", ".webp", ".jpg")):
            return None
        return _message(urllib.parse.unquote(name).replace("_", " "), "This article isn't in your copy of Wikipedia.")
    mime, data = got
    return (mime, _page(bytes(data))) if mime.startswith("text/html") else (mime.split(";")[0] or "application/octet-stream", data)


# ---- getting one ----------------------------------------------------------------------------

def books():
    """What Kiwix has now, with sizes and whether they fit."""
    found, wrong = {}, None

    def get(name):
        nonlocal wrong
        try:
            page = catalog._get(f"{KIWIX}/catalog/v2/entries?name={name}&count=20")
            found[name] = catalog.parse_catalog(page)
            if not found[name]:
                near = catalog._get(f"{KIWIX}/catalog/v2/entries?category=wikipedia&q=simple&count=20")
                print("Kiwix has no", name, "but", b" ".join(re.findall(rb"<name>[^<]*|<flavour>[^<]*|<link[^>]*zim[^>]*>", page or near) or [near])[:1500])
        except catalog.NetError as e:
            wrong = str(e)
        except Exception:  # noqa: BLE001 (an XML error)
            wrong = "Kiwix's library sent something odd. Try again later."
    work = [threading.Thread(target=get, args=(n,)) for n in dict.fromkeys(b[0] for b in BOOKS)]
    [t.start() for t in work]
    [t.join() for t in work]
    out = []
    for name, flavour, title, about in BOOKS:
        o = found.get(name, {}).get(flavour)
        if not o:
            continue
        _offers[o.filename] = o
        places = {k: {"free": catalog.free_space(d), "fits": catalog.space_problem(d, o.size - _part(o, d)) is None} for k, d in _places().items()}
        out.append({"id": o.filename, "title": title, "about": about, "size": o.size, "date": o.date, "places": places,
                    "part": any(_part(o, d) for d in _places().values())})
    if not out:
        raise phone.Problem(wrong or "Kiwix's library has no English Wikipedia right now. Try again later.")
    return out


def _part(offer, folder):
    try:
        return os.path.getsize(os.path.join(folder, offer.filename + ".part"))
    except OSError:
        return 0


def update():
    """A newer edition of the open book, or None. Asks Kiwix once a day at most."""
    b = _about()
    if not b or not b["date"] or _job or time.time() - _settings.get("checked", 0) < 86400 or _metered():
        return None
    _settings["checked"] = time.time()
    _save()
    try:
        return next((o for o in books() if o["id"].rsplit("_", 1)[0] == b["file"].rsplit("_", 1)[0] and o["date"] > b["date"]), None)
    except phone.Problem:
        return None


def download(id, place, sure=False, offer=None):
    """Starts one. Answers {"ask": size} on mobile data, so the person can wait for Wi-Fi."""
    global _job
    o = _offers.get(id) or catalog.Offer(*offer)
    folder = _places().get(place) or phone.files
    if not sure and _metered():
        return {"ask": o.size}
    problem = catalog.space_problem(folder, max(0, o.size - _part(o, folder)))
    if problem:
        raise phone.Problem(problem.split(", or pick")[0].replace("that drive", "your phone" if place == "phone" else "your memory card").rstrip(".") + ".")
    _stop()
    _settings["downloading"] = {"id": id, "place": place, "offer": [o.flavour, o.date, o.size, o.meta4]}
    _save()
    _job = catalog.Download(o, folder, _tell)
    if KIWIX.startswith("http://"):       # (the tests' little Kiwix)
        catalog.DIRECT = KIWIX + "/"
    _tell(_part(o, folder), o.size, 0, "Starting…")
    threading.Thread(target=_run, args=(_job, folder), daemon=True).start()
    return {}


def _tell(done, total, speed, note):
    global _progress
    _progress = {"done": done, "total": total, "note": note, "speed": speed, "left": (total - done) / speed if speed else None}
    phone.busy("Checking Wikipedia" if note.startswith("Checking") else "Downloading Wikipedia", done / total if total else None)
    phone.emit("download", _progress)


def _run(job, folder):
    global _job, _progress
    wrong = ""
    try:
        path = job.run()
        old = _book.path if _book else None
        _open(path)
        _drop(old, path)
    except catalog.Stopped:
        pass
    except catalog.NetError as e:
        wrong = str(e)
    except zim.ZimError:
        wrong = "The download finished but the file can't be read. Download it again."
    except OSError as e:
        wrong = str(e) if e.errno is None else f"Couldn't save the download: {e.strerror}."
    except Exception as e:  # noqa: BLE001 (never stay on "Downloading")
        wrong = f"The download stopped because of an error: {e}"
    with _lock:
        if _job is not job:
            return
        _job = _progress = None
        _settings.pop("downloading", None)
        _save()
    phone.busy(None)
    phone.emit("over", {"wrong": wrong, **state()})


def _stop():
    global _job
    if _job:
        _job.stop = True
        _job = None


def pause():
    """What's there stays: Download carries on from it."""
    if _job:
        _job.stop = True


def forget():
    """Throws a half download away."""
    for d in _places().values():
        for f in os.listdir(d):
            if f.endswith(".zim.part"):
                os.remove(os.path.join(d, f))
