from __future__ import annotations

import sys

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from .config import AppConfig
from .transcription import LocalTranscriber
from .window import TranscriptionWindow


def run_app() -> int:
    config = AppConfig.load()
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("Transcriptor local")
    qt_app.setStyle(QStyleFactory.create("Fusion"))
    palette = qt_app.palette()
    palette.setColor(QPalette.ColorRole.Window, palette.color(QPalette.ColorRole.Button))
    qt_app.setPalette(palette)

    window = TranscriptionWindow(config, LocalTranscriber(config))
    window.show()
    return qt_app.exec()
