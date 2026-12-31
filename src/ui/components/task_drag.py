"""Shared drag source for main cards and checklist handles."""

import sys

from PyQt6.QtCore import QMimeData, QPoint, Qt
from PyQt6.QtGui import QDrag, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel

TASK_MIME = "application/x-stellar-board-task"


def drag_task(widget, task, mime_type=TASK_MIME):
    drag = QDrag(widget.window())
    mime = QMimeData()
    mime.setData(mime_type, str(task.id).encode())
    drag.setMimeData(mime)
    preview = QPixmap(180, 34)
    preview.fill(Qt.GlobalColor.transparent)
    painter = QPainter(preview)
    painter.setOpacity(.8)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.GlobalColor.darkBlue)
    painter.drawRoundedRect(preview.rect(), 8, 8)
    painter.setPen(Qt.GlobalColor.white)
    title = painter.fontMetrics().elidedText(task.name, Qt.TextElideMode.ElideRight, 156)
    painter.drawText(preview.rect(), Qt.AlignmentFlag.AlignCenter, title)
    painter.end()
    drag.setPixmap(preview)
    drag.setHotSpot(QPoint(6, -10))
    window = widget.window()
    try:
        if sys.platform == "darwin" and window.timer_engine.running_count:
            from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer
            with window.timer_engine.track_native_drag() as advance:
                clock = NSTimer.timerWithTimeInterval_repeats_block_(.1, True, lambda _: advance())
                NSRunLoop.currentRunLoop().addTimer_forMode_(clock, NSRunLoopCommonModes)
                try:
                    drag.exec(Qt.DropAction.MoveAction)
                finally:
                    clock.invalidate()
        else:
            drag.exec(Qt.DropAction.MoveAction)
    finally:
        window.board.reset()
        drag.deleteLater()


class TaskHandle(QLabel):
    def __init__(self, item):
        super().__init__()
        self.item = item
        self.origin = None
        self.setFixedSize(16, 24)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("拖到另一任务下，或拖到卡片之间成为独立任务")
        self.setStyleSheet("background: transparent; color: #858590; font-size: 16px")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.pos()
            self.setFocus()

    def mouseMoveEvent(self, event):
        if (self.origin is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.pos() - self.origin).manhattanLength() >= QApplication.startDragDistance()):
            self.origin = None
            drag_task(self, self.item)

    def mouseReleaseEvent(self, event):
        self.origin = None
