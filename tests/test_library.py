# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex import library, online, scan  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.root = os.path.join(self.top, "root")
        self.db = scan.open_index(os.path.join(self.top, "index.sqlite"))
        self.addCleanup(self.db.close)

    def touch(self, *names):
        for n in names:
            p = os.path.join(self.root, n)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()

    def age(self):
        """As if everything here was made a while ago."""
        for d, _, _ in os.walk(self.root):
            os.utime(d, (1e9, 1e9))

    def scan(self):
        out = []
        ok = scan.scan(self.root, self.db, out.append)
        return ok, {os.path.relpath(m["dir"], self.root).replace(os.sep, "/"): m["assets"] for m in out}


class Scan(Folder):
    def test_only_changes_are_read(self):
        self.touch("a/x_diff.jpg", "a/x_nor.jpg", "b/c/tree.fbx")
        self.age()
        self.assertEqual(set(self.scan()[1]), {".", "a", "b", "b/c"})
        self.assertEqual(self.scan(), (True, {}))
        self.touch("b/c/bush.fbx")
        self.assertEqual([len(a) for a in self.scan()[1].values()], [2])
        shutil.rmtree(os.path.join(self.root, "b"))
        gone = self.scan()[1]
        self.assertIsNone(gone["b"])
        self.assertIsNone(gone["b/c"])

    def test_two_changes_in_one_tick_of_the_clock(self):
        self.touch("tree.fbx")
        now = time.time()
        os.utime(self.root, (now, now))
        self.scan()
        self.touch("bush.fbx")
        os.utime(self.root, (now, now))
        self.assertEqual([len(a) for a in self.scan()[1].values()], [2])

    def test_unplugged_drive_is_kept(self):
        self.touch("tree.fbx")
        self.scan()
        os.rename(self.root, self.root + "x")
        self.assertEqual(self.scan(), (False, {}))
        self.assertEqual(self.db.execute("SELECT count(*) FROM dirs").fetchone()[0], 1)

    def test_link_loop(self):
        self.touch("a/tree.fbx")
        os.symlink(self.root, os.path.join(self.root, "a", "again"))
        self.assertTrue(self.scan()[0])

    def test_broken_index(self):
        p = os.path.join(self.top, "bad.sqlite")
        with open(p, "wb") as f:
            f.write(b"not a database" * 100)
        scan.open_index(p).close()


class Search(Folder):
    def test_search(self):
        self.touch("Forest Pack/mossy_rock.fbx", "Forest Pack/plfhy.fbx", "misc/Rock.fbx")
        self.scan()
        lib = library.Library()
        lib.load(self.db, [self.root])
        names = lambda q, **k: [a.name for a in library.search(lib.all(), q, **k)]  # noqa: E731
        self.assertEqual(names("rock"), ["mossy_rock", "Rock"])
        self.assertEqual(names("ROCK moss"), ["mossy_rock"])
        self.assertEqual(names("forest"), ["mossy_rock", "plfhy"])
        self.assertEqual(names("", type_="material"), [])
        self.assertEqual(lib.counts()[self.root], 3)
        self.assertEqual(len(lib.under(os.path.join(self.root, "misc"))), 1)

    def test_model_textures(self):
        self.touch("m/source/chair.fbx", "m/textures/Seat_BaseColor.png", "m/textures/Seat_Normal.png",
                   "m/textures/Legs_BaseColor.png", "m/textures/Legs_Normal.png")
        self.scan()
        lib = library.Library()
        lib.load(self.db, [self.root])
        chair = next(a for a in lib.all() if a.name == "chair")
        files, sets = library.textures_for(chair)
        self.assertIn("seat_basecolor.png", files)
        self.assertEqual(library.match_set("M_Legs", sets)["name"], "Legs")
        self.assertIsNone(library.match_set("glass", sets))


class Online(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.real = online.get, online.urllib.request.urlopen

        def restore():
            online.get, online.urllib.request.urlopen = self.real
        self.addCleanup(restore)

    def test_polyhaven_choices(self):
        f = lambda n, s=10: {"url": f"https://x/{n}", "size": s, "md5": ""}  # noqa: E731
        online.get = lambda url: json.dumps({
            "Diffuse": {"1k": {"jpg": f("a_diff_1k.jpg")}, "4k": {"jpg": f("a_diff_4k.jpg")}},
            "nor_gl": {"1k": {"jpg": f("a_nor_gl_1k.jpg")}}, "nor_dx": {"1k": {"jpg": f("a_nor_dx_1k.jpg")}},
            "arm": {"1k": {"jpg": f("a_arm_1k.jpg")}}, "AO": {"1k": {"jpg": f("a_ao_1k.jpg")}},
            "blend": {"1k": {"blend": f("a.blend")}}}).encode()
        item = online.Item(source="Poly Haven", key="a", name="A", type="material", tags=[])
        c = online.choices(item)
        self.assertEqual([(x[0], x[1]) for x in c], [("1K", 30), ("4K", 10)])
        self.assertEqual(online.best_choice(c), 0)

    def serve(self, body):
        class R(io.BytesIO):
            headers = {"Content-Length": str(len(body))}
        online.urllib.request.urlopen = lambda req, timeout=0: R(body)

    def test_zip_is_unpacked_and_nothing_is_left(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("Bricks_1K-JPG_Color.jpg", b"x")
        self.serve(z.getvalue())
        item = online.Item(source="ambientCG", key="Bricks", name="Bricks", type="material", tags=[])
        out = online.download(item, ("1K-JPG", 0, [("https://x/b.zip", "b.zip", 0, "")]), self.top)
        self.assertEqual(os.listdir(out), ["Bricks_1K-JPG_Color.jpg"])
        self.assertEqual(os.listdir(self.top), ["ambientCG"])

    def test_bad_downloads(self):
        online.time.sleep, sleep = lambda s: None, online.time.sleep
        self.addCleanup(setattr, online.time, "sleep", sleep)
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../../evil.txt", b"x")
        item = online.Item(source="ambientCG", key="Bricks", name="Bricks", type="material", tags=[])
        for body, md5 in ((z.getvalue(), ""), (b"not a zip", ""), (b"abc", "0" * 32)):
            self.serve(body)
            with self.assertRaises(ValueError):
                online.download(item, ("1K", 0, [("https://x/b.zip", "b.zip", 0, md5)]), self.top)
        self.assertEqual(os.listdir(self.top), [])


if __name__ == "__main__":
    unittest.main()
