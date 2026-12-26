# SPDX-License-Identifier: GPL-3.0-or-later
"""The two programs behind search by look. Both talk in lines of JSON and end by themselves.

    python -m opendex.look.worker read      looks at the pictures of the assets, slowly
    python -m opendex.look.worker find      answers searches, and ends after a minute without any"""
import ctypes
import glob
import json
import os
import queue
import select
import sqlite3
import subprocess
import sys
import threading
import time

from . import files

files.add_wheels()
import numpy as np  # noqa: E402

from . import model  # noqa: E402

IDLE = 60
_last = 0, 0                     # how long the processor rested and ran in all, last time
MOST = 400                      # results for one search


def say(**m):
    print(json.dumps(m), flush=True)


def open_seen():
    os.makedirs(files.HOME, exist_ok=True)
    db = sqlite3.connect(files.SEEN, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS seen(n INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, "
               "model TEXT, v BLOB, labels TEXT)")
    if db.execute("DELETE FROM seen WHERE model<>?", (files.LIST["release"],)).rowcount:
        db.commit()
    return db


class Labels:
    def __init__(self):
        with open(os.path.join(files.MODEL, "labels.json")) as f:
            self.all = json.load(f)
        self.v = np.load(os.path.join(files.MODEL, "labels.npy")).astype(np.float32)

    def of(self, v, type_):
        """The labels that fit, the surest first."""
        type_ = {"image": "material", "project": "model", "zip": "material"}.get(type_, type_)
        s = self.v @ v
        fits = [(s[i] - l["from"][type_], l["name"]) for i, l in enumerate(self.all)
                if s[i] >= l["from"].get(type_, 9)]
        return [name for _, name in sorted(fits, reverse=True)[:10]]


# ---- looking at pictures ----------------------------------------------------------------

def on_battery():
    if sys.platform == "win32":
        status = (ctypes.c_ubyte * 12)()        # SYSTEM_POWER_STATUS: the first byte is 0 on battery
        return bool(ctypes.WinDLL("kernel32").GetSystemPowerStatus(status)) and status[0] == 0
    if sys.platform == "darwin":
        return "'Battery Power'" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
    kinds = {}
    for d in glob.glob("/sys/class/power_supply/*"):
        try:
            with open(d + "/type") as f:
                kind = f.read().strip()
            with open(d + ("/status" if kind == "Battery" else "/online")) as f:
                kinds.setdefault(kind, []).append(f.read().strip())
        except OSError:
            pass                                # a mouse's battery has no such files
    plugged = any("1" in v for k, v in kinds.items() if k != "Battery")
    return "Discharging" in kinds.get("Battery", []) and not plugged


def busy():
    """Something else is working hard: a render, a game, a build."""
    if sys.platform == "win32":
        global _last
        t = [ctypes.c_uint64() for _ in range(3)]       # idle, kernel (with idle), user
        ctypes.WinDLL("kernel32").GetSystemTimes(*map(ctypes.byref, t))
        now = t[0].value, t[1].value + t[2].value
        (idle, all_), _last = _last, now
        return idle > 0 and now[1] > all_ and 1 - (now[0] - idle) / (now[1] - all_) > 0.5
    return os.getloadavg()[0] > 1 + (os.cpu_count() or 1) * 0.4


def read():
    """Each line on stdin: [key, type, [picture, ...]]. Works a third of the time at the lowest priority."""
    from ..scan import step_aside
    step_aside()
    db, labels, eyes = open_seen(), Labels(), None
    for line in sys.stdin:
        key, type_, pictures = json.loads(line)
        while why := "battery" if on_battery() else "busy" if busy() else "":
            say(wait=why)
            time.sleep(10)
        began = time.monotonic()
        eyes = eyes or model.Eyes(files.MODEL)
        found, blob, seen = [], b"", []
        for path in pictures:
            try:
                rgb = model.square(path)
            except Exception as e:              # one bad picture must not end the rest
                print(f"{path}: {e}", file=sys.stderr)
                continue
            if rgb:
                seen.append(eyes.see(rgb))
        if seen:
            v = model.unit(np.sum(seen, 0))
            found, blob = labels.of(v, type_), model.pack(v).tobytes()
        db.execute("INSERT OR REPLACE INTO seen(key, model, v, labels) VALUES(?,?,?,?)",
                   (key, files.LIST["release"], blob, "\n".join(found)))
        db.commit()
        say(key=key, labels=found)
        time.sleep(min(3, 2 * (time.monotonic() - began)))


# ---- searching --------------------------------------------------------------------------

class Table:
    def __init__(self, keys, v):
        self.keys, self.v = keys, v
        self.long = np.array([np.linalg.norm(r.astype(np.float32)) for r in v], np.float32)

    def scores(self, q):
        out = np.empty(len(self.v), np.float32)
        for i in range(0, len(out), 8192):      # a little at a time: the memory stays small
            out[i:i + 8192] = self.v[i:i + 8192].astype(np.float32) @ q
        return out / np.maximum(self.long, 1e-9)

    def best(self, s, bar):
        top = np.argsort(-s)[:MOST]
        return [[self.keys[i], round(float(s[i]), 4)] for i in top if s[i] >= bar]


class Finder:
    def __init__(self):
        self.db = open_seen()
        z = np.load(os.path.join(files.MODEL, "online.npz"))
        self.web = Table(z["ids"].tolist(), z["v"])
        self.mine, self.state = Table([], np.zeros((0, model.SIZE), np.int8)), None
        self.words = self.eyes = None

    def fresh(self):
        state = self.db.execute("SELECT COUNT(*), MAX(n) FROM seen").fetchone()
        if state != self.state:
            keys, v = [], bytearray()
            for k, b in self.db.execute("SELECT key, v FROM seen"):
                if len(b) == model.SIZE:
                    keys.append(k)
                    v += b
            self.mine = Table(keys, np.frombuffer(v, np.int8).reshape(-1, model.SIZE))
            self.state = state

    def answer(self, m):
        if "text" in m:
            self.words = self.words or model.Words(files.MODEL)
            q = model.ask(self.words, m["text"])
        elif "picture" in m:
            rgb = model.square(m["picture"])
            if not rgb:
                return {"error": "That file can't be read as a picture."}
            self.eyes = self.eyes or model.Eyes(files.MODEL)
            q = self.eyes.see(rgb)
        else:
            row = self.db.execute("SELECT v FROM seen WHERE key=?", (m["key"],)).fetchone()
            if not row or not row[0]:
                return {"error": "OpenDex hasn't looked at this one yet. Try again in a bit."}
            q = model.unit(np.frombuffer(row[0], np.int8).astype(np.float32))
        self.fresh()
        web = self.web.scores(q)
        # What fits stands out from all kinds of assets. The thousands of free ones are the measure:
        # nearly halfway from an ordinary one to the best one (finds two thirds of what's right).
        if "text" not in m:
            return {"mine": self.mine.best(self.mine.scores(q), -1), "web": self.web.best(web, -1)}
        middle, reach = float(web.mean()), float(web.max() - web.mean())
        mine = self.mine.scores(q)
        return {"mine": self.mine.best(mine, middle + 0.45 * reach) or self.mine.best(mine, middle + 0.3 * reach)[:12],
                "web": self.web.best(web, middle + 0.45 * reach)}


def heard():
    """What comes in on stdin, until nothing came for a while or it's closed."""
    if sys.platform != "win32":
        while select.select([0], [], [], IDLE)[0]:
            if not (data := os.read(0, 1 << 16)):
                return
            yield data
        return
    came = queue.Queue()                        # Windows can't wait for a pipe with a time limit

    def listen():
        while data := os.read(0, 1 << 16):
            came.put(data)
        came.put(b"")
    threading.Thread(target=listen, daemon=True).start()
    try:
        while data := came.get(timeout=IDLE):
            yield data
    except queue.Empty:
        pass


def find():
    finder, buffer = None, b""
    for data in heard():
        *lines, buffer = (buffer + data).split(b"\n")
        if not lines:
            continue
        m = json.loads(lines[-1])               # only the latest one still matters
        finder = finder or Finder()
        say(id=m["id"], **finder.answer(m))


if __name__ == "__main__":
    {"read": read, "find": find}[sys.argv[1]]()
