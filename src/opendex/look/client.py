# SPDX-License-Identifier: GPL-3.0-or-later
"""The window's side of search by look: hands pictures to the reading program one by one, keeps
the labels, and asks the finding program. Neither runs when there's nothing for it to do."""
import collections
import json
import os
import sqlite3
import sys

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from .. import paths
from ..render import BIG, SHOWN, cache_path, smallest
from . import files

LIMIT = 1024                    # the smallest texture size is plenty
METAL = {"metallic", "arm", "rma", "metalrough", "maskmap", "metalsmooth"}


class Look(QObject):
    """labelled(): there are new labels. answered(dict): what a search found. status(): new text."""
    labelled = pyqtSignal()
    answered = pyqtSignal(dict)
    status = pyqtSignal()

    def __init__(self, previews, settings, parent):
        super().__init__(parent)
        self.previews, self.settings = previews, settings
        self.labels = {}                        # key -> "brick, red, wall"; "" when none fit
        self.todo = collections.deque()
        self.now = None                         # the asset being read
        self.tried = ""                         # don't ask for this one's preview again
        self.drawn = None                       # the asset that needs its preview first
        self.reader = self.finder = None
        self.read_buffer = self.find_buffer = b""
        self.waits, self.crashes, self.count = "", 0, 0
        self.paused = bool(settings.get("look_paused"))
        self.on = False
        self.asked = 0
        self.question = None
        self.news = QTimer(self, singleShot=True, interval=3000)
        self.news.timeout.connect(self.labelled)
        self.rest = QTimer(self, singleShot=True, interval=20000)
        self.rest.timeout.connect(self.stop_reader)
        previews.ready.connect(self.previewed)

    def start(self):
        """After turning it on, and at every start of the app when it's on."""
        self.on = bool(self.settings.get("look")) and files.ready()
        if self.on and os.path.exists(files.SEEN):
            try:
                db = sqlite3.connect(files.SEEN, timeout=5)
                self.labels = {k: ", ".join(t.split("\n")) for k, t in db.execute(
                    "SELECT key, labels FROM seen WHERE model=?", (files.LIST["release"],))}
                db.close()
            except sqlite3.DatabaseError as e:
                print(f"labels: {e}", file=sys.stderr)
        return self.on

    def stop(self):
        self.on = False
        self.todo.clear()
        self.labels = {}
        self.close()

    def close(self):
        for p in (self.reader, self.finder):
            if p:
                p.finished.disconnect()
                p.kill()
                p.waitForFinished(2000)
        self.reader = self.finder = self.now = self.drawn = None

    # -- labels
    @staticmethod
    def key(asset):
        if asset.key is None:
            asset.key = os.path.basename(cache_path(asset))[:-4]
        return asset.key

    def labels_of(self, asset):
        return self.labels.get(self.key(asset), "") if self.on else ""

    # -- reading
    def feed(self, assets):
        """Looks at every one of these that it hasn't seen yet."""
        if self.on:
            self.todo = collections.deque(a for a in assets if self.key(a) not in self.labels)
            self.next()
        self.status.emit()

    def pause(self, on):
        self.paused = on
        if on:
            self.close_reader_after()
        self.next()
        self.status.emit()

    def close_reader_after(self):
        if self.reader and not self.now:
            self.stop_reader()

    def text(self):
        if not self.on or not (self.todo or self.now or self.drawn):
            return ""
        n = len(self.todo) + bool(self.now or self.drawn)
        if self.paused:
            return f"labelling paused, {n:,} left"
        why = {"busy": " (waiting, the computer is busy)", "battery": " (waiting for the charger)"}.get(self.waits, "")
        return f"labelling, {n:,} left{why}"

    def next(self):
        if not self.on or self.paused or self.now or self.drawn:
            return
        while self.todo:
            a = self.todo.popleft()
            pictures, draw = self.pictures(a)
            if draw:
                self.drawn = a
                self.previews.also(a)
                return
            if pictures:
                self.send(a, pictures)
                return
        if self.reader:
            self.rest.start()
            self.labelled.emit()

    def pictures(self, a):
        """The pictures that show an asset best, and if its preview must be made first."""
        out, need = [], True
        if a.type == "material":
            maps = a.maps(LIMIT)
            if maps.get("color", ".exr").lower().endswith(".exr"):
                maps.pop("color", None)
            else:
                out = [maps["color"]]
                need = not METAL.isdisjoint(maps)       # its colour alone doesn't look like metal
        elif a.type == "image" and a.ext != "exr":
            return [a.main], False
        elif a.type == "zip" and not a.shows:
            return [], False
        path = cache_path(a)
        if os.path.exists(path):
            return out + [path], False          # seen flat and drawn, more is recognised
        if not need or a.id == self.tried or os.path.exists(path + ".no") or not os.path.exists(a.main) or \
                self.previews.broken or a.type == "model" and a.ext not in SHOWN and not a.preview or \
                smallest(a) > BIG.get(a.type, 1 << 60):
            return out, False
        return out, True

    def previewed(self, id_, img):
        if self.drawn and self.drawn.id == id_:
            self.tried = id_
            self.todo.appendleft(self.drawn)
            self.drawn = None
            self.next()

    def send(self, a, pictures):
        self.rest.stop()
        if not self.reader:
            self.reader, self.read_buffer = self.run("read", self.heard, self.reader_ended), b""
        self.now = a
        self.reader.write(json.dumps([self.key(a), a.type, pictures]).encode() + b"\n")

    def heard(self):
        self.read_buffer += bytes(self.reader.readAllStandardOutput())
        *lines, self.read_buffer = self.read_buffer.split(b"\n")
        for line in lines:
            m = json.loads(line)
            self.waits = m.get("wait", "")
            if "key" in m:
                self.labels[m["key"]] = ", ".join(m["labels"])
                self.now = None
                self.crashes = 0
                self.count += 1
                if not self.news.isActive():
                    self.news.start()
                self.next()
            self.status.emit()

    def reader_ended(self, *a):
        self.reader.deleteLater()
        self.reader = None
        if self.now:                            # this one brought it down: go on without it
            self.labels.setdefault(self.key(self.now), "")
            self.now = None
            self.crashes += 1
        if self.crashes < 5:
            self.next()
        else:
            self.todo.clear()
        self.status.emit()

    def stop_reader(self):
        if self.reader and not self.now:
            self.reader.finished.disconnect()
            self.reader.finished.connect(self.reader.deleteLater)
            self.reader.closeWriteChannel()     # it ends by itself
            self.reader = None

    # -- finding
    def ask(self, **question):
        """text=..., picture=path or key=... The answer has the same id as returned here."""
        self.asked += 1
        self.question = {"id": self.asked, **question}
        if not self.finder:
            self.finder, self.find_buffer = self.run("find", self.found, self.finder_ended), b""
        self.finder.write(json.dumps(self.question).encode() + b"\n")
        return self.asked

    def found(self):
        self.find_buffer += bytes(self.finder.readAllStandardOutput())
        *lines, self.find_buffer = self.find_buffer.split(b"\n")
        for line in lines:
            m = json.loads(line)
            if m["id"] == self.asked:
                self.question = None
                self.answered.emit(m)

    def finder_ended(self, *a):
        self.finder.deleteLater()
        self.finder = None
        q, self.question = self.question, None
        if q and not q.get("again"):            # asked just as it went to sleep
            q.pop("id")
            self.ask(**q, again=True)
        elif q:
            self.answered.emit({"id": q["id"], "error": "Search by look didn't work. Try again."})

    def run(self, what, heard, ended):
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONPATH", os.path.dirname(paths.WEB.rsplit("/", 1)[0]))
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("ORT_DISABLE_TELEMETRY", "1")
        env.insert("OPENBLAS_NUM_THREADS", "1")
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedErrorChannel)
        p.readyReadStandardOutput.connect(heard)
        p.finished.connect(ended)
        p.start(sys.executable, ["-m", "opendex.look.worker", what])
        return p
