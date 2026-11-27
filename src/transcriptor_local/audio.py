from __future__ import annotations

import queue
import re
import threading
import wave
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import numpy as np
import pyaudiowpatch as pyaudio

from .config import AppConfig
from .models import AudioBlock


class AudioCapture:
    """Captures the default Windows playback mix through WASAPI loopback."""

    def __init__(
        self,
        config: AppConfig,
        on_block: Callable[[AudioBlock], None],
        on_status: Callable[[str], None],
        on_error: Callable[[str], None],
    ) -> None:
        self._config = config
        self._on_block = on_block
        self._on_status = on_status
        self._on_error = on_error
        self._controls: queue.Queue[tuple[str, str | None]] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._writer: wave.Wave_write | None = None
        self._temporary_path: Path | None = None
        self._final_path: Path | None = None
        self._session_id: str | None = None
        self._sequence = 0
        self._block_started: datetime | None = None
        self._frames_written = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._control_loop,
            name="transcriptor-wasapi-loopback",
            daemon=True,
        )
        self._thread.start()
        self._on_status("Pausada · salida de Windows lista")

    def activate(self, session_id: str) -> None:
        self._controls.put(("start", session_id))

    def pause(self) -> None:
        self._controls.put(("pause", None))

    def stop(self) -> None:
        self._stop_event.set()
        self._controls.put(("exit", None))
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10.0)
        if self._thread and self._thread.is_alive():
            self._on_error("La captura de salida de Windows tardó demasiado en cerrarse.")

    def _control_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                action, session_id = self._controls.get(timeout=0.2)
            except queue.Empty:
                continue
            if action == "exit":
                return
            if action == "start" and session_id:
                try:
                    self._capture_session(session_id)
                except Exception as exc:
                    self._on_error(
                        "No se pudo capturar el audio de Windows. Comprueba que haya una "
                        "salida predeterminada y que WASAPI loopback esté disponible. "
                        f"Detalle: {exc}"
                    )
                    self._on_status("Pausada · no hay captura WASAPI activa")

    def _capture_session(self, session_id: str) -> None:
        self._session_id = session_id
        self._sequence = 0
        manager = pyaudio.PyAudio()
        stream = None
        try:
            device = manager.get_default_wasapi_loopback()
            source_rate = int(device["defaultSampleRate"])
            source_channels = int(device["maxInputChannels"])
            if source_rate <= 0 or source_channels <= 0:
                raise RuntimeError("El dispositivo WASAPI no ofrece un formato de entrada válido.")

            frames_per_read = max(512, int(source_rate * 0.1))
            stream = manager.open(
                format=pyaudio.paInt16,
                channels=source_channels,
                rate=source_rate,
                input=True,
                input_device_index=int(device["index"]),
                frames_per_buffer=frames_per_read,
            )
            self._on_status(f"Capturando salida de Windows · {device['name']}")

            while not self._stop_event.is_set():
                if self._consume_capture_control():
                    break
                raw = stream.read(frames_per_read, exception_on_overflow=False)
                pcm16 = self._to_mono_target_rate(raw, source_channels, source_rate)
                if pcm16:
                    self._write_audio(pcm16)
        finally:
            self._finish_block()
            if stream is not None:
                try:
                    if stream.is_active():
                        stream.stop_stream()
                finally:
                    stream.close()
            manager.terminate()
            self._session_id = None
            self._on_status("Pausada · procesando bloques temporales")

    def _consume_capture_control(self) -> bool:
        while True:
            try:
                action, _ = self._controls.get_nowait()
            except queue.Empty:
                return False
            if action in {"pause", "exit"}:
                return True

    def _to_mono_target_rate(self, raw: bytes, channels: int, source_rate: int) -> bytes:
        samples = np.frombuffer(raw, dtype=np.int16)
        usable_count = (samples.size // channels) * channels
        if usable_count == 0:
            return b""
        frames = samples[:usable_count].reshape(-1, channels).astype(np.float32)
        mono = frames.mean(axis=1)
        target_count = max(1, round(mono.size * self._config.sample_rate / source_rate))
        if target_count == mono.size:
            converted = mono
        else:
            source_positions = np.arange(mono.size, dtype=np.float32)
            target_positions = np.linspace(0, mono.size - 1, target_count, dtype=np.float32)
            converted = np.interp(target_positions, source_positions, mono)
        return np.clip(converted, -32768, 32767).astype(np.int16).tobytes()

    def _write_audio(self, audio_bytes: bytes) -> None:
        if self._writer is None:
            self._begin_block()
        if self._writer is None:
            return
        self._writer.writeframesraw(audio_bytes)
        self._frames_written += len(audio_bytes) // 2
        if self._frames_written >= self._config.sample_rate * self._config.block_seconds:
            self._finish_block()

    def _begin_block(self) -> None:
        if not self._session_id:
            return
        pending_dir = self._config.data_dir / ".pending"
        pending_dir.mkdir(parents=True, exist_ok=True)
        self._sequence += 1
        self._block_started = datetime.now().astimezone()
        stamp = self._block_started.strftime("%Y%m%dT%H%M%S")
        safe_session = re.sub(r"[^A-Za-z0-9_-]", "_", self._session_id)
        stem = f"session-{safe_session}__block-{self._sequence:06d}__at-{stamp}"
        self._temporary_path = pending_dir / f"{stem}.writing"
        self._final_path = pending_dir / f"{stem}.wav"
        self._writer = wave.open(str(self._temporary_path), "wb")
        self._writer.setnchannels(1)
        self._writer.setsampwidth(2)
        self._writer.setframerate(self._config.sample_rate)
        self._frames_written = 0

    def _finish_block(self) -> None:
        if self._writer is None:
            return
        writer = self._writer
        self._writer = None
        writer.close()
        if self._temporary_path and self._final_path and self._frames_written:
            self._temporary_path.replace(self._final_path)
            started_at = self._block_started or datetime.now().astimezone()
            ended_at = started_at + timedelta(
                seconds=self._frames_written / self._config.sample_rate
            )
            block = AudioBlock(
                session_id=self._session_id or "unknown",
                sequence=self._sequence,
                started_at=started_at,
                ended_at=ended_at,
                path=self._final_path,
            )
            self._on_block(block)
        elif self._temporary_path:
            self._temporary_path.unlink(missing_ok=True)
        self._temporary_path = None
        self._final_path = None
        self._block_started = None
        self._frames_written = 0
