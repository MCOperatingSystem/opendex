# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenDex's window."""
import json
import os
import signal
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import (QAbstractListModel, QEvent, QFileSystemWatcher, QItemSelection, QItemSelectionModel, QMimeData,
                          QModelIndex, QObject, QPoint, QProcess, QProcessEnvironment, QRect, QRunnable,
                          QSize, Qt, QThreadPool, QTimer, QUrl, pyqtSignal)
from PyQt6.QtGui import (QColor, QDesktopServices, QDrag, QFont, QIcon, QImage, QKeySequence,
                         QPainter, QPalette, QPen, QPixmap, QShortcut, QStandardItem,
                         QStandardItemModel)
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                             QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
                             QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QSplitter,
                             QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QToolButton, QTreeView,
                             QVBoxLayout, QWidget)

from . import archive, batch, blender, collect, online, paths, scan
from .dark_mode import apply_color_scheme
from .library import TYPES, Library, search
from .look import files as look_files
from .look.client import Look
from .render import TOO_BIG, Page, Previews, smallest, spec_for
from .server import QT_IMAGES, Server, tiny

CARD = 168
CHECK_EVERY = 5 * 60            # seconds between looks for new files, and only while in use
KEEP_PICTURES = 250             # in memory, 0.4 MB each; the rest is read from the drive again
FOLDER = Qt.ItemDataRole.UserRole + 1


def size_text(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000


def reveal(path):
    """Shows a file in the file manager, selected if the file manager can."""
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        return
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
        return
    url = QUrl.fromLocalFile(path).toString(QUrl.ComponentFormattingOption.FullyEncoded)
    try:
        r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                            "--object-path", "/org/freedesktop/FileManager1", "--method",
                            "org.freedesktop.FileManager1.ShowItems", json.dumps([url]), ""],
                           capture_output=True, timeout=5)
        if r.returncode == 0:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


class Work(QObject):
    """Runs a function on another thread and hands its result back to the window."""
    done = pyqtSignal(object, object)           # result, error
    step = pyqtSignal(object)

    def __init__(self, parent, fn, then, step=None):
        super().__init__(parent)
        self.done.connect(lambda r, e: (then(r, e), self.deleteLater()))
        if step:
            self.step.connect(step)

        def run():
            try:
                result = (fn(), None)
            except Exception as e:
                result = (None, e)
            try:
                self.done.emit(*result)
            except RuntimeError:
                pass
        # Not right away: fn may use the name this gets, which is only there after __init__
        QTimer.singleShot(0, lambda: threading.Thread(target=run, daemon=True).start())


# ---- the grid --------------------------------------------------------------------------------

class Cards(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.items, self.pictures, self.rows = [], {}, None
        self.none = set()                       # looked at, has no picture
        self.checked = lambda item: False
        self.keep = KEEP_PICTURES

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.UserRole:
            return self.items[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole,
                    Qt.ItemDataRole.AccessibleTextRole):
            return self.items[index.row()].name
        return None

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled

    def set_items(self, items):
        self.beginResetModel()
        self.items, self.rows = items, None
        self.endResetModel()

    def row_of(self, id_):
        if self.rows is None:
            self.rows = {a.id: i for i, a in enumerate(self.items)}
        return self.rows.get(id_, -1)

    def set_picture(self, id_, img):
        if img.isNull():
            self.none.add(id_)
        else:
            self.none.discard(id_)
            self.pictures[id_] = QPixmap.fromImage(img)
            while len(self.pictures) > self.keep:
                del self.pictures[next(iter(self.pictures))]
        row = self.row_of(id_)
        if row >= 0:
            i = self.index(row)
            self.dataChanged.emit(i, i)


class CardPainter(QStyledItemDelegate):
    def __init__(self, view, model):
        super().__init__(view)
        self.view, self.cards = view, model

    def sizeHint(self, option, index):
        return QSize(self.view.cell, self.view.cell + 40)

    def paint(self, p, option, index):
        item = index.data(Qt.ItemDataRole.UserRole)
        pal = option.palette
        r = option.rect.adjusted(6, 4, -6, -4)
        box = QRect(r.left(), r.top(), r.width(), r.width())
        p.save()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        on = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0x24, 0x27, 0x2b) if not hover else QColor(0x2f, 0x33, 0x38))
        p.drawRoundedRect(box, 8, 8)
        pic = self.cards.pictures.get(item.id)
        if pic:
            inner = box.adjusted(6, 6, -6, -6)
            s = pic.size().scaled(inner.size(), Qt.AspectRatioMode.KeepAspectRatio)
            spot = QRect(QPoint(0, 0), s)
            spot.moveCenter(inner.center())
            p.drawPixmap(spot, pic)
        else:
            p.setPen(QColor(0x9a, 0xa0, 0xa6))
            f = QFont(option.font)
            waiting = item.id not in self.cards.none
            if not waiting:
                f.setPointSizeF(f.pointSizeF() * 1.4)
                f.setBold(True)
            p.setFont(f)
            text = "…" if waiting else getattr(item, "ext", "").upper() or "?"
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            p.setFont(option.font)
        if self.cards.checked(item):
            dot = QRect(box.right() - 26, box.top() + 6, 20, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0x27, 0xae, 0x60))
            p.drawEllipse(dot)
            p.setPen(QColor("white"))
            p.drawText(dot, Qt.AlignmentFlag.AlignCenter, "✓")
        if on:
            p.setPen(QPen(pal.color(QPalette.ColorRole.Highlight), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 8, 8)
        fm = option.fontMetrics
        line = QRect(r.left() + 2, box.bottom() + 4, r.width() - 4, fm.height())
        p.setPen(pal.color(QPalette.ColorRole.Text))
        p.drawText(line, Qt.AlignmentFlag.AlignVCenter, fm.elidedText(item.name, Qt.TextElideMode.ElideRight, line.width()))
        line.translate(0, fm.height())
        p.setPen(pal.color(QPalette.ColorRole.PlaceholderText))
        p.drawText(line, Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(item.subtitle(), Qt.TextElideMode.ElideRight, line.width()))
        p.restore()


class Grid(QListView):
    drag = pyqtSignal(list)
    seen = pyqtSignal()
    look = pyqtSignal()
    zoomed = pyqtSignal(int)
    typed = pyqtSignal(str)                     # goes to the search box

    def __init__(self, model):
        super().__init__()
        self.cell = CARD
        self.setModel(model)
        self.setItemDelegate(CardPainter(self, model))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(2000)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMouseTracking(True)
        self.soon = QTimer(self, singleShot=True, interval=60)
        self.soon.timeout.connect(self.seen)
        self.verticalScrollBar().valueChanged.connect(lambda: self.soon.start())
        self.doubleClicked.connect(lambda i: self.look.emit())
        model.modelReset.connect(lambda: self.soon.start())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.soon.start()

    def mousePressEvent(self, e):
        self.on_card = self.indexAt(e.position().toPoint()).isValid()
        super().mousePressEvent(e)

    def startDrag(self, actions):
        items = self.chosen()
        if items and self.on_card:              # not from the empty space beside the cards
            now = self.currentIndex().row()     # the one under the mouse goes first
            items.sort(key=lambda a: self.model().row_of(a.id) != now)
            self.drag.emit(items)

    def card(self, item):
        """The picture of a card, to carry around while dragging."""
        size = QSize(140, 180)
        ratio = self.devicePixelRatioF()
        pic = QPixmap(size * ratio)
        pic.setDevicePixelRatio(ratio)
        pic.fill(Qt.GlobalColor.transparent)
        p = QPainter(pic)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(QPalette.ColorRole.Base))
        p.drawRoundedRect(QRect(QPoint(0, 0), size), 8, 8)
        o = QStyleOptionViewItem()
        o.initFrom(self)
        o.state = QStyle.StateFlag.State_Enabled
        o.rect = QRect(QPoint(0, 0), size)
        self.itemDelegate().paint(p, o, self.model().index(self.model().row_of(item.id)))
        p.end()
        return pic

    def chosen(self):
        rows = sorted(i.row() for i in self.selectionModel().selectedIndexes())
        return [self.model().items[r] for r in rows]

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.modifiers():
            self.look.emit()
            return
        if e.text().isprintable() and e.text().strip() and not e.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            self.typed.emit(e.text())
            return
        super().keyPressEvent(e)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.cell = max(96, min(320, self.cell + (16 if e.angleDelta().y() > 0 else -16)))
            self.scheduleDelayedItemsLayout()
            self.zoomed.emit(self.cell)
            e.accept()
            return
        super().wheelEvent(e)

    def on_screen(self):
        n = self.model().rowCount()
        if not n:
            return []
        w, h = self.viewport().width(), self.viewport().height()
        per_row = max(1, w // max(1, self.cell))
        top = self.indexAt(QPoint(self.cell // 2, 4))
        for y in (30, 60):
            if not top.isValid():
                top = self.indexAt(QPoint(self.cell // 2, y))
        first = top.row() if top.isValid() else 0
        count = (h // (self.cell + 40) + 3) * per_row
        self.model().keep = max(KEEP_PICTURES, 2 * count)
        return self.model().items[first:first + count]


class FileList(QListWidget):
    """The files an asset is made of. Dragging from here gives the plain files to any program."""

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setIconSize(QSize(36, 36))
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)

    def startDrag(self, actions):
        files = [i.data(FOLDER) for i in self.selectedItems()]
        if files:
            start_drag(self, files, self.selectedItems()[0].icon().pixmap(48, 48))


def start_drag(source, files, pixmap):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(f) for f in files])
    d = QDrag(source)
    d.setMimeData(mime)
    if pixmap and not pixmap.isNull():
        d.setPixmap(pixmap)
        d.setHotSpot(QPoint(-12, -12))          # beside the pointer, so the target stays visible
    return d.exec(Qt.DropAction.CopyAction)


# ---- the big viewer ----------------------------------------------------------------------------

class Viewer(QWidget):
    closed = pyqtSignal()
    move = pyqtSignal(int)
    said = pyqtSignal(dict)

    def __init__(self, server, parent):
        super().__init__(parent)
        self.server, self.view, self.ready, self.asset = server, None, False, None
        self.unload = QTimer(self, singleShot=True, interval=20000)     # gives the memory back
        self.unload.timeout.connect(self.drop_view)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(0x17, 0x19, 0x1c))
        for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Text):
            pal.setColor(role, QColor("#dddddd"))
        self.setPalette(pal)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        hint = QLabel("Space or Esc closes · ← → next asset · Tab next view")
        close = QToolButton(text="✕", autoRaise=True, toolTip="Close")
        close.clicked.connect(self.close_it)
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(hint)
        top.addWidget(close)
        self.lay = QVBoxLayout(self)
        self.lay.addLayout(top)
        self.hide()

    def make_view(self):
        self.ready = False
        self.view = QWebEngineView(self)
        page = Page(self.view)
        page.setBackgroundColor(QColor(0x17, 0x19, 0x1c))
        page.said.connect(self.heard)
        page.renderProcessTerminated.connect(self.crashed)
        self.view.setPage(page)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.view.setAcceptDrops(False)
        self.lay.addWidget(self.view, 1)
        self.view.setUrl(QUrl(self.server.page()))
        self.view.installEventFilter(self)
        QApplication.instance().installEventFilter(self)

    def drop_view(self):
        if self.view:
            QApplication.instance().removeEventFilter(self)
            self.view.deleteLater()
            self.view, self.ready = None, False

    def crashed(self, *a):
        self.drop_view()
        self.title.setText(f"{self.asset.name}: this file is too much for the 3D view")

    def heard(self, m):
        if m["what"] == "ready":
            self.ready = True
            self.send()
        self.said.emit(m)
        if os.environ.get('OPENDEX_DEBUG'):
            print('[viewer]', m, flush=True)

    def show_asset(self, asset):
        self.unload.stop()
        self.asset = asset
        self.title.setText(f"{asset.name}  ·  {asset.subtitle()}")
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        if self.view is None:
            self.make_view()
        else:
            self.send()

    def send(self):
        if not (self.ready and self.asset):
            return
        a = self.asset
        if a.type == "project":
            from .render import cache_path
            p = cache_path(a)
            spec = {"type": "image", "url": self.server.url(p if os.path.exists(p) else a.main)}
        elif smallest(a) > TOO_BIG.get(a.type, 1 << 60):
            spec = {"type": "none", "why": "it would take more memory than is safe. Dragging it out still works"}
        else:
            spec = spec_for(a, self.server, 2048)
        self.view.page().runJavaScript(f"show({json.dumps(spec)}); 0")

    def close_it(self):
        if self.isVisible():
            self.hide()
            self.asset = None
            if self.view and self.ready:
                self.view.page().runJavaScript("hide(); 0")
            self.unload.start()
            self.closed.emit()

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.KeyPress and self.isVisible() and isinstance(obj, QWidget) \
                and (obj is self or self.isAncestorOf(obj)):
            return self.key(e)
        return False

    def key(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Space, Qt.Key.Key_Escape):
            if not e.isAutoRepeat():
                self.close_it()
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.move.emit(-1)
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.move.emit(1)
        elif k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            if self.view:
                self.view.page().runJavaScript(f"nextView({1 if k == Qt.Key.Key_Tab else -1}); 0")
        else:
            return False
        return True


# ---- the window --------------------------------------------------------------------------------

class Bar(QFrame):
    """One line at the top with something to know or do."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.text = QLabel(wordWrap=True)
        self.button = QPushButton()
        self.close_ = QToolButton(text="✕", autoRaise=True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 4, 4)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.button)
        lay.addWidget(self.close_)
        self.close_.clicked.connect(self.closed)
        self.button.clicked.connect(lambda: self.act and self.act())
        self.act = self.on_close = None
        self.hide()

    def say(self, text, button="", act=None, on_close=None):
        self.text.setText(text)
        self.button.setText(button)
        self.button.setVisible(bool(button))
        self.act, self.on_close = act, on_close
        self.show()

    def closed(self):
        self.hide()
        if self.on_close:
            self.on_close()


class Browser(QWidget):
    """Search, type buttons and the grid: used by both tabs."""

    def __init__(self, types, hint):
        super().__init__()
        self.cards = Cards(self)
        self.grid = Grid(self.cards)
        self.search = QLineEdit(placeholderText=hint, clearButtonEnabled=True)
        self.type = None
        row = QHBoxLayout()
        self.search.setMinimumWidth(150)
        row.addWidget(self.search, 1)
        self.grid.typed.connect(lambda t: (self.search.setFocus(), self.search.insert(t)))
        self.photo = QToolButton(icon=QIcon.fromTheme("camera-photo"), toolTip="Search with a picture")
        if self.photo.icon().isNull():
            self.photo.setText("Picture…")
        self.photo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(self.photo)
        self.kinds = QButtonGroup(self)
        self.kinds.setExclusive(False)
        for key, label in types:
            b = QPushButton(label, checkable=True)
            b.setProperty("kind", key)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.kinds.addButton(b)
            row.addWidget(b)
        self.kinds.buttonClicked.connect(self.kind)
        self.few = QComboBox(toolTip="Kind of asset")       # instead of the buttons in a narrow window
        self.few.addItem("All kinds", None)
        for key, label in types:
            self.few.addItem(label, key)
        self.few.activated.connect(self.kind_few)
        self.few.hide()
        row.addWidget(self.few)
        self.ext = QComboBox(toolTip="File type")
        self.sort = QComboBox(toolTip="Order")
        row.addWidget(self.ext)
        row.addWidget(self.sort)
        self.empty = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.empty)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        lay.addWidget(self.stack, 1)
        self.changed = lambda: None

    def kind(self, button):
        for b in self.kinds.buttons():
            if b is not button:
                b.setChecked(False)
        self.type = button.property("kind") if button.isChecked() else None
        self.few.setCurrentIndex(self.few.findData(self.type) if self.type else 0)
        self.changed()

    def kind_few(self):
        self.type = self.few.currentData()
        for b in self.kinds.buttons():
            b.setChecked(b.property("kind") == self.type)
        self.changed()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        buttons = self.kinds.buttons()
        rest = sum(w.sizeHint().width() + 6 for w in [self.photo, self.ext, self.sort] + buttons)
        narrow = e.size().width() < rest + 240
        if narrow == self.few.isHidden():
            self.few.setVisible(narrow)
            for b in buttons:
                b.setVisible(not narrow)

    def minimumSizeHint(self):
        return QSize(480, 200)                  # the buttons give way to a list, see resizeEvent

    def show_items(self, items, empty):
        """Shows items and keeps what was selected selected."""
        keep = {a.id for a in self.grid.chosen()}
        top = self.grid.verticalScrollBar().value()
        self.cards.set_items(items)
        rows = [r for r in map(self.cards.row_of, keep) if r >= 0]
        if rows:
            sel, marked = self.grid.selectionModel(), QItemSelection()
            for row in rows:
                marked.select(self.cards.index(row), self.cards.index(row))
            sel.setCurrentIndex(self.cards.index(rows[-1]), QItemSelectionModel.SelectionFlag.NoUpdate)
            sel.select(marked, QItemSelectionModel.SelectionFlag.Select)
        self.grid.verticalScrollBar().setValue(top)
        self.empty.setText(empty)
        self.stack.setCurrentIndex(0 if items else 1)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OpenDex")
        self.resize(1320, 820)
        self.settings = paths.load_settings()
        self.roots = [r for r in self.settings.get("folders", []) if isinstance(r, str)]
        self.offline = set()
        self.server = Server()
        self.lib = Library()
        self.previews = Previews(self.server, self)
        self.previews.ready.connect(self.picture)
        self.previews.left.connect(self.progress)
        self.look = Look(self.previews, self.settings, self)
        self.look.labelled.connect(self.new_labels)
        self.look.answered.connect(self.look_answer)
        self.look.status.connect(lambda: self.progress(self.previews.waiting()))
        self.look_id, self.looks = 0, {}        # {"text" or "like": ..., "mine": {}, "web": {}}
        self.unpacking = None
        self.getting = None                     # the download, while there is one
        self.look_soon = QTimer(self, singleShot=True, interval=350)
        self.look_soon.timeout.connect(self.ask_look)
        self.look_shown = QTimer(self, singleShot=True, interval=30000)     # labels come in all the time
        self.online_ready.connect(self.online_picture)
        self.scanner, self.again, self.buffer = None, [], b""
        self.folder = ""

        self.tabs = QTabBar(drawBase=False, expanding=False)
        self.tabs.addTab("My assets")
        self.tabs.addTab("Free online")
        self.tabs.currentChanged.connect(self.tab)
        self.bar = Bar()
        self.pages = QStackedWidget()
        self.pages.addWidget(self.make_welcome())
        self.pages.addWidget(self.make_local())
        self.pages.addWidget(self.make_online())
        middle = QWidget()
        lay = QVBoxLayout(middle)
        lay.addWidget(self.tabs)
        lay.addWidget(self.bar)
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(middle)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.blender_button = QPushButton("Set up Blender", flat=True)
        self.blender_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.blender_button.clicked.connect(self.setup_blender)
        self.look_button = QPushButton("", flat=True)
        self.look_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.look_button.clicked.connect(self.look_menu)
        self.statusBar().addPermanentWidget(self.look_button)
        self.statusBar().addPermanentWidget(self.blender_button)
        # The 3D view needs a window that's drawn with OpenGL. Without this Qt makes a new window when
        # the view opens for the first time: it blinks, jumps, and the keyboard goes elsewhere.
        self.gl = QOpenGLWidget(middle)
        self.gl.hide()
        self.viewer = Viewer(self.server, middle)
        self.viewer.move.connect(self.step)
        self.viewer.closed.connect(self.viewer_closed)

        for key, fn in (("Ctrl+F", self.focus_search), ("Ctrl+O", self.add_folder), ("F5", self.refresh)):
            QShortcut(QKeySequence(key), self, activated=fn)
        self.typing = QTimer(self, singleShot=True, interval=0)
        self.typing.timeout.connect(self.apply)
        self.rebuild = QTimer(self, singleShot=True, interval=400)
        self.rebuild.timeout.connect(self.library_changed)
        self.watch = QFileSystemWatcher(self)
        self.watch_soon = QTimer(self, singleShot=True, interval=1500)
        self.watch.directoryChanged.connect(lambda p: self.watch_soon.isActive() or self.watch_soon.start())
        self.watch_soon.timeout.connect(self.check_changes)
        self.looked, self.stale = 0, False
        self.blender_ready = None               # not known yet
        QApplication.instance().applicationStateChanged.connect(self.in_use)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)

        self.setAcceptDrops(True)
        self.look.start()
        self.look_state()
        if self.roots:
            try:
                db = scan.open_index()
                self.lib.load(db, self.roots)
                db.close()
            except Exception as e:              # the scan makes a new index
                print(f"index: {e}", file=sys.stderr)
            self.library_changed()
        self.tab(0)
        QTimer.singleShot(200, self.refresh)
        QTimer.singleShot(600, self.check_blender)

    # -- making the window
    def make_welcome(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        big = QLabel("Pick a folder with your 3D models, textures or HDRIs",
                     alignment=Qt.AlignmentFlag.AlignCenter)
        f = big.font()
        f.setPointSizeF(f.pointSizeF() * 1.7)
        big.setFont(f)
        small = QLabel("It can be as messy as you like. Nothing in it gets moved, renamed or changed.",
                       alignment=Qt.AlignmentFlag.AlignCenter)
        pick = QPushButton(QIcon.fromTheme("folder-open"), "Select a folder")
        pick.clicked.connect(self.add_folder)
        lay.addWidget(big)
        lay.addWidget(small)
        lay.addSpacing(12)
        lay.addWidget(pick, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(2)
        return page

    def make_local(self):
        self.local = Browser(TYPES, "Search your assets  (Ctrl+F)")
        b = self.local
        b.changed = self.apply
        b.search.textChanged.connect(lambda: (self.typing.start(), self.typed()))
        b.photo.clicked.connect(self.pick_photo)
        b.search.returnPressed.connect(b.grid.setFocus)
        b.ext.addItem("All files", None)
        b.ext.activated.connect(lambda: self.apply())
        for label, key in (("Name", "name"), ("Newest", "newest"), ("Biggest", "size")):
            b.sort.addItem(label, key)
        b.sort.activated.connect(lambda: self.apply())
        b.grid.cell = self.settings.get("card", CARD) if isinstance(self.settings.get("card"), int) else CARD
        b.grid.zoomed.connect(lambda n: self.keep("card", n))
        b.grid.seen.connect(lambda: self.previews.want(
            [a for a in b.grid.on_screen() if a.id not in b.cards.pictures and a.id not in b.cards.none]))
        b.grid.look.connect(self.open_viewer)
        b.grid.drag.connect(self.drag_assets)
        b.grid.selectionModel().selectionChanged.connect(lambda *a: self.details())
        b.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        b.grid.customContextMenuRequested.connect(self.asset_menu)

        self.tree = QTreeView(headerHidden=True)
        self.tree.setIndentation(14)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree_model = QStandardItemModel(self)
        self.tree.setModel(self.tree_model)
        self.tree.selectionModel().currentChanged.connect(self.pick_folder)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.folder_menu)
        add = QPushButton(QIcon.fromTheme("folder-new"), "Add a folder")
        add.clicked.connect(self.add_folder)
        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tree, 1)
        self.parts_box = QCheckBox("Textures of models")
        self.parts_box.setToolTip("Also list the textures that belong to a 3D model as assets of their own")
        self.parts_box.setChecked(self.settings.get("model_textures") is True)
        self.parts_box.toggled.connect(self.toggle_parts)
        self.lib.parts_too = self.parts_box.isChecked()
        lay.addWidget(self.parts_box)
        lay.addWidget(add)
        left.setMinimumWidth(170)

        self.d_name = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        f = self.d_name.font()
        f.setBold(True)
        self.d_name.setFont(f)
        self.d_picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.d_picture.setFixedHeight(220)
        self.d_info = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.d_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.d_labels = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText,
                               toolTip="What OpenDex sees in it. Click one to find more.")
        self.d_labels.linkActivated.connect(self.local.search.setText)
        self.d_size = QComboBox(toolTip="Texture size to use when you drag it out")
        self.d_size.activated.connect(lambda: self.keep("texture_size", self.d_size.currentData()))
        self.d_show = QPushButton(QIcon.fromTheme("document-open-folder"), "Show in folder")
        self.d_show.clicked.connect(lambda: self.d_asset and reveal(self.d_asset.main))
        self.d_files = FileList()
        self.d_hint = QLabel("Drag files from here into any program.", wordWrap=True)
        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        self.d_unpack = QPushButton(QIcon.fromTheme("archive-extract"), "Unpack it")
        self.d_unpack.setToolTip("Into a folder beside it. The zip stays.")
        self.d_unpack.clicked.connect(lambda: self.d_asset and self.unpack(self.d_asset))
        for w in (self.d_picture, self.d_name, self.d_info, self.d_labels, self.d_unpack, self.d_size, self.d_show, self.d_files, self.d_hint):
            lay.addWidget(w, 1 if w is self.d_files else 0)
        right.setMinimumWidth(210)
        self.d_asset = None

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(b)
        split.addWidget(right)
        split.setSizes([220, 820, 280])
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        self.details()
        return split

    def make_online(self):
        self.web = Browser([t for t in TYPES if t[0] in ("material", "model", "hdri")],
                           "Search free textures, models and HDRIs  (Ctrl+F)")
        b = self.web
        b.changed = self.apply_online
        b.search.textChanged.connect(lambda: (self.apply_online(), self.typed()))
        b.photo.clicked.connect(self.pick_photo)
        b.ext.addItem("All sites", None)
        for s in online.SOURCES:
            b.ext.addItem(s, s)
        b.ext.setToolTip("Website")
        b.ext.activated.connect(lambda: self.apply_online())
        b.sort.addItem("Newest", "newest")
        b.sort.addItem("Name", "name")
        b.sort.activated.connect(lambda: self.apply_online())
        b.cards.checked = lambda it: self.have(it)
        b.grid.seen.connect(self.want_online)
        b.grid.drag.connect(self.drag_online)
        b.grid.look.connect(self.open_online)
        b.grid.selectionModel().selectionChanged.connect(lambda *a: self.online_details())
        self.o_name = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        f = self.o_name.font()
        f.setBold(True)
        self.o_name.setFont(f)
        self.o_picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.o_picture.setFixedHeight(220)
        self.o_info = QLabel(wordWrap=True)
        self.o_size = QComboBox()
        self.o_get = QPushButton(QIcon.fromTheme("download"), "Download")
        self.o_get.clicked.connect(self.download)
        self.o_bar = QProgressBar()
        self.o_stop = QPushButton("Cancel")
        self.o_stop.clicked.connect(self.stop_download)
        self.o_open = QPushButton("Show in My assets")
        self.o_open.clicked.connect(self.open_online)
        self.o_page = QPushButton("Open its web page", flat=True)
        self.o_page.clicked.connect(lambda: self.o_item and QDesktopServices.openUrl(QUrl(self.o_item.page)))
        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        for w in (self.o_picture, self.o_name, self.o_info, self.o_size, self.o_get, self.o_bar, self.o_stop,
                  self.o_open, self.o_page):
            lay.addWidget(w)
        lay.addStretch(1)
        # many at once: what's selected, or everything the search shows
        self.m_size = QComboBox(toolTip="Assets that don't come in this size are taken a size smaller")
        for k in (1, 2, 4, 8):
            self.m_size.addItem(f"Up to {k}K", k)
        self.m_size.setCurrentIndex(max(0, self.m_size.findData(self.settings.get("many_size", 2))))
        self.m_size.activated.connect(lambda: self.keep("many_size", self.m_size.currentData()))
        self.m_get = QPushButton(QIcon.fromTheme("download"), "")
        self.m_get.clicked.connect(self.download_many)
        self.m_all = QPushButton("Archive mode…", toolTip="Download whole categories")
        self.m_all.clicked.connect(self.archive_mode)
        self.m_text = QLabel(wordWrap=True)
        self.m_bar = QProgressBar()
        self.m_stop = QPushButton("Stop")
        self.m_stop.clicked.connect(lambda: self.many and self.many.set())
        for w in (self.m_size, self.m_get, self.m_all, self.m_text, self.m_bar, self.m_stop):
            lay.addWidget(w)
        for w in (self.m_text, self.m_bar, self.m_stop):
            w.hide()
        self.many, self.many_left, self.many_said = None, [], ""
        right.setMinimumWidth(210)
        split = QSplitter()
        split.addWidget(b)
        split.addWidget(right)
        split.setSizes([1040, 280])
        split.setStretchFactor(0, 1)
        split.setChildrenCollapsible(False)
        self.o_item, self.o_choices, self.o_cache = None, [], {}
        self.items, self.loading, self.jobs = {}, set(), {}
        self.o_pool = QThreadPool(self)
        self.o_pool.setMaxThreadCount(3)
        self.o_asked = set()
        self.online_details()
        return split

    # -- small things
    def keep(self, key, value):
        self.settings[key] = value
        try:
            paths.save_settings(self.settings)
        except OSError as e:
            self.bar.say(f"The settings can't be saved: {e.strerror}.")

    def tab(self, i):
        self.pages.setCurrentIndex(2 if i == 1 else 1 if self.roots else 0)
        if i == 1:
            self.load_online()
        self.progress(self.previews.waiting())

    def browser(self):
        return self.web if self.tabs.currentIndex() == 1 else self.local

    def focus_search(self):
        self.viewer.close_it()
        self.browser().search.setFocus()
        self.browser().search.selectAll()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, lambda: self.viewer.setGeometry(self.centralWidget().rect()))

    def progress(self, left):
        if self.tabs.currentIndex() == 1:
            n = self.web.cards.rowCount()
            self.status.setText("  ·  ".join(filter(None, (f"{n:,} free assets" if n else "", self.many_said))))
            return
        n = self.local.cards.rowCount()
        parts = [f"{n:,} asset{'' if n == 1 else 's'}"] if self.roots else []
        if self.scanner:
            parts.append("looking through your folders…")
        if left:
            parts.append(f"making previews, {left:,} left")
        if self.many_said:
            parts.append(self.many_said)
        if self.look.text():
            parts.append(self.look.text())
        self.status.setText("  ·  ".join(parts))

    # -- folders
    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Select a folder with 3D assets",
                                                os.path.expanduser("~"))
        if path:
            self.add_root(path)

    def add_root(self, path):
        path = os.path.abspath(path)
        if path in ("/", "/proc", "/sys", "/dev", os.environ.get("SystemDrive", "C:") + "\\"):
            self.bar.say("That's the whole system. Pick the folder or drive your assets are on.")
            return
        for r in self.roots:
            if paths.inside(path, r):
                self.bar.say(f"{path} is already in the list, as part of {r}.")
                return
        for r in [r for r in self.roots if paths.inside(r, path)]:
            self.remove_root(r, ask=False)
        self.roots.append(path)
        self.keep("folders", self.roots)
        self.library_changed()
        self.tabs.setCurrentIndex(0)
        self.tab(0)
        self.start_scan([path])

    def remove_root(self, path, ask=True):
        if ask and QMessageBox.question(
                self, "OpenDex", f"Take {path} off the list?\n\nThe folder and its files stay as they are."
        ) != QMessageBox.StandardButton.Yes:
            return
        self.roots.remove(path)
        self.lib.drop_root(path)
        self.offline.discard(path)
        self.keep("folders", self.roots)
        try:
            db = scan.open_index()
            db.execute("DELETE FROM dirs WHERE root=?", (path,))
            db.commit()
            db.close()
        except Exception as e:
            print(f"index: {e}", file=sys.stderr)
        self.folder = ""
        self.library_changed()
        self.tab(self.tabs.currentIndex())

    def check_changes(self):
        """Something changed in a folder. A program writing files all day must not keep this busy."""
        wait = 20 - (time.monotonic() - self.looked)
        if not self.isActiveWindow():
            self.stale = True                   # when the window is used again
        elif wait > 0:
            QTimer.singleShot(int(wait * 1000) + 100, lambda: self.watch_soon.isActive() or self.watch_soon.start())
        else:
            self.refresh()

    def in_use(self, state):
        if state == Qt.ApplicationState.ApplicationActive and self.looked and (
                self.stale or time.monotonic() - self.looked > CHECK_EVERY):
            self.stale = False
            self.watch_soon.start()
        if state == Qt.ApplicationState.ApplicationActive and self.blender_ready is False:
            self.check_blender()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            self.previews.pause(self.isMinimized() or self.viewer.isVisible())

    def refresh(self, full=False):
        self.start_scan(self.roots, full)

    def start_scan(self, roots, full=False):
        if not roots:
            return
        if self.scanner:
            self.again += [r for r in roots if r not in self.again]
            return
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        lib = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env.insert("PYTHONPATH", lib)
        env.insert("PYTHONIOENCODING", "utf-8")
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedErrorChannel)
        p.readyReadStandardOutput.connect(self.scanned)
        p.finished.connect(self.scan_done)
        p.errorOccurred.connect(lambda e: e == QProcess.ProcessError.FailedToStart and self.scan_done())
        self.scanner, self.buffer = p, b""
        self.looked = time.monotonic()
        p.start(sys.executable, ["-m", "opendex.scan"] + (["--full"] if full else []) + list(roots))
        self.progress(self.previews.waiting())

    def scanned(self):
        self.buffer += bytes(self.scanner.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        changed = False
        for line in lines:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if "done" in m:
                before = m["done"] in self.offline
                (self.offline.discard if m["online"] else self.offline.add)(m["done"])
                changed |= before == m["online"]
            elif m["root"] in self.roots:
                self.lib.put(m["dir"], m["root"], m["assets"])
                changed = True
        if changed and not self.rebuild.isActive():
            self.rebuild.start()

    def scan_done(self, *a):
        if self.scanner is None:
            return
        self.scanned()
        self.scanner.deleteLater()
        self.scanner = None
        self.looked = time.monotonic()
        self.watch_folders()
        self.progress(self.previews.waiting())
        if self.lib.all() and not self.look.on and not self.settings.get("look_asked") and not self.bar.isVisible() \
                and self.isVisible():
            self.offer_look()
        if self.again:
            roots, self.again = [r for r in self.again if r in self.roots], []
            QTimer.singleShot(500, lambda: self.start_scan(roots))

    def watch_folders(self):
        """Notice new files right away. Only so many folders: the regular check covers the rest."""
        want = set([p for r, p in self.lib.dirs][:3000]) | {r for r in self.roots if os.path.isdir(r)}
        have = set(self.watch.directories())
        if have - want:
            self.watch.removePaths(list(have - want))
        if want - have:
            self.watch.addPaths(list(want - have))

    def library_changed(self):
        self.build_tree()
        exts = {}
        for a in self.lib.all():
            exts[a.ext] = exts.get(a.ext, 0) + 1
        box = self.local.ext
        now = box.currentData()
        box.clear()
        box.addItem("All files", None)
        for e in sorted(exts):
            box.addItem(f"{e.upper()} ({exts[e]:,})", e)
        box.setCurrentIndex(max(0, box.findData(now)))
        self.look.feed(self.lib.all())
        self.apply()
        self.web.grid.viewport().update()

    def build_tree(self):
        counts = self.lib.counts()
        open_ = set()

        def note(parent):
            for i in range(self.tree_model.rowCount(parent)):
                ix = self.tree_model.index(i, 0, parent)
                if self.tree.isExpanded(ix):
                    open_.add(ix.data(FOLDER))
                    note(ix)
        note(QModelIndex())
        first = self.tree_model.rowCount() == 0
        self.tree.selectionModel().blockSignals(True)
        self.tree_model.clear()
        kids = {}
        for p in counts:
            kids.setdefault(os.path.dirname(p), []).append(p)
        icon = QIcon.fromTheme("folder")

        def item(path, name):
            it = QStandardItem(icon, f"{name}  ({counts.get(path, 0):,})")
            it.setData(path, FOLDER)
            it.setToolTip(path)
            return it
        n = len(self.lib.listed(""))
        top = QStandardItem(QIcon.fromTheme("folder-stash", icon), f"All assets  ({n:,})")
        top.setData("", FOLDER)
        self.tree_model.appendRow(top)
        items = {"": top}
        for root in self.roots:
            it = item(root, os.path.basename(root) or root)
            if root in self.offline:
                it.setText(f"{os.path.basename(root) or root}  (not connected)")
                it.setEnabled(True)
            self.tree_model.appendRow(it)
            stack = [(root, it)]
            while stack:
                path, parent = stack.pop()
                items[path] = parent
                for k in sorted(kids.get(path, []), key=str.lower):
                    name, passed = os.path.basename(k), [k]
                    # Folders with only one folder in them share its line
                    while len(kids.get(k, ())) == 1 and counts[kids[k][0]] == counts[k]:
                        k = kids[k][0]
                        name += " / " + os.path.basename(k)
                        passed.append(k)
                    child = item(k, name)
                    items.update((p, child) for p in passed)
                    parent.appendRow(child)
                    stack.append((k, child))
        for path in open_ | (set(self.roots) if first and len(self.roots) == 1 else set()):
            if path in items:
                self.tree.setExpanded(items[path].index(), True)
        if self.folder not in items:
            self.folder = ""
        self.tree.setCurrentIndex(items[self.folder].index())
        self.tree.selectionModel().blockSignals(False)

    def pick_folder(self, index, old=None):
        path = index.data(FOLDER)
        if path is not None and path != self.folder:
            self.folder = path
            self.local.grid.verticalScrollBar().setValue(0)
            self.apply()

    def folder_menu(self, pos):
        ix = self.tree.indexAt(pos)
        path = ix.data(FOLDER) if ix.isValid() else None
        m = QMenu(self)
        if path:
            m.addAction(QIcon.fromTheme("document-open-folder"), "Open folder",
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
        m.addAction(QIcon.fromTheme("view-refresh"), "Look through everything again", lambda: self.refresh(True))
        if path in self.roots:
            m.addAction(QIcon.fromTheme("list-remove"), "Take off the list", lambda: self.remove_root(path))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # -- my assets
    def apply(self):
        b = self.local
        text = b.search.text()
        looks = self.looks
        if "like" in looks:                     # only what looks like a picture, the closest first
            fits = looks["mine"]
            items = [a for a in search(self.lib.listed(self.folder), "", b.type, b.ext.currentData())
                     if self.look.key(a) in fits]
            items = sorted(items, key=lambda a: -fits[a.key])[:100]
            text = looks["like"]
        else:
            items = search(self.lib.listed(self.folder, bool(text.strip())), text, b.type, b.ext.currentData(), b.sort.currentData(),
                           labels=self.look.labels_of if self.look.on else None,
                           looks=looks.get("mine") if looks.get("text") == text.strip() else None)
        if text.strip() or b.type or b.ext.currentData():
            empty = "Nothing found."
            if self.folder:
                empty += " Click “All assets” on the left to search everywhere."
        elif self.scanner or self.rebuild.isActive():
            empty = "Looking through your folders…"
        elif self.folder in self.offline:
            empty = "This drive isn't connected."
        else:
            empty = "No 3D models, textures or HDRIs in here."
        b.show_items(items, empty)
        self.details()
        self.progress(self.previews.waiting())

    def picture(self, id_, img):
        if id_ == self.previews.extra:
            self.previews.extra = None
            if self.local.cards.row_of(id_) < 0 or id_ not in {a.id for a in self.local.grid.on_screen()}:
                return                          # nobody is looking at it: don't keep it in memory
        self.local.cards.set_picture(id_, img)
        if self.d_asset and self.d_asset.id == id_:
            self.details_picture()

    def details_picture(self):
        pic = self.local.cards.pictures.get(self.d_asset.id)
        self.d_picture.setPixmap(pic.scaled(260, 216, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation) if pic else QPixmap())

    def details_labels(self):
        words = self.look.labels_of(self.d_asset) if self.d_asset else ""
        self.d_labels.setText(" · ".join(f'<a href="{w}">{w}</a>' for w in words.split(", ")))
        self.d_labels.setVisible(bool(words))

    @staticmethod
    def files_of(a):
        """[(asset, file)] to list for an asset: colour first, and a model's textures with it."""
        first = sorted(a.files, key=lambda f: a.type == "material" and f[1] != "color")
        return [(a, f) for f in first] + [(b, f) for b in a.parts for f in b.files]

    def details(self):
        chosen = self.local.grid.chosen()
        a = self.d_asset = chosen[0] if len(chosen) == 1 else None
        for w in (self.d_picture, self.d_info, self.d_show, self.d_files, self.d_hint):
            w.setVisible(a is not None)
        self.d_size.hide()
        self.d_unpack.hide()
        self.details_labels()
        self.d_files.clear()
        if not a:
            self.d_name.setText(f"{len(chosen)} selected" if chosen else
                                "Click an asset to see its files.\n\nSpace opens it big.")
            return
        self.d_name.setText(a.name)
        self.details_picture()
        total = 0
        sizes = set()
        self.d_unpack.setVisible(a.type == "zip")
        for of, f in self.files_of(a)[:200]:
            path = os.path.join(of.dir, f[0])
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
            sizes.add(f[2])
            it = QListWidgetItem(QIcon.fromTheme("image-x-generic" if f[1] not in ("", "model") else "document-open"),
                                 f"{f[0]}\n{of.file_label(f)}")
            it.setData(FOLDER, path)
            it.setToolTip(path)
            self.d_files.addItem(it)
        self.d_info.setText(f"{a.subtitle()}\n{size_text(total)}\n{a.dir}")
        sizes = sorted(s for s in sizes if s >= 1024)
        if a.type == "material" and len(sizes) > 1:
            self.d_size.clear()
            for s in (1024, 2048, 4096, 8192):
                self.d_size.addItem(f"Drag out up to {s // 1024}K", s)
            self.d_size.addItem("Drag out the biggest size", 0)
            self.d_size.setCurrentIndex(max(0, self.d_size.findData(self.settings.get("texture_size", 2048))))
            self.d_size.show()
        if a.type in ("material", "image") or a.parts:
            self.small_icons(a)

    def toggle_parts(self, on):
        self.lib.parts_too = on
        self.keep("model_textures", on)
        self.library_changed()

    def unpack(self, a):
        """Zipped downloads: into a folder beside the zip, then shown."""
        if self.unpacking:
            return
        stop = self.unpacking = threading.Event()
        said = {"at": 0}

        def progress(done, total):
            if time.monotonic() - said["at"] > 0.2:
                said["at"] = time.monotonic()
                work.step.emit(100 * done // max(1, total))

        def done(folder, error):
            self.unpacking = None
            if error:
                self.bar.say(f"{a.name} couldn't be unpacked. {online.explain(error)}")
                return
            self.bar.hide()
            if folder:
                self.start_scan([a.root])
        self.bar.say(f"Unpacking {a.name}…", "Cancel", stop.set)
        work = Work(self, lambda: archive.unpack(a.main, progress, stop.is_set), done,
                    lambda p: self.unpacking is stop and self.bar.say(f"Unpacking {a.name}: {p}%", "Cancel", stop.set))

    def small_icons(self, a):
        def load():
            time.sleep(0.25)                    # not for every asset passed with the arrow keys
            out = []
            every = self.files_of(a)
            for i, (of, f) in enumerate(every[:40]):
                if a is not self.d_asset:
                    break
                low = f[0].lower()
                if os.path.splitext(low)[1] in QT_IMAGES:
                    out.append((i, tiny(os.path.join(of.dir, f[0]))))
            return out

        def show(result, error):
            if a is self.d_asset and result:
                for i, img in result:
                    if not img.isNull() and i < self.d_files.count():
                        self.d_files.item(i).setIcon(QIcon(QPixmap.fromImage(img)))
        Work(self, load, show)

    def asset_menu(self, pos):
        items = self.local.grid.chosen()
        if not items:
            return
        a = items[0]
        m = QMenu(self)
        if len(items) == 1:
            m.addAction(QIcon.fromTheme("view-preview"), "Unpack it  (Space)" if a.type == "zip" else
                        "Look at it  (Space)", self.open_viewer)
            m.addAction(QIcon.fromTheme("edit-find"), "Find ones that look like this", lambda: self.find_like(a))
            m.addAction(QIcon.fromTheme("document-open"), "Open with its program",
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(a.main)))
            m.addAction(QIcon.fromTheme("document-open-folder"), "Show in folder", lambda: reveal(a.main))
            m.addAction(QIcon.fromTheme("edit-copy-path"), "Copy its location",
                        lambda: QApplication.clipboard().setText(a.main))

        def copy():
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(p) for i in items for p in i.paths()])
            QApplication.clipboard().setMimeData(mime)
        m.addAction(QIcon.fromTheme("edit-copy"), "Copy the files", copy)
        m.exec(self.local.grid.viewport().mapToGlobal(pos))

    def plain_files(self, a):
        limit = self.settings.get("texture_size", 2048)
        if a.type == "material":
            maps = a.maps(limit if isinstance(limit, int) else 2048)
            return [maps[k] for k in sorted(maps, key=lambda k: k != "color")]     # some programs take only one
        if a.type == "hdri":
            return [a.main]
        return a.paths()

    def say_install(self):
        self.bar.say(("Blender asks one last time to install a newer OpenDex add-on. From then on it updates by itself. "
                      if blender.older() else "The first time, Blender asks to install the OpenDex add-on. ")
                     + "Click OK there and it goes on with what you dragged.")

    def drag_assets(self, items):
        """To Blender goes one note that says which asset it is, to anything else its files."""
        gone = [a for a in items if not os.path.exists(a.main)]
        if gone:
            self.bar.say(f"{gone[0].name} isn't there any more, or its drive isn't connected.")
            self.refresh()
            return
        pic = self.local.grid.card(items[0])
        exe = blender.running()
        if exe and items[0].type == "zip":
            self.bar.say("It's still zipped. Unpack it first, then drag it into Blender.", "Unpack it",
                         lambda: self.unpack(items[0]))
            return
        # Blender makes nothing useful of loose texture files, so it always gets the note
        if exe and blender.takes(items[0]) and (len(items) == 1 or items[0].type == "material"):
            try:
                note = blender.drop_file(items[0], self.settings.get("texture_size", 2048))
                ready = blender.installed(exe)
                what = note if ready else blender.first_drop(note, items[0])
            except OSError as e:
                self.bar.say(f"This can't be dragged: {e.strerror}.")
                return
            if not ready:
                self.blender_ready = False      # looked at again when this window is used next
                self.say_install()
            start_drag(self.local.grid, [what], pic)
            return
        start_drag(self.local.grid, [f for a in items for f in self.plain_files(a)], pic)

    # -- search by look
    def look_state(self):
        self.look_button.setText("Search by look: " + (
            "getting ready…" if self.getting else "off" if not self.look.on else
            "paused" if self.look.paused else "on"))

    def look_menu(self):
        if self.getting:
            self.bar.show()
        elif not self.look.on:
            self.offer_look()
        else:
            m = QMenu(self)
            if self.look.paused:
                m.addAction("Go on labelling my assets", lambda: self.pause_look(False))
            else:
                m.addAction("Pause labelling", lambda: self.pause_look(True))
            m.addAction("Turn off and delete its files", self.drop_look)
            m.exec(self.look_button.mapToGlobal(QPoint(0, -m.sizeHint().height())))

    def pause_look(self, on):
        self.keep("look_paused", on)
        self.look.pause(on)
        self.look_state()

    def offer_look(self):
        self.bar.say("Search by look finds “mossy rock” or a photo of it even when the file is called IMG_0231. "
                     "It labels your assets on this computer, slowly in the background. It needs a "
                     f"{look_files.download_size() >> 20} MB download once, and nothing of yours is sent anywhere.",
                     "Turn it on", self.get_look, lambda: self.keep("look_asked", True))

    def get_look(self):
        if self.getting:
            return
        stop = self.getting = threading.Event()
        said = {"at": 0}

        def progress(done, total):
            if time.monotonic() - said["at"] > 0.2:
                said["at"] = time.monotonic()
                work.step.emit((done, total))

        def step(p):
            if self.getting is stop and not stop.is_set():
                self.bar.say(f"Getting search by look ready: {100 * p[0] // max(1, p[1])}% of {size_text(p[1])}",
                             "Cancel", stop.set)

        def done(result, error):
            self.getting = None
            if isinstance(error, online.Stopped):
                self.bar.hide()
            elif error:
                self.bar.say(f"Search by look couldn't be set up. {online.explain(error)}", "Try again", self.get_look)
            else:
                self.keep("look", True)
                self.keep("look_asked", True)
                self.look.start()
                self.look.feed(self.lib.all())
                self.bar.say("Search by look is on. Type what something looks like, or click the camera to search "
                             "with a picture. Your own assets are added one by one.")
            self.look_state()
        self.bar.say("Getting search by look ready…", "Cancel", stop.set)
        work = Work(self, lambda: look_files.download(progress, stop.is_set), done, step)
        self.look_state()

    def drop_look(self):
        self.look.stop()
        self.keep("look", False)
        self.looks = {}
        look_files.remove()
        self.apply()
        self.look_state()

    def new_labels(self):
        self.details_labels()
        if self.browser() is self.local and self.local.search.text().strip() and "like" not in self.looks \
                and not self.look_shown.isActive():
            self.look_shown.start()
            self.apply()

    def typed(self):
        if "like" in self.looks:
            self.looks = {}
            self.bar.hide()
        if self.look.on:
            self.look_soon.start()

    def ask_look(self):
        text = self.browser().search.text().strip()
        if self.look.on and len(text) > 2 and self.looks.get("text") != text:
            self.look_id = self.look.ask(text=text)
            self.look_for = {"text": text}

    def look_answer(self, m):
        if m["id"] != self.look_id:
            return
        if "error" in m:
            if "like" in self.look_for:
                self.bar.say(m["error"])
            return
        self.looks = {**self.look_for, "mine": dict(m["mine"]), "web": dict(m["web"])}
        if "like" in self.looks:
            self.bar.say(f"Looks like: {self.looks['like']}", "Show everything again", self.end_like, self.end_like)
        self.apply()
        self.apply_online()

    def end_like(self):
        self.looks = {}
        self.bar.hide()
        self.apply()
        self.apply_online()

    def find_like(self, asset):
        self.start_like(asset.name, key=self.look.key(asset))

    def start_like(self, name, **question):
        if not self.look.on:
            self.offer_look()
            return
        for b in (self.local, self.web):        # words and a picture together would only confuse
            b.search.clear()
        self.look_soon.stop()
        self.look_id = self.look.ask(**question)
        self.look_for = {"like": name}
        self.bar.say("Looking…")

    def pick_photo(self):
        if not self.look.on:
            self.offer_look()
            return
        path, _ = QFileDialog.getOpenFileName(self, "Search with a picture", os.path.expanduser("~"),
                                              "Pictures (" + " ".join("*" + e for e in sorted(QT_IMAGES)) + ")")
        if path:
            self.start_like(os.path.basename(path), picture=path)

    @staticmethod
    def dropped(e):
        urls = e.mimeData().urls() if e.source() is None else []
        path = urls[0].toLocalFile() if len(urls) == 1 else ""
        return path if os.path.splitext(path)[1].lower() in QT_IMAGES else ""

    def dragEnterEvent(self, e):
        if self.dropped(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        path = self.dropped(e)
        if path:
            e.acceptProposedAction()
            self.start_like(os.path.basename(path), picture=path)

    # -- the big viewer
    def open_viewer(self):
        chosen = self.local.grid.chosen()
        ix = self.local.grid.currentIndex()
        a = ix.data(Qt.ItemDataRole.UserRole) if ix.isValid() else chosen[0] if chosen else None
        if a and a.type == "zip":
            self.unpack(a)
        elif a:
            self.previews.pause(True)
            self.viewer.show_asset(a)

    def viewer_closed(self):
        self.previews.pause(False)
        self.local.grid.setFocus()

    def step(self, d):
        row = self.local.grid.currentIndex().row() + d
        if 0 <= row < self.local.cards.rowCount():
            ix = self.local.cards.index(row)
            a = ix.data(Qt.ItemDataRole.UserRole)
            self.local.grid.setCurrentIndex(ix)
            if a.type == "zip":
                self.viewer.close_it()
            else:
                self.viewer.show_asset(a)

    # -- Blender
    def check_blender(self):
        def look():
            exe = blender.running()
            have, ready = bool(blender.commands()), blender.installed(exe)
            if have and not ready and not exe and blender.older():
                ready = not blender.install()   # it was set up before: only a newer version of the add-on
            return have, ready

        def done(result, error):
            have, ready = result or (False, False)
            if ready and self.blender_ready is False:
                self.bar.hide()                 # it was set up from a drag
            self.blender_ready = ready
            self.blender_button.setVisible(have)
            self.blender_button.setText("Blender is set up ✓" if ready else "Set up Blender")
            if have and not ready and not self.settings.get("blender_asked"):
                self.offer_blender()
        Work(self, look, done)

    def offer_blender(self):
        self.bar.say("Drag textures, models and HDRIs straight into Blender, with the material already set up.",
                     "Set up Blender", self.setup_blender, lambda: self.keep("blender_asked", True))

    def setup_blender(self):
        exe = blender.running()
        if exe and not blender.installed(exe):
            self.bar.say("Blender is open, so it's quick: drag any asset into its 3D view and click OK there.")
            return
        self.bar.say("Setting up Blender…")
        self.blender_button.setEnabled(False)

        def done(problem, error):
            self.blender_button.setEnabled(True)
            problem = str(error) if error else problem
            if problem:
                short, _, details = problem.partition("\n\n")
                self.bar.say(short, "Details" if details else "",
                             lambda: QMessageBox.information(self, "OpenDex", details))
                return
            self.keep("blender_asked", True)
            self.blender_button.setText("Blender is set up ✓")
            self.bar.say("Blender is ready. Drag a texture onto an object, or a model or HDRI into the 3D view.")
        Work(self, blender.install, done)

    # -- free online assets
    def load_online(self):
        for name in online.SOURCES:
            if name in self.items or name in self.loading:
                continue
            self.loading.add(name)

            def done(result, error, name=name):
                self.loading.discard(name)
                if error:
                    self.bar.say(f"{name}: {online.explain(error)}", "Try again", self.retry_online)
                else:
                    self.items[name] = result[0]
                self.apply_online()
                self.offer_rest()
            Work(self, online.LISTS[name], done)
        self.apply_online()

    def retry_online(self):
        self.bar.hide()
        self.load_online()

    def apply_online(self):
        b = self.web
        words = b.search.text().lower().split()
        site = b.ext.currentData()
        items = [i for name, part in self.items.items() if not site or site == name for i in part
                 if not b.type or i.type == b.type]
        looks, alike = self.looks, []
        if "like" in looks:
            fits, words = looks["web"], []
            items = sorted((i for i in items if i.id in fits), key=lambda i: -fits[i.id])[:100]
        elif words:
            fits = looks.get("web", {}) if looks.get("text") == b.search.text().strip() else {}
            alike = sorted((i for i in items if i.id in fits and not all(w in i.low for w in words)),
                           key=lambda i: -fits[i.id])
            items = [i for i in items if all(w in i.low for w in words)]
        if "like" in looks:
            pass
        elif b.sort.currentData() == "name":
            items.sort(key=lambda i: i.name.lower())
        else:                                   # each site newest first, taking turns
            place, turn = {}, {}
            for i in sorted(items, key=lambda i: -i.date):
                turn[i.source] = turn.get(i.source, 0) + 1
                place[i.id] = turn[i.source]
            items.sort(key=lambda i: (place[i.id], i.source))
        b.show_items(items + alike, "Loading…" if self.loading else "Nothing found." if self.items else
                     "The free libraries can't be reached right now.")
        self.online_details()
        if self.tabs.currentIndex() == 1:
            self.progress(0)

    def want_online(self):
        if self.tabs.currentIndex() != 1:
            return
        cards = self.web.cards
        for item in self.web.grid.on_screen():
            if item.id in cards.pictures or item.id in self.o_asked or not item.thumb:
                continue
            self.o_asked.add(item.id)
            self.o_pool.start(_OnlinePicture(item, self))

    online_ready = pyqtSignal(str, QImage)

    def online_picture(self, id_, img):
        self.o_asked.discard(id_)
        self.web.cards.set_picture(id_, img)
        if img.isNull():
            self.o_asked.add(id_)               # not again until the next start
        if self.o_item and self.o_item.id == id_:
            self.online_details()

    def target(self):
        """Downloads go into the first folder, or a new one if there's none."""
        for r in self.roots:
            if r not in self.offline and os.access(r, os.W_OK):
                return os.path.join(r, "Free online assets") if os.path.basename(r) != "Free online assets" else r
        return os.path.expanduser("~/Free online assets")

    def have(self, item):
        """The folder this was downloaded to, or ''."""
        places = self.settings.get("downloaded", {})
        path = places.get(item.id, "") if isinstance(places, dict) else ""
        return path if path and os.path.isdir(path) else ""

    def online_details(self):
        chosen = self.web.grid.chosen()
        item = self.o_item = chosen[0] if len(chosen) == 1 else None
        for w in (self.m_size, self.m_get):
            w.setVisible(item is None and self.many is None and self.web.cards.rowCount() > 0)
        self.m_all.setVisible(item is None and self.many is None and bool(self.items) and not self.loading)
        for w in (self.o_picture, self.o_info, self.o_page):
            w.setVisible(item is not None)
        for w in (self.o_size, self.o_get, self.o_bar, self.o_stop, self.o_open):
            w.hide()
        if not item:
            n = len(chosen) or self.web.cards.rowCount()
            self.o_name.setText(f"{n:,} selected" if chosen else
                                "Everything here is free to use for anything, also to sell (CC0).")
            self.m_get.setText(f"Download {n:,}…" if chosen else f"Download all {n:,} shown…")
            return
        self.o_name.setText(item.name)
        self.o_info.setText(item.subtitle())
        pic = self.web.cards.pictures.get(item.id)
        self.o_picture.setPixmap(pic.scaled(260, 216, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation) if pic else QPixmap())
        if item.id in self.jobs:
            self.o_bar.show()
            self.o_stop.show()
            return
        self.o_open.setVisible(bool(self.have(item)))
        options = self.o_cache.get(item.id)
        if options is None:
            self.o_get.setText("Looking up sizes…")
            self.o_get.setEnabled(False)
            self.o_get.show()

            def done(result, error):
                if error:
                    if self.o_item is item:
                        self.o_info.setText(online.explain(error))
                        self.o_get.hide()
                    return
                self.o_cache[item.id] = result
                if self.o_item is item:
                    self.online_details()
            Work(self, lambda: online.choices(item), done)
            return
        if not options:
            self.o_info.setText(item.subtitle() + "\nThere's nothing to download for this one.")
            return
        self.o_size.clear()
        for label, size, files in options:
            self.o_size.addItem(f"{label}  ·  {size_text(size)}" if size else label)
        self.o_size.setCurrentIndex(online.best_choice(options))
        self.o_size.show()
        self.o_get.setText("Download again" if self.have(item) else "Download")
        self.o_get.setEnabled(True)
        self.o_get.show()

    def download(self):
        item = self.o_item
        options = self.o_cache.get(item.id) if item else None
        if not options or item.id in self.jobs:
            return
        choice = options[max(0, self.o_size.currentIndex())]
        self.fetch(item, lambda: choice)

    def fetch(self, item, pick, progress_=lambda done, total: None, done_=lambda folder, error: None):
        """Downloads one asset. pick() gives the choice, on the other thread."""
        root = self.target()
        stop = self.jobs[item.id] = threading.Event()
        state = {"at": 0}

        def step(p):
            progress_(*p)
            if self.o_item is item:
                self.o_bar.setRange(0, 1000 if p[1] else 0)
                self.o_bar.setValue(int(1000 * p[0] / p[1]) if p[1] else 0)

        def progress(done, total):
            if time.monotonic() - state["at"] > 0.1:
                state["at"] = time.monotonic()
                work.step.emit((done, total))

        def done(folder, error):
            del self.jobs[item.id]
            if error:
                if not isinstance(error, online.Stopped):
                    self.bar.say(f"{item.name} couldn't be downloaded. {online.explain(error)}")
            else:
                self.note_download({item.id: folder}, root)
            self.online_details()
            done_(folder, error)
        work = Work(self, lambda: online.download(item, pick(), root, progress, stop.is_set), done, step)
        self.o_bar.setRange(0, 0)
        self.online_details()
        return stop

    def note_download(self, folders, root):
        """folders: {item id: folder} that were just downloaded below root."""
        places = self.settings.get("downloaded")
        places = places if isinstance(places, dict) else {}
        places.update(folders)
        self.keep("downloaded", places)
        inside = next((r for r in self.roots if paths.inside(root, r)), None)
        if not inside:
            self.roots.append(root)
            self.keep("folders", self.roots)
        self.start_scan([inside or root])
        self.web.grid.viewport().update()

    # many at once
    def archive_mode(self):
        """Whole categories, into a folder of its own if wanted."""
        saved = self.settings.get("archive")
        saved = saved if isinstance(saved, dict) else {}
        items = [i for part in self.items.values() for i in part]
        folder = saved.get("folder")
        d = collect.Dialog(self, items, self.have, {tuple(c) for c in saved.get("chosen", [])}, saved.get("limit", 2),
                           folder if folder and os.path.isdir(folder) else self.target(),
                           lambda f: f"{size_text(batch.room(f))} free")
        if d.exec():
            self.keep("archive", {"chosen": sorted(d.chosen()), "limit": d.size.currentData(), "folder": d.folder})
            self.download_many(items=d.wanted(), root=d.folder, limit=d.size.currentData())

    def download_many(self, *a, items=None, root=None, limit=None):
        """Adds up the sizes, asks, and downloads one after another."""
        if self.many:
            return
        items = items or self.web.grid.chosen() or list(self.web.cards.items)
        new = [i for i in items if not self.have(i) and i.id not in self.jobs]
        if not new:
            self.bar.say("You already have all of these.")
            return
        if root and root != self.target() and not os.path.isdir(root):
            self.bar.say(f"{root} isn't there. Connect the drive it's on first.", "Try again",
                         lambda: (self.bar.hide(), self.download_many(items=items, root=root, limit=limit)))
            return
        stop = self.many = threading.Event()
        root, limit = root or self.target(), limit or self.m_size.currentData()
        self.many_show("Adding up the sizes…", 0, 1)

        def done(result, error):
            self.many_end()
            if error:
                if not isinstance(error, online.Stopped):
                    self.bar.say(online.explain(error))
                return
            plan, bad = result
            if not plan:
                self.bar.say("The website has nothing to download for these.")
            elif self.ask_many(plan, len(items) - len(new), root):
                self.fetch_many(plan, root, limit)
        work = Work(self, lambda: batch.sizes(new, limit, self.o_cache, lambda *n: work.step.emit(n), stop.is_set),
                    done, lambda n: self.many is stop and self.many_show(
                        f"Adding up the sizes… {n[0]:,} of {n[1]:,}", *n))

    def ask_many(self, plan, had, root):
        size, free, n = batch.total(plan), batch.room(root), len(plan)
        what = f"{n:,} asset{'' if n == 1 else 's'}, {'about ' if batch.guessed(plan) else ''}{size_text(size)}"
        if size > free:
            QMessageBox.information(self, "OpenDex", f"That's {what}, and there's only room for "
                                    f"{size_text(free)} in {root}.\n\nPick a smaller size, fewer assets or, "
                                    "in archive mode, a folder on another drive.")
            return False
        box = QMessageBox(QMessageBox.Icon.Question, "OpenDex", f"Download {what}?", parent=self)
        box.setInformativeText(f"They go into {root}, where {size_text(free)} is free." + (
            f" The {had:,} you already have {'is' if had == 1 else 'are'} left out." if had else "")
            + " They come one after another, and you can stop at any time.")
        yes = box.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is yes

    def fetch_many(self, plan, root, limit):
        stop = self.many = threading.Event()
        size, n, about = batch.total(plan), len(plan), "about " if batch.guessed(plan) else ""
        begun, said, fresh = time.monotonic(), {"at": 0, "scan": time.monotonic(), "wait": 20}, {}
        self.keep("downloads_left", [i.id for i, _ in plan])
        self.keep("downloads_to", [root, limit])

        def step(p):
            if isinstance(p[0], str):           # an asset is there
                fresh[p[0]] = p[1]
                if time.monotonic() - said["scan"] > said["wait"]:
                    said["scan"], said["wait"] = time.monotonic(), min(600, said["wait"] * 1.5)
                    self.note_many(fresh, root)
                return
            if self.many is not stop:
                return
            at, done = p
            text = f"Downloading {min(at + 1, n):,} of {n:,}  ·  {size_text(done)} of {about}{size_text(size)}"
            gone = time.monotonic() - begun
            if gone > 10 and done:
                text += f"  ·  {batch.time_text(gone * (size - done) / done)} left"
            self.many_show(text, done, size)

        def progress(at, done):
            if time.monotonic() - said["at"] > 0.3:
                said["at"] = time.monotonic()
                work.step.emit((at, done))

        def done(result, error):
            self.many_end()
            failed, left, why = result or ([], [i for i, _ in plan if i.id not in fresh], error)
            if fresh:
                self.note_many(fresh, root)
            got = n - len(failed) - len(left)
            self.keep("downloads_left", [i.id for i in left])
            text = f"{got:,} of {n:,} downloaded." if failed or left else \
                f"{'Both are' if n == 2 else 'It is' if n == 1 else f'All {n:,} are'} downloaded and in My assets."
            if why:
                text += " " + online.explain(why)
            if failed:
                text += f" The website didn't give out {', '.join(i.name for i in failed[:3])}" + (
                    f" and {len(failed) - 3:,} more." if len(failed) > 3 else ".")
            again = left or failed
            self.bar.say(text, "Go on" if left else "Try again" if failed else "",
                         lambda: (self.bar.hide(), self.download_many(items=again, root=root, limit=limit)),
                         lambda: self.keep("downloads_left", []))
        work = Work(self, lambda: batch.run(plan, root, limit, self.o_cache, progress, lambda i, f: work.step.emit((i.id, f)),
                                            stop.is_set), done, step)
        step((0, 0))

    def note_many(self, fresh, root):
        self.note_download(fresh, root)
        left = self.settings.get("downloads_left") or []
        self.keep("downloads_left", [i for i in left if i not in fresh])
        fresh.clear()

    def many_show(self, text, at, of):
        self.many_said = text
        self.m_text.setText(text)
        self.m_bar.setRange(0, 1000)
        self.m_bar.setValue(int(1000 * at / of) if of else 0)
        if self.m_bar.isHidden():
            for w in (self.m_text, self.m_bar, self.m_stop):
                w.show()
            self.online_details()
        self.progress(self.previews.waiting())

    def many_end(self):
        self.many, self.many_said = None, ""
        for w in (self.m_text, self.m_bar, self.m_stop):
            w.hide()
        self.online_details()
        self.progress(self.previews.waiting())

    def offer_rest(self):
        """The app was closed in the middle of many downloads."""
        ids = self.settings.get("downloads_left")
        if self.many or self.loading or not isinstance(ids, list) or not ids or self.many_left is None:
            return
        self.many_left = None                   # once
        wanted = set(map(str, ids))
        items = [i for part in self.items.values() for i in part if i.id in wanted and not self.have(i)]
        to = self.settings.get("downloads_to")
        root, limit = to if isinstance(to, list) and len(to) == 2 else (None, None)
        if items:
            self.bar.say(f"{len(items):,} downloads are left from last time.", "Go on",
                         lambda: (self.bar.hide(), self.download_many(items=items, root=root, limit=limit)),
                         lambda: self.keep("downloads_left", []))

    def stop_download(self):
        if self.o_item and self.o_item.id in self.jobs:
            self.jobs[self.o_item.id].set()

    def downloaded_assets(self, item):
        folder = self.have(item)
        found = self.lib.under(folder) if folder else []
        main = [a for a in found if a.type == item.type]
        return main or found

    def open_online(self):
        found = self.downloaded_assets(self.o_item) if self.o_item else []
        if not found:
            return
        self.tabs.setCurrentIndex(0)
        b = self.local
        b.search.clear()
        for k in b.kinds.buttons():
            k.setChecked(False)
        b.type = None
        b.ext.setCurrentIndex(0)
        self.folder = ""
        self.library_changed()
        row = b.cards.row_of(found[0].id)
        if row >= 0:
            b.grid.setCurrentIndex(b.cards.index(row))
            b.grid.scrollTo(b.cards.index(row))
            b.grid.setFocus()

    def drag_online(self, items):
        item = items[0]
        found = self.downloaded_assets(item)
        if found:
            self.drag_assets(found[:1])
        elif item.id in self.jobs or self.many and item.id in (self.settings.get("downloads_left") or []):
            self.bar.say(f"{item.name} is still being downloaded.")
        elif not blender.running():
            self.bar.say("Open Blender to drag this straight into it, or download it first to drag it anywhere else.")
        else:
            self.drag_ahead(item)

    def drag_ahead(self, item):
        """Into Blender before it's downloaded: the download starts when Blender has it."""
        try:
            note = blender.waiting_note(item)
            what = note if blender.installed(blender.running()) else blender.first_drop(note, item)
        except OSError as e:
            self.bar.say(f"This can't be dragged: {e.strerror}.")
            return
        if what != note:
            self.blender_ready = False
            self.say_install()
        took = start_drag(self.web.grid, [what], self.web.grid.card(item)) != Qt.DropAction.IgnoreAction
        if took and what == note:
            self.fetch_for_blender(item, note)
            return
        # The add-on may still have to be installed, and not every system says how a drag ended
        end = time.monotonic() + (300 if what != note else 10)
        wait = QTimer(self, interval=300)

        def look():
            if blender.taken(note):
                self.fetch_for_blender(item, note)
            elif time.monotonic() < end:
                return
            wait.stop()
            wait.deleteLater()
        wait.timeout.connect(look)
        wait.start()

    def fetch_for_blender(self, item, note):
        if item.id in self.jobs:
            blender.tell(note, "failed", why="it's already being downloaded")
            return
        said = {"at": 0.0}
        size = self.settings.get("texture_size", 2048)

        def pick():
            options = batch.look_up(item, self.o_cache)
            if not options:
                raise ValueError("The website has nothing to download for it.")
            return options[online.best_choice(options, max(1, size // 1024) if size else 2)]

        def beat():                             # also when nothing moves, so Blender knows it's not forgotten
            if blender.called_off(note):
                stop.set()
            blender.tell(note, "loading", at=said["at"])

        def progress(done, total):
            said["at"] = min(1.0, done / total) if total else 0.0

        def done(folder, error):
            pulse.stop()
            pulse.deleteLater()
            if error:
                blender.tell(note, "stopped" if isinstance(error, online.Stopped) else "failed",
                             why=online.explain(error))
                return

            def ready(data, error):
                if error:
                    blender.tell(note, "failed", why=online.explain(error))
                else:
                    blender.tell(note, "ready", drop=data)
            Work(self, lambda: blender.drop_data(blender.asset_in(folder, item.type), size), ready)
        pulse = QTimer(self, interval=500)
        pulse.timeout.connect(beat)
        stop = self.fetch(item, pick, progress, done)
        pulse.start()

    def closeEvent(self, e):
        for stop in [*self.jobs.values(), self.many]:
            if stop:
                stop.set()
        if self.scanner:
            self.scanner.finished.disconnect()
            self.scanner.kill()
            self.scanner.waitForFinished(2000)
        for stop in (self.getting, self.unpacking):
            if stop:
                stop.set()
        self.look.close()
        self.previews.pause(True)
        super().closeEvent(e)


class _OnlinePicture(QRunnable):
    def __init__(self, item, window):
        super().__init__()
        self.item, self.window = item, window

    def run(self):
        from .server import read_image
        try:
            img = read_image(online.thumb(self.item), 320)
        except Exception:
            img = QImage()
        try:
            self.window.online_ready.emit(self.item.id, img)
        except RuntimeError:
            pass


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(os, "nice"):
        os.nice(5)                              # everything else on the computer goes first
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    # 3D is drawn by the graphics card, or the processor where that's not possible. Putting the
    # page into the window always goes through the processor: some drivers show nothing otherwise.
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        flags + " --enable-unsafe-swiftshader --ignore-gpu-blocklist --disable-gpu-compositing").strip()
    paths.move_old()
    QApplication.setApplicationName("opendex")
    QApplication.setApplicationDisplayName("OpenDex")
    QApplication.setDesktopFileName("opendex")
    app = QApplication(sys.argv)
    apply_color_scheme(app)
    app.setWindowIcon(QIcon.fromTheme("folder-image"))
    w = Window()
    for a in sys.argv[1:]:
        if os.path.isdir(a):
            w.add_root(a)
    w.show()
    return app.exec()
