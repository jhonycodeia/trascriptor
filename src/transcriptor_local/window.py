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
from .models import AudioSource, TranscriptBlock
from .storage import TranscriptStore
from .transcription import LocalTranscriber
from .worker import TranscriptionWorker


class UiBus(QObject):
    audio_status = Signal(str)
    worker_status = Signal(str)
    worker_idle = Signal()
    transcript_ready = Signal(object)
    error = Signal(str)
    capture_error = Signal(str)


class TranscriptionPanel(QWidget):
    def __init__(
        self,
        config: AppConfig,
        source: AudioSource,
        transcriber: LocalTranscriber,
    ) -> None:
        super().__init__()
        self._source = source
        self._store = TranscriptStore(config, source)
        self._bus = UiBus(self)
        self._worker = TranscriptionWorker(
            transcriber,
            self._store,
            on_status=self._bus.worker_status.emit,
            on_transcript=self._bus.transcript_ready.emit,
            on_error=self._bus.error.emit,
            on_idle=self._bus.worker_idle.emit,
        )
        self._capture = AudioCapture(
            config,
            on_block=self._worker.submit,
            on_status=self._bus.audio_status.emit,
            on_error=self._bus.capture_error.emit,
            source=source,
        )
        self._mode = "paused"
        self._needs_retry = False

        self._build_ui()
        self._connect_bus()
        self._set_status("Pausada · lista para iniciar")
        self._refresh_buttons()
        self._capture.start()
        self._worker.recover_pending()
        self._worker.start()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        heading = QLabel(self._source.label)
        heading.setFont(QFont("Tahoma", 12, QFont.Weight.Bold))
        layout.addWidget(heading)

        self._status = QLabel()
        self._status.setFrameStyle(QFrame.Shape.Panel | QFrame.Shadow.Sunken)
        self._status.setMargin(6)
        self._status.setWordWrap(True)
        self._status.setMinimumHeight(38)
        self._status.setProperty("role", "status")
        layout.addWidget(self._status)

        self._transcript = QPlainTextEdit()
        self._transcript.setReadOnly(True)
        self._transcript.setPlaceholderText("La transcripción aparecerá aquí…")
        self._transcript.setAccessibleName(f"Transcripción de {self._source.label.lower()}")
        self._transcript.setFont(QFont("Courier New", 10))
        layout.addWidget(self._transcript, stretch=1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._start_button = QPushButton("Iniciar")
        self._start_button.setMinimumWidth(96)
        self._start_button.clicked.connect(self._activate)
        self._pause_button = QPushButton("Pausar")
        self._pause_button.setMinimumWidth(96)
        self._pause_button.clicked.connect(self._pause)
        self._clear_button = QPushButton("Limpiar")
        self._clear_button.setMinimumWidth(96)
        self._clear_button.setToolTip("Vacía el texto visible de esta columna.")
        self._clear_button.clicked.connect(self._clear_transcript)
        buttons.addWidget(self._start_button)
        buttons.addWidget(self._pause_button)
        buttons.addWidget(self._clear_button)
        layout.addLayout(buttons)

    def _connect_bus(self) -> None:
        self._bus.audio_status.connect(self._on_audio_status)
        self._bus.worker_status.connect(self._on_worker_status)
        self._bus.worker_idle.connect(self._on_worker_idle)
        self._bus.transcript_ready.connect(self._show_transcript)
        self._bus.error.connect(self._show_error)
        self._bus.capture_error.connect(self._show_capture_error)

    def _activate(self) -> None:
        if self._needs_retry:
            self._needs_retry = False
            self._worker.resume()
            self._set_status("Reintentando transcribir los bloques pendientes…")
            self._refresh_buttons()
            return
        if self._mode != "paused" or self._worker.pending_count:
            return
        try:
            session_id = self._store.start_session(datetime.now().astimezone())
        except Exception as exc:
            self._set_status(f"No se pudo iniciar la sesión. Detalle: {exc}")
            return
        self._mode = "recording"
        self._set_status(f"Iniciando captura · sesión {session_id}")
        self._refresh_buttons()
        self._worker.resume()
        self._capture.activate(session_id)

    def _pause(self) -> None:
        if self._mode != "recording":
            return
        self._mode = "draining"
        if not self._needs_retry:
            self._set_status("Pausando y guardando el bloque actual…")
        self._refresh_buttons()
        self._capture.pause()

    def _on_audio_status(self, text: str) -> None:
        if text.startswith("Pausada"):
            self._mode = "paused"
            if self._worker.pending_count:
                text = "Pausada · procesando bloques pendientes…"
        self._refresh_buttons()
        if not self._needs_retry and self._mode != "draining":
            self._set_status(text)

    def _on_worker_status(self, text: str) -> None:
        self._refresh_buttons()
        if not self._needs_retry and self._mode != "draining":
            prefix = "Capturando · " if self._mode == "recording" else ""
            self._set_status(prefix + text)

    def _on_worker_idle(self) -> None:
        self._refresh_buttons()
        if self._worker.pending_count or self._needs_retry:
            return
        if self._mode == "paused":
            self._set_status("Pausada · bloques guardados · lista para iniciar")
        elif self._mode == "recording":
            self._set_status("Capturando · bloques guardados")

    def _refresh_buttons(self) -> None:
        self._start_button.setEnabled(
            self._needs_retry or (self._mode == "paused" and self._worker.pending_count == 0)
        )
        self._pause_button.setEnabled(self._mode == "recording")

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
        self._needs_retry = True
        self._set_status("Error: " + message)
        self._refresh_buttons()

    def _show_capture_error(self, message: str) -> None:
        self._mode = "paused"
        self._refresh_buttons()
        self._set_status(message)

    def stop(self) -> None:
        self._capture.stop()
        self._worker.stop()


class TranscriptionWindow(QMainWindow):
    def __init__(self, config: AppConfig, transcriber: LocalTranscriber) -> None:
        super().__init__()
        self.setWindowTitle("Transcriptor local de audio")
        self.resize(1000, 500)
        self.setMinimumSize(680, 360)
        central = QWidget(self)
        central.setObjectName("classicPanel")
        layout = QHBoxLayout(central)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(16)
        self._panels = (
            TranscriptionPanel(config, AudioSource.SYSTEM, transcriber),
            TranscriptionPanel(config, AudioSource.MICROPHONE, transcriber),
        )
        for panel in self._panels:
            layout.addWidget(panel, stretch=1)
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

    def closeEvent(self, event: QCloseEvent) -> None:
        for panel in self._panels:
            panel.stop()
        event.accept()
