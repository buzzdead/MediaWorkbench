from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImageReader, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QListWidget, QListWidgetItem, QSpinBox,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem,
)


class ScrubSpinBox(QSpinBox):
    """Spin box with design-tool-style horizontal scrubbing."""

    scrub_started = Signal()
    scrub_finished = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setKeyboardTracking(False)
        self._drag_origin: int | None = None
        self._drag_value = 0

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = event.globalPosition().toPoint().x()
            self._drag_value = self.value()
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            self.scrub_started.emit()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            distance = event.globalPosition().toPoint().x() - self._drag_origin
            multiplier = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.setValue(self._drag_value + distance * multiplier)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_origin = None
        self.unsetCursor()
        super().mouseReleaseEvent(event)
        self.scrub_finished.emit()

    def stepBy(self, steps: int) -> None:
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            steps *= 10
        super().stepBy(steps)


class FilmstripDelegate(QStyledItemDelegate):
    remove_requested = Signal(int)
    result_requested = Signal(int)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        painter.save()
        is_add = not bool(index.data(Qt.ItemDataRole.UserRole))
        if not is_add and option.state & QStyle.StateFlag.State_MouseOver:
            remove_rect = QRect(option.rect.right() - 19, option.rect.top() + 3, 16, 16)
            painter.setBrush(QColor("#d84b4b"))
            painter.setPen(QPen(QColor("#ff9b9b"), 1))
            painter.drawEllipse(remove_rect)
            painter.setPen(QPen(QColor("#ffffff"), 1.7))
            painter.drawText(remove_rect, Qt.AlignmentFlag.AlignCenter, "×")
        status = index.data(Qt.ItemDataRole.UserRole + 1)
        customized = bool(index.data(Qt.ItemDataRole.UserRole + 2))
        if status in {"success", "failure"}:
            color = QColor("#42d392" if status == "success" else "#ff6b6b")
            badge = QRect(option.rect.right() - 22, option.rect.bottom() - 22, 18, 18)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(badge)
            painter.setPen(QColor("#08110d"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "✓" if status == "success" else "×")
        if customized:
            painter.setBrush(QColor("#f0b35b"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRect(option.rect.left() + 5, option.rect.top() + 5, 8, 8))
        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and index.data(Qt.ItemDataRole.UserRole):
            remove_rect = QRect(option.rect.right() - 19, option.rect.top() + 3, 16, 16)
            if remove_rect.contains(event.position().toPoint()):
                self.remove_requested.emit(index.row())
                return True
            if index.data(Qt.ItemDataRole.UserRole + 1) in {"success", "failure"}:
                result_rect = QRect(option.rect.right() - 24, option.rect.bottom() - 24, 22, 22)
                if result_rect.contains(event.position().toPoint()):
                    self.result_requested.emit(index.row())
                    return True
        return super().editorEvent(event, model, option, index)


class FilmstripWidget(QListWidget):
    order_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("filmstrip")
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Snap)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setIconSize(QSize(88, 58))
        self.setGridSize(QSize(128, 92))
        self.setFixedHeight(106)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.model().rowsMoved.connect(lambda *_args: self.order_changed.emit())

    def add_path(
        self, path: Path, status: str = "", customized: bool = False,
        thumbnail: QPixmap | None = None,
    ) -> None:
        pixmap = thumbnail if thumbnail is not None else QPixmap()
        if pixmap.isNull():
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            reader.setScaledSize(QSize(88, 58))
            pixmap = QPixmap.fromImage(reader.read())
        icon = QIcon(pixmap) if not pixmap.isNull() else QIcon.fromTheme("video-x-generic")
        item = QListWidgetItem(icon, path.name)
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        item.setData(Qt.ItemDataRole.UserRole + 1, status)
        item.setData(Qt.ItemDataRole.UserRole + 2, customized)
        item.setToolTip(str(path))
        self.addItem(item)

    def update_thumbnail(self, path: Path, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        for row in range(self.count()):
            item = self.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == str(path):
                item.setIcon(QIcon(pixmap))
                self.viewport().update()
                return

    def add_plus_tile(self, media_label: str = "images") -> None:
        item = QListWidgetItem(f"＋\nAdd {media_label}")
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setData(Qt.ItemDataRole.UserRole, "")
        item.setToolTip(f"Add more {media_label} to this batch")
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"Add more {media_label}")
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDragEnabled)
        self.addItem(item)
