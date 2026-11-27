from __future__ import annotations

import sys

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from .config import AppConfig
from .storage import TranscriptStore
from .transcription import LocalTranscriber
from .window import TranscriptionWindow, UiBus
from .worker import TranscriptionWorker


def run_app() -> int:
    config = AppConfig.load()
    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("Transcriptor local")
    qt_app.setStyle(QStyleFactory.create("Fusion"))
    palette = qt_app.palette()
    palette.setColor(QPalette.ColorRole.Window, palette.color(QPalette.ColorRole.Button))
    qt_app.setPalette(palette)

    bus = UiBus()
    store = TranscriptStore(config)
    worker = TranscriptionWorker(
        LocalTranscriber(config),
        store,
        on_status=bus.worker_status.emit,
        on_transcript=bus.transcript_ready.emit,
        on_error=bus.error.emit,
        on_idle=bus.worker_idle.emit,
    )
    worker.start()
    worker.recover_pending()

    window = TranscriptionWindow(config, store, worker, bus)
    window.attach_capture()
    window.show()
    return qt_app.exec()
