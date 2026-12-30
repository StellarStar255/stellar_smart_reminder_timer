"""Task board drag targeting, feedback and undo for both timer views."""

import sqlite3
import sys
from time import monotonic

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QCursor, QKeySequence, QShortcut
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QWidget

from src.core.task_moves import Move, TaskMoves
from src.ui.components.task_drag import TASK_MIME


class TaskBoard(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.moves = TaskMoves(window.task_repo, window.timer_engine)
        self.drafts = {}
        self.expansion = set()
        self.container = None
        self.target = self.hover = None
        self.expanded = set()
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

    def cards(self):
        layout = self.window._active_cards_layout()
        return [layout.itemAt(i).widget() for i in range(layout.count())
                if hasattr(layout.itemAt(i).widget(), "checklist")]

    def roots(self):
        return [card.task for card in self.cards()]

    def forget(self, task_id):
        self.drafts.pop(task_id, None)
        self.expansion.discard(task_id)
        self.moves.history = [move for move in self.moves.history
                              if task_id not in (move.task_id, move.parent_id)]
        self.toast.hide()

    def message(self, text, undo=False):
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
        self.window._rebuild_timer_cards(new)
        parent = move.parent_id
        card = self.window._timer_cards[parent or move.task_id]
        if parent:
            card.checklist.toggle.setChecked(True)
        if undo:
            text = "已撤销移动"
        elif parent:
            text = f"已移至「{card.task.name[:20]}」下"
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
        task = card.task
        panel = card.checklist
        rect = card.geometry()
        source = self.window._timer_cards.get(self.source_id)
        if task.id == self.source_id or task.done or (source and source.task.subtasks):
            self.hover = None
            self.deadline = None
            reason = ("不能移到自身" if task.id == self.source_id else
                      "已完成的任务不能接收子任务" if task.done else "请先移出已有子任务")
            self.feedback(QRect(), "⊘ " + reason)
            return
        local = panel.mapFrom(self.container, self.point)
        if panel.isVisible() and panel.rect().contains(local):
            self.deadline = None
            self.hover = task.id
            index = len(panel.handles)
            y = panel.input.y()-3
            for i, handle in enumerate(panel.handles):
                if local.y() < handle.geometry().center().y():
                    index, y = i, handle.y()-2
                    break
            self.target = Move(self.source_id, task.id, index)
            left = panel.layout().contentsMargins().left()
            start = panel.mapTo(self.container, QPoint(left, y))
            self.feedback(QRect(start.x(), start.y(), panel.width()-left, 3), "松开插入子任务")
            return
        if self.hover != task.id:
            self.hover = task.id
            self.deadline = monotonic() + .35
        if self.deadline and monotonic() < self.deadline:
            self.feedback(rect, "停留以添加子任务", True)
        else:
            if self.deadline:
                self.deadline = None
                self.activate()
            self.target = Move(self.source_id, task.id, len(task.subtasks))
            self.feedback(rect, "松开添加为子任务", True)
