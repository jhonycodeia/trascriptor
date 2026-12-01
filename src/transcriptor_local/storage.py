from __future__ import annotations

import os
import re
import shutil
import wave
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from .config import AppConfig
from .models import AudioBlock, AudioSource, TranscriptBlock


_BLOCK_PATTERN = re.compile(
    r"^session-(?P<session>.+)__block-(?P<sequence>\d+)__at-(?P<started>\d{8}T\d{6})\.(wav|writing)$"
)


class TranscriptStore:
    def __init__(self, config: AppConfig, source: AudioSource = AudioSource.SYSTEM) -> None:
        self._config = config
        self._source = source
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
        entry = (
            f"# bloque {block.session_id}:{block.sequence:06d}\n"
            f"[{block.started_at.astimezone().strftime('%H:%M:%S')}–"
            f"{block.ended_at.astimezone().strftime('%H:%M:%S')}] "
            f"({block.language or 'idioma no detectado'}) {block.text.strip()}\n\n"
        )
        temporary = NamedTemporaryFile(dir=transcript_path.parent, suffix=".writing", delete=False)
        temporary_path = Path(temporary.name)
        try:
            with temporary:
                try:
                    with transcript_path.open("rb") as transcript_file:
                        shutil.copyfileobj(transcript_file, temporary)
                except FileNotFoundError:
                    # Recovery can start with a WAV and no corresponding TXT.
                    pass
                temporary.write(entry.encode("utf-8"))
                temporary.flush()
                os.fsync(temporary.fileno())
            temporary_path.replace(transcript_path)
        finally:
            temporary_path.unlink(missing_ok=True)
        self._written_blocks.add(key)

    def has_block(self, session_id: str, sequence: int) -> bool:
        return (session_id, sequence) in self._written_blocks

    def pending_blocks(self, session_id: str | None = None) -> list[AudioBlock]:
        blocks: list[AudioBlock] = []
        pending_dir = self._config.data_dir / self._source.pending_dir
        for path in pending_dir.glob("session-*__block-*__at-*.*"):
            match = _BLOCK_PATTERN.match(path.name)
            if not match:
                continue
            block_session = match.group("session")
            if session_id is not None and block_session != session_id:
                continue
            try:
                started_at = datetime.strptime(match.group("started"), "%Y%m%dT%H%M%S").astimezone()
                with wave.open(str(path), "rb") as wav_file:
                    frames, rate = wav_file.getnframes(), wav_file.getframerate()
                    if rate <= 0:
                        continue
                    if path.suffix == ".writing" and (
                        frames == 0
                        or wav_file.getnchannels() != 1
                        or wav_file.getsampwidth() != 2
                        # AudioCapture writes a 44-byte PCM WAV header.
                        or path.stat().st_size != 44 + frames * 2
                    ):
                        continue
                if path.suffix == ".writing":
                    wav_path = path.with_suffix(".wav")
                    if wav_path.exists():
                        continue
                    path.replace(wav_path)
                    path = wav_path
            except (wave.Error, EOFError, OSError, ValueError):
                continue
            blocks.append(
                AudioBlock(
                    session_id=block_session,
                    sequence=int(match.group("sequence")),
                    started_at=started_at,
                    ended_at=started_at + timedelta(seconds=frames / rate),
                    path=path,
                )
            )
        return sorted(blocks, key=lambda block: (block.session_id, block.sequence))

    def remove_audio(self, block: AudioBlock) -> None:
        block.path.unlink(missing_ok=True)

    def _transcript_path(self, session_id: str) -> Path:
        return self._config.data_dir / f"{self._source.transcript_prefix}{session_id}.txt"

    def _load_existing_markers(self) -> None:
        for transcript_path in self._config.data_dir.glob(f"{self._source.transcript_prefix}*.txt"):
            if (
                self._source is AudioSource.SYSTEM
                and transcript_path.name.startswith(AudioSource.MICROPHONE.transcript_prefix)
            ):
                continue
            try:
                text = transcript_path.read_text(encoding="utf-8")
            except OSError:
                continue
            for match in re.finditer(r"^# bloque (.+):(\d{6})$", text, re.MULTILINE):
                self._written_blocks.add((match.group(1), int(match.group(2))))
