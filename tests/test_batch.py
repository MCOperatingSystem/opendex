# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from opendex import batch, online  # noqa: E402


def item(n, **options):
    return online.Item(source="ambientCG", key=f"Rock{n}", name=f"Rock {n}", type="material",
                       options={k: [f"https://x/{n}_{k}.zip", v, ""] for k, v in options.items()})


class Batch(unittest.TestCase):
    def plan(self, n):
        return batch.sizes([item(i, **{"1K-JPG": 10, "2K-JPG": 40, "4K-JPG": 100}) for i in range(n)], 2, {})[0]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def run_with(self, download, n=5, **kw):
        got = []
        with mock.patch.object(online, "download", download):
            out = batch.run(self.plan(n), self.root, got=lambda i, f: got.append(i.key), rest=0, **kw)
        return got, [i.key for i in out[0]], [i.key for i in out[1]], out[2]

    def test_sizes(self):
        items = [item(1, **{"1K-JPG": 10, "2K-JPG": 40, "4K-JPG": 100}), item(2, **{"1K-JPG": 7}), item(3)]
        plan, bad = batch.sizes(items, 2, {})
        self.assertEqual([c[0] for _, c in plan], ["2K-JPG", "1K-JPG"])
        self.assertEqual(batch.total(plan), 47)
        self.assertEqual(bad, [items[2]])

    def test_one_bad_asset_does_not_end_it(self):
        def download(i, *a):
            if i.key == "Rock1":
                raise ValueError("damaged")
            return "/f"
        self.assertEqual(self.run_with(download), (["Rock0", "Rock2", "Rock3", "Rock4"], ["Rock1"], [], None))

    def test_no_internet_ends_it_and_forgets_nothing(self):
        def download(i, *a):
            if i.key == "Rock0":
                return "/f"
            raise ConnectionError("gone")
        got, failed, left, why = self.run_with(download)
        self.assertEqual((got, failed, left), (["Rock0"], [], ["Rock1", "Rock2", "Rock3", "Rock4"]))
        self.assertIsInstance(why, ConnectionError)

    def test_full_drive_ends_it(self):
        def download(i, *a):
            raise OSError(28, "No space left on device")
        self.assertEqual(self.run_with(download)[2], ["Rock0", "Rock1", "Rock2", "Rock3", "Rock4"])

    def test_stop(self):
        def download(i, *a):
            if i.key == "Rock2":
                raise online.Stopped
            return "/f"
        self.assertEqual(self.run_with(download), (["Rock0", "Rock1"], [], ["Rock2", "Rock3", "Rock4"], None))

    def test_many_sizes_are_guessed_and_looked_up_later(self):
        items = [online.Item(source="Poly Haven", key=f"wall{n}", name="w", type="material") for n in range(300)]
        options = [("1K", 5, [("https://x", "a.jpg", 5, "")]), ("2K", 20, [("https://x", "b.jpg", 20, "")])]
        known, took = {}, []
        with mock.patch.object(online, "choices", side_effect=lambda i: options) as ask:
            plan, bad = batch.sizes(items, 2, known, rest=0)
            self.assertEqual((ask.call_count, len(plan), bad), (batch.SAMPLE, 300, []))
            self.assertEqual((batch.total(plan), batch.guessed(plan)), (6000, True))
            with mock.patch.object(online, "download", lambda i, c, *a: took.append(c[0]) or "/f"):
                self.assertEqual(batch.run(plan, self.root, 2, known, rest=0), ([], [], None))
            self.assertEqual((ask.call_count, took), (300, ["2K"] * 300))

    def test_a_pulled_out_drive_is_not_made_again(self):
        def download(i, *a):
            shutil.rmtree(self.root)
            return "/f"
        got, failed, left, why = self.run_with(download)
        os.makedirs(self.root)
        self.assertEqual((got, failed, len(left)), (["Rock0"], [], 4))
        self.assertIsInstance(why, batch.Gone)

    def test_too_little_room_ends_it(self):
        with mock.patch.object(batch, "room", return_value=39):
            self.assertEqual(len(self.run_with(lambda *a: "/f")[2]), 5)


if __name__ == "__main__":
    unittest.main()
