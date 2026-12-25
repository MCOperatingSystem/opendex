# SPDX-License-Identifier: GPL-3.0-or-later
"""Hands files to the app's own 3D view. Listens on this computer only, and every address
starts with a random key, so no web page or other program can use it to read files."""
import collections
import mimetypes
import os
import secrets
import shutil
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PyQt6.QtGui import QImage, QImageReader

from . import paths

TYPES = {".js": "text/javascript", ".html": "text/html", ".css": "text/css",
         ".wasm": "application/wasm"}
# Chromium shows these by itself; anything else is turned into PNG first
WEB_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
QT_IMAGES = WEB_IMAGES | {".tif", ".tiff", ".tga", ".psd", ".dds", ".jxl"}
_decode = threading.Lock()                      # one at a time: an 8K picture is a quarter GB open
_small = collections.OrderedDict()              # (path, time) -> tiny picture, for the file lists


def read_image(path, limit=0):
    """The picture, at most limit pixels wide and high, or a null QImage."""
    r = QImageReader(path)
    r.setAutoTransform(True)
    r.setDecideFormatFromContent(True)
    r.setAllocationLimit(1100)
    size = r.size()
    if limit and size.isValid() and max(size.width(), size.height()) > limit:
        r.setScaledSize(size.scaled(QSize(limit, limit), Qt.AspectRatioMode.KeepAspectRatio)
                        .expandedTo(QSize(1, 1)))
    with _decode:
        img = r.read()
    if limit and not img.isNull() and max(img.width(), img.height()) > limit:
        img = img.scaled(limit, limit, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    return img


def tiny(path):
    """A 72 pixel picture. The latest few hundred are remembered."""
    try:
        key = path, os.path.getmtime(path)
    except OSError:
        return QImage()
    img = _small.get(key)
    if img is None:
        img = _small[key] = read_image(path, 72)
        while len(_small) > 300:
            _small.pop(next(iter(_small)), None)
    return img


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        try:
            self.answer()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def answer(self):
        url = urllib.parse.urlsplit(self.path)
        parts = url.path.split("/", 3)          # "", key, web|file, rest
        host = (self.headers.get("Host") or "").split(":")[0]
        if len(parts) < 4 or not secrets.compare_digest(parts[1], self.server.key) \
                or host != "127.0.0.1":
            return self.fail()
        rest = urllib.parse.unquote(parts[3], errors="surrogateescape")
        if parts[2] == "web":
            path = os.path.realpath(os.path.join(paths.WEB, rest))
            if not path.startswith(os.path.realpath(paths.WEB) + os.sep):
                return self.fail()
        elif parts[2] == "file":
            path = rest if os.name == "nt" else "/" + rest     # C:/...
        else:
            return self.fail()
        limit = urllib.parse.parse_qs(url.query).get("max", ["0"])[0]
        ext = os.path.splitext(path)[1].lower()
        if parts[2] == "file" and ext in QT_IMAGES and (limit != "0" or ext not in WEB_IMAGES):
            img = tiny(path) if limit == "72" else read_image(path, int(limit) if limit.isdigit() else 0)
            if img.isNull():
                return self.fail()
            if img.depth() > 32 or img.format() == QImage.Format.Format_Grayscale16:
                img = img.convertToFormat(QImage.Format.Format_RGBA8888 if img.hasAlphaChannel()
                                          else QImage.Format.Format_RGB888)
            data = QByteArray()
            buf = QBuffer(data)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            alpha = img.hasAlphaChannel()
            img.save(buf, "PNG" if alpha or ext not in (".jpg", ".jpeg") else "JPG", 90 if not alpha else 80)
            body = bytes(data)
            self.head(len(body), "image/png" if body[:4] == b"\x89PNG" else "image/jpeg")
            self.wfile.write(body)
            return
        try:
            f = open(path, "rb")
        except (OSError, ValueError):
            return self.fail()
        with f:
            kind = TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.head(os.fstat(f.fileno()).st_size, kind)
            shutil.copyfileobj(f, self.wfile, 1 << 20)

    def head(self, length, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def fail(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.key = secrets.token_urlsafe(24)
        self.base = f"http://127.0.0.1:{self.server_address[1]}/{self.key}/"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request, client_address):
        pass

    def page(self):
        return self.base + "web/render.html"

    def url(self, path, limit=0):
        path = path.replace("\\", "/") if os.name == "nt" else path.lstrip("/")
        quoted = urllib.parse.quote(path.encode("utf-8", "surrogateescape"))
        return self.base + "file/" + quoted + (f"?max={limit}" if limit else "")
