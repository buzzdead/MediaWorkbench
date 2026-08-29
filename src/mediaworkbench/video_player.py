"""Embedded Qt video playback with an FFmpeg-generated poster frame."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QProcess, QRectF, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider,
    QStackedWidget, QStyle, QStyleOptionSlider, QVBoxLayout, QWidget,
)


def format_milliseconds(milliseconds: int) -> str:
    seconds = max(0, milliseconds // 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_timecode(milliseconds: int) -> str:
    milliseconds = max(0, milliseconds)
    seconds, fraction = divmod(milliseconds, 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:03d}"


def parse_timecode(value: str) -> int:
    parts = value.strip().split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError("Use HH:MM:SS.mmm")
    try:
        seconds = float(parts[-1])
        minutes = int(parts[-2]) if len(parts) >= 2 else 0
        hours = int(parts[-3]) if len(parts) == 3 else 0
    except ValueError as error:
        raise ValueError("Use HH:MM:SS.mmm") from error
    if seconds < 0 or seconds >= 60 or minutes < 0 or minutes >= 60 or hours < 0:
        raise ValueError("Invalid timecode")
    return round((hours * 3600 + minutes * 60 + seconds) * 1000)


class SeekSlider(QSlider):
    """A slider whose groove can be clicked directly, while retaining handle drag."""

    seekRequested = Signal(int)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        if handle.contains(event.position().toPoint()):
            super().mousePressEvent(event)
            return
        groove = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderGroove,
            self,
        )
        handle_length = handle.width()
        slider_min = groove.left()
        slider_max = max(slider_min + 1, groove.right() - handle_length + 1)
        position = round(event.position().x() - handle_length / 2)
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), position - slider_min,
            slider_max - slider_min, option.upsideDown,
        )
        self.setValue(value)
        self.seekRequested.emit(value)
        event.accept()


class TrimRangeSlider(QWidget):
    rangeChanged = Signal(int, int)
    userRangeChanged = Signal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self.minimum = 0
        self.maximum = 0
        self.lower = 0
        self.upper = 0
        self.active_handle = ""
        self.setMinimumHeight(30)
        self.setMouseTracking(True)

    def set_limits(self, minimum: int, maximum: int) -> None:
        self.minimum = minimum
        self.maximum = max(minimum, maximum)
        self.set_values(minimum, self.maximum)

    def set_values(self, lower: int, upper: int, user: bool = False) -> None:
        lower = max(self.minimum, min(lower, self.maximum))
        upper = max(lower, min(upper, self.maximum))
        changed = (lower, upper) != (self.lower, self.upper)
        self.lower, self.upper = lower, upper
        if changed:
            self.rangeChanged.emit(lower, upper)
            if user:
                self.userRangeChanged.emit(lower, upper)
            self.update()

    def value_x(self, value: int) -> float:
        span = max(1, self.maximum - self.minimum)
        return 12 + (self.width() - 24) * (value - self.minimum) / span

    def x_value(self, x: float) -> int:
        ratio = max(0.0, min(1.0, (x - 12) / max(1, self.width() - 24)))
        return round(self.minimum + ratio * (self.maximum - self.minimum))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = self.height() / 2
        left, right = 12.0, self.width() - 12.0
        groove = QRectF(left, center - 3, max(1, right - left), 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0e1217"))
        painter.drawRoundedRect(groove, 3, 3)
        lower_x, upper_x = self.value_x(self.lower), self.value_x(self.upper)
        painter.setBrush(QColor("#2d6cdf"))
        painter.drawRoundedRect(QRectF(lower_x, center - 3, max(1, upper_x - lower_x), 6), 3, 3)
        for x, active in ((lower_x, self.active_handle == "lower"), (upper_x, self.active_handle == "upper")):
            painter.setBrush(QColor("#62a0ff" if active else "#e8edf3"))
            painter.setPen(QPen(QColor("#4382ed"), 2))
            painter.drawEllipse(QRectF(x - 7, center - 7, 14, 14))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        lower_distance = abs(event.position().x() - self.value_x(self.lower))
        upper_distance = abs(event.position().x() - self.value_x(self.upper))
        self.active_handle = "lower" if lower_distance <= upper_distance else "upper"
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.move_handle(event.position().x())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.active_handle:
            self.move_handle(event.position().x())
        else:
            near = min(
                abs(event.position().x() - self.value_x(self.lower)),
                abs(event.position().x() - self.value_x(self.upper)),
            ) <= 12
            self.setCursor(Qt.CursorShape.SizeHorCursor if near else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.move_handle(event.position().x())
        self.active_handle = ""
        self.unsetCursor()

    def move_handle(self, x: float) -> None:
        value = self.x_value(x)
        if self.active_handle == "lower":
            self.set_values(min(value, max(self.minimum, self.upper - 1)), self.upper, True)
        elif self.active_handle == "upper":
            self.set_values(self.lower, max(value, min(self.maximum, self.lower + 1)), True)


class VideoPlayerWidget(QWidget):
    playback_error = Signal(str)
    trim_changed = Signal(int, int, bool)
    thumbnail_ready = Signal(str, QPixmap)

    def __init__(self, ffmpeg: str = "ffmpeg", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ffmpeg = ffmpeg
        self.poster_pixmap = QPixmap()
        self.seeking = False
        self.has_started = False
        self.seek_bootstrap = False
        self.seek_target = 0
        self.source_path = ""
        self.thumbnail_emitted = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.surface_stack = QStackedWidget()
        self.poster = QLabel("Open a video to begin")
        self.poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.poster.setObjectName("videoPoster")
        self.poster.setMinimumSize(640, 280)
        self.video = QVideoWidget()
        self.video.setMinimumSize(640, 280)
        self.surface_stack.addWidget(self.poster)
        self.surface_stack.addWidget(self.video)
        layout.addWidget(self.surface_stack, 1)

        self.details = QLabel()
        self.details.setObjectName("muted")
        self.details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.details.setWordWrap(True)
        layout.addWidget(self.details)

        controls = QHBoxLayout()
        self.play_button = QPushButton("▶")
        self.play_button.setFixedWidth(46)
        self.play_button.setToolTip("Play or pause")
        self.play_button.clicked.connect(self.toggle_playback)
        controls.addWidget(self.play_button)
        self.position = SeekSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.position.setSingleStep(1000)
        self.position.setPageStep(5000)
        self.position.setToolTip("Click or drag to seek")
        self.position.sliderPressed.connect(self.seek_started)
        self.position.sliderReleased.connect(self.seek_finished)
        self.position.sliderMoved.connect(self.seek_preview)
        self.position.seekRequested.connect(self.seek_clicked)
        controls.addWidget(self.position, 1)
        self.time = QLabel("0:00 / 0:00")
        self.time.setMinimumWidth(112)
        self.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        controls.addWidget(self.time)
        self.mute = QPushButton("🔊")
        self.mute.setCheckable(True)
        self.mute.setFixedWidth(46)
        self.mute.setToolTip("Mute")
        self.mute.toggled.connect(self.mute_changed)
        controls.addWidget(self.mute)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(70)
        self.volume.setFixedWidth(110)
        self.volume.setToolTip("Volume")
        controls.addWidget(self.volume)
        layout.addLayout(controls)

        trim_controls = QHBoxLayout()
        self.trim_enabled = QCheckBox("Trim")
        self.trim_enabled.toggled.connect(self.trim_toggled)
        trim_controls.addWidget(self.trim_enabled)
        self.trim_range = TrimRangeSlider()
        self.trim_range.rangeChanged.connect(self.trim_range_changed)
        self.trim_range.userRangeChanged.connect(self.trim_user_changed)
        trim_controls.addWidget(self.trim_range, 1)
        self.set_in_button = QPushButton("Set In")
        self.set_in_button.clicked.connect(self.set_in)
        trim_controls.addWidget(self.set_in_button)
        self.trim_in = QLineEdit("00:00:00.000")
        self.trim_in.setFixedWidth(112)
        self.trim_in.setToolTip("Trim start (HH:MM:SS.mmm)")
        self.trim_in.editingFinished.connect(self.trim_text_changed)
        trim_controls.addWidget(self.trim_in)
        self.set_out_button = QPushButton("Set Out")
        self.set_out_button.clicked.connect(self.set_out)
        trim_controls.addWidget(self.set_out_button)
        self.trim_out = QLineEdit("00:00:00.000")
        self.trim_out.setFixedWidth(112)
        self.trim_out.setToolTip("Trim end (HH:MM:SS.mmm)")
        self.trim_out.editingFinished.connect(self.trim_text_changed)
        trim_controls.addWidget(self.trim_out)
        self.reset_trim_button = QPushButton("Reset")
        self.reset_trim_button.clicked.connect(self.reset_trim)
        trim_controls.addWidget(self.reset_trim_button)
        layout.addLayout(trim_controls)

        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.7)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.video.videoSink().videoFrameChanged.connect(self.seek_frame_ready)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.positionChanged.connect(self.position_changed)
        self.player.playbackStateChanged.connect(self.playback_state_changed)
        self.player.errorOccurred.connect(self.player_failed)
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))

        self.poster_process = QProcess(self)
        self.poster_process.finished.connect(self.poster_ready)

    def set_source(
        self, path: Path, title: str, details: str,
        trim: tuple[int, int, bool] = (0, 0, False),
    ) -> None:
        self.cancel_seek_bootstrap()
        self.player.stop()
        if self.poster_process.state() != QProcess.ProcessState.NotRunning:
            self.poster_process.kill()
            self.poster_process.waitForFinished(500)
        self.source_path = str(path)
        self.thumbnail_emitted = False
        self.has_started = False
        self.surface_stack.setCurrentWidget(self.poster)
        self.poster_pixmap = QPixmap()
        self.poster.setPixmap(QPixmap())
        self.poster.setText("Loading poster…")
        self.details.setText(f"{title}\n{details}")
        self.position.setValue(0)
        self.pending_trim = trim
        self.trim_enabled.blockSignals(True)
        self.trim_enabled.setChecked(trim[2])
        self.trim_enabled.blockSignals(False)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.poster_process.start(self.ffmpeg, [
            "-hide_banner", "-loglevel", "error", "-ss", "0", "-i", str(path),
            "-frames:v", "1", "-an", "-f", "image2pipe", "-vcodec", "png", "pipe:1",
        ])

    def clear(self) -> None:
        self.cancel_seek_bootstrap()
        self.player.stop()
        self.source_path = ""
        self.thumbnail_emitted = False
        self.player.setSource(QUrl())
        if self.poster_process.state() != QProcess.ProcessState.NotRunning:
            self.poster_process.kill()
        self.poster_pixmap = QPixmap()
        self.poster.setPixmap(QPixmap())
        self.poster.setText("Open a video to begin")
        self.details.clear()
        self.position.setRange(0, 0)
        self.trim_range.set_limits(0, 0)
        self.trim_enabled.setChecked(False)
        self.time.setText("0:00 / 0:00")
        self.surface_stack.setCurrentWidget(self.poster)

    def toggle_playback(self) -> None:
        if not self.player.source().isValid():
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self.trim_enabled.isChecked() and not (
                self.trim_range.lower <= self.player.position() < self.trim_range.upper
            ):
                self.player.setPosition(self.trim_range.lower)
            if self.player.duration() and self.player.position() >= self.player.duration() - 100:
                self.player.setPosition(0)
            self.has_started = True
            self.surface_stack.setCurrentWidget(self.video)
            self.player.play()

    def pause(self) -> None:
        self.player.pause()

    def seek_started(self) -> None:
        self.seeking = True
        self.surface_stack.setCurrentWidget(self.video)

    def seek_preview(self, position: int) -> None:
        self.seek_to(position)

    def seek_clicked(self, position: int) -> None:
        self.seeking = False
        self.seek_to(position)

    def seek_finished(self) -> None:
        value = self.position.value()
        self.seeking = False
        self.seek_to(value)

    def seek_to(self, position: int) -> None:
        if self.trim_enabled.isChecked():
            position = max(self.trim_range.lower, min(position, self.trim_range.upper))
        position = max(0, min(position, self.player.duration()))
        self.seek_target = position
        self.position.setValue(position)
        self.time.setText(
            f"{format_milliseconds(position)} / {format_milliseconds(self.player.duration())}"
        )
        self.has_started = True
        self.surface_stack.setCurrentWidget(self.video)
        if self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            if not self.seek_bootstrap:
                self.seek_bootstrap = True
                self.audio.setMuted(True)
                self.player.play()
            self.player.setPosition(position)
            QTimer.singleShot(400, self.finish_seek_bootstrap)
        else:
            self.player.setPosition(position)

    def seek_frame_ready(self, frame) -> None:
        if frame.isValid() and not self.thumbnail_emitted and self.source_path:
            image = frame.toImage()
            if not image.isNull():
                pixmap = QPixmap.fromImage(image).scaled(
                    176, 116, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.thumbnail_emitted = True
                self.thumbnail_ready.emit(self.source_path, pixmap)
        if self.seek_bootstrap and frame.isValid():
            self.finish_seek_bootstrap()

    def finish_seek_bootstrap(self) -> None:
        if not self.seek_bootstrap:
            return
        self.seek_bootstrap = False
        self.player.pause()
        self.player.setPosition(self.seek_target)
        self.audio.setMuted(self.mute.isChecked())

    def cancel_seek_bootstrap(self) -> None:
        if self.seek_bootstrap:
            self.seek_bootstrap = False
            self.audio.setMuted(self.mute.isChecked())

    def duration_changed(self, duration: int) -> None:
        self.position.setRange(0, max(0, duration))
        pending = getattr(self, "pending_trim", (0, 0, False))
        self.trim_range.set_limits(0, max(0, duration))
        if pending[2] and pending[1] > pending[0]:
            self.trim_range.set_values(
                min(pending[0], duration), min(pending[1], duration),
            )
            self.trim_changed.emit(
                self.trim_range.lower, self.trim_range.upper, True,
            )
        self.update_trim_text()
        self.position_changed(self.player.position())

    def position_changed(self, position: int) -> None:
        if not self.seeking:
            self.position.setValue(position)
            self.time.setText(
                f"{format_milliseconds(position)} / {format_milliseconds(self.player.duration())}"
            )
        if (
            self.trim_enabled.isChecked()
            and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            and position >= self.trim_range.upper
        ):
            self.player.pause()
            self.player.setPosition(self.trim_range.upper)

    def trim_toggled(self, enabled: bool) -> None:
        self.trim_changed.emit(self.trim_range.lower, self.trim_range.upper, enabled)

    def trim_range_changed(self, _lower: int, _upper: int) -> None:
        self.update_trim_text()

    def trim_user_changed(self, lower: int, upper: int) -> None:
        if not self.trim_enabled.isChecked():
            self.trim_enabled.setChecked(True)
        else:
            self.trim_changed.emit(lower, upper, True)

    def update_trim_text(self) -> None:
        self.trim_in.setText(format_timecode(self.trim_range.lower))
        self.trim_out.setText(format_timecode(self.trim_range.upper))
        self.trim_in.setStyleSheet("")
        self.trim_out.setStyleSheet("")

    def trim_text_changed(self) -> None:
        try:
            lower = parse_timecode(self.trim_in.text())
            upper = parse_timecode(self.trim_out.text())
            if upper <= lower or upper > self.player.duration():
                raise ValueError("Invalid range")
        except ValueError:
            self.trim_in.setStyleSheet("border-color: #ef6461;")
            self.trim_out.setStyleSheet("border-color: #ef6461;")
            return
        self.trim_range.set_values(lower, upper)
        if not self.trim_enabled.isChecked():
            self.trim_enabled.setChecked(True)
        else:
            self.trim_changed.emit(lower, upper, True)

    def set_in(self) -> None:
        upper = self.trim_range.upper
        lower = min(self.player.position(), max(0, upper - 1))
        self.trim_range.set_values(lower, upper)
        if not self.trim_enabled.isChecked():
            self.trim_enabled.setChecked(True)
        else:
            self.trim_changed.emit(lower, upper, True)

    def set_out(self) -> None:
        lower = self.trim_range.lower
        upper = max(self.player.position(), lower + 1)
        upper = min(upper, self.player.duration())
        self.trim_range.set_values(lower, upper)
        if not self.trim_enabled.isChecked():
            self.trim_enabled.setChecked(True)
        else:
            self.trim_changed.emit(lower, upper, True)

    def reset_trim(self) -> None:
        self.trim_range.set_values(0, self.player.duration())
        if self.trim_enabled.isChecked():
            self.trim_enabled.setChecked(False)
        else:
            self.trim_changed.emit(0, self.player.duration(), False)

    def playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("❚❚" if playing else "▶")
        self.play_button.setToolTip("Pause" if playing else "Play")

    def mute_changed(self, muted: bool) -> None:
        self.audio.setMuted(muted)
        self.mute.setText("🔇" if muted else "🔊")
        self.mute.setToolTip("Unmute" if muted else "Mute")

    def player_failed(self, _error: QMediaPlayer.Error, message: str) -> None:
        self.playback_error.emit(message or "Video playback failed")

    def poster_ready(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        data = bytes(self.poster_process.readAllStandardOutput())
        pixmap = QPixmap()
        if exit_code == 0 and pixmap.loadFromData(data):
            self.poster_pixmap = pixmap
            self.update_poster()
            if not self.thumbnail_emitted and self.source_path:
                thumbnail = pixmap.scaled(
                    176, 116, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.thumbnail_emitted = True
                self.thumbnail_ready.emit(self.source_path, thumbnail)
        else:
            self.poster.setText("Poster unavailable · press Play")

    def update_poster(self) -> None:
        if self.poster_pixmap.isNull():
            return
        self.poster.setPixmap(self.poster_pixmap.scaled(
            self.poster.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def resizeEvent(self, event) -> None:
        self.update_poster()
        super().resizeEvent(event)

    def shutdown(self) -> None:
        self.cancel_seek_bootstrap()
        self.player.stop()
        if self.poster_process.state() != QProcess.ProcessState.NotRunning:
            self.poster_process.kill()
            self.poster_process.waitForFinished(500)
