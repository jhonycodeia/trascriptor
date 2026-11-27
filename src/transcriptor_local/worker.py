from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

from .models import AudioBlock, TranscriptBlock
from .storage import TranscriptStore
from .transcription import LocalTranscriber


_MAX_PARALLEL_TRANSCRIPTIONS = 2


class TranscriptionWorker:
    """Transcribes completed disk blocks concurrently while preserving order."""

    def __init__(
        self,
        transcriber: LocalTranscriber,
        store: TranscriptStore,
        on_status: Callable[[str], None],
        on_transcript: Callable[[TranscriptBlock], None],
        on_error: Callable[[str], None],
        on_idle: Callable[[], None],
    ) -> None:
        self._transcriber = transcriber
        self._store = store
        self._on_status = on_status
        self._on_transcript = on_transcript
        self._on_error = on_error
        self._on_idle = on_idle
        self._queue: queue.Queue[AudioBlock | None] = queue.Queue()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._stop_event = threading.Event()
        self._pending_lock = threading.Lock()
        self._pending_blocks = 0
        self._idle_announced = True
        self._thread = threading.Thread(
            target=self._run,
            name="transcriptor-transcription-coordinator",
            daemon=True,
        )

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def submit(self, block: AudioBlock) -> None:
        with self._pending_lock:
            self._pending_blocks += 1
            self._idle_announced = False
            count = self._pending_blocks
        self._queue.put(block)
        self._on_status(f"Bloque recibido; pendientes: {count}")

    def recover_pending(self) -> None:
        for block in self._store.pending_blocks():
            self.submit(block)

    def resume(self) -> None:
        self._resume_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()
        self._queue.put(None)
        if self._thread.is_alive():
            self._thread.join(timeout=8.0)

    @property
    def pending_count(self) -> int:
        with self._pending_lock:
            return self._pending_blocks

    def _run(self) -> None:
        futures: dict[Future[TranscriptBlock], AudioBlock] = {}
        completed: dict[str, dict[int, tuple[AudioBlock, TranscriptBlock]]] = {}
        next_to_write: dict[str, int] = {}
        executor = ThreadPoolExecutor(
            max_workers=_MAX_PARALLEL_TRANSCRIPTIONS,
            thread_name_prefix="transcriptor-whisper",
        )
        try:
            while not self._stop_event.is_set():
                self._resume_event.wait(timeout=0.1)
                if self._stop_event.is_set():
                    break

                if self._resume_event.is_set():
                    self._flush_completed(completed, next_to_write)
                while (
                    self._resume_event.is_set()
                    and len(futures) + sum(len(items) for items in completed.values())
                    < _MAX_PARALLEL_TRANSCRIPTIONS
                ):
                    try:
                        block = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if block is None:
                        self._queue.task_done()
                        continue
                    self._queue.task_done()
                    next_to_write.setdefault(block.session_id, block.sequence)
                    if self._store.has_block(block.session_id, block.sequence):
                        transcript = _empty_transcript(block)
                        completed.setdefault(block.session_id, {})[block.sequence] = (
                            block,
                            transcript,
                        )
                    else:
                        self._on_status(
                            f"Transcribiendo bloque {block.sequence:06d} "
                            f"({len(futures) + 1}/{_MAX_PARALLEL_TRANSCRIPTIONS} en paralelo)…"
                        )
                        futures[executor.submit(self._transcriber.transcribe, block)] = block

                if futures:
                    done, _ = wait(
                        futures,
                        timeout=0.1,
                        return_when=FIRST_COMPLETED,
                    )
                    for future in done:
                        block = futures.pop(future)
                        try:
                            transcript = future.result()
                        except Exception as exc:
                            self._queue.put(block)
                            self._resume_event.clear()
                            self._on_error(
                                "No se pudo transcribir el bloque. El WAV se conservó; "
                                f"pulsa Iniciar para reintentar. Detalle: {exc}"
                            )
                            continue
                        completed.setdefault(block.session_id, {})[block.sequence] = (
                            block,
                            transcript,
                        )
                        # Audio is no longer needed once the transcription result exists.
                        self._store.remove_audio(block)

                if self._resume_event.is_set():
                    self._flush_completed(completed, next_to_write)
                if self.pending_count == 0:
                    self._announce_idle()
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _flush_completed(
        self,
        completed: dict[str, dict[int, tuple[AudioBlock, TranscriptBlock]]],
        next_to_write: dict[str, int],
    ) -> None:
        for session_id, results in list(completed.items()):
            sequence = next_to_write.get(session_id)
            while sequence is not None and sequence in results:
                block, transcript = results[sequence]
                try:
                    self._store.append(transcript)
                    self._store.remove_audio(block)
                except Exception as exc:
                    self._resume_event.clear()
                    self._on_error(
                        "No se pudo finalizar el guardado o limpiar el WAV del bloque. "
                        f"Pulsa Iniciar para reintentar. Detalle: {exc}"
                    )
                    return
                if transcript.text:
                    self._on_transcript(transcript)
                del results[sequence]
                with self._pending_lock:
                    self._pending_blocks = max(0, self._pending_blocks - 1)
                    remaining = self._pending_blocks
                self._on_status(f"Bloque guardado; pendientes: {remaining}")
                sequence += 1
            if sequence is not None:
                next_to_write[session_id] = sequence
            if not results:
                completed.pop(session_id, None)

    def _announce_idle(self) -> None:
        with self._pending_lock:
            if self._idle_announced or self._pending_blocks:
                return
            self._idle_announced = True
        self._on_idle()


def _empty_transcript(block: AudioBlock) -> TranscriptBlock:
    return TranscriptBlock(
        session_id=block.session_id,
        sequence=block.sequence,
        started_at=block.started_at,
        ended_at=block.ended_at,
        language=None,
        text="",
    )
