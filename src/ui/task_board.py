"""Task board drag targeting, feedback and undo for both timer views."""

import json
from dataclasses import replace
import sqlite3
import sys
from time import monotonic

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QCursor, QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QWidget, QMessageBox

from src.core.task_moves import Move, TaskMoves, as_timer, timer_owner
from src.models import TaskStatus
from src.ui.components.task_drag import TASK_MIME


class TaskBoard(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.moves = TaskMoves(window.task_repo, window.timer_engine)
        state = json.loads(window.db.get_setting("task_tree_view", "{}"))
        self.drafts = {int(k): v for k, v in state.get("drafts", {}).items()}
        self.expansion = set(state.get("expanded", []))
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save_state)
        self.container = None
        self.target = self.hover = None
        self.expanded = set()
        self.auto_branches = set()
        self.deadline = None
        self.native_scroll = None
        self.scroll = QTimer(self)
        self.scroll.timeout.connect(self.autoscroll)
        self.mark = QWidget(window)
        self.tip = QLabel(window)
        for widget in (self.mark, self.tip):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            widget.hide()
        self.tip.setStyleSheet("background:#1261bc;color:white;border-radius:6px;padding:5px;")
        self.undo_callback = None
        self.toast = QPushButton(window)
        self.toast.setStyleSheet("background:#254b78;color:white;border-radius:8px;padding:10px 18px;")
        self.toast.clicked.connect(lambda: self.undo(button=True))
        self.toast.hide()
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.toast.hide)
        self.shortcut = QShortcut(QKeySequence.StandardKey.Undo, window)
        self.shortcut.activated.connect(self.undo)
        for container in (window.timer_container, window.list_container):
            container.installEventFilter(self)

    def save_later(self):
        self.save_timer.start(250)

    def save_state(self):
        self.save_timer.stop()
        try:
            temporary = {key for _, key in self.auto_branches}
            value = json.dumps({"drafts": self.drafts, "expanded": sorted(self.expansion - temporary)})
            with self.window.db.connection:
                self.window.db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                                       ("task_tree_view", value))
        except sqlite3.Error:
            self.message("无法保存展开状态和草稿")

    def panel_for(self, key):
        for card in self.window._timer_cards.values():
            if any(node.id == key for node in card.task.walk()):
                return card.checklist
        return None

    def insert(self, item):
        try:
            with self.window.db.connection:
                self.moves.repo.write(item)
            return True
        except sqlite3.Error:
            self.message("添加失败，输入已保留")
            return False

    def rename(self, item, name):
        try:
            self.moves.repo.update(replace(item, name=name))
        except (sqlite3.Error, ValueError):
            self.message("重命名失败，已保留原名")
            return False
        item.name = name
        self.window._apply_task_filters()
        return True

    def edit_timer(self, item):
        from src.ui.components.timer_card import EditTimerDialog
        w = self.window
        nodes = {t.id: t for root in self.roots() for t in root.walk()}
        if item.id not in nodes:
            return
        draft = as_timer(item, timer_owner(nodes, item))
        dialog = EditTimerDialog(draft, list(w._categories.values()), w, dark_mode=w._dark_mode)
        if dialog.exec() and self.panel_for(item.id) and not item.done:
            edited = replace(item, **dialog.get_result(), checklist_only=False,
                             status=TaskStatus.PAUSED if item.checklist_only else item.status)
            try:
                self.moves.repo.update(edited)
            except sqlite3.Error:
                self.message("计时设置保存失败")
                return
            vars(item).update(vars(edited))
            w.timer_engine.add_task(item)
            self.panel_for(item.id).render()
            w._apply_task_filters()

    def choose(self, title, prompt, first, second):
        box = QMessageBox(self.window)
        box.setWindowTitle(title)
        box.setText(prompt)
        one = box.addButton(first, QMessageBox.ButtonRole.AcceptRole)
        two = box.addButton(second, QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(one)
        box.exec()
        return 1 if box.clickedButton() == one else 2 if box.clickedButton() == two else 0

    def delete(self, item):
        if item.subtasks:
            choice = self.choose("删除任务", f"如何处理「{item.name}」的子任务？",
                                 "保留子任务并提升一级", "删除整组")
            if not choice:
                return
        else:
            if QMessageBox.question(self.window, "删除任务", f"删除「{item.name}」？",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            choice = 2
        try:
            roots = self.moves.delete(self.roots(), item, choice == 1)
        except (ValueError, sqlite3.Error):
            self.message("删除失败，任务已保留")
            return
        for node in ([item] if choice == 1 else item.walk()):
            self.forget(node.id)
        self.save_later()
        if item.parent_id is None:
            self.window._rebuild_timer_cards(roots)
        else:
            panel = self.panel_for(item.parent_id)
            if panel.entry_parent.id not in {node.id for node in panel.task.walk()}:
                panel._entry(panel.scope)
            panel.render()
            self.window._apply_task_filters()
        self.window._update_stats()

    def complete(self, item, checked):
        if not checked and item.completed_at is not None:
            self.window.restart_interval(item)
            return
        targets = [item]
        if checked and any(not node.done for node in item.walk() if node is not item):
            choice = self.choose("完成任务", f"「{item.name}」还有未完成的子任务。",
                                 "仅完成当前任务", "一起完成所有子任务")
            if not choice:
                return
            if choice == 2:
                targets = [node for node in item.walk() if not node.done]
        panel = self.panel_for(item.id)
        if not panel:
            return
        changes = []
        for node in targets:
            status = TaskStatus.COMPLETED if checked else (
                TaskStatus.PENDING if node.checklist_only else TaskStatus.PAUSED)
            changes.append((node, replace(node, status=status, pinned=checked and node.parent_id is None)))
        try:
            with self.window.db.connection:
                for _, copy in changes:
                    self.moves.repo.write(copy)
        except sqlite3.Error:
            self.message("保存失败，完成状态未改变")
            return
        for node, copy in changes:
            if checked and node.status == TaskStatus.RUNNING:
                self.window.timer_engine.pause(node.id)
            vars(node).update(vars(copy))
        if item.parent_id is None:
            self.window._rebuild_timer_cards()
        elif len(changes) > 1:
            panel.render()
        elif not item.checklist_only:
            panel.refresh_timer(item)
        self.window._update_stats()

    def cards(self):
        layout = self.window._active_cards_layout()
        return [layout.itemAt(i).widget() for i in range(layout.count())
                if hasattr(layout.itemAt(i).widget(), "checklist")]

    def roots(self):
        return [card.task for card in self.cards()]

    def forget(self, task_id, keep_state=False):
        if not keep_state:
            self.drafts.pop(task_id, None)
            self.expansion.discard(task_id)
        self.moves.history = [move for move in self.moves.history
                              if task_id not in (move.task_id, move.parent_id)]
        self.toast.hide()
        self.save_later()

    def message(self, text, undo=False, callback=None):
        self.undo_callback = callback
        self.toast.setText(text + ("    撤销" if undo else ""))
        self.toast.setEnabled(undo)
        self.toast.adjustSize()
        self.toast.move((self.window.width()-self.toast.width())//2,
                        self.window.height()-self.toast.height()-22)
        self.toast.show()
        self.toast.raise_()
        self.timeout.start(5000)

    def undo(self, button=False):
        if not button and isinstance(QApplication.focusWidget(), QLineEdit):
            QApplication.focusWidget().undo()
            return
        if self.undo_callback and not self.toast.isHidden():
            self.undo_callback()
            return
        if self.moves.history:
            self.apply(self.moves.history[-1], undo=True)

    def apply(self, move, undo=False):
        editor = QApplication.focusWidget()
        if isinstance(editor, QLineEdit):
            editor.clearFocus()
        roots = self.roots()
        try:
            new = self.moves.undo(roots) if undo else self.moves.move(roots, move)
        except (sqlite3.Error, ValueError) as error:
            if undo and isinstance(error, ValueError):
                self.moves.history.pop()
            self.message(str(error) if isinstance(error, ValueError) else "保存失败，任务位置未改变")
            return
        if new is None:
            return
        # Reveal the destination and the moved branch without expanding all leaves.
        if move.parent_id is not None:
            source = next(node for root in new for node in root.walk() if node.id == move.task_id)
            if source.subtasks:
                self.expansion.add(move.task_id)
                self.save_later()
        self.window._rebuild_timer_cards(new)
        parent = move.parent_id
        panel = self.panel_for(move.task_id)
        card = self.window._timer_cards[panel.task.id]
        if parent:
            panel.reveal([parent])
            destination = next(t for t in panel.task.walk() if t.id == parent)
        if undo:
            text = "已撤销移动"
        elif parent:
            text = f"已移至「{destination.name[:20]}」下"
        elif self.moves.history[-1].parent_id is not None:
            text = f"已将「{card.task.name[:20]}」移为独立任务"
        else:
            text = "已调整主任务位置"
        if card.isHidden():
            text += "（当前筛选已隐藏）"
        self.message(text, not undo)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.DragLeave and self.container is obj:
            self.reset()
            return True
        if kind not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return False
        if not event.mimeData().hasFormat(TASK_MIME):
            return False
        source = event.source()
        if not source or source.window() != self.window:
            return False
        if kind == QEvent.Type.DragEnter:
            self.reset()
            self.container = obj
            self.source_id = int(bytes(event.mimeData().data(TASK_MIME)))
            if sys.platform == "darwin":
                # Cocoa tracks drags in a nested run loop that suspends Qt timers.
                from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer
                self.native_scroll = NSTimer.timerWithTimeInterval_repeats_block_(
                    .035, True, lambda _: self.autoscroll())
                NSRunLoop.currentRunLoop().addTimer_forMode_(self.native_scroll, NSRunLoopCommonModes)
            else:
                self.scroll.start(35)
        if self.container is not obj:
            return False
        self.locate(event.position().toPoint())
        if kind == QEvent.Type.Drop:
            move = self.target
            self.reset()
            if move:
                event.acceptProposedAction()
                self.apply(move)
            else:
                event.ignore()
        elif self.target or self.hover or kind == QEvent.Type.DragEnter:
            event.acceptProposedAction()
        else:
            event.ignore()
        return True

    def reset(self):
        self.deadline = None
        self.scroll.stop()
        if self.native_scroll is not None:
            self.native_scroll.invalidate()
            self.native_scroll = None
        self.mark.hide()
        self.tip.hide()
        for key in self.expanded:
            card = self.window._timer_cards.get(key)
            if card:
                card.checklist.toggle.setChecked(False)
        self.expanded.clear()
        for panel, key in self.auto_branches:
            panel.expanded.discard(key)
        for panel in {p for p, _ in self.auto_branches}:
            panel.render()
        self.auto_branches.clear()
        self.target = self.hover = self.container = None

    def activate(self):
        card = self.window._timer_cards.get(self.hover)
        if card and self.container:
            panel = card.checklist
            if not panel.toggle.isChecked():
                self.expanded.add(self.hover)
                panel.preview = True
                panel.toggle.setChecked(True)
                panel.preview = False

    def autoscroll(self):
        w = self.window
        areas = [(w._main_scroll, False)]
        if w._view_mode == "card":
            areas.append((w.cards_scroll, True))
        for area, horizontal in areas:
            view = area.viewport()
            point = view.mapFromGlobal(QCursor.pos())
            coord = point.x() if horizontal else point.y()
            extent = view.width() if horizontal else view.height()
            bar = area.horizontalScrollBar() if horizontal else area.verticalScrollBar()
            delta = -12 if coord < 28 else 12 if coord > extent-28 else 0
            if delta:
                bar.setValue(bar.value()+delta)
        if self.container:
            self.locate(self.container.mapFromGlobal(QCursor.pos()))

    def feedback(self, rect, text, highlight=False):
        widget = self.mark
        if widget.parent() != self.container:
            widget.setParent(self.container)
        if widget.property("highlight") != highlight:
            widget.setProperty("highlight", highlight)
            widget.setStyleSheet("background:rgba(20,130,255,35);border:2px solid #238aff;border-radius:9px;"
                                 if highlight else "background:#238aff;")
        widget.setGeometry(rect)
        widget.show()
        widget.raise_()
        if self.tip.text() != text:
            self.tip.setText(text)
            self.tip.adjustSize()
        p = self.container.mapTo(self.window, self.point)
        self.tip.move(max(0, min(p.x()+10, self.window.width()-self.tip.width())), max(0,p.y()-38))
        self.tip.show()
        self.tip.raise_()

    def locate(self, point):
        self.point = point
        self.target = None
        vertical = self.window._view_mode == "list"
        cards = self.cards()
        visible = [(i, c) for i, c in enumerate(cards) if not c.isHidden()]
        coord = point.y() if vertical else point.x()
        line = 0
        index = len(cards)
        for i, card in visible:
            rect = card.geometry()
            start, end = (rect.top(), rect.bottom()) if vertical else (rect.left(), rect.right())
            edge = 12 if vertical else 26
            if coord < start + edge:
                index, line = i, start - (5 if vertical else 9)
                break
            if coord <= end-edge and rect.contains(point):
                self.inside(card)
                return
            line = end + (3 if vertical else 7)
        self.hover = None
        self.deadline = None
        self.target = Move(self.source_id, None, index)
        rect = (QRect(0, max(0, min(line, self.container.height()-3)), self.container.width(), 3)
                if vertical else QRect(max(0, min(line, self.container.width()-3)), 0, 3, self.container.height()))
        self.feedback(rect, "松开调整顺序" if self.source_id in self.window._timer_cards else "松开成为独立任务")

    def inside(self, card):
        panel = card.checklist
        nodes = {node.id: node for node in card.task.walk()}
        source = nodes.get(self.source_id)
        forbidden = {node.id for node in source.walk()} if source else set()
        local = panel.mapFrom(self.container, self.point)
        rect = card.geometry()
        target = card.task
        if panel.isVisible() and panel.rect().adjusted(-12, 0, 0, 0).contains(local):
            target = panel.scope
            handle = min(panel.handles, key=lambda h: abs(h.geometry().center().y()-local.y()),
                         default=None)
            if handle and local.y() < panel.input.y()-3:
                delta = local.y()-handle.geometry().center().y()
                item = handle.item
                if abs(delta) <= 7 and item is not source:
                    target = item
                    rect = QRect(panel.mapTo(self.container, QPoint(handle.x(), handle.y())),
                                 handle.size())
                    rect.setWidth(panel.width()-handle.x())
                else:
                    self.insert_line(panel, nodes, forbidden, handle, local, delta)
                    return
            else:
                self.hover = self.deadline = None
                if target.id in forbidden:
                    self.feedback(QRect(), "⊘ 不能移入自身或后代")
                    return
                self.target = Move(self.source_id, target.id, len(target.subtasks))
                start = panel.mapTo(self.container, QPoint(panel.layout().contentsMargins().left(),
                                                          panel.input.y()-3))
                self.feedback(QRect(start.x(), start.y(), panel.input.width(), 3), "松开插入子任务")
                return
        if target.id in forbidden:
            self.hover = self.deadline = None
            self.feedback(QRect(), "⊘ 不能移入自身或后代")
            return
        if self.hover != target.id:
            self.hover = target.id
            self.deadline = monotonic() + .35
        if self.deadline and monotonic() < self.deadline:
            self.feedback(rect, "停留以添加子任务", True)
            return
        if self.deadline:
            self.deadline = None
            if target is card.task:
                self.activate()
            elif target.subtasks and target.id not in panel.expanded:
                self.auto_branches.add((panel, target.id))
                panel.expanded.add(target.id)
                panel.render()
        self.target = Move(self.source_id, target.id, len(target.subtasks))
        self.feedback(rect, f"松开移入「{target.name[:16]}」", True)

    def insert_line(self, panel, nodes, forbidden, handle, local, delta):
        self.hover = self.deadline = None
        item = handle.item
        parent = nodes[item.parent_id]
        siblings = parent.subtasks
        pos = siblings.index(item)
        after = delta > 0
        index = pos + int(after)
        x = handle.x()
        step = panel.indent_step
        threshold = 16 if panel.compact else 12
        dx = local.x() - handle.geometry().center().x()
        label = "松开调整顺序"
        if dx <= -threshold:
            index = (self.roots() if parent.parent_id is None else
                     nodes[parent.parent_id].subtasks).index(parent)+1
            parent = nodes.get(parent.parent_id)
            x = max(0, x-step)
            label = "松开提升一级" if parent else "松开成为独立任务"
        elif dx >= threshold and (item.id == self.source_id or local.x() <= handle.x()+step*3):
            previous = next((t for t in reversed(siblings[:index]) if t.id != self.source_id), None)
            if previous:
                parent = previous
                index = len(parent.subtasks)
                x += step
                label = f"松开移入「{parent.name[:16]}」"
        key = parent.id if parent else None
        if key in forbidden:
            self.feedback(QRect(), "⊘ 不能移入自身或后代")
            return
        self.target = Move(self.source_id, key, index)
        y = handle.geometry().bottom()+1 if after else handle.y()-2
        start = panel.mapTo(self.container, QPoint(x, y))
        self.feedback(QRect(start.x(), start.y(), panel.width()-x, 3), label)
