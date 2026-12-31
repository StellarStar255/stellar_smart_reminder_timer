"""Searchable stopped and completed tasks, sharing the board's filters."""

from datetime import date, timedelta
from html import escape

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMenu,
    QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from src.models import TaskStatus
from src.ui.styles import DARK_THEME, LIGHT_THEME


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
            QPushButton::menu-indicator {{ image:none; width:0; }}
            QPushButton[flat="true"] {{ background:transparent; color:{theme.primary}; }}
            QPushButton[flat="true"]:hover {{ background:{theme.border}; }}
        """)

    def refresh(self, status, categories, category, keywords, reload=False):
        if status != self.status or reload:
            self.tasks = self.repo.archived(status) if status else []
            self.status = status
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
                           "暂无已停止的任务" if status == TaskStatus.CANCELLED else "暂无已完成的任务")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMinimumHeight(96)
            self.rows.addWidget(label)
        self.more = QPushButton()
        self.more.clicked.connect(self.load_more)
        self.offset = 0
        self.load_more()
        return len(self.matches)

    def load_more(self):
        self.rows.removeWidget(self.more)
        for task in self.matches[self.offset:self.offset + self.PAGE]:
            self.rows.addWidget(self.row(task))
            self.offset += 1
        self.rows.addWidget(self.more)
        self.more.setText(f"显示更多（还有 {len(self.matches)-self.offset} 条）")
        self.more.setVisible(self.offset < len(self.matches))

    def row(self, task):
        frame = QFrame()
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
        when = QLabel(ended_label(task))
        when.setObjectName("meta")
        layout.addWidget(when)
        details = QPushButton("详情")
        details.setFlat(True)
        details.clicked.connect(lambda: self.details(task))
        layout.addWidget(details)
        stopped = not task.done
        primary = QPushButton("恢复" if stopped else "重新开始")
        primary.setToolTip("恢复到当前任务，保持暂停" if stopped else "按原时长开始新一轮，重置清单勾选")
        primary.clicked.connect(lambda: self.action.emit("restore" if stopped else "restart", task.id))
        layout.addWidget(primary)
        more = QPushButton("•••")
        more.setFlat(True)
        more.setAccessibleName("更多操作")
        menu = QMenu(more)
        if stopped:
            menu.addAction("重新开始", lambda: self.action.emit("restart", task.id))
        menu.addAction("删除任务…", lambda: self.action.emit("delete", task.id))
        more.setMenu(menu)
        layout.addWidget(more)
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
