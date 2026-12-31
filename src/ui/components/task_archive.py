"""Searchable stopped and completed tasks, sharing the board's filters."""

from datetime import date, timedelta
from html import escape

from PyQt6.QtCore import QElapsedTimer, QEvent, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication, QStyle, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMenu,
    QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from src.data.repositories.task_repository import TRASH
from src.ui.components.task_drag import drag_task
from src.models import TaskStatus
from src.ui.styles import DARK_THEME, LIGHT_THEME


ARCHIVE_MIME = "application/x-stellar-archive-task"


class TrashButton(QPushButton):
    dropped = pyqtSignal(int)

    def __init__(self, label):
        super().__init__(label)
        self.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
        self.setAcceptDrops(True)
        self.setToolTip("拖入已停止或已完成的任务，点击查看或还原")

    def dragEnterEvent(self, event):
        if event.source() is self.window() and event.mimeData().hasFormat(ARCHIVE_MIME):
            self.setDown(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.setDown(False)
        event.accept()

    def dropEvent(self, event):
        self.setDown(False)
        if event.source() is self.window() and event.mimeData().hasFormat(ARCHIVE_MIME):
            key = int(bytes(event.mimeData().data(ARCHIVE_MIME)))
            event.acceptProposedAction()
            self.dropped.emit(key)


class RowTrashButton(QPushButton):
    """A theme-colored outline stays legible on both light and dark rows."""

    def __init__(self):
        super().__init__()
        self.setObjectName("trash")
        self.setFixedSize(36, 28)
        self.setAccessibleName("移入回收站")
        self.setToolTip("移入回收站，可撤销")
        size = self.sizePolicy()
        size.setRetainSizeWhenHidden(True)
        self.setSizePolicy(size)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        color = QColor("#f44336") if self.underMouse() else self.palette().buttonText().color()
        painter.setPen(QPen(color, 1.6,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(-7, -5, 7, -5)
        painter.drawLine(-2, -7, 2, -7)
        painter.drawRoundedRect(-5, -5, 10, 12, 2, 2)
        for x in (-2, 2):
            painter.drawLine(x, -1, x, 4)


class ArchiveRow(QFrame):
    def __init__(self, task):
        super().__init__()
        self.task = task
        self.trash = RowTrashButton()
        self.origin = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("拖到上方回收站，或点击行尾的回收站按钮")

    def enterEvent(self, event):
        super().enterEvent(event)
        self.trash.show()
        QApplication.instance().installEventFilter(self)

    def _hide_trash(self):
        QApplication.instance().removeEventFilter(self)
        self.trash.hide()

    def leaveEvent(self, event):
        self._hide_trash()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._hide_trash()
        super().hideEvent(event)

    def eventFilter(self, obj, event):
        # A row rebuilt under a stationary pointer may never receive Leave.
        if (event.type() == QEvent.Type.Enter and isinstance(obj, QWidget)
                and obj is not self and not self.isAncestorOf(obj)):
            self._hide_trash()
        return False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self.origin is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.pos() - self.origin).manhattanLength() >= QApplication.startDragDistance()):
            self.origin = None
            drag_task(self, self.task, ARCHIVE_MIME)

    def mouseReleaseEvent(self, event):
        self.origin = None
        super().mouseReleaseEvent(event)


def ended_label(task):
    stamp = task.completed_at or task.started_at or task.created_at
    today = date.today()
    day = {today: "今天", today - timedelta(days=1): "昨天"}.get(
        stamp.date(), stamp.strftime("%Y-%m-%d"))
    return ("" if task.completed_at else "约 ") + day + stamp.strftime(" %H:%M")


def summary(task, categories):
    category = categories.get(task.category_id)
    name = f"{category.icon} {category.name}" if category else "未分类"
    parts = [name, f"已专注 {task.format_elapsed()}"]
    if not task.done:
        parts.append(f"剩余 {task.format_remaining()}")
    if task.subtasks:
        done, total, _ = task.counts()[task.id]
        parts.append(f"子任务 {done}/{total}")
    return "    ·    ".join(parts)


class TaskArchive(QWidget):
    action = pyqtSignal(str, int)
    PAGE = 20

    def __init__(self, repo):
        super().__init__()
        self.repo = repo
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(8)
        self.status = None
        self.last_removal = QElapsedTimer()
        self.last_target = QRect()
        self.hide()

    def set_theme(self, dark):
        theme = DARK_THEME if dark else LIGHT_THEME
        self.setStyleSheet(f"""
            QFrame#archiveRow {{
                background:{theme.surface}; border:1px solid {theme.border}; border-radius:10px;
            }}
            QLabel {{ background:transparent; color:{theme.text_primary}; font-size:14px; font-weight:600; }}
            QLabel#meta {{ color:{theme.text_secondary}; font-size:12px; font-weight:400; }}
            QPushButton {{ padding:5px 12px; font-size:13px; border-radius:6px; }}
            QPushButton#trash {{ color:{theme.text_secondary}; padding:0; }}
            QPushButton#trash:hover {{ background:rgba(255,60,50,32); }}
            QPushButton::menu-indicator {{ image:none; width:0; }}
            QPushButton[flat="true"] {{ background:transparent; color:{theme.primary}; }}
            QPushButton[flat="true"]:hover {{ background:{theme.border}; }}
        """)

    def refresh(self, status, categories, category, keywords, reload=False, keep_page=False):
        limit = self.offset if keep_page and status == self.status and status else self.PAGE
        if status != self.status or reload:
            self.tasks = self.repo.archived(status) if status else []
            self.status = status
        # Hiding the focused button would move focus down every remaining row
        # and make QScrollArea follow it to the bottom during the rebuild.
        focused = QApplication.focusWidget()
        if focused is not None and self.isAncestorOf(focused):
            focused.clearFocus()
        self.setVisible(bool(status))
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        if not status:
            return 0
        self.categories = categories
        self.matches = []
        for task in self.tasks:
            if category is not None and not any(
                    n.category_id == category and not n.checklist_only for n in task.walk()):
                continue
            if keywords:
                text = " ".join(n.name.lower() for n in task.walk())
                if not all(k in text for k in keywords):
                    continue
            self.matches.append(task)
        if not self.matches:
            label = QLabel("没有匹配的任务" if keywords or category is not None else
                           "回收站为空" if status == TRASH else
                           "暂无已停止的任务" if status == TaskStatus.CANCELLED else "暂无已完成的任务")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMinimumHeight(96)
            self.rows.addWidget(label)
        self.more = QPushButton()
        self.more.clicked.connect(lambda: self.load_more())
        self.offset = 0
        self.load_more(limit)
        return len(self.matches)

    def load_more(self, count=PAGE):
        self.rows.removeWidget(self.more)
        for task in self.matches[self.offset:self.offset + max(self.PAGE, count)]:
            self.rows.addWidget(self.row(task))
            self.offset += 1
        self.rows.addWidget(self.more)
        self.more.setText(f"显示更多（还有 {len(self.matches)-self.offset} 条）")
        self.more.setVisible(self.offset < len(self.matches))

    def _trash_clicked(self, row):
        # A refreshed list can place a different task under the second click.
        button = row.trash
        center = button.mapToGlobal(button.rect().center())
        if (self.last_removal.isValid()
                and self.last_removal.elapsed() < QApplication.doubleClickInterval()
                and self.last_target.contains(center)):
            return
        self.last_target = QRect(button.mapToGlobal(button.rect().topLeft()), button.size())
        self.last_removal.start()
        self.action.emit("trash", row.task.id)

    def row(self, task):
        trashed = self.status == TRASH
        frame = QFrame() if trashed else ArchiveRow(task)
        frame.setObjectName("archiveRow")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(16, 9, 12, 9)
        text = QVBoxLayout()
        text.setSpacing(4)
        title = QLabel(task.name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setToolTip(escape(task.name))
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text.addWidget(title)
        meta = QLabel(summary(task, self.categories))
        meta.setTextFormat(Qt.TextFormat.PlainText)
        meta.setObjectName("meta")
        meta.setWordWrap(True)
        text.addWidget(meta)
        layout.addLayout(text, 1)
        prefix = ("已完成  " if task.done else "已停止  ") if trashed else ""
        when = QLabel(prefix + ended_label(task))
        when.setObjectName("meta")
        layout.addWidget(when)
        details = QPushButton("详情")
        details.setFlat(True)
        details.clicked.connect(lambda: self.details(task))
        layout.addWidget(details)
        if trashed:
            primary = QPushButton("还原")
            primary.setToolTip("还原到已完成" if task.done else "还原到已停止")
            primary.clicked.connect(lambda: self.action.emit("untrash", task.id))
        else:
            primary = QPushButton("重新开始" if task.done else "恢复")
            primary.setToolTip("按原时长开始新一轮，重置清单勾选" if task.done else "恢复到当前任务，保持暂停")
            primary.clicked.connect(lambda: self.action.emit("restart" if task.done else "restore", task.id))
        layout.addWidget(primary)
        if not trashed and not task.done:
            more = QPushButton("•••")
            more.setFlat(True)
            more.setAccessibleName("更多操作")
            menu = QMenu(more)
            menu.addAction("重新开始", lambda: self.action.emit("restart", task.id))
            menu.addAction("移入回收站", lambda: self.action.emit("trash", task.id))
            more.setMenu(menu)
            layout.addWidget(more)
        if trashed:
            remove = QPushButton("永久删除…")
            remove.clicked.connect(lambda: self.action.emit("delete", task.id))
        else:
            remove = frame.trash
            remove.clicked.connect(lambda: self._trash_clicked(frame))
        remove.setFlat(True)
        layout.addWidget(remove)
        if not trashed:
            remove.hide()
        for button in frame.findChildren(QPushButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        return frame

    def details(self, task):
        dialog = QDialog(self)
        dialog.setWindowTitle("任务详情")
        dialog.resize(490, 380)
        layout = QVBoxLayout(dialog)
        lines = [task.name, summary(task, self.categories),
                 f"计划时长 {task.format_duration()}",
                 "创建于 " + task.created_at.strftime("%Y-%m-%d %H:%M"),
                 ("已完成  " if task.done else "已停止  ") + ended_label(task)]
        if task.notes:
            lines.extend(["", task.notes])
        if task.subtasks:
            lines.extend(["", "子任务"])
            depths = {task.id: -1}
            for node in task.walk():
                if node is task:
                    continue
                depth = depths[node.id] = depths.get(node.parent_id, -1) + 1
                mark = "☑" if node.done else "☐"
                link = "（独立计时，恢复时归回）" if node.parent_id is None else ""
                lines.append("    " * depth + f"{mark} {node.name}{link}")
        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText("\n".join(lines))
        layout.addWidget(body)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()
