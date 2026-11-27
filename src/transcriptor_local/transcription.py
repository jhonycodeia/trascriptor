from __future__ import annotations

import math
import threading
import wave

import numpy as np
from faster_whisper import WhisperModel

from .config import AppConfig
from .models import AudioBlock, TranscriptBlock


class LocalTranscriber:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._model: WhisperModel | None = None
        self._model_lock = threading.Lock()

    def transcribe(self, block: AudioBlock) -> TranscriptBlock:
        if not _contains_audio(block.path):
            return TranscriptBlock(
                session_id=block.session_id,
                sequence=block.sequence,
                started_at=block.started_at,
                ended_at=block.ended_at,
                language=None,
                text="",
            )
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    self._model = WhisperModel(
                        self._config.whisper_name,
                        device=self._config.whisper_device,
                        compute_type=self._config.whisper_compute_type,
                        num_workers=2,
                        download_root=str(self._config.data_dir / "models" / "whisper"),
                    )
        audio = _read_audio(block.path)
        model = self._model
        segments, info = model.transcribe(
            audio,
            beam_size=5,
            vad_filter=True,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
        )
        accepted_segments = []
        for segment in segments:
            if getattr(segment, "no_speech_prob", 0.0) >= 0.6:
                continue
            if getattr(segment, "avg_logprob", 0.0) < -1.0:
                continue
            if segment.text.strip():
                accepted_segments.append(segment.text.strip())
        text = " ".join(accepted_segments)
        return TranscriptBlock(
            session_id=block.session_id,
            sequence=block.sequence,
            started_at=block.started_at,
            ended_at=block.ended_at,
            language=getattr(info, "language", None),
            text=text,
        )


def _contains_audio(path, threshold: float = 24.0) -> bool:
    """Skip silent chunks without loading the entire WAV into memory."""
    with wave.open(str(path), "rb") as wav_file:
        if wav_file.getnframes() == 0:
            return False
        while raw := wav_file.readframes(8000):
            samples = memoryview(raw).cast("h")
            if samples and math.sqrt(sum(sample * sample for sample in samples) / len(samples)) >= threshold:
                return True
    return False


def _read_audio(path) -> np.ndarray:
    """Load one 10-second WAV block as float audio for Whisper."""
    with wave.open(str(path), "rb") as wav_file:
        if wav_file.getnchannels() != 1 or wav_file.getsampwidth() != 2:
            raise ValueError("El bloque de audio debe ser PCM mono de 16 bits.")
        samples = np.frombuffer(wav_file.readframes(wav_file.getnframes()), dtype="<i2")
    return samples.astype(np.float32) / 32768.0
