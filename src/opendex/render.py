# SPDX-License-Identifier: GPL-3.0-or-later
"""The 3D view (a small web page with three.js) and the queue that draws previews with it."""
import base64
import collections
import json
import os
import time

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

from . import archive, blend
from .server import read_image
from .specs import BIG, SHOWN, SIZE, TOO_BIG, cache_path, smallest, spec_for  # noqa: F401


class Page(QWebEnginePage):
    said = pyqtSignal(dict)

    def __init__(self, parent=None):
        profile = QWebEngineProfile(parent)     # keeps nothing on disk
        super().__init__(profile, parent)
        profile.setParent(self)

    def javaScriptConsoleMessage(self, level, text, line, source):
        if text.startswith("AS:"):
            try:
                self.said.emit(json.loads(text[3:]))
            except ValueError:
                pass
        elif os.environ.get("OPENDEX_DEBUG"):
            print(f"[view] {text} ({source.rsplit('/', 1)[-1]}:{line})", flush=True)

    def acceptNavigationRequest(self, url, kind, main):
        return url.host() == "127.0.0.1" or url.scheme() in ("about", "blob", "data")


class _Done(QObject):
    done = pyqtSignal(object, QImage, str)


class _Picture(QRunnable):
    """Reads a preview that needs no drawing: from the cache, a preview file or a picture."""

    def __init__(self, asset, out):
        super().__init__()
        self.asset, self.out = asset, out

    def run(self):
        a, img, why = self.asset, QImage(), ""
        try:
            path = cache_path(a)
            img = QImage(path)
            if img.isNull() and not os.path.exists(path + ".no"):
                img, why = self.make(a)
                if not img.isNull():
                    store(path, img)
            elif img.isNull():
                why = "no"
        except Exception as e:                  # a preview must never take the app down
            why = str(e) or "no"
        try:
            self.out.done.emit(a, img, why)
        except RuntimeError:                    # the window was closed meanwhile
            pass

    @staticmethod
    def make(a):
        if a.preview:
            img = read_image(os.path.join(a.dir, a.preview), SIZE)
            if not img.isNull():
                return img, ""
        if a.type == "image" and a.ext not in ("exr",):
            img = read_image(a.main, SIZE)
            return img, "" if not img.isNull() else "no"
        if a.type == "zip":
            data = archive.picture(a.main, a.shows) if a.shows else b""
            img = QImage.fromData(data) if data else QImage()
            if not img.isNull():
                img = img.scaled(SIZE, SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            return img, "" if not img.isNull() else "no"
        if a.type == "project":
            t = blend.thumbnail(a.main) if a.ext == "blend" else None
            if t:
                return QImage(t[2], t[0], t[1], t[0] * 4, QImage.Format.Format_RGBA8888).copy(), ""
            return QImage(), "no"
        if a.type == "model" and a.ext not in SHOWN or smallest(a) > BIG.get(a.type, 1 << 60):
            return QImage(), "no"
        return QImage(), "draw"


def store(path, img):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    if img.save(tmp, "PNG"):
        os.replace(tmp, path)


class Previews(QObject):
    """ready(asset id, picture): a null picture means there's none to show.
    Only what's on screen is ever made, once, and then kept on the drive. The 3D view is
    closed again when there's nothing left to draw."""
    ready = pyqtSignal(str, QImage)
    left = pyqtSignal(int)

    def __init__(self, server, parent=None):
        super().__init__(parent)
        self.server = server
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.out = _Done()
        self.out.done.connect(self.picture)
        self.busy = {}                          # id -> asset, being read
        self.wanted = collections.OrderedDict()  # on screen, not started
        self.draw = collections.OrderedDict()   # needs the 3D view
        self.drawing = None
        self.extra = None                       # one that's not on screen, for search by look
        self.count = 0
        self.began = 0
        self.page = None
        self.is_ready = False
        self.paused = False
        self.broken = False
        self.limit = QTimer(self, singleShot=True, interval=45000)
        self.limit.timeout.connect(self.stuck)
        self.rest = QTimer(self, singleShot=True, interval=15000)
        self.rest.timeout.connect(self.close_page)
        self.slow = QTimer(self, singleShot=True, interval=30)
        self.slow.timeout.connect(self.pump)

    # -- asking
    def want(self, assets):
        """The assets on screen now."""
        self.wanted = collections.OrderedDict((a.id, a) for a in assets if a.id not in self.busy)
        now = {a.id for a in assets}
        for key in [k for k in self.draw if k not in now and k != self.extra]:      # scrolled away: not needed
            del self.draw[key]
        self.pump()

    def also(self, asset):
        """Makes this preview too, after what's on screen."""
        self.extra = asset.id
        if asset.id not in self.busy and asset.id not in self.draw and asset is not self.drawing:
            self.read(asset)

    def waiting(self):
        return sum(k != self.extra for k in self.draw) + (
            self.drawing is not None and self.drawing.id != self.extra)

    def pump(self):
        while self.wanted and len(self.busy) < 4 and not self.paused:
            self.read(self.wanted.popitem(last=False)[1])
        self.next_drawing()
        self.left.emit(self.waiting())

    def read(self, a):
        self.busy[a.id] = a
        self.pool.start(_Picture(a, self.out))

    def picture(self, asset, img, why):
        self.busy.pop(asset.id, None)
        if why == "draw" and self.broken:
            self.ready.emit(asset.id, QImage())
        elif why == "draw":
            self.draw[asset.id] = asset
        else:
            if img.isNull():
                self.never(asset)
            self.ready.emit(asset.id, img)
        self.slow.start()

    def never(self, asset):
        """Don't try this one again until the file changes."""
        if not os.path.exists(asset.main):      # an unplugged drive, not a broken file
            return
        p = cache_path(asset) + ".no"
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()
        except OSError:
            pass

    # -- drawing, one at a time
    def start_page(self):
        self.is_ready = False
        self.count = 0
        if self.page:
            self.page.deleteLater()
        self.page = Page(self)
        self.page.said.connect(self.said)
        self.page.renderProcessTerminated.connect(lambda *a: self.stuck())
        self.page.setUrl(QUrl(self.server.page()))
        self.limit.start()

    def next_drawing(self):
        if self.drawing or not self.draw or self.paused:
            if self.page and not self.drawing and not self.rest.isActive():
                self.rest.start()
            return
        if self.page is None:
            self.start_page()
        if not self.is_ready:
            return
        key, asset = self.draw.popitem(last=False)
        self.drawing = asset
        self.began = time.monotonic()
        spec = spec_for(asset, self.server, 512)
        self.rest.stop()
        self.limit.start()
        self.page.runJavaScript(f"thumb({json.dumps(key)}, {json.dumps(spec)}, {SIZE}); 0")

    def said(self, m):
        if self.sender() is not self.page:
            return
        if m["what"] == "ready":
            self.is_ready = True
            self.limit.stop()
            self.next_drawing()
        elif m["what"] == "lost":
            self.stuck()
        elif m["what"] == "thumb" and self.drawing and m.get("id") == self.drawing.id:
            if m["ok"]:
                self.page.runJavaScript("window.result", lambda data, a=self.drawing: self.drawn(a, data))
            else:
                self.finish(QImage())

    def drawn(self, asset, data):
        if asset is not self.drawing:
            return
        img = QImage()
        if isinstance(data, str) and "," in data:
            img.loadFromData(base64.b64decode(data.split(",", 1)[1]), "PNG")
        if not img.isNull():
            store(cache_path(asset), img)
        self.finish(img)

    def finish(self, img):
        asset, self.drawing = self.drawing, None
        self.limit.stop()
        if img.isNull():
            self.never(asset)
        self.ready.emit(asset.id, img)
        self.count += 1
        if self.count >= 200 and self.draw:     # give back what the graphics driver kept
            self.start_page()
        # rest as long as the drawing took, so this never keeps the computer busy
        QTimer.singleShot(int(max(50, min(2000, (time.monotonic() - self.began) * 1000))), self.pump)

    def close_page(self):
        """Gives the memory and the graphics card back."""
        if self.page and not self.drawing and not self.draw:
            self.limit.stop()
            self.page.deleteLater()
            self.page = None
            self.is_ready = False

    def stuck(self):
        """The file hung or crashed the 3D view: give up on it and start a fresh one."""
        self.limit.stop()
        asset, self.drawing = self.drawing, None
        if asset:
            self.never(asset)
            self.ready.emit(asset.id, QImage())
            self.start_page()
            QTimer.singleShot(0, self.pump)
        elif self.page is not None and not self.is_ready:   # no 3D on this computer
            for key, a in self.draw.items():
                self.ready.emit(key, QImage())
            self.draw.clear()
            self.page.deleteLater()
            self.page = None
            self.broken = True
            self.left.emit(0)
        elif self.page is not None:
            self.start_page()

    def pause(self, on):
        self.paused = on
        self.pump()
