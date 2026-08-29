from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys

from PySide6.QtCore import (
    QEvent, QObject, QPointF, QProcess, QProcessEnvironment, QRect, QRectF, Qt,
    QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QDragEnterEvent, QDropEvent, QMouseEvent, QPainter, QPen, QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from .processing import ImageJob, PreviewPlan, build_magick_args, preview_plan
from .worker import worker_args


class ComparisonCanvas(QWidget):
    files_dropped = Signal(list)
    zoom_changed = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("comparisonCanvas")
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMinimumSize(640, 330)
        self.before = QPixmap()
        self.after = QPixmap()
        self.mode = "wipe"
        self.zoom = 0.0
        self.pan = QPointF()
        self.divider = 0.5
        self._interaction = ""
        self._last_mouse = QPointF()
        self.hold_original = False
        self.summary_text = ""
        self.summary_tone = "muted"

    def set_summary(self, text: str, tone: str = "muted") -> None:
        self.summary_text = text
        self.summary_tone = tone
        self.update()

    def set_images(self, before: QPixmap | None = None, after: QPixmap | None = None) -> None:
        if before is not None:
            self.before = before
        if after is not None:
            self.after = after
        self.update()

    def clear(self) -> None:
        self.before = QPixmap()
        self.after = QPixmap()
        self.pan = QPointF()
        self.summary_text = ""
        self.update()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.pan = QPointF()
        self.update()

    def set_zoom(self, actual_pixels: bool) -> None:
        self.zoom = 1.0 if actual_pixels else 0.0
        self.pan = QPointF()
        self.update()
        self.zoom_changed.emit(self.zoom)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()

    def _target(self, pixmap: QPixmap, area: QRectF) -> QRectF:
        if pixmap.isNull():
            return QRectF()
        scale = self.zoom or min(area.width() / pixmap.width(), area.height() / pixmap.height())
        width, height = pixmap.width() * scale, pixmap.height() * scale
        center = area.center() + self.pan
        return QRectF(center.x() - width / 2, center.y() - height / 2, width, height)

    def divider_hit(self, position: QPointF, padding: float = 32) -> bool:
        if self.mode != "wipe":
            return False
        area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        divider_x = area.left() + area.width() * self.divider
        return abs(position.x() - divider_x) < padding

    def update_hover_cursor(self, position: QPointF) -> None:
        if not self._interaction:
            self.setCursor(Qt.CursorShape.SplitHCursor if self.divider_hit(position) else Qt.CursorShape.ArrowCursor)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.HoverMove:
            self.update_hover_cursor(event.position())
        return super().event(event)

    def enterEvent(self, event) -> None:
        self.update_hover_cursor(event.position())
        super().enterEvent(event)

    def _draw_image(self, painter: QPainter, pixmap: QPixmap, area: QRectF, clip: QRectF | None = None) -> None:
        if pixmap.isNull():
            return
        painter.save()
        if clip is not None:
            painter.setClipRect(clip)
        painter.drawPixmap(self._target(pixmap, area), pixmap, QRectF(pixmap.rect()))
        painter.restore()

    def _draw_checkerboard(self, painter: QPainter, area: QRectF) -> None:
        painter.save()
        painter.setClipRect(area)
        tile = 14
        light, dark = QColor("#252c35"), QColor("#1b222b")
        left, top = int(area.left()), int(area.top())
        for y in range(top, int(area.bottom()) + tile, tile):
            for x in range(left, int(area.right()) + tile, tile):
                alternate = ((x - left) // tile + (y - top) // tile) % 2 == 0
                painter.fillRect(QRect(x, y, tile, tile), light if alternate else dark)
        painter.restore()

    def _draw_badge(self, painter: QPainter, text: str, top_left: QPointF) -> None:
        rect = QRectF(top_left.x(), top_left.y(), 62, 25)
        painter.setPen(QPen(QColor("#526275"), 1))
        painter.setBrush(QColor("#10161ed9"))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(QColor("#edf3fa"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_summary(self, painter: QPainter, area: QRectF) -> None:
        if not self.summary_text:
            return
        metrics = painter.fontMetrics()
        width = min(area.width() - 24, metrics.horizontalAdvance(self.summary_text) + 28)
        rect = QRectF(area.right() - width - 12, area.bottom() - 43, width, 31)
        colors = {
            "good": (QColor("#42d392"), QColor("#0d201acc")),
            "warning": (QColor("#f0b35b"), QColor("#251b0ecc")),
            "muted": (QColor("#b8c3d1"), QColor("#10161ed9")),
        }
        foreground, background = colors.get(self.summary_tone, colors["muted"])
        painter.setBrush(background)
        painter.setPen(QPen(foreground, 1))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(foreground)
        painter.drawText(
            rect.adjusted(12, 0, -12, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            self.summary_text,
        )

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#0c1117"))
        area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        if self.before.isNull():
            painter.setPen(QColor("#aab6c6"))
            painter.drawText(
                area, Qt.AlignmentFlag.AlignCenter,
                "Drop images anywhere\nPreview, convert, resize, and optimize locally",
            )
            return
        self._draw_checkerboard(painter, area)
        if self.hold_original:
            self._draw_image(painter, self.before, area, area)
            self._draw_badge(painter, "Original", area.topLeft() + QPointF(10, 10))
            self._draw_summary(painter, area)
            return
        if self.mode == "side":
            gap = 6
            left = QRectF(area.left(), area.top(), (area.width() - gap) / 2, area.height())
            right = QRectF(left.right() + gap, area.top(), left.width(), area.height())
            self._draw_image(painter, self.before, left, left)
            self._draw_image(painter, self.after, right, right)
            self._draw_badge(painter, "Before", left.topLeft() + QPointF(10, 10))
            self._draw_badge(painter, "After", right.topLeft() + QPointF(10, 10))
            self._draw_summary(painter, area)
            return
        self._draw_image(painter, self.before, area)
        divider_x = area.left() + area.width() * self.divider
        right_clip = QRectF(divider_x, area.top(), area.right() - divider_x, area.height())
        self._draw_image(painter, self.after, area, right_clip)
        painter.setPen(QPen(QColor("#09101a"), 5))
        painter.drawLine(int(divider_x), int(area.top()), int(divider_x), int(area.bottom()))
        painter.setPen(QPen(QColor("#4d8dff"), 2))
        painter.drawLine(int(divider_x), int(area.top()), int(divider_x), int(area.bottom()))
        pill = QRectF(divider_x - 23, area.center().y() - 14, 46, 28)
        painter.setBrush(QColor("#172235"))
        painter.setPen(QPen(QColor("#4d8dff"), 2))
        painter.drawRoundedRect(pill, 10, 10)
        painter.setPen(QColor("#f4f7fb"))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, "‹  ›")
        self._draw_badge(painter, "Before", area.topLeft() + QPointF(10, 10))
        self._draw_badge(painter, "After", QPointF(area.right() - 72, area.top() + 10))
        self._draw_summary(painter, area)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        if self.divider_hit(event.position()):
            self._interaction = "divider"
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif self.zoom > 0:
            self._interaction = "pan"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.LeftButton:
            self.hold_original = True
            self._interaction = "compare"
            self.update()
        self._last_mouse = event.position()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._interaction == "divider":
            area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
            self.divider = max(0.02, min(0.98, (event.position().x() - area.left()) / max(1, area.width())))
            self.update()
        elif self._interaction == "pan":
            self.pan += event.position() - self._last_mouse
            self._last_mouse = event.position()
            self.update()
        elif not self._interaction:
            self.update_hover_cursor(event.position())

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self.hold_original = False
        self._interaction = ""
        self.update_hover_cursor(event.position())
        self.update()

    def leaveEvent(self, event) -> None:
        if not self._interaction:
            self.unsetCursor()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.mode == "wipe":
            area = QRectF(self.rect()).adjusted(10, 10, -10, -10)
            divider_x = area.left() + area.width() * self.divider
            if abs(event.position().x() - divider_x) < 30:
                self.divider = 0.5
                self.update()

    def keyPressEvent(self, event) -> None:
        if self.mode == "wipe" and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            delta = -0.01 if event.key() == Qt.Key.Key_Left else 0.01
            self.divider = max(0.02, min(0.98, self.divider + delta))
            self.update()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.hold_original = True
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.hold_original = False
            self.update()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            base = self.zoom or 1.0
            direction = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.zoom = max(0.25, min(4.0, base * direction))
            self.update()
            self.zoom_changed.emit(self.zoom)
            event.accept()
        else:
            super().wheelEvent(event)


class PreviewRunner(QObject):
    """Own asynchronous current-image previews and whole-batch size estimates."""

    preview_started = Signal(object)
    preview_ready = Signal(object, object, object)
    preview_failed = Signal(object, str, int)
    backend_failed = Signal(str)
    aggregate_started = Signal(int)
    aggregate_ready = Signal(int, int, int)
    aggregate_failed = Signal()

    def __init__(
        self,
        magick: str | None,
        process_environment: QProcessEnvironment,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.magick = magick
        self.preview_process = QProcess(self)
        self.preview_process.setProcessEnvironment(process_environment)
        self.preview_process.finished.connect(self._preview_finished)
        self.preview_process.errorOccurred.connect(self._preview_error)
        self.aggregate_process = QProcess(self)
        self.aggregate_process.setProcessEnvironment(process_environment)
        self.aggregate_process.finished.connect(self._aggregate_finished)
        self.aggregate_process.errorOccurred.connect(self._aggregate_error)
        self.aggregate_process.readyReadStandardOutput.connect(self._consume_aggregate_output)

        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(300)
        self.preview_timer.timeout.connect(self._start_preview)
        self.aggregate_timer = QTimer(self)
        self.aggregate_timer.setSingleShot(True)
        self.aggregate_timer.setInterval(750)
        self.aggregate_timer.timeout.connect(self._start_aggregate)

        self.preview_generation = 0
        self.active_preview_generation = 0
        self.requested_job: ImageJob | None = None
        self.active_preview_job: ImageJob | None = None
        self.active_preview_plan: PreviewPlan | None = None
        self.aggregate_signature: tuple[ImageJob, ...] | None = None
        self.aggregate_generation = 0
        self.aggregate_active_generation = 0
        self.aggregate_jobs: list[ImageJob] = []
        self.aggregate_position = 0
        self.aggregate_source_bytes = 0
        self.aggregate_output_bytes = 0
        self.aggregate_current_bytes = 0

    def request(self, job: ImageJob | None, aggregate_jobs: tuple[ImageJob, ...]) -> None:
        if not job or not self.magick:
            return
        self.requested_job = job
        self.preview_generation += 1
        self.preview_timer.start()
        if aggregate_jobs != self.aggregate_signature:
            self.aggregate_signature = aggregate_jobs
            self.aggregate_generation += 1
            self.aggregate_started.emit(len(aggregate_jobs))
            self.aggregate_timer.start()

    def pause(self) -> None:
        self.preview_timer.stop()

    def reset(self) -> None:
        self.preview_timer.stop()
        self.aggregate_timer.stop()
        self.preview_generation += 1
        self.aggregate_generation += 1
        self.requested_job = None
        self.aggregate_signature = None
        if self.preview_process.state() != QProcess.ProcessState.NotRunning:
            self.preview_process.terminate()
        if self.aggregate_process.state() != QProcess.ProcessState.NotRunning:
            self.aggregate_process.terminate()

    def shutdown(self) -> None:
        self.preview_timer.stop()
        self.aggregate_timer.stop()
        for process in (self.preview_process, self.aggregate_process):
            if process.state() != QProcess.ProcessState.NotRunning:
                process.terminate()
                if not process.waitForFinished(1200):
                    process.kill()
                    process.waitForFinished(300)

    def _start_preview(self) -> None:
        if self.preview_process.state() != QProcess.ProcessState.NotRunning:
            expected_id = self.preview_process.processId()
            self.preview_process.terminate()
            QTimer.singleShot(1500, lambda: self._force_kill_preview(expected_id))
            return
        job = self.requested_job
        if not job:
            return
        self.active_preview_generation = self.preview_generation
        self.active_preview_job = job
        self.active_preview_plan = preview_plan(job)
        self.preview_started.emit(job)
        if job.png_lossy:
            proxy = replace(
                job,
                destination="-",
                resize=True,
                width=self.active_preview_plan.width,
                height=self.active_preview_plan.height,
            )
            self.preview_process.start(sys.executable, worker_args(proxy, "-"))
        else:
            self.preview_process.start(self.magick, self.active_preview_plan.args)

    def _preview_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        if self.active_preview_generation != self.preview_generation:
            QTimer.singleShot(0, self._start_preview)
            return
        job, plan = self.active_preview_job, self.active_preview_plan
        if not job or not plan:
            return
        if exit_code != 0:
            error = bytes(self.preview_process.readAllStandardError()).decode(errors="replace")
            self.preview_failed.emit(job, error.strip(), exit_code)
            return
        self.preview_ready.emit(job, plan, bytes(self.preview_process.readAllStandardOutput()))

    def _preview_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.backend_failed.emit(self.preview_process.errorString())

    def _force_kill_preview(self, expected_process_id: int) -> None:
        if (
            self.preview_process.state() != QProcess.ProcessState.NotRunning
            and self.preview_process.processId() == expected_process_id
        ):
            self.preview_process.kill()

    def _start_aggregate(self) -> None:
        if self.aggregate_process.state() != QProcess.ProcessState.NotRunning:
            self.aggregate_process.terminate()
            return
        if not self.aggregate_signature:
            return
        self.aggregate_active_generation = self.aggregate_generation
        self.aggregate_jobs = list(self.aggregate_signature)
        self.aggregate_position = 0
        self.aggregate_source_bytes = sum(job.source.stat().st_size for job in self.aggregate_jobs)
        self.aggregate_output_bytes = 0
        self._start_next_aggregate()

    def _start_next_aggregate(self) -> None:
        if self.aggregate_active_generation != self.aggregate_generation:
            if not self.aggregate_timer.isActive():
                QTimer.singleShot(0, self._start_aggregate)
            return
        if self.aggregate_position >= len(self.aggregate_jobs):
            self.aggregate_ready.emit(
                len(self.aggregate_jobs), self.aggregate_source_bytes, self.aggregate_output_bytes,
            )
            return
        job = self.aggregate_jobs[self.aggregate_position]
        self.aggregate_current_bytes = 0
        if job.png_lossy:
            self.aggregate_process.start(sys.executable, worker_args(job, "-"))
        else:
            self.aggregate_process.start(self.magick, build_magick_args(job))

    def _consume_aggregate_output(self) -> None:
        self.aggregate_current_bytes += len(bytes(self.aggregate_process.readAllStandardOutput()))

    def _aggregate_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._consume_aggregate_output()
        if self.aggregate_active_generation != self.aggregate_generation:
            if not self.aggregate_timer.isActive():
                QTimer.singleShot(0, self._start_aggregate)
            return
        if exit_code != 0 or self.aggregate_current_bytes <= 0:
            self.aggregate_failed.emit()
            return
        self.aggregate_output_bytes += self.aggregate_current_bytes
        self.aggregate_position += 1
        QTimer.singleShot(0, self._start_next_aggregate)

    def _aggregate_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.aggregate_failed.emit()
