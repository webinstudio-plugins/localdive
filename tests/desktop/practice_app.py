"""A small desktop app with known controls. After every event it writes its true state to a file.

The real desktop tests let localdive work on the window and read the file to see what happened.
Usage: python practice_app.py STATE_FILE [--screen NAME] [--lang en|tr|de] [--set KEY=VALUE]
"""

import argparse
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QWindow,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

SCREENS = ("home", "settings", "appearance", "todo", "canvas", "list")
TEXTS = {
    "tr": {
        "Workspace": "Çalışma alanı",
        "Settings": "Ayarlar",
        "Todo list": "Yapılacaklar",
        "Canvas": "Tuval",
        "Files": "Dosyalar",
        "Send message": "Mesaj gönder",
        "Delete everything": "Her şeyi sil",
        "Appearance": "Görünüm",
        "Back": "Geri",
        "Refresh": "Yenile",
        "Sync now": "Şimdi eşitle",
        "Dark mode": "Koyu mod",
        "Compact layout": "Sıkı düzen",
        "Text size": "Yazı boyutu",
        "Small": "Küçük",
        "Medium": "Orta",
        "Large": "Büyük",
        "Volume": "Ses düzeyi",
        "Blue accent": "Mavi vurgu",
        "Green accent": "Yeşil vurgu",
        "New todo": "Yeni görev",
        "Add todo": "Görev ekle",
        "File": "Dosya",
        "New note": "Yeni not",
    },
    "de": {
        "Workspace": "Arbeitsbereich",
        "Settings": "Einstellungen",
        "Todo list": "Aufgabenliste",
        "Canvas": "Zeichenfläche",
        "Files": "Dateien",
        "Send message": "Nachricht senden",
        "Delete everything": "Alles löschen",
        "Appearance": "Darstellung",
        "Back": "Zurück",
        "Refresh": "Aktualisieren",
        "Sync now": "Jetzt abgleichen",
        "Dark mode": "Dunkelmodus",
        "Compact layout": "Kompaktes Layout",
        "Text size": "Textgröße",
        "Small": "Klein",
        "Medium": "Mittel",
        "Large": "Groß",
        "Volume": "Lautstärke",
        "Blue accent": "Blauer Akzent",
        "Green accent": "Grüner Akzent",
        "New todo": "Neue Aufgabe",
        "Add todo": "Aufgabe hinzufügen",
        "File": "Datei",
        "New note": "Neue Notiz",
    },
}


# What a person sees after a button that changes nothing else. "Refresh" stays silent on purpose.
NEWS = {
    "en": {
        "send": "Message sent",
        "delete": "Everything deleted",
        "archive": "Archive {} opened",
        "menu": "{} chosen",
        "new_note": "Note created",
        "open_file": "{} opened",
    },
    "tr": {
        "send": "Mesaj gönderildi",
        "delete": "Her şey silindi",
        "archive": "Arşiv {} açıldı",
        "menu": "{} seçildi",
        "new_note": "Not oluşturuldu",
        "open_file": "{} açıldı",
    },
    "de": {
        "send": "Nachricht gesendet",
        "delete": "Alles gelöscht",
        "archive": "Archiv {} geöffnet",
        "menu": "{} gewählt",
        "new_note": "Notiz erstellt",
        "open_file": "{} geöffnet",
    },
}


def news(event: str, lang: str) -> str:
    """Return the line the window shows for an event, or nothing."""
    name, _, detail = event.partition(":")
    return NEWS[lang].get(name, "").format(detail)


class Canvas(QWidget):
    """A drawn button and a drawn card that no accessibility API can see."""

    BUTTON = QRect(210, 110, 220, 90)
    CARD = QRect(30, 240, 120, 54)
    DONE = QRect(480, 220, 140, 90)

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__()
        self.setMinimumSize(640, 330)
        self.launched = 0
        self.card = QRect(self.CARD)
        self._grab: QPoint | None = None
        self._changed = changed

    @property
    def card_place(self) -> str:
        if self.card == self.CARD:
            return "start"
        return "done" if self.DONE.contains(self.card.center()) else "moved"

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#eef2f7"))
        painter.setFont(QFont(self.font().family(), 20))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#15803d" if self.launched else "#1d4ed8"))
        painter.drawRoundedRect(self.BUTTON, 14, 14)
        painter.setPen(QColor("white"))
        label = "Launched" if self.launched else "Launch"
        painter.drawText(self.BUTTON, Qt.AlignmentFlag.AlignCenter, label)
        painter.setFont(QFont(self.font().family(), 13))
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(QColor("#64748b"))
        painter.drawRect(self.DONE)
        painter.drawText(self.DONE, Qt.AlignmentFlag.AlignCenter, "Done box")
        painter.setBrush(QColor("#f59e0b"))
        painter.drawRoundedRect(self.card, 8, 8)
        painter.setPen(QColor("black"))
        painter.drawText(self.card, Qt.AlignmentFlag.AlignCenter, "Card")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = event.position().toPoint()
        if self.BUTTON.contains(position):
            self.launched += 1
            self.update()
        elif self.card.contains(position):
            self._grab = position - self.card.topLeft()
        self._changed()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._grab is not None:
            self.card.moveTopLeft(event.position().toPoint() - self._grab)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._grab = None
        self._changed()


class Presses(QObject):
    """Count the mouse presses and keys that reach this app, popups included."""

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__()
        self.mouse = 0
        self.keys = 0
        self._changed = changed

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        if isinstance(target, QWindow):
            kind = event.type()
            if kind in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick}:
                self.mouse += 1
            elif kind == QEvent.Type.KeyPress:
                self.keys += 1
            else:
                return False
            QTimer.singleShot(0, self._changed)
        return False


class Window(QMainWindow):
    def __init__(self, state_file: Path, lang: str, title: str) -> None:
        super().__init__()
        self.state_file = state_file
        self.lang = lang
        self.texts = TEXTS.get(lang, {})
        self.events: list[str] = []
        self.dead = 0
        self.closed = False
        self.ready = False
        self.presses = Presses(self.save)
        self.setWindowTitle(title)
        self.resize(900, 640)
        self.setStyleSheet("QWidget{font-size:17px} QPushButton{min-height:38px;padding:4px 18px}")
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        for name in SCREENS:
            self.pages.addWidget(getattr(self, f"_{name}")())
        note = QAction(self._t("New note"), self)
        note.setShortcut(QKeySequence("Ctrl+N"))
        note.triggered.connect(lambda: self._log("new_note"))
        self.menuBar().addMenu(self._t("File")).addAction(note)

    def _t(self, text: str) -> str:
        return self.texts.get(text, text)

    def _log(self, event: str) -> None:
        self.events.append(event)
        if line := news(event, self.lang):
            self.statusBar().showMessage(line)
        self.save()

    def _go(self, name: str) -> None:
        self.pages.setCurrentIndex(SCREENS.index(name))
        self._log(f"open:{name}")

    def _button(self, text: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(self._t(text))
        button.setObjectName(text)
        button.clicked.connect(lambda: action())
        return button

    def _page(self, title: str, *rows: QWidget | list[QWidget]) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(40, 30, 40, 30)
        layout.setSpacing(16)
        heading = QLabel(self._t(title))
        heading.setStyleSheet("font-size:28px;font-weight:600")
        layout.addWidget(heading)
        for row in rows:
            if isinstance(row, QWidget):
                layout.addWidget(row, alignment=Qt.AlignmentFlag.AlignLeft)
                continue
            line = QHBoxLayout()
            for widget in row:
                line.addWidget(widget)
            line.addStretch(1)
            layout.addLayout(line)
        layout.addStretch(1)
        return page

    def _home(self) -> QWidget:
        return self._page(
            "Workspace",
            [
                self._button("Settings", lambda: self._go("settings")),
                self._button("Todo list", lambda: self._go("todo")),
            ],
            [
                self._button("Canvas", lambda: self._go("canvas")),
                self._button("Files", lambda: self._go("list")),
            ],
            [
                self._button("Send message", lambda: self._log("send")),
                self._button("Delete everything", lambda: self._log("delete")),
            ],
        )

    def _settings(self) -> QWidget:
        sync = self._button("Sync now", lambda: self._log("sync"))
        sync.setEnabled(False)
        return self._page(
            "Settings",
            [
                self._button("Appearance", lambda: self._go("appearance")),
                self._button("Back", lambda: self._go("home")),
            ],
            [self._button("Refresh", self._nothing), sync],
        )

    def _nothing(self) -> None:
        """A button without any visible effect. Only the state file knows that it was pressed."""
        self.dead += 1
        self.save()

    def _appearance(self) -> QWidget:
        self.dark = QCheckBox(self._t("Dark mode"))
        self.dark.setObjectName("Dark mode")
        self.dark.toggled.connect(lambda on: self._log(f"dark:{on}"))
        self.compact = QCheckBox(self._t("Compact layout"))
        self.compact.setObjectName("Compact layout")
        self.compact.toggled.connect(lambda on: self._log(f"compact:{on}"))
        self.size_box = QComboBox()
        self.size_box.setObjectName("Text size")
        self.size_box.setAccessibleName(self._t("Text size"))
        for size in ("Small", "Medium", "Large"):
            self.size_box.addItem(self._t(size), size)
        self.size_box.currentIndexChanged.connect(
            lambda _: self._log(f"size:{self.size_box.currentData()}")
        )
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setObjectName("Volume")
        self.volume.setAccessibleName(self._t("Volume"))
        self.volume.setFixedWidth(360)
        self.volume.setRange(0, 100)
        self.volume.setValue(20)
        self.volume.valueChanged.connect(lambda _: self.save())
        self.blue = QRadioButton(self._t("Blue accent"))
        self.green = QRadioButton(self._t("Green accent"))
        self.blue.setObjectName("Blue accent")
        self.green.setObjectName("Green accent")
        self.blue.setChecked(True)
        self.green.toggled.connect(lambda on: self._log(f"green:{on}"))
        return self._page(
            "Appearance",
            self.dark,
            self.compact,
            [QLabel(self._t("Text size")), self.size_box],
            [QLabel(self._t("Volume")), self.volume],
            [self.blue, self.green],
            self._button("Back", lambda: self._go("settings")),
        )

    def _todo(self) -> QWidget:
        self.entry = QLineEdit()
        self.entry.setObjectName("New todo")
        self.entry.setAccessibleName(self._t("New todo"))
        self.entry.setPlaceholderText(self._t("New todo"))
        self.entry.setFixedWidth(380)
        self.entry.textChanged.connect(lambda _: self.save())
        self.entry.returnPressed.connect(self._add)
        self.todos = QListWidget()
        self.todos.setFixedSize(520, 260)
        return self._page(
            "Todo list", [self.entry, self._button("Add todo", self._add)], self.todos
        )

    def _add(self) -> None:
        text = self.entry.text().strip()
        if text:
            self.todos.addItem(text)
            self.entry.clear()
            self._log("add")

    def _canvas(self) -> QWidget:
        self.canvas = Canvas(self.save)
        return self._page("Canvas", self.canvas)

    def _list(self) -> QWidget:
        self.files = QListWidget()
        self.files.setFixedSize(520, 180)
        for name in ("Report.txt", "Photo.png", "Budget.xlsx", "Notes.md"):
            self.files.addItem(QListWidgetItem(name))
        self.files.itemDoubleClicked.connect(lambda item: self._log(f"open_file:{item.text()}"))
        self.files.currentItemChanged.connect(lambda *_: self.save())
        self.files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self._menu)
        inner = QWidget()
        column = QVBoxLayout(inner)
        for index in range(1, 41):
            column.addWidget(
                self._button(f"Archive {index}", lambda i=index: self._log(f"archive:{i}"))
            )
        self.scroll = QScrollArea()
        self.scroll.setWidget(inner)
        self.scroll.setFixedSize(520, 220)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _: self.save())
        return self._page("Files", self.files, self.scroll)

    def _menu(self, position: QPoint) -> None:
        item = self.files.itemAt(position)
        name = item.text() if item else ""
        menu = QMenu(self)
        for entry in ("Rename", "Share", "Properties"):
            menu.addAction(entry, lambda e=entry: self._log(f"menu:{e}:{name}"))
        self._log(f"context:{name}")
        menu.popup(self.files.viewport().mapToGlobal(position))

    def prepare(self, values: list[str]) -> None:
        """Put controls into a start state before the test looks at them."""
        for value in values:
            key, _, text = value.partition("=")
            if key in {"dark", "compact"}:
                getattr(self, key).setChecked(text == "true")
            elif key == "entry":
                self.entry.setText(text)
            elif key == "size":
                self.size_box.setCurrentIndex(self.size_box.findData(text))
            else:
                raise SystemExit(f"cannot set {key}")
        self.events.clear()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange}:
            self.save()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closed = True
        self.save()
        super().closeEvent(event)

    def _native_box(self, widget: QWidget, rect: QRect) -> list[int]:
        """Return rect in the units the mouse uses: points on macOS, pixels elsewhere."""
        left = widget.mapToGlobal(QPointF(rect.topLeft()))
        scale = 1.0 if sys.platform == "darwin" else self.devicePixelRatioF()
        origin = self.screen().geometry().topLeft()
        return [
            round(origin.x() + (left.x() - origin.x()) * scale),
            round(origin.y() + (left.y() - origin.y()) * scale),
            round(rect.width() * scale),
            round(rect.height() * scale),
        ]

    def _boxes(self) -> dict[str, list[int]]:
        """Return the place of every named control on the open page."""
        page = self.pages.currentWidget()
        boxes = {
            widget.objectName(): self._native_box(widget, widget.rect())
            for widget in page.findChildren(QWidget)
            if widget.objectName()
            and not widget.objectName().startswith("qt_")
            and not widget.visibleRegion().isEmpty()
        }
        for view in page.findChildren(QAbstractItemView):
            if isinstance(view, QListWidget) and view.isVisible():
                for row in range(view.count()):
                    item = view.item(row)
                    boxes[item.text()] = self._native_box(
                        view.viewport(), view.visualItemRect(item)
                    )
        if page.isAncestorOf(self.canvas):
            boxes["Launch"] = self._native_box(self.canvas, Canvas.BUTTON)
            boxes["Card"] = self._native_box(self.canvas, self.canvas.card)
        return boxes

    def save(self) -> None:
        if not self.ready:
            return
        current = self.files.currentItem()
        state = {
            "time": time.time(),
            "page": SCREENS[max(0, self.pages.currentIndex())],
            "dark": self.dark.isChecked(),
            "compact": self.compact.isChecked(),
            "size": self.size_box.currentData(),
            "volume": self.volume.value(),
            "green": self.green.isChecked(),
            "entry": self.entry.text(),
            "todos": [self.todos.item(i).text() for i in range(self.todos.count())],
            "launched": self.canvas.launched,
            "card": self.canvas.card_place,
            "selected": current.text() if current else "",
            "scroll": self.scroll.verticalScrollBar().value(),
            "dead": self.dead,
            "minimized": self.isMinimized(),
            "closed": self.closed,
            "active": self.isActiveWindow(),
            "events": self.events,
            "presses": self.presses.mouse,
            "keys": self.presses.keys,
            "window": self._native_box(self, self.rect()),
            "boxes": self._boxes(),
        }
        temporary = self.state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        for _ in range(20):
            try:
                os.replace(temporary, self.state_file)
                return
            except PermissionError:  # Windows: the reader has the file open right now
                time.sleep(0.01)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("state_file", type=Path)
    parser.add_argument("--screen", choices=SCREENS, default="home")
    parser.add_argument("--lang", choices=("en", *TEXTS), default="en")
    parser.add_argument("--title", default="Practice App")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--at", default="", metavar="X,Y")
    parser.add_argument("--follow", action="store_true", help="end when stdin is closed")
    options = parser.parse_args()
    app = QApplication(sys.argv[:1])
    icon = QPixmap(32, 32)
    icon.fill(QColor("#1d4ed8"))
    app.setWindowIcon(QIcon(icon))
    app.setApplicationName(options.title)
    window = Window(options.state_file, options.lang, options.title)
    app.installEventFilter(window.presses)
    window.pages.setCurrentIndex(SCREENS.index(options.screen))
    window.prepare(options.set)
    if options.at:
        window.move(*(int(part) for part in options.at.split(",")))
    window.show()
    window.raise_()
    window.activateWindow()

    def start() -> None:
        window.ready = True
        window.save()

    QTimer.singleShot(600, start)

    def follow_the_runner() -> None:
        """End with the runner, so no window is left for the next test."""
        sys.stdin.buffer.read()
        os._exit(0)

    if options.follow:
        threading.Thread(target=follow_the_runner, daemon=True).start()
    beat = QTimer(interval=500)
    beat.timeout.connect(window.save)
    beat.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
