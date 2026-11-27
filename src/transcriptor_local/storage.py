from __future__ import annotations

import re
import wave
from datetime import datetime, timedelta
from pathlib import Path

from .config import AppConfig
from .models import AudioBlock, TranscriptBlock


_BLOCK_PATTERN = re.compile(
    r"^session-(?P<session>.+)__block-(?P<sequence>\d+)__at-(?P<started>\d{8}T\d{6})\.wav$"
)


class TranscriptStore:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._written_blocks: set[tuple[str, int]] = set()
        self._load_existing_markers()

    def start_session(self, session_started_at: datetime) -> str:
        base_id = session_started_at.strftime("%Y%m%d_%H%M%S")
        session_id = base_id
        suffix = 1
        transcript_path = self._transcript_path(session_id)
        while transcript_path.exists():
            suffix += 1
            session_id = f"{base_id}_{suffix:02d}"
            transcript_path = self._transcript_path(session_id)
        with transcript_path.open("x", encoding="utf-8") as transcript_file:
            transcript_file.flush()
        return session_id

    def append(self, block: TranscriptBlock) -> None:
        key = (block.session_id, block.sequence)
        if key in self._written_blocks or not block.text.strip():
            return
        transcript_path = self._transcript_path(block.session_id)
        marker = f"# bloque {block.session_id}:{block.sequence:06d}"
        with transcript_path.open("a", encoding="utf-8", newline="\n") as transcript_file:
            transcript_file.write(marker + "\n")
            transcript_file.write(
                f"[{block.started_at.astimezone().strftime('%H:%M:%S')}–"
                f"{block.ended_at.astimezone().strftime('%H:%M:%S')}] "
                f"({block.language or 'idioma no detectado'}) {block.text.strip()}\n\n"
            )
            transcript_file.flush()
            import os

            os.fsync(transcript_file.fileno())
        self._written_blocks.add(key)

    def has_block(self, session_id: str, sequence: int) -> bool:
        return (session_id, sequence) in self._written_blocks

    def pending_blocks(self, session_id: str | None = None) -> list[AudioBlock]:
        blocks: list[AudioBlock] = []
        pending_dir = self._config.data_dir / ".pending"
        for path in pending_dir.glob("session-*__block-*__at-*.wav"):
            match = _BLOCK_PATTERN.match(path.name)
            if not match:
                continue
            block_session = match.group("session")
            if session_id is not None and block_session != session_id:
                continue
            started_at = datetime.strptime(match.group("started"), "%Y%m%dT%H%M%S").astimezone()
            try:
                with wave.open(str(path), "rb") as wav_file:
                    duration = wav_file.getnframes() / wav_file.getframerate()
            except (wave.Error, EOFError, OSError):
                continue
            blocks.append(
                AudioBlock(
                    session_id=block_session,
                    sequence=int(match.group("sequence")),
                    started_at=started_at,
                    ended_at=started_at + timedelta(seconds=duration),
                    path=path,
                )
            )
        return sorted(blocks, key=lambda block: (block.session_id, block.sequence))

    def remove_audio(self, block: AudioBlock) -> None:
        block.path.unlink(missing_ok=True)

    def _transcript_path(self, session_id: str) -> Path:
        return self._config.data_dir / f"transcripcion_{session_id}.txt"

    def _load_existing_markers(self) -> None:
        for transcript_path in self._config.data_dir.glob("transcripcion_*.txt"):
            try:
                text = transcript_path.read_text(encoding="utf-8")
            except OSError:
                continue
            for match in re.finditer(r"^# bloque (.+):(\d{6})$", text, re.MULTILINE):
                self._written_blocks.add((match.group(1), int(match.group(2))))
