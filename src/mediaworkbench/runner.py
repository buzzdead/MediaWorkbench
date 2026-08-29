from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import shutil
import sys
import tempfile

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .processing import ImageJob, build_magick_args
from .recovery import RecoveryJournal
from .worker import worker_args
from .target_worker import target_worker_args
from .video import (
    FrameExportJob, VideoJob, build_ffmpeg_args, build_frame_export_args,
    parse_progress_time,
)
from .video_target_worker import video_target_worker_args


class SaveRunner(QObject):
    """Sequential, cancellable and atomic execution of prepared image jobs."""

    job_started = Signal(int, int, object)
    job_succeeded = Signal(object, object)
    job_failed = Signal(object, str)
    progress_changed = Signal(int, int)
    completed = Signal(int, int, object, bool)
    video_progress = Signal(object, int, int, float)
    backend_fallback = Signal(object, str)

    def __init__(
        self,
        magick: str | None,
        process_environment: QProcessEnvironment,
        parent: QObject | None = None,
        ffmpeg: str | None = None,
        recovery: RecoveryJournal | None = None,
    ) -> None:
        super().__init__(parent)
        self.magick = magick
        self.ffmpeg = ffmpeg
        self.recovery = recovery
        self.process = QProcess(self)
        self.process.setProcessEnvironment(process_environment)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.process.readyReadStandardOutput.connect(self._read_video_progress)
        self.jobs: list[ImageJob | VideoJob | FrameExportJob] = []
        self.position = 0
        self.saved = 0
        self.failures: list[str] = []
        self.cancelled = False
        self.active_job: ImageJob | VideoJob | FrameExportJob | None = None
        self.temporary_destination: Path | None = None
        self.progress_buffer = ""
        self.progress_values: dict[str, str] = {}
        self.fallback_attempted = False

    @property
    def active(self) -> bool:
        return bool(self.jobs)

    def start(self, jobs: list[ImageJob | VideoJob | FrameExportJob]) -> None:
        if self.active or not jobs:
            return
        self.jobs = list(jobs)
        self.position = 0
        self.saved = 0
        self.failures = []
        self.cancelled = False
        self.progress_changed.emit(0, len(self.jobs))
        self._start_next()

    def cancel(self) -> None:
        self.cancelled = True
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.terminate()
            QTimer.singleShot(1500, self._force_kill)
        else:
            self._finish()

    def _start_next(self) -> None:
        if self.cancelled or self.position >= len(self.jobs):
            self._finish()
            return
        job = self.jobs[self.position]
        self.active_job = job
        self.progress_buffer = ""
        self.progress_values.clear()
        self.fallback_attempted = False
        destination = Path(job.destination)
        self.job_started.emit(self.position + 1, len(self.jobs), job)
        try:
            if isinstance(job, FrameExportJob) and job.output_mode == "PNG sequence":
                temporary = tempfile.mkdtemp(
                    prefix=".mediaworkbench-", dir=destination.parent,
                )
                self.temporary_destination = Path(temporary)
            else:
                descriptor, temporary = tempfile.mkstemp(
                    prefix=".mediaworkbench-",
                    suffix=Path(job.destination).suffix,
                    dir=destination.parent,
                )
                os.close(descriptor)
                self.temporary_destination = Path(temporary)
            if self.recovery:
                try:
                    self.recovery.register(self.temporary_destination)
                except OSError:
                    # Atomic output still works when the XDG state directory is read-only.
                    pass
        except OSError as error:
            self._record_failure(job, str(error))
            self._advance()
            return
        process_job = replace(job, destination=self.temporary_destination)
        if isinstance(process_job, FrameExportJob):
            self.process.start(
                self.ffmpeg, build_frame_export_args(process_job, progress=True),
            )
        elif isinstance(process_job, VideoJob):
            if process_job.target_bytes:
                self.process.start(
                    sys.executable,
                    video_target_worker_args(process_job, self.ffmpeg or "ffmpeg"),
                )
            else:
                self.process.start(self.ffmpeg, build_ffmpeg_args(process_job, progress=True))
        elif process_job.target_bytes:
            self.process.start(sys.executable, target_worker_args(process_job))
        elif process_job.png_lossy:
            self.process.start(sys.executable, worker_args(process_job))
        else:
            self.process.start(self.magick, build_magick_args(process_job))

    def _process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._read_video_progress()
        job = self.active_job
        temporary = self.temporary_destination
        if not job:
            return
        destination = Path(job.destination)
        if (
            not self.cancelled and exit_code == 0 and temporary
            and temporary.exists()
            and (
                any(temporary.iterdir()) if temporary.is_dir()
                else temporary.stat().st_size > 0
            )
        ):
            try:
                os.replace(temporary, destination)
                if self.recovery:
                    self.recovery.clear(temporary)
                self.temporary_destination = None
                self.saved += 1
                self.job_succeeded.emit(job, destination)
            except OSError as error:
                self._record_failure(job, f"could not finalize output: {error}")
        elif not self.cancelled and exit_code != 0:
            error = bytes(self.process.readAllStandardError()).decode(errors="replace")
            if (
                isinstance(job, VideoJob) and job.fallback_encoder
                and not self.fallback_attempted and temporary
            ):
                self.fallback_attempted = True
                message = error.strip()[-300:] or "hardware encoder error"
                self.backend_fallback.emit(job, message)
                fallback = replace(
                    job, destination=temporary, hardware_backend="CPU",
                    encoder=job.fallback_encoder, hardware_device=None,
                    fallback_encoder=None,
                )
                self.progress_buffer = ""
                self.progress_values.clear()
                if fallback.target_bytes:
                    self.process.start(
                        sys.executable,
                        video_target_worker_args(fallback, self.ffmpeg or "ffmpeg"),
                    )
                else:
                    self.process.start(self.ffmpeg, build_ffmpeg_args(fallback, progress=True))
                return
            message = (
                "Target search could not produce a usable output"
                if isinstance(job, ImageJob) and job.target_bytes else
                "Target-size video encoding failed"
                if isinstance(job, VideoJob) and job.target_bytes else
                "pngquant could not meet the selected visual quality; lower it or use Lossless"
                if isinstance(job, ImageJob) and job.png_lossy and exit_code == 99
                else error.strip() or "Encoder error"
            )
            self._record_failure(job, message)
        elif not self.cancelled:
            self._record_failure(job, "encoder produced no usable output")
        self._cleanup_temporary()
        self._advance()

    def _read_video_progress(self) -> None:
        job = self.active_job
        if not isinstance(job, (VideoJob, FrameExportJob)):
            return
        self.progress_buffer += bytes(self.process.readAllStandardOutput()).decode(errors="replace")
        lines = self.progress_buffer.split("\n")
        self.progress_buffer = lines.pop()
        for raw_line in lines:
            key, separator, value = raw_line.strip().partition("=")
            if not separator:
                continue
            self.progress_values[key] = value
            if key != "progress":
                continue
            output_ms = 0
            raw_microseconds = self.progress_values.get("out_time_us") or self.progress_values.get("out_time_ms")
            if raw_microseconds:
                try:
                    output_ms = int(raw_microseconds) // 1000
                except ValueError:
                    output_ms = 0
            elif raw_time := self.progress_values.get("out_time"):
                try:
                    output_ms = parse_progress_time(raw_time)
                except ValueError:
                    output_ms = 0
            try:
                speed = float(self.progress_values.get("speed", "0").removesuffix("x"))
            except ValueError:
                speed = 0.0
            duration = max(0, job.expected_duration_ms)
            if duration:
                output_ms = min(output_ms, duration)
            self.video_progress.emit(job, output_ms, duration, max(0.0, speed))
            self.progress_values.clear()

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.ProcessError.FailedToStart or not self.active_job:
            return
        self._record_failure(self.active_job, self.process.errorString())
        self._cleanup_temporary()
        self._advance()

    def _record_failure(self, job: ImageJob | VideoJob | FrameExportJob, message: str) -> None:
        message = message.strip()[-800:] or "Unknown encoder error"
        self.failures.append(f"{job.source.name}: {message}")
        self.job_failed.emit(job, message)

    def _advance(self) -> None:
        self.position += 1
        self.progress_changed.emit(self.position, len(self.jobs))
        QTimer.singleShot(0, self._start_next)

    def _cleanup_temporary(self) -> None:
        temporary = self.temporary_destination
        self.temporary_destination = None
        if temporary and temporary.exists():
            try:
                if temporary.is_dir():
                    shutil.rmtree(temporary)
                else:
                    temporary.unlink()
            except OSError:
                pass
        if temporary and self.recovery:
            self.recovery.clear(temporary)

    def _force_kill(self) -> None:
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()

    def _finish(self) -> None:
        total = len(self.jobs)
        saved = self.saved
        failures = list(self.failures)
        cancelled = self.cancelled
        self._cleanup_temporary()
        self.jobs = []
        self.active_job = None
        self.completed.emit(saved, total, failures, cancelled)
