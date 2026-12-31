"""Timer card widget for displaying individual task timers."""

from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QMenu,
    QDialog, QLineEdit, QSpinBox, QComboBox, QDialogButtonBox, QApplication
)
from PyQt6.QtCore import Qt, pyqtSignal, QPointF
from PyQt6.QtGui import QFont, QPainter, QColor
from typing import List

from .task_drag import drag_task
from src.models import Task, TaskStatus, Category
from src.ui.components.subtask_list import SubtaskList
from src.ui.components.circular_progress import CircularProgress


class _ElidedLabel(QLabel):
    """Center-aligned label that wraps text across at most two lines and appends
    a single ellipsis to the last line when the full text doesn't fit.

    Wrapping is computed from the widget's *real* width during painting, so the
    front of the name stays continuous and text is never clipped mid-character
    (the failure mode of guessing the available width up front)."""

    def __init__(self, parent=None, max_lines=2, align_left=False):
        super().__init__(parent)
        self._full_text = ""
        self._text_color = QColor("#1d1d1f")
        self._max_lines = max_lines
        self._align_left = align_left

    def setFullText(self, text: str):
        self._full_text = text or ""
        self.setToolTip(self._full_text)
        self.update()

    def fullText(self) -> str:
        return self._full_text

    def setTextColor(self, color):
        self._text_color = QColor(color)
        self.update()

    def _wrap_lines(self, width: int) -> List[str]:
        """Greedily pack the text into up to ``_max_lines`` lines that each fit
        ``width``; the last line is elided with '…' if text remains."""
        fm = self.fontMetrics()
        lines: List[str] = []
        remaining = self._full_text
        for idx in range(self._max_lines):
            if not remaining:
                break
            is_last = idx == self._max_lines - 1
            # Largest prefix of ``remaining`` that fits the line width.
            fit = 1
            for j in range(1, len(remaining) + 1):
                if fm.horizontalAdvance(remaining[:j]) <= width:
                    fit = j
                else:
                    break
            if fit >= len(remaining):
                lines.append(remaining)
                remaining = ""
            elif is_last:
                lines.append(fm.elidedText(remaining, Qt.TextElideMode.ElideRight, width))
                remaining = ""
            else:
                lines.append(remaining[:fit])
                remaining = remaining[fit:]
        return lines

    def paintEvent(self, event):
        if not self._full_text:
            return
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self._text_color)
        fm = self.fontMetrics()
        width = self.width()
        lines = self._wrap_lines(width)

        line_height = fm.lineSpacing()
        total_h = len(lines) * line_height
        y = (self.height() - total_h) / 2 + fm.ascent()
        for line in lines:
            x = 0 if self._align_left else (width - fm.horizontalAdvance(line)) / 2
            painter.drawText(QPointF(x, y), line)
            y += line_height


class TimerCard(QFrame):
    """A card widget displaying a single task timer."""

    # Signals
    toggle_clicked = pyqtSignal(int)  # task_id
    stop_clicked = pyqtSignal(int)  # task_id
    delete_clicked = pyqtSignal(int)  # task_id
    edit_requested = pyqtSignal(int)  # task_id
    notebook_requested = pyqtSignal(str)  # task_name
    name_edited = pyqtSignal(int, str)  # task_id, new_name

    def __init__(self, task: Task, category: Category = None, parent=None,
                 view_mode: str = "card"):
        super().__init__(parent)

        self.task = task
        self.category = category
        self._dark_mode = False
        self.view_mode = view_mode
        # List-mode-only widgets (stay None in card mode)
        self.time_label = None
        self.status_label = None

        self.checklist = SubtaskList(task, view_mode == "list")
        self._setup_ui()
        self.progress.drag_requested.connect(lambda: drag_task(self, self.task))
        self.layout().addWidget(self.checklist)
        self._update_display()

        # Enable right-click context menu
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

    def _setup_ui(self):
        """Set up the UI in the current view mode."""
        self.setFrameStyle(QFrame.Shape.StyledPanel)
        self.setObjectName("timerCard")
        self._apply_frame_style()

        if self.view_mode == "list":
            self._setup_list_ui()
        else:
            self._setup_card_ui()

    def _apply_frame_style(self):
        """Apply the outer frame style for the current theme and view mode.

        Compact rows use layout margins, so the frame must not add QSS
        padding on top of the layout margins or the content gets squeezed.
        """
        if self._dark_mode:
            bg, border, hover = "#2c2c2e", "#48484a", "#636366"
        else:
            bg, border, hover = "#ffffff", "#e5e5ea", "#d2d2d7"
        padding = "0px" if self.view_mode == "list" else "16px"
        self.setStyleSheet(f"""
            QFrame#timerCard {{
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 12px;
                padding: {padding};
            }}
            QFrame#timerCard:hover {{
                border-color: {hover};
            }}
        """)

    def _build_buttons(self):
        """Create the toggle/stop buttons shared by both view modes."""
        self.toggle_btn = QPushButton("开始")
        self.toggle_btn.clicked.connect(self._on_toggle)
        # Transparent border keeps the box model identical to the stop
        # button (which has a real 1px border), so both render the same size.
        self.toggle_btn.setStyleSheet("""
            QPushButton {
                background-color: #007AFF;
                color: white;
                border: 1px solid transparent;
                padding: 8px 16px;
                border-radius: 6px;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #0056b3;
            }
        """)

        self.stop_btn = QPushButton("停止")
        self.stop_btn.setToolTip("停止计时，稍后可从「已停止」恢复")
        self.stop_btn.clicked.connect(self._on_stop)
        self.stop_btn.setStyleSheet("""
            QPushButton {
                background-color: #f5f5f7;
                color: #1d1d1f;
                border: 1px solid #d2d2d7;
                padding: 8px 16px;
                border-radius: 6px;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #e5e5ea;
            }
        """)

    def _setup_list_ui(self):
        """Compact one-row layout for the list view."""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 8, 14, 8)
        outer.setSpacing(6)
        layout = QHBoxLayout()
        outer.addLayout(layout)
        layout.setSpacing(12)

        # Small progress ring (clickable, no inner text)
        self.progress = CircularProgress()
        self.progress.setCompact(True)
        self.progress.setFixedSize(40, 40)
        self.progress.clicked.connect(self._on_toggle)
        self.progress.setToolTip("点击暂停/继续")
        layout.addWidget(self.progress)

        # Name + category stacked, taking the remaining width
        text_col = QVBoxLayout()
        text_col.setSpacing(2)

        self.name_label = _ElidedLabel(max_lines=1, align_left=True)
        name_font = QFont()
        name_font.setPixelSize(14)
        name_font.setWeight(QFont.Weight.Medium)
        self.name_label.setFont(name_font)
        self.name_label.setFixedHeight(20)
        self.name_label.setStyleSheet("QLabel { background: transparent; }")
        text_col.addWidget(self.name_label)

        # Inline name editor (hidden until the name is double-clicked)
        self.name_edit = QLineEdit()
        self.name_edit.setFixedHeight(24)
        self.name_edit.hide()
        self.name_edit.returnPressed.connect(self._commit_name_edit)
        self.name_edit.editingFinished.connect(self._commit_name_edit)
        self.name_edit.installEventFilter(self)
        text_col.addWidget(self.name_edit)

        self.category_label = QLabel()
        self.category_label.setStyleSheet("""
            QLabel {
                font-size: 12px;
                color: #6e6e73;
                background: transparent;
            }
        """)
        meta = QHBoxLayout()
        meta.setSpacing(10)
        meta.addWidget(self.category_label)
        meta.addWidget(self.checklist.toggle)
        meta.addStretch()
        text_col.addLayout(meta)
        layout.addLayout(text_col, 1)

        # Remaining time + status
        self.time_label = QLabel("00:00")
        self.time_label.setMinimumWidth(64)
        self.time_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.time_label.setStyleSheet(
            "QLabel { font-size: 18px; font-weight: 500;"
            " color: #1d1d1f; background: transparent; }"
        )
        layout.addWidget(self.time_label)

        self.status_label = QLabel()
        self.status_label.setMinimumWidth(40)
        self.status_label.setStyleSheet(
            "QLabel { font-size: 11px; color: #6e6e73; background: transparent; }"
        )
        layout.addWidget(self.status_label)

        self._build_buttons()
        for btn in (self.toggle_btn, self.stop_btn):
            btn.setFixedSize(64, 30)
        layout.addWidget(self.toggle_btn)
        layout.addWidget(self.stop_btn)

        # Let the row grow when the checklist opens.
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _setup_card_ui(self):
        """Vertical card layout for the grid view."""
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        # Category indicator
        self.category_label = QLabel()
        self.category_label.setStyleSheet("""
            QLabel {
                font-size: 12px;
                color: #6e6e73;
                background: transparent;
            }
        """)
        layout.addWidget(self.category_label, alignment=Qt.AlignmentFlag.AlignCenter)

        # Circular progress - clickable to toggle timer
        self.progress = CircularProgress()
        self.progress.setMinimumSize(140, 140)
        self.progress.clicked.connect(self._on_toggle)
        self.progress.setToolTip("点击暂停/继续")
        layout.addWidget(self.progress, alignment=Qt.AlignmentFlag.AlignCenter)

        # Task name (custom label: wraps to two lines, ellipsis only at the end)
        self.name_label = _ElidedLabel()
        name_font = QFont()
        name_font.setPixelSize(15)
        name_font.setWeight(QFont.Weight.Medium)
        self.name_label.setFont(name_font)
        # Reserve room for two lines so cards with short and long names keep
        # their buttons aligned at the same height.
        self.name_label.setFixedHeight(44)
        self.name_label.setStyleSheet("QLabel { background: transparent; }")
        layout.addWidget(self.name_label)

        # Inline name editor (hidden until the name is double-clicked)
        self.name_edit = QLineEdit()
        self.name_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_edit.setFixedHeight(44)
        self.name_edit.hide()
        self.name_edit.returnPressed.connect(self._commit_name_edit)
        self.name_edit.editingFinished.connect(self._commit_name_edit)
        self.name_edit.installEventFilter(self)
        layout.addWidget(self.name_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)

        self._build_buttons()
        for btn in (self.toggle_btn, self.stop_btn):
            btn.setMinimumWidth(70)
            btn.setFixedHeight(34)

        # Equal stretch makes the layout give both buttons exactly the same
        # width, so they always render identical in size.
        btn_layout.addWidget(self.toggle_btn, 1)
        btn_layout.addWidget(self.stop_btn, 1)

        layout.addLayout(btn_layout)
        layout.addWidget(self.checklist.toggle)

        # Set size policy
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedWidth(200)
        self.checklist.width_changed.connect(self.setFixedWidth)
        self.checklist.toggle.toggled.connect(
            lambda opened: self.setFixedWidth(self.checklist.expanded_width if opened else 200))

    def _update_display(self):
        """Update the display based on current task state."""
        # Update name (the label clamps it to two lines with a trailing
        # ellipsis; the full name is shown as a tooltip).
        self.name_label.setFullText(self.task.name)

        # Update category
        if self.category:
            self.category_label.setText(f"{self.category.icon} {self.category.name}")
            self.progress.setProgressColor(self.category.color)
        else:
            self.category_label.setText("")

        # Update progress
        self.progress.setProgress(self.task.progress)
        self.progress.setTimeText(self.task.format_remaining())

        # Update status and button
        if self.task.status == TaskStatus.RUNNING:
            self.toggle_btn.setText("暂停")
            status = "计时中"
            self.stop_btn.setEnabled(True)
        elif self.task.status == TaskStatus.PAUSED:
            self.toggle_btn.setText("继续")
            status = "已暂停"
            self.stop_btn.setEnabled(True)
        elif self.task.status == TaskStatus.COMPLETED:
            self.toggle_btn.setText("完成")
            self.toggle_btn.setEnabled(False)
            status = "已完成"
            self.stop_btn.setText("收起")
            self.stop_btn.setToolTip("移至「已完成」")
            self.stop_btn.setEnabled(True)

        else:
            self.toggle_btn.setText("开始")
            status = ""
            self.stop_btn.setEnabled(False)
        self.progress.setStatusText(status)

        # List mode shows time/status next to the ring instead of inside it
        if self.time_label is not None:
            self.time_label.setText(self.task.format_remaining())
            self.status_label.setText(status)

    def update_task(self, task: Task):
        """Update the task and refresh display."""
        self.task = task
        self._update_display()

    def set_category(self, category: Category):
        """Set the category and update display."""
        self.category = category
        self._update_display()

    def _on_toggle(self):
        """Handle toggle button click."""
        self.toggle_clicked.emit(self.task.id)

    def _on_stop(self):
        """Handle stop button click."""
        self.stop_clicked.emit(self.task.id)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.checklist.set_card_hovered(not self.task.done)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.checklist.set_card_hovered(False)

    def mousePressEvent(self, event):
        """Save drag start position on left click."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """Start drag if mouse moved far enough from press point."""
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if not hasattr(self, '_drag_start_pos') or self._drag_start_pos is None:
            return
        if (event.pos() - self._drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            return

        self._drag_start_pos = None
        drag_task(self, self.task)

    def mouseReleaseEvent(self, event):
        """Reset drag start position."""
        self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Double-click the name to rename inline; elsewhere opens the notebook."""
        child = self.childAt(event.pos())
        # Double-clicking the name (label or its reserved area) edits it inline.
        if child is self.name_label or self._is_in_name_area(event.pos()):
            self._start_name_edit()
            return
        if child in (self.toggle_btn, self.stop_btn, self.progress, self.checklist.toggle) or (
                child and self.checklist.isAncestorOf(child)):
            super().mouseDoubleClickEvent(event)
            return
        self.notebook_requested.emit(self.task.name)

    def _is_in_name_area(self, pos):
        """Whether a point falls within the name label's area."""
        geo = self.name_label.geometry()
        if self.view_mode == "list":
            # The row also holds time/buttons at the same height, so only
            # the label's own rectangle counts.
            return geo.contains(pos)
        return geo.top() <= pos.y() <= geo.bottom()

    def _start_name_edit(self):
        """Switch the name label to an editable line edit."""
        self.name_edit.setText(self.task.name)
        self._apply_name_edit_style()
        self.name_label.hide()
        self.name_edit.show()
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _commit_name_edit(self):
        """Persist the inline-edited name and restore the label."""
        if not self.name_edit.isVisible():
            return
        # Block re-entrancy: editingFinished fires again when we hide the editor.
        self.name_edit.blockSignals(True)
        new_name = self.name_edit.text().strip()
        self.name_edit.hide()
        self.name_label.show()
        self.name_edit.blockSignals(False)

        if new_name and new_name != self.task.name:
            self.task.name = new_name
            self.name_label.setFullText(new_name)
            self.name_edited.emit(self.task.id, new_name)

    def eventFilter(self, obj, event):
        """Cancel an in-progress inline rename when Escape is pressed."""
        from PyQt6.QtCore import QEvent
        if obj is self.name_edit and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.name_edit.blockSignals(True)
                self.name_edit.hide()
                self.name_label.show()
                self.name_edit.blockSignals(False)
                return True
        return super().eventFilter(obj, event)

    def _show_context_menu(self, pos):
        """Show right-click context menu for the timer card."""
        menu = QMenu(self)
        add_action = menu.addAction("添加子任务")
        complete = menu.addAction("重新计时" if self.task.completed_at else
                                  "撤销完成" if self.task.done else "标记完成")
        delete = menu.addAction("删除任务")
        edit_action = menu.addAction("编辑此计时器")
        copy_name_action = menu.addAction("复制当前名称")
        menu.addSeparator()
        toggle_action = None
        if self.task.status == TaskStatus.RUNNING:
            toggle_action = menu.addAction("暂停")
        elif self.task.status == TaskStatus.PAUSED:
            toggle_action = menu.addAction("继续")
        stop_action = menu.addAction("收起" if self.task.done else "停止")

        action = menu.exec(self.mapToGlobal(pos))
        if action == add_action:
            self.checklist.start_adding()
        elif action == complete:
            self.checklist.board.complete(self.task, not self.task.done)
        elif action == delete:
            self.checklist.board.delete(self.task)
        elif action == edit_action:
            self.edit_requested.emit(self.task.id)
        elif action == copy_name_action:
            QApplication.clipboard().setText(self.task.name)
        elif action and action == toggle_action:
            self.toggle_clicked.emit(self.task.id)
        elif action == stop_action:
            self.stop_clicked.emit(self.task.id)

    def _apply_name_edit_style(self):
        """Style the inline name editor to match the current theme."""
        if self._dark_mode:
            text, bg, border = "#ffffff", "#3a3a3c", "#0a84ff"
        else:
            text, bg, border = "#1d1d1f", "#ffffff", "#007AFF"
        self.name_edit.setStyleSheet(f"""
            QLineEdit {{
                font-size: 15px;
                font-weight: 500;
                color: {text};
                background-color: {bg};
                border: 1px solid {border};
                border-radius: 6px;
                padding: 4px 8px;
            }}
        """)

    def set_dark_mode(self, enabled: bool):
        """Toggle dark mode styling."""
        self._dark_mode = enabled
        self.checklist.set_dark_mode(enabled)
        self._apply_frame_style()
        if enabled:
            self.name_label.setTextColor("#ffffff")
            self.category_label.setStyleSheet("""
                QLabel {
                    font-size: 12px;
                    color: #8e8e93;
                    background: transparent;
                }
            """)
            self.progress.setTrackColor("#48484a")
            self.progress.setTextColor("#ffffff")
            self.progress.setStatusColor("#8e8e93")
            if self.time_label is not None:
                self.time_label.setStyleSheet(
                    "QLabel { font-size: 18px; font-weight: 500;"
                    " color: #ffffff; background: transparent; }"
                )
                self.status_label.setStyleSheet(
                    "QLabel { font-size: 11px; color: #8e8e93; background: transparent; }"
                )
        else:
            self.name_label.setTextColor("#1d1d1f")
            self.category_label.setStyleSheet("""
                QLabel {
                    font-size: 12px;
                    color: #6e6e73;
                    background: transparent;
                }
            """)
            self.progress.setTrackColor("#e5e5ea")
            self.progress.setTextColor("#1d1d1f")
            self.progress.setStatusColor("#6e6e73")
            if self.time_label is not None:
                self.time_label.setStyleSheet(
                    "QLabel { font-size: 18px; font-weight: 500;"
                    " color: #1d1d1f; background: transparent; }"
                )
                self.status_label.setStyleSheet(
                    "QLabel { font-size: 11px; color: #6e6e73; background: transparent; }"
                )


class EditTimerDialog(QDialog):
    """Dialog for editing a running/paused timer."""

    def __init__(self, task: Task, categories: List[Category], parent=None, dark_mode: bool = False):
        super().__init__(parent)

        self.task = task
        self.categories = categories
        self.result_data = None

        self._setup_ui()
        # Reuse the shared theme-aware dialog styling so this matches the other
        # dialogs and stays readable in dark mode.
        from src.ui.components.preset_bar import _apply_dialog_theme
        _apply_dialog_theme(self, dark_mode)
        # Re-apply the secondary tint to the elapsed-time hint after theming.
        hint_color = "#98989d" if dark_mode else "#6e6e73"
        self.info_label.setStyleSheet(
            f"QLabel {{ font-size: 12px; color: {hint_color}; background: transparent; }}"
        )

    def _setup_ui(self):
        """Set up the dialog UI."""
        self.setWindowTitle("编辑计时器")
        self.setMinimumWidth(300)

        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)

        # Task name
        name_label = QLabel("任务名称")
        self.name_input = QLineEdit()
        self.name_input.setText(self.task.name)
        layout.addWidget(name_label)
        layout.addWidget(self.name_input)

        # Duration (show total duration in minutes)
        duration_label = QLabel("总时长（分钟）")
        self.duration_input = QSpinBox()
        self.duration_input.setRange(1, 480)
        self.duration_input.setValue(self.task.duration_seconds // 60)
        self.duration_input.setSuffix(" 分钟")
        layout.addWidget(duration_label)
        layout.addWidget(self.duration_input)

        # Info about elapsed time
        elapsed_mins = self.task.elapsed_seconds // 60
        elapsed_secs = self.task.elapsed_seconds % 60
        self.info_label = QLabel(f"已计时: {elapsed_mins}分{elapsed_secs}秒")
        self.info_label.setStyleSheet("QLabel { font-size: 12px; color: #6e6e73; }")
        layout.addWidget(self.info_label)

        # Category
        category_label = QLabel("分类")
        self.category_combo = QComboBox()
        current_index = 0
        for i, cat in enumerate(self.categories):
            self.category_combo.addItem(f"{cat.icon} {cat.name}", cat.id)
            if cat.id == self.task.category_id:
                current_index = i
        self.category_combo.setCurrentIndex(current_index)
        layout.addWidget(category_label)
        layout.addWidget(self.category_combo)

        # Buttons
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)

    def _on_accept(self):
        """Handle dialog acceptance."""
        name = self.name_input.text().strip()
        if not name:
            name = self.task.name

        self.result_data = {
            'name': name,
            'duration_seconds': self.duration_input.value() * 60,
            'category_id': self.category_combo.currentData(),
        }
        self.accept()

    def get_result(self):
        """Get the dialog result."""
        return self.result_data
