from __future__ import annotations

import os
import threading
import unittest
import wave
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from transcriptor_local.audio import AudioCapture
from transcriptor_local.config import AppConfig
from transcriptor_local.models import AudioBlock, TranscriptBlock
from transcriptor_local.storage import TranscriptStore
from transcriptor_local.transcription import LocalTranscriber
from transcriptor_local.window import TranscriptionWindow
from transcriptor_local.worker import TranscriptionWorker


class WorkspaceTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        data_dir = Path(workspace.name)
        self.config = AppConfig(data_dir, data_dir, 16000, 30, "small", "cpu", "int8")
        self.started_at = datetime(2026, 12, 1, 8, 0, 0).astimezone()
        self.session_id = "20261201_080000"

    def create_block(self, sequence: int, directory: Path | None = None) -> AudioBlock:
        directory = directory or self.config.data_dir / ".pending"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"session-{self.session_id}__block-{sequence:06d}__at-20261201T080000.wav"
        with wave.open(str(path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(self.config.sample_rate)
            wav_file.writeframes(b"\x00\x00" * 160)
        return AudioBlock(self.session_id, sequence, self.started_at, self.started_at, path)

    def transcript(self, sequence: int, text: str) -> TranscriptBlock:
        return TranscriptBlock(
            self.session_id, sequence, self.started_at, self.started_at, "es", text
        )


class AudioSourcesTest(WorkspaceTest):
    def test_sources_keep_separate_files_and_recovery(self) -> None:
        from transcriptor_local.models import AudioSource

        system = TranscriptStore(self.config)
        microphone = TranscriptStore(self.config, AudioSource.MICROPHONE)
        self.assertEqual(system.start_session(self.started_at), self.session_id)
        self.assertEqual(microphone.start_session(self.started_at), self.session_id)
        system.append(self.transcript(1, "salida"))
        microphone.append(self.transcript(2, "voz"))
        system_pending = self.create_block(2)
        mic_pending = self.create_block(1, self.config.data_dir / ".pending" / "microphone")

        system = TranscriptStore(self.config)
        microphone = TranscriptStore(self.config, AudioSource.MICROPHONE)
        self.assertEqual([block.path for block in system.pending_blocks()], [system_pending.path])
        self.assertEqual([block.path for block in microphone.pending_blocks()], [mic_pending.path])
        self.assertTrue(system.has_block(self.session_id, 1))
        self.assertFalse(system.has_block(self.session_id, 2))
        self.assertTrue(microphone.has_block(self.session_id, 2))
        self.assertFalse(microphone.has_block(self.session_id, 1))
        self.assertIn("salida", (self.config.data_dir / f"transcripcion_{self.session_id}.txt").read_text("utf-8"))
        self.assertIn("voz", (self.config.data_dir / f"transcripcion_microfono_{self.session_id}.txt").read_text("utf-8"))

    def test_wav_contains_exactly_thirty_seconds_and_keeps_the_remainder(self) -> None:
        blocks = []
        capture = AudioCapture(self.config, blocks.append, Mock(), Mock())
        capture._session_id = self.session_id
        block_frames = self.config.sample_rate * 30
        audio = b"\x01\x00" * block_frames + b"\x02\x00" * block_frames + b"\x03\x00" * 160

        capture._write_audio(audio)
        self.assertEqual(len(blocks), 2)
        capture._finish_block()
        self.assertEqual([block.sequence for block in blocks], [1, 2, 3])
        for block, expected_frames, expected_sample in zip(
            blocks, [block_frames, block_frames, 160], [b"\x01\x00", b"\x02\x00", b"\x03\x00"]
        ):
            with self.subTest(block=block.sequence), wave.open(str(block.path), "rb") as wav_file:
                self.assertEqual(wav_file.getnframes(), expected_frames)
                self.assertEqual(wav_file.readframes(expected_frames), expected_sample * expected_frames)

    def test_each_source_opens_its_default_device_and_saves_short_capture(self) -> None:
        from transcriptor_local.models import AudioSource

        for source, device_index in ((AudioSource.SYSTEM, 3), (AudioSource.MICROPHONE, 7)):
            with self.subTest(source=source):
                blocks = []
                capture = AudioCapture(self.config, blocks.append, Mock(), Mock(), source)
                manager = Mock()
                manager.get_default_wasapi_loopback.return_value = {
                    "defaultSampleRate": 16000, "maxInputChannels": 2, "index": 3, "name": "Salida"
                }
                manager.get_default_input_device_info.return_value = {
                    "defaultSampleRate": 16000, "maxInputChannels": 1, "index": 7, "name": "Micrófono"
                }

                def read(frames: int, **kwargs) -> bytes:
                    capture.pause()
                    channels = manager.open.call_args.kwargs["channels"]
                    return b"\x01\x00" * frames * channels

                manager.open.return_value.read.side_effect = read
                with patch("transcriptor_local.audio.pyaudio.PyAudio", return_value=manager):
                    capture._capture_session(self.session_id)

                self.assertEqual(manager.open.call_args.kwargs["input_device_index"], device_index)
                manager.terminate.assert_called_once()
                manager.open.return_value.close.assert_called_once()
                if source is AudioSource.MICROPHONE:
                    manager.get_default_wasapi_loopback.assert_not_called()
                    self.assertEqual(blocks[0].path.parent.name, "microphone")
                else:
                    manager.get_default_input_device_info.assert_not_called()
                    self.assertEqual(blocks[0].path.parent.name, ".pending")
                with wave.open(str(blocks[0].path), "rb") as wav_file:
                    self.assertEqual(wav_file.getnframes(), 1600)

    def test_portaudio_setup_is_serialized_while_streams_read_concurrently(self) -> None:
        from transcriptor_local.models import AudioSource

        errors = []
        system = AudioCapture(self.config, Mock(), Mock(), errors.append, AudioSource.SYSTEM)
        microphone = AudioCapture(self.config, Mock(), Mock(), errors.append, AudioSource.MICROPHONE)
        system_initializing = threading.Event()
        finish_system_init = threading.Event()
        microphone_initializing = threading.Event()
        both_reading = threading.Barrier(2)
        read_finished = threading.Event()
        self.addCleanup(microphone.stop)
        self.addCleanup(system.stop)
        self.addCleanup(finish_system_init.set)

        def initialize() -> Mock:
            is_system = threading.current_thread().name.endswith("system")
            capture = system if is_system else microphone
            if is_system:
                system_initializing.set()
                self.assertTrue(finish_system_init.wait(3))
            else:
                microphone_initializing.set()
            manager = Mock()
            device = {"defaultSampleRate": 16000, "maxInputChannels": 1, "index": 1, "name": "Prueba"}
            manager.get_default_wasapi_loopback.return_value = device
            manager.get_default_input_device_info.return_value = device

            def read(frames: int, **kwargs) -> bytes:
                both_reading.wait(timeout=3)
                capture.pause()
                read_finished.set()
                return b"\x00\x00" * frames

            manager.open.return_value.read.side_effect = read
            return manager

        with patch("transcriptor_local.audio.pyaudio.PyAudio", side_effect=initialize):
            system.start()
            microphone.start()
            system.activate(self.session_id)
            try:
                self.assertTrue(system_initializing.wait(3))
                microphone.activate(self.session_id)
                self.assertFalse(microphone_initializing.wait(0.2))
            finally:
                finish_system_init.set()
            self.assertTrue(read_finished.wait(5))
            system.stop()
            microphone.stop()

        self.assertEqual(errors, [])

    def test_failed_append_leaves_existing_transcript_and_markers_untouched(self) -> None:
        store = TranscriptStore(self.config)
        store.start_session(self.started_at)
        store.append(self.transcript(1, "antes"))
        path = self.config.data_dir / f"transcripcion_{self.session_id}.txt"
        previous = path.read_bytes()

        with patch("os.fsync", side_effect=OSError("sin espacio")):
            with self.assertRaises(OSError):
                store.append(self.transcript(2, "después"))

        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(TranscriptStore(self.config).has_block(self.session_id, 2))
        store.append(self.transcript(2, "después"))
        self.assertEqual(path.read_text("utf-8").count("después"), 1)

    def test_recovery_promotes_closed_wav_after_failed_rename(self) -> None:
        capture = AudioCapture(self.config, Mock(), Mock(), Mock())
        capture._session_id = self.session_id
        capture._write_audio(b"\x00\x00" * 160)
        temporary_path = capture._temporary_path
        store = TranscriptStore(self.config)
        with patch.object(Path, "replace", side_effect=PermissionError("archivo bloqueado")):
            with self.assertRaises(PermissionError):
                capture._finish_block()
            self.assertEqual(store.pending_blocks(), [])

        self.assertTrue(temporary_path.exists())
        incomplete_path = temporary_path.with_name(
            temporary_path.name.replace("block-000001", "block-000002")
        )
        incomplete_path.write_bytes(temporary_path.read_bytes()[:-2])

        blocks = store.pending_blocks()

        self.assertEqual([block.sequence for block in blocks], [1])
        self.assertEqual(blocks[0].path, temporary_path.with_suffix(".wav"))
        self.assertTrue(blocks[0].path.exists())
        self.assertFalse(temporary_path.exists())
        self.assertTrue(incomplete_path.exists())


class WorkerTest(WorkspaceTest):
    def setUp(self) -> None:
        super().setUp()
        self.store = TranscriptStore(self.config)
        self.store.start_session(self.started_at)
        self.idle = threading.Event()
        self.error = threading.Event()
        self.results = []

    def start_worker(self, transcriber: LocalTranscriber, *blocks: AudioBlock) -> TranscriptionWorker:
        worker = TranscriptionWorker(
            transcriber, self.store, Mock(), self.results.append, lambda _: self.error.set(), self.idle.set
        )
        for block in blocks:
            worker.submit(block)
        worker.start()
        self.addCleanup(worker.stop)
        return worker

    def test_results_wait_for_earlier_blocks_and_for_successful_write(self) -> None:
        first = self.create_block(1)
        second = self.create_block(2)
        second_transcribed = threading.Event()
        transcriber = Mock()

        def transcribe(block: AudioBlock) -> TranscriptBlock:
            if block.sequence == 1:
                self.assertTrue(second_transcribed.wait(3))
            else:
                second_transcribed.set()
            return self.transcript(block.sequence, f"texto {block.sequence}")

        transcriber.transcribe.side_effect = transcribe
        append = self.store.append

        def fail_second_save(block: TranscriptBlock) -> None:
            if block.sequence == 2:
                raise OSError("sin espacio")
            append(block)

        with patch.object(self.store, "append", side_effect=fail_second_save):
            worker = self.start_worker(transcriber, first, second)
            self.assertTrue(self.error.wait(5))
            self.assertFalse(first.path.exists())
            self.assertTrue(second.path.exists())
            self.assertEqual([block.sequence for block in self.results], [1])
            self.assertEqual(worker.pending_count, 1)

        worker.resume()
        self.assertTrue(self.idle.wait(5))
        self.assertFalse(second.path.exists())
        self.assertEqual([block.sequence for block in self.results], [1, 2])

    def test_retry_prioritizes_failed_block_over_later_work(self) -> None:
        blocks = [self.create_block(sequence) for sequence in (1, 2, 3)]
        transcriber = Mock()
        failed = False

        def transcribe(block: AudioBlock) -> TranscriptBlock:
            nonlocal failed
            if block.sequence == 1 and not failed:
                failed = True
                raise RuntimeError("fallo de Whisper")
            return self.transcript(block.sequence, str(block.sequence))

        transcriber.transcribe.side_effect = transcribe
        worker = self.start_worker(transcriber, *blocks)
        self.assertTrue(self.error.wait(5))
        self.assertTrue(all(block.path.exists() for block in blocks))

        worker.resume()
        self.assertTrue(self.idle.wait(5))
        self.assertEqual([block.sequence for block in self.results], [1, 2, 3])

    def test_recovery_processes_gaps_and_discards_silence(self) -> None:
        first = self.create_block(1)
        third = self.create_block(3)
        worker = self.start_worker(LocalTranscriber(self.config), first, third)

        self.assertTrue(self.idle.wait(5))
        self.assertEqual(worker.pending_count, 0)
        self.assertEqual(self.results, [])
        self.assertFalse(first.path.exists())
        self.assertFalse(third.path.exists())
        self.assertEqual(
            (self.config.data_dir / f"transcripcion_{self.session_id}.txt").read_bytes(), b""
        )

    def test_recovery_preserves_display_order_across_sessions(self) -> None:
        first = self.create_block(1)
        self.session_id = self.store.start_session(self.started_at.replace(hour=9))
        second = self.create_block(1)
        later_transcribed = threading.Event()
        later_saved = threading.Event()
        release_first = threading.Event()
        transcriber = Mock()

        def transcribe(block: AudioBlock) -> TranscriptBlock:
            if block.session_id == first.session_id:
                self.assertTrue(release_first.wait(5))
            else:
                later_transcribed.set()
            return TranscriptBlock(
                block.session_id, block.sequence, block.started_at, block.ended_at, "es", "texto"
            )

        append = self.store.append

        def save(block: TranscriptBlock) -> None:
            append(block)
            if block.session_id == second.session_id:
                later_saved.set()

        transcriber.transcribe.side_effect = transcribe
        with patch.object(self.store, "append", side_effect=save):
            worker = self.start_worker(transcriber)
            worker.recover_pending()
            try:
                self.assertTrue(later_transcribed.wait(5))
                self.assertFalse(later_saved.wait(0.2))
            finally:
                release_first.set()
            self.assertTrue(self.idle.wait(5))

        self.assertEqual(
            [block.session_id for block in self.results], [first.session_id, second.session_id]
        )

    def test_stop_preserves_unwritten_wav(self) -> None:
        block = self.create_block(1)
        started = threading.Event()
        release = threading.Event()
        transcriber = Mock()

        def transcribe(_: AudioBlock) -> TranscriptBlock:
            started.set()
            release.wait(5)
            return self.transcript(1, "pendiente")

        transcriber.transcribe.side_effect = transcribe
        worker = self.start_worker(transcriber, block)
        try:
            self.assertTrue(started.wait(5))
            worker.stop()
            self.assertTrue(block.path.exists())
            self.assertFalse(self.store.has_block(self.session_id, 1))
        finally:
            release.set()


class WindowTest(WorkspaceTest):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_capture_controls_status_and_text_belong_to_each_panel(self) -> None:
        system_worker, microphone_worker = Mock(pending_count=0), Mock(pending_count=0)
        system_capture, microphone_capture = Mock(), Mock()
        with (
            patch("transcriptor_local.window.TranscriptionWorker", side_effect=[system_worker, microphone_worker]),
            patch("transcriptor_local.window.AudioCapture", side_effect=[system_capture, microphone_capture]),
        ):
            window = TranscriptionWindow(self.config, LocalTranscriber(self.config))
        self.addCleanup(window.close)
        system, microphone = window._panels

        system._start_button.click()
        system_capture.activate.assert_called_once()
        microphone_capture.activate.assert_not_called()
        self.assertTrue(microphone._start_button.isEnabled())
        self.assertFalse(microphone._pause_button.isEnabled())

        microphone._start_button.click()
        microphone_capture.activate.assert_called_once()
        system_worker.pending_count = 1
        system._bus.error.emit("error al guardar")
        self.assertTrue(system._start_button.isEnabled())
        system._start_button.click()
        self.assertEqual(system_worker.resume.call_count, 2)
        system_capture.activate.assert_called_once()
        self.assertFalse(microphone._start_button.isEnabled())

        system._pause_button.click()
        system_capture.pause.assert_called_once()
        microphone_capture.pause.assert_not_called()
        system_worker.pending_count = 0
        system._bus.worker_idle.emit()
        self.assertFalse(system._start_button.isEnabled())
        system._bus.audio_status.emit("Pausada")
        self.assertTrue(system._start_button.isEnabled())
        self.assertTrue(microphone._pause_button.isEnabled())

        system._bus.transcript_ready.emit(self.transcript(1, " salida\nuno "))
        system._bus.transcript_ready.emit(self.transcript(2, "salida dos"))
        microphone._bus.transcript_ready.emit(self.transcript(1, "voz"))
        self.assertEqual(system._transcript.toPlainText(), "salida uno salida dos")
        self.assertEqual(microphone._transcript.toPlainText(), "voz")
        path = system._store._transcript_path(system_capture.activate.call_args.args[0])
        system._store.append(TranscriptBlock(path.stem.removeprefix("transcripcion_"), 1, self.started_at, self.started_at, "es", "guardado"))
        previous = path.read_bytes()
        system._clear_button.click()
        self.assertEqual(system._transcript.toPlainText(), "")
        self.assertEqual(microphone._transcript.toPlainText(), "voz")
        self.assertEqual(path.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
