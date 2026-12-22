# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
try:
    from opendex import collect
except ImportError:                             # no PyQt6 here
    collect = None
from opendex import online  # noqa: E402


def item(key, type_, *groups):
    return online.Item(source="Poly Haven", key=key, name=key, type=type_, groups=list(groups))


class Names(unittest.TestCase):
    def test_ambientcg(self):
        for id_, name in (("PavingStones150", "Paving stones"), ("DaySkyHDRI012", "Day sky"), ("Facade021A", "Facade"),
                          ("Rock1", "Rock")):
            self.assertEqual(online._group(id_), name)


@unittest.skipUnless(collect, "needs PyQt6")
class Collect(unittest.TestCase):
    def setUp(self):
        self.items = [item("a", "material", "brick", "wall"), item("b", "material", "Bricks"),
                      item("c", "model", "brick"), item("d", "material", "collection: moon"), item("e", "material")]

    def test_groups(self):
        got = {t: {n: [i.key for i in p] for n, p in g.items()} for t, g in collect.groups(self.items).items()}
        self.assertEqual(got, {"material": {"Brick": ["a", "b"], "Wall": ["a"], "Collection: moon": ["d"],
                                            "Other": ["e"]}, "model": {"Brick": ["c"]}})

    def test_picked_once(self):
        def keys(*chosen):
            return [i.key for i in collect.picked(self.items, set(chosen))]
        self.assertEqual(keys(("material", "Brick"), ("material", "Wall")), ["a", "b"])
        self.assertEqual(keys(("material", "")), ["a", "b", "d", "e"])
        self.assertEqual(keys(), [])


if __name__ == "__main__":
    unittest.main()
