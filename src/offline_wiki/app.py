# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline Wikipedia's window: download English Wikipedia once, then read it with no internet."""
import html
import json
import os
import sys
import threading
import time
import urllib.parse

from PyQt6.QtCore import (QBuffer, QByteArray, QObject, QStringListModel, Qt, QTimer, QUrl,
                          pyqtSignal)
from PyQt6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PyQt6.QtWidgets import (QApplication, QCompleter, QFileDialog, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar,
                             QPushButton, QRadioButton, QSizePolicy, QStackedWidget, QToolBar, QVBoxLayout,
                             QWidget)
from PyQt6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
                                   QWebEngineUrlRequestInterceptor,
                                   QWebEngineUrlRequestJob, QWebEngineUrlScheme,
                                   QWebEngineUrlSchemeHandler)
from PyQt6.QtWebEngineWidgets import QWebEngineView

from . import catalog
from .dark_mode import apply_color_scheme, is_dark
from .zim import ZimError, ZimFile

APP = "offline-wiki"
SCHEME = b"zim"
HOST = "wiki"
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), APP)
DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), APP)
SETTINGS = os.path.join(CONFIG, "settings.json")
UPDATE_EVERY = 24 * 3600


def load_settings():
    try:
        with open(SETTINGS) as f:
            s = json.load(f)
            return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(s):
    os.makedirs(CONFIG, exist_ok=True)
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS)


def register_scheme():
    """Must run before QApplication is made."""
    s = QWebEngineUrlScheme(SCHEME)
    s.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    s.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.LocalAccessAllowed)
    QWebEngineUrlScheme.registerScheme(s)


def page_url(e):
    return QUrl(f"zim://{HOST}/{e.ns}/" + urllib.parse.quote(e.path, safe="/"))


PAGE_STYLE = """
body { font-family: sans-serif; max-width: 52em; margin: 2em auto; padding: 0 1em; line-height: 1.5; }
a { color: #3366cc; text-decoration: none; } a:hover { text-decoration: underline; }
li { margin: .3em 0; } h2 { font-size: 1.1em; margin-top: 1.6em; color: #555; }
.none { color: #777; }
"""


class ZimSchemeHandler(QWebEngineUrlSchemeHandler):
    """Serves zim://wiki/NS/PATH from the open .zim file, and zim://wiki/_app/search?q=…"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def requestStarted(self, job: QWebEngineUrlRequestJob):
        url = job.requestUrl()
        path = url.path(QUrl.ComponentFormattingOption.FullyDecoded).lstrip("/")
        zim = self.window.zim
        try:
            if path == "_app/search":
                q = urllib.parse.parse_qs(url.query(QUrl.ComponentFormattingOption.FullyEncoded)).get("q", [""])[0]
                return self._reply(job, "text/html", self.window.search_page(q).encode())
            if zim is None:
                return job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            ns, _, rest = path.partition("/")
            got = zim.get(ns, rest)
            if got is None and ns == zim.content_ns and not rest.endswith((".css", ".js")):
                return self._reply(job, "text/html", self.window.missing_page(rest).encode())
            if got is None:
                return job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            mime, data = got
            self._reply(job, mime.split(";")[0] or "application/octet-stream", data)
        except ZimError as e:
            self._reply(job, "text/html", self.window.message_page("This page can't be shown", str(e)).encode())

    def _reply(self, job, mime, data):
        buf = QBuffer(parent=job)
        buf.setData(QByteArray(data))
        buf.open(QBuffer.OpenModeFlag.ReadOnly)
        job.reply(mime.encode(), buf)


class OfflineOnly(QWebEngineUrlRequestInterceptor):
    """Nothing inside the reader goes to the internet: pages are read from the file only."""

    def interceptRequest(self, info):
        if info.requestUrl().scheme() not in ("zim", "data", "blob"):
            info.block(True)


class WikiPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if url.scheme() in ("http", "https", "mailto"):
            # links out of Wikipedia (sources, other sites) open in the normal browser
            if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class DownloadWorker(QObject):
    progress = pyqtSignal(float, float, float, str)
    finished = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(self, offer, folder):
        super().__init__()
        self.job = catalog.Download(offer, folder, self.progress.emit)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.job.stop = True

    def _run(self):
        try:
            self.finished.emit(self.job.run())
        except catalog.Stopped:
            self.stopped.emit()
        except (OSError, catalog.NetError) as e:
            msg = str(e) if isinstance(e, catalog.NetError) or e.errno is None else \
                f"Couldn't save the download: {e.strerror}. Check the folder and free space."
            self.failed.emit(msg)
        except Exception as e:  # never leave the window stuck on "Downloading"
            self.failed.emit(f"The download stopped because of an error: {e}")


class CatalogWorker(QObject):
    done = pyqtSignal(object, str)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.done.emit(catalog.fetch_catalog(), "")
        except catalog.NetError as e:
            self.done.emit(None, str(e))
        except Exception as e:
            self.done.emit(None, f"Couldn't read Kiwix's list of files: {e}")


def eta(seconds):
    if seconds <= 0 or seconds > 30 * 86400:
        return ""
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    return f"about {h} h {m} min left" if h else f"about {max(m, 1)} min left"


class GetWikipedia(QWidget):
    """First run (and later downloads): pick an edition and a folder, then download."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.offers = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 30, 40, 30)
        title = QLabel("<h1>Wikipedia, with no internet</h1>")
        lay.addWidget(title)
        self.intro = QLabel("Download English Wikipedia once. After that every article opens "
                            "instantly, even with no internet. It comes packed small and has no pictures.")
        self.intro.setWordWrap(True)
        lay.addWidget(self.intro)
        self.choices = {}
        for flavour, (name, desc) in catalog.EDITIONS.items():
            b = QRadioButton(name)
            b.setStyleSheet("font-weight: bold; margin-top: 12px")
            d = QLabel(desc)
            d.setWordWrap(True)
            d.setStyleSheet("margin-left: 26px; color: palette(placeholder-text)")
            lay.addWidget(b)
            lay.addWidget(d)
            self.choices[flavour] = (b, name)
        self.choices["nopic"][0].setChecked(True)

        row = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        row.addWidget(self.folder_label, 1)
        pick = QPushButton("Choose another folder…")
        pick.clicked.connect(self.pick_folder)
        row.addWidget(pick)
        lay.addSpacing(16)
        lay.addLayout(row)
        self.space = QLabel()
        self.space.setWordWrap(True)
        lay.addWidget(self.space)

        self.status = QLabel("Looking up the newest Wikipedia…")
        self.status.setWordWrap(True)
        lay.addSpacing(10)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        lay.addWidget(self.bar)

        buttons = QHBoxLayout()
        self.go = QPushButton("Download")
        self.go.setDefault(True)
        self.go.setEnabled(False)
        self.go.setMinimumHeight(36)
        self.go.clicked.connect(self.start_or_pause)
        buttons.addWidget(self.go)
        self.retry = QPushButton("Try again")
        self.retry.clicked.connect(self.window.load_catalog)
        self.retry.hide()
        buttons.addWidget(self.retry)
        buttons.addStretch(1)
        have = QPushButton("I already have a .zim file…")
        have.clicked.connect(self.window.open_file_dialog)
        buttons.addWidget(have)
        self.back = QPushButton("Back to reading")
        self.back.clicked.connect(self.window.show_reader)
        buttons.addWidget(self.back)
        lay.addLayout(buttons)
        lay.addStretch(1)
        for b, _ in self.choices.values():
            b.toggled.connect(self.update_space)
        self.update_folder()

    def flavour(self):
        return next(f for f, (b, _) in self.choices.items() if b.isChecked())

    def folder(self):
        return self.window.settings.get("folder") or DATA

    def update_folder(self):
        self.folder_label.setText(f"Saves to: <b>{html.escape(self.folder())}</b>")
        self.update_space()

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Where should Wikipedia be saved?", self.folder())
        if d:
            if not os.access(d, os.W_OK):
                QMessageBox.warning(self, "Can't use that folder",
                                    "This app isn't allowed to save in that folder. Pick another one.")
                return
            self.window.settings["folder"] = d
            save_settings(self.window.settings)
            self.update_folder()

    def set_offers(self, offers, error=""):
        self.offers = offers or {}
        for flavour, (b, name) in self.choices.items():
            o = self.offers.get(flavour)
            b.setText(f"{name}  —  {catalog.human(o.size)}, from {o.date}" if o else name)
            b.setEnabled(o is not None)
        self.retry.setVisible(bool(error))
        if error:
            self.status.setText(error)
        elif not self.offers:
            self.status.setText("Kiwix's library has no English Wikipedia right now. Try again later.")
            self.retry.show()
        else:
            if not self.choices[self.flavour()][0].isEnabled():
                next(b for b, _ in self.choices.values() if b.isEnabled()).setChecked(True)
            self.status.setText("")
        self.update_space()
        self.update_buttons()

    def update_space(self):
        o = self.offers.get(self.flavour()) if self.offers else None
        if not o:
            self.space.setText("")
            return
        part = os.path.join(self.folder(), o.filename + ".part")
        have = os.path.getsize(part) if os.path.exists(part) else 0
        problem = catalog.space_problem(self.folder(), o.size - have)
        self.space.setText(f"<span style='color:#c0392b'>{html.escape(problem)}</span>" if problem else
                           f"Free space on that drive: {catalog.human(catalog.free_space(self.folder()))}")
        self.update_buttons()

    def update_buttons(self):
        w = self.window
        downloading = w.download is not None
        o = self.offers.get(self.flavour()) if self.offers else None
        for b, _ in self.choices.values():
            b.setEnabled(not downloading and bool(self.offers.get(next(
                f for f, (bb, _) in self.choices.items() if bb is b))))
        if downloading:
            self.go.setText("Pause")
            self.go.setEnabled(True)
        else:
            part = o and os.path.exists(os.path.join(self.folder(), o.filename + ".part"))
            self.go.setText("Resume download" if part else "Download")
            self.go.setEnabled(bool(o))
        self.back.setVisible(w.zim is not None)

    def start_or_pause(self):
        if self.window.download is not None:
            self.window.stop_download()
        else:
            o = self.offers.get(self.flavour())
            if o:
                self.window.start_download(o, self.folder())

    def show_progress(self, done, total, speed, note):
        self.bar.show()
        self.bar.setValue(int(done / total * 1000) if total else 0)
        if note:
            self.status.setText(note)
        else:
            left = eta((total - done) / speed) if speed > 0 else ""
            self.status.setText(f"Downloading… {catalog.human(done)} of {catalog.human(total)}"
                                f"  ({catalog.human(speed)}/s{', ' + left if left else ''}).  "
                                "You can close the app: it carries on from here next time.")


class Reader(QWidget):
    def __init__(self, window, profile):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.banner = QFrame()
        self.banner.setStyleSheet("QFrame { background: palette(alternate-base); }")
        b = QHBoxLayout(self.banner)
        b.setContentsMargins(10, 6, 10, 6)
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        b.addWidget(self.banner_text, 1)
        self.banner_button = QPushButton()
        b.addWidget(self.banner_button)
        close = QPushButton("Not now")
        close.clicked.connect(self.banner.hide)
        b.addWidget(close)
        self.banner.hide()
        lay.addWidget(self.banner)
        self.view = QWebEngineView()
        self.view.setPage(WikiPage(profile, self.view))
        if is_dark(QApplication.instance()):  # articles go dark with the app
            dark = getattr(QWebEngineSettings.WebAttribute, "ForceDarkMode", None)  # Qt 6.7+
            if dark is not None:
                self.view.settings().setAttribute(dark, True)
        lay.addWidget(self.view, 1)


class Window(QMainWindow):
    def __init__(self, open_path=None):
        super().__init__()
        self.setWindowTitle("Offline Wikipedia")
        self.resize(1100, 800)
        self.settings = load_settings()
        self.zim = None
        self.download = None
        self.download_offer = None
        self.offers = None
        self.closing = False

        self.profile = QWebEngineProfile(self)  # off the record: no cache or cookies on disk
        self.handler = ZimSchemeHandler(self)
        self.profile.installUrlSchemeHandler(SCHEME, self.handler)
        self.interceptor = OfflineOnly(self)
        self.profile.setUrlRequestInterceptor(self.interceptor)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.getter = GetWikipedia(self)
        self.reader = Reader(self, self.profile)
        self.stack.addWidget(self.getter)
        self.stack.addWidget(self.reader)
        self.view = self.reader.view
        self.view.titleChanged.connect(lambda t: self.setWindowTitle(f"{t} – Offline Wikipedia" if t else "Offline Wikipedia"))
        self.make_toolbar()

        self.catalog_worker = None
        self.load_catalog()
        path = open_path or self.settings.get("file")
        if path and self.open_zim(path, quiet=open_path is None):
            self.show_reader()
        else:
            self.show_getter()
        # carry on with a download that was going when the app was closed
        pending = self.settings.get("downloading")
        if isinstance(pending, dict) and pending.get("meta4"):
            o = catalog.Offer(pending.get("flavour", ""), pending.get("date", ""),
                              int(pending.get("size") or 0), pending["meta4"])
            QTimer.singleShot(500, lambda: self.start_download(o, pending.get("folder") or DATA))

    # --- toolbar ---------------------------------------------------------------------------

    def make_toolbar(self):
        tb = QToolBar("Navigation")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.toolbar = tb
        for text, icon, key, slot in (
                ("Back", "go-previous", QKeySequence.StandardKey.Back, self.view.back),
                ("Forward", "go-next", QKeySequence.StandardKey.Forward, self.view.forward),
                ("Front page", "go-home", None, self.go_home),
                ("Random article", "media-playlist-shuffle", None, self.go_random)):
            a = QAction(text, self)
            ic = QIcon.fromTheme(icon)
            if not ic.isNull():
                a.setIcon(ic)
            if key is not None:
                a.setShortcut(key)
            a.triggered.connect(slot)
            tb.addAction(a)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search Wikipedia…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(320)
        self.search.returnPressed.connect(self.do_search)
        self.suggestions = QStringListModel(self)
        comp = QCompleter(self.suggestions, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        comp.activated.connect(self.open_title)
        self.search.setCompleter(comp)
        self.search.textEdited.connect(self.suggest)
        tb.addWidget(self.search)
        focus = QAction(self)
        focus.setShortcuts([QKeySequence("Ctrl+L"), QKeySequence("Ctrl+K")])
        focus.triggered.connect(lambda: (self.search.setFocus(), self.search.selectAll()))
        self.addAction(focus)

        find = QAction("Find on this page", self)
        find.setShortcut(QKeySequence.StandardKey.Find)
        find.triggered.connect(self.find_in_page)
        self.addAction(find)
        for key, step in (("Ctrl++", 0.1), ("Ctrl+=", 0.1), ("Ctrl+-", -0.1)):
            a = QAction(self)
            a.setShortcut(QKeySequence(key))
            a.triggered.connect(lambda _=False, s=step: self.view.setZoomFactor(max(0.5, min(3, self.view.zoomFactor() + s))))
            self.addAction(a)
        z0 = QAction(self)
        z0.setShortcut(QKeySequence("Ctrl+0"))
        z0.triggered.connect(lambda: self.view.setZoomFactor(1))
        self.addAction(z0)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        self.dl_label = QLabel()
        tb.addWidget(self.dl_label)
        manage = QAction("Download / update…", self)
        manage.triggered.connect(self.show_getter)
        tb.addAction(manage)
        openf = QAction("Open file…", self)
        openf.setShortcut(QKeySequence.StandardKey.Open)
        openf.triggered.connect(self.open_file_dialog)
        tb.addAction(openf)

    # --- the file --------------------------------------------------------------------------

    def open_zim(self, path, quiet=False):
        try:
            z = ZimFile(path)
            if z.main_page() is None and z.count == 0:
                raise ZimError("This file has no pages in it.")
        except ZimError as e:
            if not quiet:
                QMessageBox.warning(self, "Can't open that file", str(e))
            return False
        if self.zim is not None:
            self.zim.close()
        self.zim = z
        self.settings["file"] = os.path.abspath(path)
        save_settings(self.settings)
        self.go_home()
        self.check_update_banner()
        return True

    def open_file_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open a Wikipedia file", self.getter.folder(),
                                              "Kiwix files (*.zim);;All files (*)")
        if path and self.open_zim(path):
            self.show_reader()

    def show_reader(self):
        if self.zim is None:
            return self.show_getter()
        self.stack.setCurrentWidget(self.reader)
        self.toolbar.setVisible(True)
        self.search.setFocus()

    def show_getter(self):
        self.getter.update_folder()
        self.getter.update_buttons()
        self.stack.setCurrentWidget(self.getter)
        self.toolbar.setVisible(self.zim is not None)

    # --- pages -----------------------------------------------------------------------------

    def go_home(self):
        if self.zim is None:
            return
        e = self.zim.main_page()
        if e is None:
            e = self.zim.random_article()
        if e is not None:
            self.view.load(page_url(e))

    def go_random(self):
        if self.zim is not None:
            e = self.zim.random_article()
            if e is not None:
                self.view.load(page_url(e))

    def suggest(self, text):
        if self.zim is None or len(text.strip()) < 2:
            self.suggestions.setStringList([])
            return
        try:
            self.suggestions.setStringList([e.title for e in self.zim.title_search(text, 12)])
        except ZimError:
            self.suggestions.setStringList([])

    def open_title(self, title):
        hits = [e for e in self.zim.title_search(title, 5) if e.title == title] if self.zim else []
        if hits:
            self.view.load(page_url(hits[0]))
        else:
            self.do_search()

    def do_search(self):
        text = self.search.text().strip()
        if not text or self.zim is None:
            return
        self.search.completer().popup().hide()
        # a title typed exactly (in any capitalisation) opens straight away
        exact = [e for e in self.zim.title_search(text, 5) if e.title.lower() == text.lower()]
        if exact:
            self.view.load(page_url(exact[0]))
        else:
            self.view.load(QUrl(f"zim://{HOST}/_app/search?q=" + urllib.parse.quote(text)))
        self.view.setFocus()

    def find_in_page(self):
        from PyQt6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "Find on this page", "Find:")
        if ok and text:
            self.view.findText(text)

    def search_page(self, q):
        q = q.strip()
        if self.zim is None:
            return self.message_page("No Wikipedia yet", "Download Wikipedia first.")
        titles = self.zim.title_search(q, 20)
        full = self.zim.fulltext_search(q, 40)
        shown = {e.title for e in titles}
        full = [e for e in full if e.title not in shown]
        def items(entries):
            return "".join(f'<li><a href="{page_url(e).toString(QUrl.ComponentFormattingOption.FullyEncoded)}">'
                           f"{html.escape(e.title)}</a></li>" for e in entries)
        body = f"<h1>Search: {html.escape(q)}</h1>"
        if titles:
            body += f"<h2>Titles</h2><ul>{items(titles)}</ul>"
        if full:
            body += f"<h2>Articles that mention it</h2><ul>{items(full)}</ul>"
        if not titles and not full:
            body += '<p class="none">Nothing found. Check the spelling, or try fewer words.</p>'
            if not self.zim.has_fulltext():
                body += ('<p class="none">Only article titles can be searched right now '
                         "(the search-inside-articles part is missing).</p>")
        return self._page(f"Search: {q}", body)

    def missing_page(self, path):
        name = path.replace("_", " ")
        q = urllib.parse.quote(name)
        return self._page(name, f"<h1>{html.escape(name)}</h1><p>This article isn't in your copy of "
                                f"Wikipedia.</p><p><a href='zim://{HOST}/_app/search?q={q}'>Search for "
                                f"“{html.escape(name)}”</a></p>")

    def message_page(self, title, text):
        return self._page(title, f"<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>")

    def _page(self, title, body):
        return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
                f"<style>{PAGE_STYLE}</style></head><body>{body}</body></html>")

    # --- downloads and updates ----------------------------------------------------------

    def load_catalog(self):
        self.getter.retry.hide()
        self.getter.status.setText("Looking up the newest Wikipedia…")
        self.catalog_worker = CatalogWorker()
        self.catalog_worker.done.connect(self.got_catalog)
        self.catalog_worker.start()

    def got_catalog(self, offers, error):
        self.offers = offers
        if offers:
            self.settings["last_check"] = time.time()
            save_settings(self.settings)
        if self.download is None:
            self.getter.set_offers(offers, error)
        else:
            self.getter.offers = offers or self.getter.offers
        self.check_update_banner()

    def installed_flavour(self):
        if self.zim is None:
            return None
        name = os.path.basename(self.zim.path)
        for f in catalog.EDITIONS:
            if f"_{f}_" in name:
                return f
        return None

    def check_update_banner(self):
        flavour = self.installed_flavour()
        if not self.offers or flavour is None or self.download is not None:
            return
        o = self.offers.get(flavour)
        have = catalog.date_of(self.zim.path)
        if not o or not have or o.date <= have:
            return
        if self.settings.get("skipped_update") == o.filename:
            return
        r = self.reader
        r.banner_text.setText(f"A newer Wikipedia is out (from {o.date}, yours is from {have}). "
                              f"It's a {catalog.human(o.size)} download; you can keep reading while it comes.")
        r.banner_button.setText("Update")
        try:
            r.banner_button.clicked.disconnect()
        except TypeError:
            pass
        r.banner_button.clicked.connect(lambda: self.start_update(o))
        r.banner.show()

    def start_update(self, offer):
        self.reader.banner.hide()
        folder = os.path.dirname(self.zim.path)
        if not os.access(folder, os.W_OK):
            folder = self.getter.folder()
        problem = catalog.space_problem(folder, offer.size)
        if problem:
            QMessageBox.warning(self, "Not enough room for the update",
                                problem + "\n\nThe old copy is deleted once the new one is ready, "
                                "so both need room for a while.")
            return
        self.start_download(offer, folder)

    def start_download(self, offer, folder):
        if self.download is not None:
            return
        problem = catalog.space_problem(folder, max(0, offer.size - self._part_size(offer, folder)))
        if problem:
            self.getter.status.setText(problem)
            if self.zim is None:
                self.show_getter()
            return
        self.download_offer = offer
        self.settings["downloading"] = {"meta4": offer.meta4, "flavour": offer.flavour, "date": offer.date,
                                        "size": offer.size, "folder": folder}
        save_settings(self.settings)
        w = DownloadWorker(offer, folder)
        w.progress.connect(self.on_progress)
        w.finished.connect(self.on_downloaded)
        w.failed.connect(self.on_download_failed)
        w.stopped.connect(self.on_download_stopped)
        self.download = w
        w.start()
        self.getter.update_buttons()
        self.getter.status.setText("Starting the download…")
        self.dl_label.setText("Downloading Wikipedia…  ")

    def _part_size(self, offer, folder):
        p = os.path.join(folder, offer.filename + ".part")
        return os.path.getsize(p) if os.path.exists(p) else 0

    def stop_download(self):
        if self.download is not None:
            self.download.stop()

    def on_progress(self, done, total, speed, note):
        self.getter.show_progress(done, total, speed, note)
        pct = f"{done / total * 100:.0f}%" if total else ""
        self.dl_label.setText(f"Downloading Wikipedia: {pct}  ")

    def _download_over(self):
        self.download = None
        self.dl_label.setText("")
        self.getter.update_buttons()

    def on_downloaded(self, path):
        old = self.zim.path if self.zim is not None else None
        self.settings.pop("downloading", None)
        save_settings(self.settings)
        self._download_over()
        self.getter.bar.hide()
        if self.open_zim(path):
            self.getter.status.setText("Done! Wikipedia is ready.")
            if old and os.path.abspath(old) != os.path.abspath(path) and catalog.date_of(old):
                try:
                    os.remove(old)  # the old copy downloaded by this app
                except OSError:
                    pass
            self.show_reader()
        else:
            self.getter.status.setText("The download finished but the file can't be read. "
                                       "Delete it and download again.")

    def on_download_failed(self, msg):
        self._download_over()
        self.getter.status.setText(msg + "  Press Resume download to try again.")
        if self.zim is not None:
            QMessageBox.warning(self, "Download stopped", msg)

    def on_download_stopped(self):
        self._download_over()
        if self.closing:
            return  # closed mid-download: it carries on next time
        self.settings.pop("downloading", None)
        save_settings(self.settings)
        self.getter.status.setText("Paused. Press Resume download to carry on from here.")

    def closeEvent(self, event):
        self.closing = True
        if self.download is not None:
            self.download.job.stop = True  # the .part file stays; it resumes next time
        super().closeEvent(event)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    register_scheme()
    os.environ.setdefault("QTWEBENGINE_DICTIONARIES_PATH", "/nonexistent")
    app = QApplication(argv)
    apply_color_scheme(app)
    app.setApplicationName("Offline Wikipedia")
    app.setDesktopFileName(APP)
    path = next((a for a in argv[1:] if not a.startswith("-")), None)
    if path and path.startswith("file://"):
        path = QUrl(path).toLocalFile()
    w = Window(path)
    w.show()
    rc = app.exec()
    from PyQt6 import sip
    sip.delete(w.view.page())  # pages must go before their profile
    return rc
