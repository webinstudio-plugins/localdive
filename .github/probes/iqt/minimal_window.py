"""Show a minimal Qt window and record when its first post-show timer fires."""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QWidget


def main() -> None:
    state_file = Path(sys.argv[1])
    app = QApplication(sys.argv[:1])
    icon = QPixmap(32, 32)
    icon.fill(QColor("#1d4ed8"))
    app.setWindowIcon(QIcon(icon))
    window = QWidget()
    window.setWindowTitle("IQT minimal window")
    window.resize(480, 320)
    window.show()
    window.raise_()
    window.activateWindow()

    def shown() -> None:
        state_file.write_text(
            json.dumps(
                {
                    "visible": window.isVisible(),
                    "active": window.isActiveWindow(),
                    "platform": app.platformName(),
                }
            ),
            encoding="utf-8",
        )

    QTimer.singleShot(600, shown)
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
