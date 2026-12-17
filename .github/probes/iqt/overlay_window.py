"""Show localdive's real overlay window and record its post-show state."""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from localdive.overlay.pill import Pill


def main() -> None:
    state_file = Path(sys.argv[1])
    app = QApplication(sys.argv[:1])
    app.setApplicationName("localdive IQT probe")
    pill = Pill()
    pill.place(QGuiApplication.primaryScreen())
    pill.show_pill()

    def shown() -> None:
        handle = pill.windowHandle()
        state_file.write_text(
            json.dumps(
                {
                    "visible": pill.isVisible(),
                    "native_visible": handle.isVisible() if handle is not None else None,
                    "platform": app.platformName(),
                    "geometry": pill.geometry().getRect(),
                }
            ),
            encoding="utf-8",
        )

    QTimer.singleShot(600, shown)
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
