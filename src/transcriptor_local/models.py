from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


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
