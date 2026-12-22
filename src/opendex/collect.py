# SPDX-License-Identifier: GPL-3.0-or-later
"""Archive mode: pick whole categories of the free sites, a size and a folder."""
import os
import re

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

NAMES = (("material", "Textures"), ("model", "Models"), ("hdri", "HDRIs"))
SIZES = ((1, "Up to 1K"), (2, "Up to 2K"), (4, "Up to 4K"), (8, "Up to 8K"), (999, "The biggest there is"))
BOX = Qt.CheckState


def _same(name):
    """Bricks on one site and brick on the other are one category."""
    return re.sub(r"(?<!s)s$", "", name.lower())


def groups(items):
    """{type: {category: [items]}}, by name. An item can be in several categories."""
    out, labels = {}, {}
    for item in items:
        kind = out.setdefault(item.type, {})
        for name in item.groups or ["Other"]:
            label = labels.setdefault((item.type, _same(name)), name[:1].upper() + name[1:])
            part = kind.setdefault(label, [])
            if not part or part[-1] is not item:
                part.append(item)
    return {t: dict(sorted(g.items(), key=lambda x: (x[0].startswith("Collection:"), x[0].lower())))
            for t, g in out.items()}


def picked(items, chosen):
    """The items in the chosen (type, category) pairs, each once. Category "": all of that type."""
    whole = {t for t, name in chosen if not name}
    ids = {i.id for t, g in groups(items).items() for name, part in g.items() if (t, name) in chosen for i in part}
    return [i for i in items if i.type in whole or i.id in ids]


class Dialog(QDialog):
    def __init__(self, parent, items, have, chosen, limit, folder, free):
        """have(item): is it downloaded already. free(folder): text about the room there."""
        super().__init__(parent)
        self.setWindowTitle("Archive mode")
        self.resize(460, 600)
        self.items, self.free = items, free
        self.had = {i.id for i in items if have(i)}
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Tick the categories to download completely.", wordWrap=True))
        find = QLineEdit(placeholderText="Search categories", clearButtonEnabled=True)
        find.textChanged.connect(self.find)
        lay.addWidget(find)
        self.tree = QTreeWidget(columnCount=2, headerHidden=True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        found = groups(items)
        for type_, name in NAMES:
            if type_ not in found:
                continue
            top = self.row(self.tree, f"All {name if name == 'HDRIs' else name.lower()}",
                           sum(i.type == type_ for i in items), (type_, ""), chosen)
            for label, part in found[type_].items():
                self.row(top, label, len(part), (type_, label), chosen)
            if (type_, "") in chosen:
                self.tick(top)
            top.setExpanded(True)
        self.tree.itemChanged.connect(self.changed)
        lay.addWidget(self.tree, 1)
        self.size = QComboBox(toolTip="Assets that don't come in this size are taken a size smaller")
        for k, text in SIZES:
            self.size.addItem(text, k)
        self.size.setCurrentIndex(max(0, self.size.findData(limit)))
        lay.addWidget(self.size)
        line = QHBoxLayout()
        self.where = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        change = QPushButton("Change…")
        change.clicked.connect(self.change)
        line.addWidget(self.where, 1)
        line.addWidget(change)
        lay.addLayout(line)
        self.count = QLabel(wordWrap=True)
        lay.addWidget(self.count)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Add up the size…", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.set_folder(folder)
        self.recount()

    def row(self, parent, name, n, key, chosen):
        row = QTreeWidgetItem(parent, [name, f"{n:,}"])
        row.setData(0, Qt.ItemDataRole.UserRole, key)
        row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.setCheckState(0, BOX.Checked if key in chosen else BOX.Unchecked)
        return row

    def rows(self):
        for n in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(n)
            yield top
            for m in range(top.childCount()):
                yield top.child(m)

    def tick(self, top):
        for m in range(top.childCount()):
            top.child(m).setCheckState(0, top.checkState(0))

    def changed(self, row):
        self.tree.blockSignals(True)
        if row.parent() is None:
            self.tick(row)
        elif row.checkState(0) == BOX.Unchecked:
            row.parent().setCheckState(0, BOX.Unchecked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()
        self.recount()

    def chosen(self):
        return {tuple(r.data(0, Qt.ItemDataRole.UserRole)) for r in self.rows() if r.checkState(0) == BOX.Checked}

    def wanted(self):
        return picked(self.items, self.chosen())

    def recount(self):
        items = self.wanted()
        had = sum(i.id in self.had for i in items)
        self.count.setText(f"{len(items):,} assets" + (f", you already have {had:,} of them" if had else "")
                           if items else "Nothing ticked yet.")
        self.go.setEnabled(len(items) > had)

    def find(self, text):
        text = text.strip().lower()
        for n in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(n)
            for m in range(top.childCount()):
                top.child(m).setHidden(text not in top.child(m).text(0).lower())

    def set_folder(self, folder):
        self.folder = folder
        self.where.setText(f"Into {folder}\n{self.free(folder)}")

    def change(self):
        start = self.folder
        while not os.path.isdir(start):
            start = os.path.dirname(start)
        path = QFileDialog.getExistingDirectory(self, "Select where the archive goes", start)
        if path:
            self.set_folder(path)
