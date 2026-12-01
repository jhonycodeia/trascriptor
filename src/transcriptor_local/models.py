from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path


class AudioSource(Enum):
    SYSTEM = ("Salida de Windows", "transcripcion_", Path(".pending"))
    MICROPHONE = ("Micrófono", "transcripcion_microfono_", Path(".pending/microphone"))

    def __init__(self, label: str, transcript_prefix: str, pending_dir: Path) -> None:
        self.label = label
        self.transcript_prefix = transcript_prefix
        self.pending_dir = pending_dir


@dataclass(frozen=True, slots=True)
class AudioBlock:
    session_id: str
    sequence: int
    started_at: datetime
    ended_at: datetime
    path: Path


@dataclass(frozen=True, slots=True)
class TranscriptBlock:
    session_id: str
    sequence: int
    started_at: datetime
    ended_at: datetime
    language: str | None
    text: str
