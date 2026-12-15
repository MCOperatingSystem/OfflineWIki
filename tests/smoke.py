# SPDX-License-Identifier: GPL-3.0-or-later
"""Opens the real window on tests/data/tiny.zim and checks that pages and search show.
Run: QT_QPA_PLATFORM=offscreen python3 tests/smoke.py [path to the app's lib folder]"""
import os
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "..", "src"))
os.environ["HOME"] = tempfile.mkdtemp()
os.environ.pop("XDG_CONFIG_HOME", None)
os.environ.pop("XDG_DATA_HOME", None)
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")

from PyQt6.QtCore import QTimer  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from offline_wiki import app  # noqa: E402

app.register_scheme()
qa = QApplication(sys.argv[:1])
w = app.Window(os.path.join(here, "data", "tiny.zim"))
w.show()
seen = []
steps = [
    lambda: None,
    lambda: (w.search.setText("minecraft"), w.do_search()),
    lambda: (w.search.setText("creeper"), w.do_search()),
]


def check(html):
    seen.append(html)


def step(i=0):
    w.view.page().toHtml(check)
    if i < len(steps):
        steps[i]()
        QTimer.singleShot(3000, lambda: step(i + 1))
    else:
        QTimer.singleShot(500, qa.quit)


QTimer.singleShot(4000, step)
QTimer.singleShot(60000, qa.quit)
qa.exec()
print([s[:120] for s in seen])
assert any("Main Page" in s for s in seen), "front page didn't show"
assert any("placing blocks" in s for s in seen), "typing a title didn't open the article"
print("window ok")
