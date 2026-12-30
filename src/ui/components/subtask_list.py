"""One level of checklist items owned by a timer."""

from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget
)

from src.models.task import Task, TaskStatus
from .task_drag import TaskHandle


class SubtaskList(QWidget):
    toggle_timer = pyqtSignal(int)
    promote = pyqtSignal(int)
    changed = pyqtSignal(int)
    reveal_input = pyqtSignal(QWidget)

    def __init__(self, task: Task, compact: bool):
        super().__init__()
        self.task = task
        self.compact = compact
        self.handles = []
        self.controls = {}
        self.preview = False
        self.setObjectName("subtasks")
        self.toggle = QPushButton()
        self.toggle.setCheckable(True)
        self._hovered = False
        # Keep the timer and adjacent rows stationary on pointer transitions.
        policy = self.toggle.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.toggle.setSizePolicy(policy)
        self.toggle.setToolTip("展开或收起子任务，带时间的子任务独立计时")
        self.toggle.toggled.connect(self._expand)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(52 if compact else 0, 0, 0, 0)
        layout.setSpacing(4)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        layout.addLayout(self.rows)
        entry = QHBoxLayout()
        entry.setSpacing(4)
        self.input = QLineEdit()
        # Wait for both nested scroll areas to resize after inserting a row.
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._reveal_input)
        self.input.installEventFilter(self)
        self.input.setPlaceholderText("输入子任务")
        self.input.setToolTip("回车添加，空白回车或 Esc 收起清单")
        self.input.returnPressed.connect(self._submit)
        entry.addWidget(self.input, 1)
        add = QPushButton("＋")
        add.setFixedSize(24, 26)
        add.setToolTip("添加子任务")
        add.clicked.connect(self._add)
        entry.addWidget(add)
        self.collapse_btn = QPushButton("收起")
        self.collapse_btn.setToolTip("收起子任务清单（Esc），保留未提交的输入")
        self.collapse_btn.setFixedSize(36, 26)
        self.collapse_btn.clicked.connect(self._collapse)
        entry.addWidget(self.collapse_btn)
        layout.addLayout(entry)
        for item in task.subtasks:
            self._append_row(item)
        self.hide()
        self._summary()

    def set_dark_mode(self, dark: bool):
        accent = "#64b5ff" if dark else "#0062c8"
        muted = "#aaaab0" if dark else "#68686e"
        button = f"""
            QPushButton {{ color: {accent}; background: transparent;
                padding: 2px; font-size: 12px; border: none; }}
            QPushButton:hover {{ background: rgba(64, 145, 255, 0.14); }}
        """
        self.toggle.setStyleSheet(button)
        self.setStyleSheet(button + f"""
            QWidget#subtasks {{ background: transparent; }}
            QPushButton#check {{ padding: 0; border-radius: 4px;
                border: 1px solid {muted}; }}
            QPushButton#check:checked {{ color: white; background: #007aff; border-color: #007aff; }}
            QLineEdit {{ padding: 3px; min-height: 18px; font-size: 13px; }}
            QLineEdit[item="true"]:!focus {{
                background: transparent; border: 1px solid transparent;
            }}
            QLineEdit[item="true"]:hover {{ border: 1px solid {muted}; }}
            QLineEdit[done="true"]:!focus {{ color: {muted}; }}
            QPushButton#remove {{ color: {muted}; }}
            QPushButton#remove:hover {{ color: #ff453a; }}
        """)

    def set_card_hovered(self, hovered: bool):
        self._hovered = hovered
        for handle in self.handles:
            handle.setText("⠿" if hovered else "")
        self._sync_toggle_visibility()

    def _sync_toggle_visibility(self):
        self.toggle.setVisible(
            self._hovered or self.toggle.isChecked() or bool(self.task.subtasks)
        )

    def _summary(self):
        items = self.task.subtasks
        arrow = "▾" if self.toggle.isChecked() else "▸"
        if items:
            self.toggle.setText(f"{arrow} 子任务 {sum(i.done for i in items)}/{len(items)}")
        else:
            self.toggle.setText("▾ 子任务" if self.toggle.isChecked() else "＋ 子任务")

        running = sum(i.status == TaskStatus.RUNNING for i in items)
        if running:
            self.toggle.setText(self.toggle.text() + f" · ▶ {running}")
        elif items and all(i.done for i in items):
            self.toggle.setText(self.toggle.text() + " ✓")
        self._sync_toggle_visibility()

    def refresh_timer(self, item):
        button = self.controls[item.id]
        running = item.status == TaskStatus.RUNNING
        button.setText("✓ 已完成" if item.done else
                       ("Ⅱ " if running else "▶ ") + item.format_remaining())
        button.setEnabled(not item.done)
        button.setToolTip("已完成" if item.done else "暂停" if running else "继续")
        self._summary()

    def _collapse(self):
        self.toggle.setChecked(False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._collapse()
            event.accept()
            return
        super().keyPressEvent(event)

    def _expand(self, expanded):
        if not expanded:
            self._reveal_timer.stop()
        self.setVisible(expanded)
        self._summary()
        if expanded and not self.task.subtasks and not self.preview:
            self._focus_input()

    def eventFilter(self, obj, event):
        if obj is self.input and event.type() == QEvent.Type.Move and self.input.hasFocus():
            self._reveal_timer.start(0)
        return super().eventFilter(obj, event)

    def _reveal_input(self):
        self.reveal_input.emit(self.input)

    def _focus_input(self):
        self.input.setFocus()
        self._reveal_timer.start(15)

    def start_adding(self):
        self.toggle.setChecked(True)
        self._focus_input()

    def _save(self):
        self._summary()
        self.changed.emit(self.task.id)

    def _submit(self):
        if self.input.text():
            self._add()
        else:
            self._collapse()

    def _add(self):
        name = self.input.text().strip()
        if not name:
            self._focus_input()
            return
        item = self.task.new_item(name)
        self.task.subtasks.append(item)
        self._append_row(item)
        self.input.clear()
        self._save()
        self._focus_input()

    def _append_row(self, item):
        row = QHBoxLayout()
        check = QPushButton()
        check.setObjectName("check")
        check.setCheckable(True)
        check.setFixedSize(16, 16)
        check.setChecked(item.done)
        check.setToolTip("标记完成或撤销完成")
        handle = TaskHandle(item)
        self.handles.append(handle)
        handle.setText("⠿" if self._hovered else "")
        prefix = QHBoxLayout()
        prefix.setSpacing(2)
        prefix.addWidget(handle)
        prefix.addWidget(check)
        row.addLayout(prefix)
        row.setSpacing(3)
        edit = QLineEdit(item.name)
        edit.setMinimumWidth(30)
        edit.setProperty("item", True)
        edit.setToolTip(item.name)
        edit.setCursorPosition(0)
        row.addWidget(edit, 1)
        remove = QPushButton("×")
        remove.setObjectName("remove")
        remove.setFixedSize(24, 24)
        remove.setToolTip("删除子任务")
        row.addWidget(remove)
        self.rows.addLayout(row)
        if not item.checklist_only:
            check.hide()
            remove.setText("↗")
            remove.setToolTip("移为独立任务")
            remove.clicked.connect(lambda: self.promote.emit(item.id))
            button = QPushButton()
            button.setFixedHeight(22)
            button.clicked.connect(lambda: self.toggle_timer.emit(item.id))
            self.controls[item.id] = button
            if self.compact:
                row.insertWidget(row.count()-1, button)
            else:
                self.rows.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
            self.refresh_timer(item)

        def style_name():
            check.setText("✓" if item.done else "")
            check.setAccessibleName(item.name)
            font = edit.font()
            font.setStrikeOut(item.done)
            edit.setFont(font)
            edit.setProperty("done", item.done)
            edit.style().unpolish(edit)
            edit.style().polish(edit)

        def toggle(checked):
            item.status = TaskStatus.COMPLETED if checked else TaskStatus.PENDING
            style_name()
            self._save()

        def rename():
            name = edit.text().strip() or item.name
            edit.setText(name)
            edit.setCursorPosition(0)
            edit.setToolTip(name)
            if name != item.name:
                item.name = name
                check.setAccessibleName(name)
                self._save()

        def delete():
            if QMessageBox.question(self, "删除子任务", f"删除「{item.name}」？",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            # Identical names and completion states are allowed.
            index = self.handles.index(handle)
            self.handles.pop(index)
            self.task.subtasks.pop(index)
            self.rows.removeItem(row)
            for widget in (handle, check, edit, remove):
                widget.hide()
                widget.deleteLater()
            row.deleteLater()
            self._save()

        style_name()
        check.toggled.connect(toggle)
        edit.editingFinished.connect(rename)
        if item.checklist_only:
            remove.clicked.connect(delete)
