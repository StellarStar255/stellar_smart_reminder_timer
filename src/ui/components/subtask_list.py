"""A flat view of the visible branches of a task tree."""

from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget
)

from src.models.task import Task, TaskStatus
from .task_drag import TaskHandle


class SubtaskList(QWidget):
    width_changed = pyqtSignal(int)
    toggle_timer = pyqtSignal(int)
    promote = pyqtSignal(int)
    reveal_input = pyqtSignal(QWidget)

    def __init__(self, task: Task, compact: bool):
        super().__init__()
        self.task = task
        self.compact = compact
        self.board = None
        self.expanded = set()
        self.drafts = {}
        self.scope = self.entry_parent = task
        self.handles = []
        self.branches = {}
        self.counters = {}
        self.indent_step = 20 if compact else 16
        self.expanded_width = 300
        self.lines = []
        self.actions = []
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
        self.back = QPushButton()
        self.back.hide()
        self.back.clicked.connect(lambda: self.focus_branch(self.task))
        layout.addWidget(self.back)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        layout.addLayout(self.rows)
        self.destination = QPushButton()
        self.destination.hide()
        self.destination.clicked.connect(lambda: self.focus_branch(self.entry_parent))
        self.destination.setToolTip("聚焦正在添加子任务的分支")
        layout.addWidget(self.destination)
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
        self.input.textChanged.connect(self._draft)
        self.input.setAcceptDrops(False)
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
            QLabel#leafCount {{ color: {muted}; background: transparent; font-size: 12px; }}
            QPushButton#branch {{ padding: 0; font-size: 15px; }}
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
        self.update()
        for action in self.actions:
            action.setVisible(hovered)
        for handle in self.handles:
            handle.setText("⠿" if hovered else "")
        self._sync_toggle_visibility()

    def _sync_toggle_visibility(self):
        self.toggle.setVisible(
            self._hovered or self.toggle.isChecked() or bool(self.task.subtasks)
        )

    def bind(self, board):
        self.board = board
        self.expanded = board.expansion
        self.drafts = board.drafts
        self._entry(self.task)
        self.render()
        self.preview = True
        self.toggle.setChecked(self.task.id in self.expanded)
        self.preview = False

    def _draft(self, value):
        if value:
            self.drafts[self.entry_parent.id] = value
        else:
            self.drafts.pop(self.entry_parent.id, None)
        if self.board:
            self.board.save_later()

    def _entry(self, parent):
        self.entry_parent = parent
        self.destination.setText(f"添加到「{parent.name[:12]}」")
        self.destination.setVisible(parent is not self.scope)
        self.input.setText(self.drafts.get(parent.id, ""))
        self.input.setPlaceholderText("输入子任务" if parent is self.task else f"添加到「{parent.name}」")
        self.collapse_btn.setText("收起" if parent is self.scope else "返回")

    def restore_context(self, previous):
        # Rebuilds also happen on unrelated timer completions and moves.
        # A destination that moved out of this tree must not receive new rows.
        if previous.scope is not self.task and any(t is previous.scope for t in self.task.walk()):
            self.focus_branch(previous.scope)
        if previous.entry_parent is not self.scope and any(
                t is previous.entry_parent for t in self.scope.walk()):
            self._entry(previous.entry_parent)

    def focus_branch(self, item):
        self.scope = item
        self.back.setText(f"‹ 返回全部 · {item.name[:10]}")
        self.back.setVisible(item is not self.task)
        self._entry(item)
        self.render()

    def reveal(self, ids):
        nodes = {t.id: t for t in self.task.walk()}
        path = set()
        for key in ids:
            while key in nodes and key not in path:
                path.add(key)
                key = nodes[key].parent_id
        if not path:
            return
        if self.scope is not self.task and not set(ids).issubset({t.id for t in self.scope.walk()}):
            self.focus_branch(self.task)
        if path - self.expanded:
            self.expanded.update(path)
            self.render()
            self.board.save_later()
        self.toggle.setChecked(True)

    def branch(self, item):
        if item.id in self.expanded:
            self.expanded.discard(item.id)
        else:
            self.expanded.add(item.id)
        self.board.save_later()
        self.render()

    def _summary(self):
        counts = self.task.counts()
        done, total, running = counts[self.task.id]
        arrow = "▾" if self.toggle.isChecked() else "▸"
        text = f"{arrow} 子任务 {done}/{total}" if total else ("▾ 子任务" if self.toggle.isChecked() else "＋ 子任务")
        self.toggle.setText(text + (f" · ▶ {running}" if running else " ✓" if total and done == total else ""))
        for key, button in self.branches.items():
            if key not in counts:
                continue
            d, n, r = counts[key]
            arrow = "▾" if key in self.expanded else "▸"
            button.setText(arrow)
            self.counters[key].setText(f"{d}/{n}" + (" ▶" if r else ""))
        self._sync_toggle_visibility()

    def refresh_timer(self, item, summary=True):
        button = self.controls.get(item.id)
        if button:
            running = item.status == TaskStatus.RUNNING
            button.setText("✓ 已完成" if item.done else
                           ("Ⅱ " if running else "▶ ") + item.format_remaining())
            button.setEnabled(not item.done)
            button.setToolTip("已完成" if item.done else "暂停" if running else "继续")
        if summary:
            self._summary()

    def _collapse(self):
        if self.entry_parent is not self.scope:
            self._entry(self.scope)
        elif self.scope is not self.task:
            self.focus_branch(self.task)
        else:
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
        if self.board and not self.preview:
            (self.expanded.add if expanded else self.expanded.discard)(self.task.id)
            self.board.save_later()
        self.setVisible(expanded)
        self._summary()
        if expanded and not self.task.subtasks and not self.preview:
            self._focus_input()

    def eventFilter(self, obj, event):
        # Cocoa may finish the layout before the window becomes active.
        # Its designated editor still needs to follow the newly inserted row.
        if (obj is self.input and event.type() == QEvent.Type.Move
                and self.window().focusWidget() is self.input):
            self._reveal_timer.start(0)
        return super().eventFilter(obj, event)

    def _reveal_input(self):
        self.reveal_input.emit(self.input)

    def _focus_input(self):
        self.input.setFocus()
        self._reveal_timer.start(15)

    def start_adding(self, item=None):
        self._entry(item or self.scope)
        self.toggle.setChecked(True)
        self._focus_input()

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
        parent = self.entry_parent
        item = parent.new_item(name)
        if not self.board.insert(item):
            return
        parent.subtasks.append(item)
        self.input.clear()
        self.expanded.add(parent.id)
        self.board.save_later()
        if parent is self.scope:
            self._append_row(item, 0)
        else:
            self.render()
        self._summary()
        self.board.window._apply_task_filters()
        self._focus_input()

    def render(self):
        # Keep one layout per visible node, regardless of tree depth.
        def clear(layout):
            while layout.count():
                entry = layout.takeAt(0)
                if entry.layout():
                    clear(entry.layout())
                    entry.layout().deleteLater()
                elif entry.widget():
                    widget = entry.widget()
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
        clear(self.rows)
        self.handles.clear()
        self.controls.clear()
        self.branches.clear()
        self.counters.clear()
        self.actions.clear()
        self.lines.clear()
        visible = []
        stack = [(node, 0) for node in reversed(self.scope.subtasks)]
        while stack:
            item, depth = stack.pop()
            visible.append((item, depth))
            if item.id in self.expanded:
                stack.extend((child, depth+1) for child in reversed(item.subtasks))
        # Distribute the available space over all visible levels. A fixed
        # per-row cap flattens adjacent levels and leaves no room for names.
        deepest = max((depth for _, depth in visible), default=0)
        self.indent_budget = 240 if self.compact else 180
        self.indent_step = min(20 if self.compact else 16,
                               max(1, self.indent_budget // max(1, deepest)))
        if not self.compact:
            self.expanded_width = 300 + max(0, self.indent(deepest) - 24)
            if self.toggle.isChecked():
                self.width_changed.emit(self.expanded_width)
        for item, depth in visible:
            self._append_row(item, depth)
        self._summary()
        self.update()

    def indent(self, depth):
        return min(self.indent_step * depth, self.indent_budget)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(QColor(135, 140, 150, 100))
        # Draw one trunk per parent, from its disclosure arrow to the last child.
        ends = {}
        for parent, handle in self.lines:
            arrow = self.branches[parent.item.id]
            x = arrow.geometry().center().x()
            y = handle.geometry().center().y()
            child_arrow = self.branches.get(handle.item.id)
            end = child_arrow.x() if child_arrow else (
                handle.x() if self._hovered else handle.geometry().right())
            if end > x:
                painter.drawLine(x, y, end - 2, y)
                ends[arrow] = y
        for arrow, bottom in ends.items():
            x = arrow.geometry().center().x()
            painter.drawLine(x, arrow.geometry().bottom(), x, bottom)

    def _menu(self, item, widget, pos):
        menu = QMenu(self)
        add = menu.addAction("添加子任务")
        focus = menu.addAction("聚焦此任务")
        lift = menu.addAction("移为独立任务")
        timer = menu.addAction("启用独立计时" if item.checklist_only else "编辑计时器")
        timer.setEnabled(not item.done)
        remove = menu.addAction("删除任务")
        action = menu.exec(widget.mapToGlobal(pos))
        if action == add:
            self.start_adding(item)
        elif action == focus:
            self.focus_branch(item)
        elif action == lift:
            self.promote.emit(item.id)
        elif action == timer:
            self.board.edit_timer(item)
        elif action == remove:
            self.board.delete(item)

    def _append_row(self, item, depth):
        row = QHBoxLayout()
        row.setContentsMargins(self.indent(depth), 0, 0, 0)
        check = QPushButton()
        check.setObjectName("check")
        check.setCheckable(True)
        check.setFixedSize(16, 16)
        check.setChecked(item.done)
        check.setToolTip("标记完成或撤销完成")
        if item.completed_at is not None:
            check.setEnabled(False)
            check.setToolTip("本次计时已完成并记录")
        handle = TaskHandle(item)
        handle.depth = depth
        handle.setText("⠿" if self._hovered else "")
        if depth:
            self.lines.append((self._ancestors[depth-1], handle))
        else:
            self._ancestors = {}
        self._ancestors[depth] = handle
        self.handles.append(handle)
        prefix = QHBoxLayout()
        prefix.setSpacing(2)
        # Every row reserves the same disclosure slot, including leaves.
        if item.subtasks:
            branch = QPushButton()
            branch.setObjectName("branch")
            branch.setFixedSize(16, 20)
            branch.setToolTip("展开或收起 · 已完成的末级任务 / 总数")
            branch.clicked.connect(lambda: self.branch(item))
            self.branches[item.id] = branch
            prefix.addWidget(branch)
        else:
            prefix.addSpacing(18)
        prefix.addWidget(handle)
        prefix.addWidget(check)
        row.addLayout(prefix)
        row.setSpacing(3)
        edit = QLineEdit(item.name)
        edit.setMinimumWidth(26)
        edit.setAcceptDrops(False)
        edit.setProperty("item", True)
        edit.setToolTip(item.name)
        edit.setCursorPosition(0)
        row.addWidget(edit, 1)
        handle.editor = edit
        if self.indent_step < 8:
            level = QLabel(f"层 {depth+1}")
            level.setObjectName("leafCount")
            level.setToolTip("当前分支内的层级，可通过更多菜单聚焦子树")
            row.addWidget(level)
        if item.subtasks:
            counter = QLabel()
            counter.setObjectName("leafCount")
            counter.setToolTip("已完成的末级任务 / 总数")
            self.counters[item.id] = counter
            row.addWidget(counter)
        for widget in (handle, edit):
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(lambda pos, w=widget: self._menu(item, w, pos))
        add = QPushButton("＋")
        add.setFixedSize(18, 24)
        add.setToolTip("添加子任务")
        add.clicked.connect(lambda: self.start_adding(item))
        more = QPushButton("⋯")
        more.setFixedSize(18, 24)
        more.setToolTip("聚焦、计时、移出或删除")
        more.clicked.connect(lambda: self._menu(item, more, more.rect().bottomLeft()))
        for action in (add, more):
            policy = action.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            action.setSizePolicy(policy)
            action.setVisible(self._hovered)
            self.actions.append(action)
            row.addWidget(action)
        remove = QPushButton("×" if item.checklist_only else "↗")
        remove.setObjectName("remove")
        remove.setFixedSize(18, 24)
        remove.setToolTip("删除子任务" if item.checklist_only else "移为独立任务")
        if item.checklist_only:
            remove.clicked.connect(lambda: self.board.delete(item))
        else:
            remove.clicked.connect(lambda: self.promote.emit(item.id))
        row.addWidget(remove)
        self.rows.addLayout(row)
        if not item.checklist_only:
            button = QPushButton()
            button.setFixedHeight(22)
            button.clicked.connect(lambda: self.toggle_timer.emit(item.id))
            self.controls[item.id] = button
            if self.compact:
                row.insertWidget(2, button)
            else:
                self.rows.addWidget(button, alignment=Qt.AlignmentFlag.AlignRight)
            self.refresh_timer(item, summary=False)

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
            self.board.complete(item, checked)
            check.setChecked(item.done)
            style_name()
            self._summary()

        def rename():
            name = edit.text().strip() or item.name
            edit.setText(name)
            edit.setCursorPosition(0)
            edit.setToolTip(name)
            if name != item.name:
                if self.board.rename(item, name):
                    check.setAccessibleName(name)
                else:
                    edit.setText(item.name)
                    edit.setToolTip(item.name)

        style_name()
        check.clicked.connect(toggle)
        edit.editingFinished.connect(rename)
