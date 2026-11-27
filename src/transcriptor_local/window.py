from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QCloseEvent, QFont, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QFrame,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .audio import AudioCapture
from .config import AppConfig
from .models import TranscriptBlock
from .storage import TranscriptStore
from .worker import TranscriptionWorker


class UiBus(QObject):
    audio_status = Signal(str)
    worker_status = Signal(str)
    worker_idle = Signal()
    transcript_ready = Signal(object)
    error = Signal(str)
    capture_error = Signal(str)


class TranscriptionWindow(QMainWindow):
    def __init__(
        self,
        config: AppConfig,
        store: TranscriptStore,
        worker: TranscriptionWorker,
        bus: UiBus,
    ) -> None:
        super().__init__()
        self._config = config
        self._store = store
        self._worker = worker
        self._bus = bus
        self._capture: AudioCapture | None = None
        self._closing = False
        self._mode = "paused"

        self.setWindowTitle("Transcriptor de audio de Windows")
        self.resize(680, 460)
        self.setMinimumSize(540, 360)
        self._build_ui()
        self._connect_bus()
        if self._worker.pending_count:
            self._start_button.setEnabled(True)
            self._set_status("Hay audio pendiente; pulsa Iniciar para reintentar")
        else:
            self._start_button.setEnabled(True)
            self._set_status("Pausada · lista para capturar la salida de Windows")

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("classicPanel")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        heading = QLabel("Transcriptor de audio de Windows")
        heading.setFont(QFont("Tahoma", 12, QFont.Weight.Bold))
        layout.addWidget(heading)

        self._status = QLabel()
        self._status.setFrameStyle(QFrame.Shape.Panel | QFrame.Shadow.Sunken)
        self._status.setMargin(6)
        layout.addWidget(self._status)

        layout.addWidget(QLabel(
            "Captura el audio que reproducen las aplicaciones de Windows (WASAPI). "
            "No usa el micrófono."
        ))

        self._transcript = QPlainTextEdit()
        self._transcript.setReadOnly(True)
        self._transcript.setPlaceholderText("La transcripción aparecerá aquí…")
        self._transcript.setFont(QFont("Courier New", 10))
        layout.addWidget(self._transcript, stretch=1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._start_button = QPushButton("Iniciar")
        self._start_button.setMinimumWidth(112)
        self._start_button.clicked.connect(self._activate)
        self._pause_button = QPushButton("Pausar")
        self._pause_button.setMinimumWidth(112)
        self._pause_button.setEnabled(False)
        self._pause_button.clicked.connect(self._pause)
        self._clear_button = QPushButton("Limpiar")
        self._clear_button.setMinimumWidth(112)
        self._clear_button.setToolTip("Vacía el texto visible; el archivo guardado no cambia.")
        self._clear_button.clicked.connect(self._clear_transcript)
        buttons.addWidget(self._start_button)
        buttons.addWidget(self._pause_button)
        buttons.addWidget(self._clear_button)
        layout.addLayout(buttons)

        central.setStyleSheet(
            "QWidget#classicPanel { background: #ece9d8; }"
            "QLabel { color: #202020; }"
            "QLabel[role='status'] { background: #ffffff; border: 1px solid #808080; }"
            "QPushButton { padding: 5px 12px; }"
            "QPlainTextEdit { background: #ffffff; color: #202020; "
            "selection-background-color: #316ac5; selection-color: #ffffff; "
            "border: 1px solid #808080; }"
        )
        self.setCentralWidget(central)
        self._status.setProperty("role", "status")
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def _connect_bus(self) -> None:
        self._bus.audio_status.connect(self._on_audio_status)
        self._bus.worker_status.connect(self._set_status)
        self._bus.worker_idle.connect(self._on_worker_idle)
        self._bus.transcript_ready.connect(self._show_transcript)
        self._bus.error.connect(self._show_error)
        self._bus.capture_error.connect(self._show_capture_error)

    def attach_capture(self) -> None:
        if self._closing:
            return
        self._capture = AudioCapture(
            self._config,
            on_block=self._worker.submit,
            on_status=self._bus.audio_status.emit,
            on_error=self._bus.capture_error.emit,
        )
        self._capture.start()

    def _activate(self) -> None:
        if not self._capture or self._mode == "recording":
            return
        if self._worker.pending_count:
            self._worker.resume()
            self._start_button.setEnabled(False)
            self._set_status("Reintentando transcribir los bloques pendientes…")
            return
        try:
            session_id = self._store.start_session(datetime.now().astimezone())
            self._worker.resume()
            self._capture.activate(session_id)
            self._mode = "recording"
            self._start_button.setEnabled(False)
            self._pause_button.setEnabled(True)
            self._set_status(f"Capturando audio de Windows · sesión {session_id}")
        except Exception as exc:
            self._show_error(f"No se pudo iniciar la sesión: {exc}")

    def _pause(self) -> None:
        if not self._capture or self._mode != "recording":
            return
        self._capture.pause()
        self._mode = "draining"
        self._start_button.setEnabled(False)
        self._pause_button.setEnabled(False)
        self._set_status("Pausando y guardando el bloque actual…")

    def _on_audio_status(self, text: str) -> None:
        if text.startswith("Pausada") and self._mode in {"recording", "draining"}:
            self._mode = "paused"
            self._pause_button.setEnabled(False)
        self._set_status(text)
        if self._mode == "paused" and self._worker.pending_count == 0:
            self._start_button.setEnabled(True)

    def _on_worker_idle(self) -> None:
        if self._mode == "draining":
            self._mode = "paused"
        if self._mode == "paused":
            self._start_button.setEnabled(True)
            self._set_status("Pausada · bloques guardados; lista para iniciar")

    def _set_status(self, text: str) -> None:
        self._status.setText(text)

    def _show_transcript(self, block: TranscriptBlock) -> None:
        text = " ".join(block.text.split())
        if not text:
            return
        cursor = self._transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not cursor.atStart():
            cursor.insertText(" ")
        cursor.insertText(text)
        self._transcript.setTextCursor(cursor)
        self._transcript.ensureCursorVisible()

    def _clear_transcript(self) -> None:
        self._transcript.clear()

    def _show_error(self, message: str) -> None:
        self._set_status("Error: " + message)
        self._start_button.setEnabled(self._worker.pending_count > 0)

    def _show_capture_error(self, message: str) -> None:
        self._mode = "paused"
        self._pause_button.setEnabled(False)
        self._start_button.setEnabled(True)
        self._set_status("Error de captura WASAPI: " + message)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        if self._capture:
            self._capture.stop()
        self._worker.stop()
        event.accept()
