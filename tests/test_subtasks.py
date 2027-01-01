import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton

from src.data.database import Database
from src.data.repositories import TaskRepository
from src.data.repositories.task_repository import TRASH
from src.models import Task, TaskStatus
from src.ui.main_window import MainWindow


class TestSubtasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.db = Database(":memory:")
        self.db.initialize()
        self.addCleanup(self.db.connection.close)
        self.repo = TaskRepository(self.db)
        for _ in range(2):
            self.repo.create(Task("布置读书角", 1200, 1, status=TaskStatus.PAUSED,
                                  elapsed_seconds=17, notes="北窗"))

    def window(self):
        with patch.object(MainWindow, "_setup_tray"), \
                patch.object(MainWindow, "_setup_system_notifications"), \
                patch.object(MainWindow, "_check_for_updates"):
            window = MainWindow(self.db)
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.board.save_timer.stop)
        self.addCleanup(window.timer_engine.stop_all)
        self.addCleanup(window.hide)
        QTest.qWait(40)
        return window

    def test_upgrade(self):
        self.db.execute("ALTER TABLE tasks DROP COLUMN subtasks")
        self.db.initialize()
        self.db.initialize()
        task = self.repo.get_by_id(1)
        self.assertEqual((task.subtasks, task.elapsed_seconds, task.notes), ([], 17, "北窗"))

    def test_context_menu_and_reorder(self):
        window = self.window()
        card = window._timer_cards[2]

        # Cocoa can deliver timer events before the popup becomes active.
        poll = QTimer(card)
        poll.setInterval(15)

        def choose_add():
            menu = next((m for m in card.findChildren(QMenu) if m.isVisible()), None)
            if menu is None:
                return
            poll.stop()
            action = next((a for a in menu.actions() if a.text() == "添加子任务"), None)
            if not action:
                menu.close()
                return
            menu.setActiveAction(action)
            QTest.keyClick(menu, Qt.Key.Key_Return)

        poll.timeout.connect(choose_add)
        poll.start()
        card._show_context_menu(card.rect().center())
        poll.stop()
        QTest.qWait(40)
        self.assertTrue(card.checklist.isVisible())
        window._on_card_toggle(2)
        card.checklist.input.setText("标签")
        QTest.keyClick(card.checklist.input, Qt.Key.Key_Return)
        self.assertEqual([t.id for t in self.repo.get_active()], [2, 1])
        self.assertEqual(self.repo.get_active()[0].subtasks[0].name, "标签")

    def test_checklist(self):
        self.db.set_setting("timer_view_mode", "list")
        window = self.window()
        card = window._timer_cards[1]
        panel = card.checklist
        collapsed = card.height()
        QTest.mouseClick(panel.toggle, Qt.MouseButton.LeftButton)
        for name in ("  ", "绘本", "书签", "绘本"):
            panel.input.setText(name)
            QTest.keyClick(panel.input, Qt.Key.Key_Return)
        QTest.qWait(40)
        self.assertGreater(card.height(), collapsed)
        self.assertGreaterEqual(panel.height(), panel.minimumSizeHint().height())
        self.assertEqual(len(card.task.subtasks), 3)
        self.assertFalse(self.repo.get_by_id(2).subtasks)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            panel.findChildren(QPushButton, "remove")[2].click()
        QTest.qWait(20)
        self.assertEqual([i.name for i in card.task.subtasks], ["绘本", "书签"])
        for button in panel.findChildren(QPushButton, "check"):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertIn("2/2", panel.toggle.text())
        self.assertEqual(card.task.status, TaskStatus.PAUSED)
        self.assertEqual(card.task.elapsed_seconds, 17)
        panel.findChildren(QPushButton, "check")[1].click()
        window._on_card_toggle(1)
        edit = panel.rows.itemAt(1).layout().itemAt(1).widget()
        edit.setFocus()
        edit.setText("制作书签")
        window.timer_engine._on_tick(1)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.assertEqual(card.task.status, TaskStatus.RUNNING)
        self.assertEqual(self.repo.get_by_id(1).subtasks[1].name, "制作书签")
        panel.toggle.click()
        window.task_search_input.setText("读书 制作")
        self.assertTrue(panel.isVisible())
        self.assertTrue(window._timer_cards[2].isHidden())
        window._toggle_view_mode()
        QTest.qWait(40)
        card = window._timer_cards[1]
        self.assertTrue(card.checklist.isVisible())
        self.assertGreaterEqual(window.cards_scroll.height(), card.height())
        window._on_card_toggle(1)
        window.hide()
        restored = self.window()._timer_cards[1]
        self.assertIn("1/2", restored.checklist.toggle.text())
        self.assertEqual(restored.task.subtasks, card.task.subtasks)
        self.assertEqual(restored.task.elapsed_seconds, 18)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM task_history").fetchone()[0], 0)

    def test_switch_with_draft(self):
        window = self.window()
        panel = window._timer_cards[1].checklist
        panel.start_adding()
        panel.input.setText("待确认的书目")
        window._toggle_view_mode()
        panel = window._timer_cards[1].checklist
        self.assertEqual(panel.input.text(), "待确认的书目")
        self.assertFalse(self.repo.get_by_id(1).subtasks)

    def test_long_list(self):
        window = self.window()
        window.resize(900, 720)
        for _ in range(2):
            panel = window._timer_cards[1].checklist
            panel.start_adding()
            for index in range(24):
                panel.input.setText(f"第{index}册 📖")
                QTest.keyClick(panel.input, Qt.Key.Key_Return)
            QTest.qWait(100)
            viewport = window._main_scroll.viewport()
            point = panel.input.mapTo(viewport, panel.input.rect().bottomLeft())
            self.assertTrue(viewport.rect().contains(point), (point, viewport.rect()))
            window._toggle_view_mode()

    def test_finish_and_restart(self):
        window = self.window()
        card = window._timer_cards[1]
        card.task.duration_seconds = 18
        panel = card.checklist
        panel.start_adding()
        for name in ("选书", "编目"):
            panel.input.setText(name)
            QTest.keyClick(panel.input, Qt.Key.Key_Return)
        panel.findChildren(QPushButton, "check")[0].click()
        service = window.notification_service
        with patch.object(service, "_start_continuous_alarm"), \
                patch.object(service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = True
            window._on_card_toggle(1)
            window.timer_engine._on_tick(1)
            dialog.return_value.exec.assert_called_once()
        # Checklist items now have their own database identities.
        new_id, = set(window._timer_cards) - {2}
        new = window._timer_cards[new_id]
        self.assertEqual(new.task.status, TaskStatus.RUNNING)
        self.assertEqual(new.toggle_btn.text(), "暂停")
        self.assertEqual([(i.name, i.done) for i in new.task.subtasks], [("选书", True), ("编目", False)])
        self.assertTrue({i.id for i in new.task.subtasks}.isdisjoint(i.id for i in card.task.subtasks))
        self.assertEqual(self.repo.get_by_id(new_id).subtasks, new.task.subtasks)
        new.checklist.findChildren(QPushButton, "check")[0].click()
        self.assertTrue(card.task.subtasks[0].done)
        self.assertTrue(self.repo.get_by_id(1).subtasks[0].done)
        window._on_card_stop(new_id)
        self.assertEqual(self.db.execute("SELECT SUM(elapsed_seconds) FROM task_history").fetchone()[0], 18)

    def test_hover_add_only_for_empty_collapsed_checklist(self):
        window = self.window()
        window.resize(1100, 960)
        window.raise_()
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(window, 2000))
        for mode in ("card", "list"):
            if window._view_mode != mode:
                window._toggle_view_mode()
            QTest.qWait(50)
            card = window._timer_cards[1]
            panel = card.checklist
            outside = window.task_search_input

            def hover(widget):
                for _ in range(10):
                    QTest.mouseMove(widget, widget.rect().center())
                    QTest.qWait(30)
                    if card.underMouse() == (widget is not outside):
                        break

            hover(outside)
            self.assertFalse(panel.toggle.isVisible())
            geometry = card.geometry()
            hover(card.name_label)
            self.assertTrue(panel.toggle.isVisible())
            self.assertFalse(window._timer_cards[2].checklist.toggle.isVisible())
            hover(panel.toggle)
            self.assertEqual(card.geometry(), geometry)
            self.assertTrue(panel.toggle.isVisible())
            hover(outside)
            self.assertFalse(panel.toggle.isVisible())
            self.assertEqual(card.geometry(), geometry)
            hover(card.toggle_btn)
            QTest.mouseClick(panel.toggle, Qt.MouseButton.LeftButton)
            panel.input.setText("整理花盆")
            hover(outside)
            self.assertTrue(panel.input.isVisible())
            self.assertEqual(panel.input.text(), "整理花盆")
            QTest.keyClick(panel.input, Qt.Key.Key_Return)
            panel.toggle.click()
            self.assertTrue(panel.toggle.isVisible())
            self.assertIn("0/1", panel.toggle.text())
            panel.toggle.click()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                panel.findChild(QPushButton, "remove").click()
            panel.toggle.click()
            hover(outside)
            self.assertFalse(panel.toggle.isVisible())

    def test_exit_subtask_entry(self):
        window = self.window()
        for mode in ("card", "list"):
            if window._view_mode != mode:
                window._toggle_view_mode()
            card = window._timer_cards[1 if mode == "card" else 2]
            panel = card.checklist
            panel.start_adding()
            QTest.qWait(30)
            QTest.keyClick(panel.input, Qt.Key.Key_Escape)
            self.assertFalse(panel.isVisible())
            self.assertFalse(panel.toggle.isChecked())
            panel.start_adding()
            panel.input.setText("选花盆")
            QTest.keyClick(panel.input, Qt.Key.Key_Return)
            self.assertTrue(panel.input.isVisible())
            panel.input.setText("准备土壤")
            QTest.keyClick(panel.input, Qt.Key.Key_Escape)
            self.assertFalse(panel.isVisible())
            panel.toggle.click()
            self.assertEqual(panel.input.text(), "准备土壤")
            QTest.qWait(30)
            self.assertTrue(panel.collapse_btn.isVisible())
            self.assertGreaterEqual(panel.input.width(), 60)
            QTest.mouseClick(panel.collapse_btn, Qt.MouseButton.LeftButton)
            self.assertFalse(panel.isVisible())
            panel.start_adding()
            panel.input.clear()
            QTest.keyClick(panel.input, Qt.Key.Key_Return)
            self.assertFalse(panel.isVisible())
            self.assertEqual([i.name for i in self.repo.get_by_id(card.task.id).subtasks], ["选花盆"])
            self.assertEqual(card.task.status, TaskStatus.PAUSED)

    def test_move_timer_and_undo_preserves_elapsed_and_draft(self):
        from src.core.task_moves import Move
        w = self.window()
        w._on_card_toggle(2)
        task = w.timer_engine.get_task(2)
        timer = w.timer_engine._timers[2]
        w._timer_cards[2].checklist.input.setText("待整理")
        w.board.apply(Move(2, 1, 0))
        self.assertIs(w._timer_cards[1].task.subtasks[0], task)
        self.assertTrue(timer.isActive())
        panel = w._timer_cards[1].checklist
        panel.toggle.setChecked(False)
        self.assertIn("▶", panel.toggle.text())
        w.timer_engine._on_tick(2)
        panel.controls[2].click()
        self.assertFalse(timer.isActive())
        w.board.toast.click()
        self.assertEqual(w._timer_cards[2].checklist.input.text(), "待整理")
        self.assertEqual(w.board.roots(), self.repo.get_active())
        self.assertEqual(task.elapsed_seconds, 18)
        self.assertEqual(task.notes, "北窗")
        self.assertIs(w.timer_engine._timers[2], timer)
        self.assertEqual(task.status, TaskStatus.PAUSED)

    def test_duplicate_rows_and_completed_promotion(self):
        from src.core.task_moves import Move
        w = self.window()
        panel = w._timer_cards[1].checklist
        for _ in range(2):
            panel.input.setText("读诗")
            panel._add()
        a, b = panel.task.subtasks
        panel.findChildren(QPushButton, "check")[1].click()
        w.board.apply(Move(b.id, 1, 0))
        self.assertEqual(panel.task.subtasks, [b, a])
        w.board.apply(Move(b.id, 2, 0))
        w.board.apply(Move(b.id, None, 1))
        self.assertEqual([r.id for r in self.repo.get_active()], [1, b.id, 2])
        self.assertTrue(b.done)
        self.assertTrue(b.pinned)
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_history").fetchone()[0], 0)
        for _ in range(3):
            w.board.toast.click() if w.board.toast.isEnabled() else w.board.undo(button=True)
        self.assertEqual(self.repo.get_active()[0].subtasks, [a, b])
        self.assertTrue(b.checklist_only)
        w.board.apply(Move(a.id, None, 2))
        self.assertEqual((a.duration_seconds, a.status), (1200, TaskStatus.PAUSED))
        w._on_card_toggle(a.id)
        w.timer_engine._on_tick(a.id)
        w.board.undo(button=True)
        self.assertTrue(w.timer_engine._timers[a.id].isActive())
        self.assertEqual(a.elapsed_seconds, 1)

    def test_child_completion_and_parent_stop(self):
        from src.core.task_moves import Move
        w = self.window()
        w.board.apply(Move(2, 1, 0))
        w._on_card_toggle(2)
        w.timer_engine.get_task(2).duration_seconds = 18
        service = w.notification_service
        with patch.object(service, "_start_continuous_alarm"), \
                patch.object(service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = True
            w.timer_engine._on_tick(2)
            dialog.return_value.exec.assert_called_once()
        child, = w._timer_cards[1].task.subtasks
        self.assertTrue(child.id != 2 and child.status == TaskStatus.RUNNING)
        self.assertEqual(self.repo.get_by_id(2).status, TaskStatus.COMPLETED)
        w._on_card_stop(1)
        self.assertEqual(list(w._timer_cards), [child.id])
        self.assertIsNone(child.parent_id)
        self.assertTrue(w.timer_engine._timers[child.id].isActive())
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_history WHERE task_id=2").fetchone()[0], 1)

    def test_hidden_order_and_failure_rollback(self):
        from src.core.task_moves import Move
        self.repo.create(Task("翻页", 600, 1, status=TaskStatus.PAUSED))
        w = self.window()
        w.task_search_input.setText("翻页")
        self.assertTrue(w._timer_cards[1].isHidden())
        w.board.apply(Move(3, None, 0))
        self.assertEqual([r.id for r in w.board.roots()], [3, 1, 2])
        w.task_search_input.clear()
        self.db.execute("""CREATE TRIGGER fail_move BEFORE UPDATE ON tasks
            WHEN NEW.parent_id IS NOT NULL BEGIN SELECT RAISE(ABORT, 'blocked'); END""")
        w.board.apply(Move(3, 2, 0))
        self.assertIn("保存失败", w.board.toast.text())
        self.assertEqual(w.board.roots(), self.repo.get_active())
        self.assertEqual([r.id for r in w.board.roots()], [3, 1, 2])

    def test_both_views_hover_cancel_and_drop(self):
        from src.core.task_moves import Move
        w = self.window()
        board = w.board
        for container in (w.timer_container, w.list_container):
            QTest.qWait(50)
            board.container = container
            board.source_id = 2
            card = w._timer_cards[1]
            board.locate(card.geometry().center())
            self.assertIsNone(board.target)
            board.deadline = 1
            board.locate(card.geometry().center())
            self.assertEqual(board.target, Move(2, 1, 0))
            self.assertTrue(card.checklist.toggle.isChecked())
            board.reset()
            self.assertFalse(card.checklist.toggle.isChecked())
            self.assertEqual(len(self.repo.get_active()), 2)
            w._toggle_view_mode()

    def test_restart_keeps_timer_state_and_parent_completion_releases_child(self):
        from src.core.task_moves import Move
        w = self.window()
        w.board.apply(Move(2, 1, 0))
        w._on_card_toggle(2)
        w.timer_engine._on_tick(2)
        w.task_manager.save_timers()
        w.timer_engine.stop_all()
        w.hide()
        restored = self.window()
        self.assertEqual(list(restored._timer_cards), [1])
        child = restored.timer_engine.get_task(2)
        self.assertEqual((child.parent_id, child.elapsed_seconds, child.status),
                         (1, 18, TaskStatus.RUNNING))
        self.assertTrue(restored.timer_engine._timers[2].isActive())
        parent = restored.timer_engine.get_task(1)
        self.assertEqual(parent.status, TaskStatus.PAUSED)
        parent.duration_seconds = 18
        service = restored.notification_service
        with patch.object(service, "_start_continuous_alarm"), \
                patch.object(service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = False
            restored._on_card_toggle(1)
            restored.timer_engine._on_tick(1)
        self.assertEqual(list(restored._timer_cards), [2])
        self.assertIsNone(self.repo.get_by_id(2).parent_id)
        self.assertTrue(restored.timer_engine._timers[2].isActive())

    def test_progress_drag_does_not_toggle(self):
        w = self.window()
        progress = w._timer_cards[1].progress
        center = progress.rect().center()
        with patch("src.ui.components.timer_card.drag_task") as drag:
            QTest.mousePress(progress, Qt.MouseButton.LeftButton, pos=center)
            self.assertEqual(w.timer_engine.get_task(1).status, TaskStatus.PAUSED)
            QTest.mouseMove(progress, progress.rect().bottomRight())
            QTest.mouseRelease(progress, Qt.MouseButton.LeftButton, pos=center)
            drag.assert_called_once()
        self.assertEqual(w.timer_engine.get_task(1).status, TaskStatus.PAUSED)
        QTest.mouseClick(progress, Qt.MouseButton.LeftButton, pos=center)
        self.assertEqual(w.timer_engine.get_task(1).status, TaskStatus.RUNNING)

    def test_delete_parent_preserves_timer_and_removes_plain_rows(self):
        from src.core.task_moves import Move
        w = self.window()
        panel = w._timer_cards[1].checklist
        panel.input.setText("诗集")
        panel._add()
        key = panel.task.subtasks[0].id
        w.board.apply(Move(2, 1, 0))
        w.task_manager.delete_task(1)
        self.assertIsNone(self.repo.get_by_id(key))
        self.assertEqual(list(w._timer_cards), [2])
        self.assertIsNone(self.repo.get_by_id(2).parent_id)

    def test_keyboard_undo_and_editing_priority(self):
        from src.core.task_moves import Move
        w = self.window()
        w.raise_()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w, 2000))
        w.board.apply(Move(2, 1, 0))
        w.activateWindow()
        QTest.qWait(150)
        edit = w._timer_cards[1].checklist.input
        edit.setFocus()
        QTest.keyClicks(edit, "abc")
        QTest.keyClick(edit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(edit.text(), "")
        self.assertEqual(list(w._timer_cards), [1])
        edit.clearFocus()
        QTest.keyClick(w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(list(w._timer_cards), [1, 2])

    def test_native_tracking_preserves_partial_tick_and_single_completion(self):
        w = self.window()
        engine = w.timer_engine
        task = engine.get_task(1)
        task.duration_seconds = 21
        w._on_card_toggle(1)
        timer = engine._timers[1]
        with patch("src.core.timer_engine.monotonic", return_value=100) as now:
            with engine.track_native_drag() as advance:
                self.assertFalse(timer.isActive())
                now.return_value += 2.4
                advance()
                self.assertEqual(task.elapsed_seconds, 19)
            self.assertTrue(timer.isActive())
            self.assertLess(timer.interval(), 850)
            with engine.track_native_drag() as advance:
                now.return_value += 6
                advance()
                self.assertEqual(task.elapsed_seconds, 20)
            self.assertEqual(timer.interval(), 1)
        with patch.object(w.notification_service, "notify_task_completed") as notify:
            engine._on_tick(1)
            engine._on_tick(1)
            notify.assert_called_once()
        self.assertEqual(task.elapsed_seconds, 21)
        self.assertFalse(timer.isActive())

    def tree(self):
        from src.core.task_moves import Move
        w = self.window()
        panel = w._timer_cards[1].checklist
        panel.start_adding()
        for value in ("展柜", "海报"):
            panel.input.setText(value)
            panel._add()
        branch, leaf = panel.task.subtasks
        panel.start_adding(branch)
        panel.input.setText("古地图")
        panel._add()
        w.board.apply(Move(2, branch.id, 1))
        return w, w._timer_cards[1].checklist, branch, leaf

    def test_tree_focus_search_drafts_and_restoration(self):
        w, panel, branch, leaf = self.tree()
        panel.start_adding(branch)
        panel.input.setText("未提交的说明")
        QTest.keyClick(panel.input, Qt.Key.Key_Escape)
        self.assertIs(panel.entry_parent, panel.task)
        panel.focus_branch(branch)
        self.assertEqual(len(panel.handles), 2)
        self.assertEqual(panel.input.text(), "未提交的说明")
        panel.back.click()
        panel.branches[branch.id].click()
        self.assertEqual(len(panel.handles), 2)
        w.task_search_input.setText("古地图")
        self.assertEqual(len(panel.handles), 4)
        w.task_search_input.clear()
        w.board.save_state()
        self.assertNotIn("task_tree_view", w._collect_config_data()["settings"])
        w.hide()
        restored = self.window()
        restored_panel = restored._timer_cards[1].checklist
        self.assertTrue(restored_panel.isVisible())
        self.assertEqual(len(restored_panel.handles), 4)
        restored_panel.start_adding(restored_panel.task.subtasks[0])
        self.assertEqual(restored_panel.input.text(), "未提交的说明")
        self.assertEqual(len(self.repo.get_by_id(branch.id).subtasks), 2)

    def test_leaf_counts_and_completion_choices(self):
        w, panel, branch, leaf = self.tree()
        w._on_card_toggle(2)
        self.assertIn("0/3", panel.toggle.text())
        with patch.object(w.board, "choose", return_value=0):
            panel.findChildren(QPushButton, "check")[0].click()
        self.assertFalse(branch.done)
        with patch.object(w.board, "choose", return_value=1):
            panel.findChildren(QPushButton, "check")[0].click()
        self.assertTrue(branch.done)
        self.assertTrue(w.timer_engine._timers[2].isActive())
        self.assertIn("0/3", panel.toggle.text())
        with patch.object(w.board, "choose", return_value=2):
            w.board.complete(panel.task, True)
        self.assertFalse(w.timer_engine._timers[2].isActive())
        self.assertTrue(all(t.done for t in self.repo.get_active()[0].walk()))
        self.assertIn("3/3", w._timer_cards[1].checklist.toggle.text())

    def test_group_delete_keep_children_or_remove_all(self):
        for keep in (True, False):
            with self.subTest(keep=keep):
                if not keep:
                    # Use the remaining root and start a fresh nested branch.
                    p = w._timer_cards[1].checklist
                    p.start_adding()
                    p.input.setText("标签")
                    p._add()
                    branch = p.task.subtasks[-1]
                    from src.core.task_moves import Move
                    w.board.apply(Move(2, branch.id, 0))
                else:
                    w, p, branch, leaf = self.tree()
                    w._on_card_toggle(2)
                with patch.object(w.board, "choose", return_value=1 if keep else 2):
                    w.board.delete(branch)
                self.assertIsNone(self.repo.get_by_id(branch.id))
                self.assertEqual(w.board.roots(), self.repo.get_active())
                if keep:
                    self.assertEqual(self.repo.get_by_id(2).parent_id, 1)
                    self.assertTrue(w.timer_engine._timers[2].isActive())
                else:
                    self.assertIsNone(self.repo.get_by_id(2))
                    self.assertIsNone(w.timer_engine.get_task(2))

    def test_nested_timer_restart_inside_plain_parent(self):
        w, panel, branch, leaf = self.tree()
        timer = w.timer_engine.get_task(2)
        timer.duration_seconds = 18
        panel.start_adding(timer)
        panel.input.setText("彩印")
        panel._add()
        key = timer.subtasks[0].id
        with patch.object(w.notification_service, "_start_continuous_alarm"), \
                patch.object(w.notification_service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = True
            w._on_card_toggle(2)
            w.timer_engine._on_tick(2)
        new = branch.subtasks[1]
        self.assertNotEqual(new.id, 2)
        self.assertEqual(new.parent_id, branch.id)
        self.assertEqual(new.subtasks[0].id, key)
        self.assertTrue(w.timer_engine._timers[new.id].isActive())
        self.assertEqual(w.board.roots(), self.repo.get_active())
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_history").fetchone()[0], 1)

    def test_deep_timer_restart_and_stop(self):
        w, panel, branch, leaf = self.tree()
        w._on_card_toggle(2)
        w.task_manager.save_timers()
        w.timer_engine.stop_all()
        w.hide()
        restored = self.window()
        self.assertTrue(restored.timer_engine._timers[2].isActive())
        restored._on_card_stop(1)
        self.assertIn(branch.id, restored._timer_cards)
        self.assertTrue(restored.timer_engine._timers[2].isActive())
        self.assertEqual(self.repo.get_by_id(2).parent_id, branch.id)
        self.assertIsNone(self.repo.get_by_id(branch.id).parent_id)

    def test_branch_target_and_horizontal_drag_both_views(self):
        from src.core.task_moves import Move
        from PyQt6.QtCore import QPoint
        w, panel, branch, leaf = self.tree()
        w.resize(1100, 950)
        board = w.board
        for container in (w.timer_container, w.list_container):
            panel = w._timer_cards[1].checklist
            QTest.qWait(80)
            board.container = container
            board.source_id = leaf.id
            line = panel.handles[-1]
            board.locate(line.mapTo(container, line.rect().center()+QPoint(24, 0)))
            self.assertEqual(board.target, Move(leaf.id, branch.id, 2))
            board.source_id = 2
            timer = next(h for h in panel.handles if h.item.id == 2)
            board.locate(timer.mapTo(container, timer.rect().center()+QPoint(-20, 0)))
            self.assertEqual(board.target, Move(2, 1, 1))
            board.source_id = branch.id
            board.locate(timer.mapTo(container, timer.rect().center()))
            self.assertIsNone(board.target)
            board.reset()
            w._toggle_view_mode()

    def test_plain_branch_enable_timer_and_restore(self):
        w, panel, branch, leaf = self.tree()
        with patch("src.ui.components.timer_card.EditTimerDialog") as dialog:
            dialog.return_value.get_result.return_value = dict(
                name="古籍陈列", duration_seconds=900, category_id=1)
            w.board.edit_timer(branch)
        self.assertFalse(branch.checklist_only)
        self.assertEqual(branch.status, TaskStatus.PAUSED)
        self.assertIs(w.timer_engine.get_task(branch.id), branch)
        panel.controls[branch.id].click()
        panel.controls[2].click()
        self.assertIn("▶ 2", panel.toggle.text())
        w.task_manager.save_timers()
        w.timer_engine.stop_all()
        w.hide()
        restored = self.window()
        self.assertEqual(restored.timer_engine.running_count, 2)
        self.assertEqual(restored.timer_engine.get_task(2).parent_id, branch.id)
        self.assertEqual(restored.timer_engine.get_task(branch.id).duration_seconds, 900)

    def test_tree_columns_do_not_depend_on_branch_or_counter_width(self):
        w, panel, branch, leaf = self.tree()
        w.resize(1100, 950)
        for mode in ("list", "card"):
            if w._view_mode != mode:
                w._toggle_view_mode()
            panel = w._timer_cards[1].checklist

            def positions():
                QTest.qWait(45)
                return {handle.item.id: handle.editor.x() for handle in panel.handles}

            before = positions()
            self.assertEqual(before[branch.id], before[leaf.id])
            for child in branch.subtasks:
                self.assertEqual(before[child.id] - before[branch.id], panel.indent_step)
            panel.set_card_hovered(True)
            panel.counters[branch.id].setText("12/100 ▶")
            self.assertEqual(positions(), before)
            panel.set_card_hovered(False)
            panel.branches[branch.id].click()
            self.assertEqual(positions(), {key: before[key] for key in (branch.id, leaf.id)})
            panel.branches[branch.id].click()
            self.assertEqual(positions(), before)

    def test_promoted_finished_timer_does_not_reappear_after_restart(self):
        from src.core.task_moves import Move
        w = self.window()
        w.board.apply(Move(2, 1, 0))
        timer = w.timer_engine.get_task(2)
        timer.duration_seconds = 18
        with patch.object(w.notification_service, "_start_continuous_alarm"), \
                patch.object(w.notification_service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = False
            w._on_card_toggle(2)
            w.timer_engine._on_tick(2)
        w.board.apply(Move(2, None, 1))
        self.assertTrue(timer.pinned)
        w.restart_interval(timer)
        self.assertFalse(self.repo.get_by_id(timer.id).pinned)
        self.assertEqual(w.board.roots(), self.repo.get_active())
        w.timer_engine.stop_all()
        w.hide()
        restored = self.window()
        self.assertNotIn(timer.id, restored._timer_cards)
        self.assertEqual(len(restored._timer_cards), 2)
        self.assertEqual(restored.timer_engine.running_count, 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_history").fetchone()[0], 1)

    def test_reorder_keeps_scope_and_draft_but_moving_target_out_resets_entry(self):
        from src.core.task_moves import Move
        w, panel, branch, leaf = self.tree()
        panel.focus_branch(branch)
        timer = w.timer_engine.get_task(2)
        panel.start_adding(timer)
        panel.input.setText("待补充")
        w.board.apply(Move(timer.id, branch.id, 0))
        for _ in range(2):
            panel = w._timer_cards[1].checklist
            self.assertIs(panel.scope, branch)
            self.assertIs(panel.entry_parent, timer)
            self.assertEqual(panel.input.text(), "待补充")
            w._toggle_view_mode()
        w.board.apply(Move(timer.id, None, 1))
        panel = w._timer_cards[1].checklist
        self.assertIs(panel.entry_parent, branch)
        self.assertEqual(w._timer_cards[2].checklist.input.text(), "待补充")
        panel.input.setText("新增")
        panel._add()
        self.assertEqual(self.repo.get_by_id(branch.id).subtasks[-1].name, "新增")
        self.assertFalse(self.repo.get_by_id(2).subtasks)

    def test_deep_indentation_and_room_for_names(self):
        w = self.window()
        w.resize(1100, 900)
        panel = w._timer_cards[1].checklist
        panel.start_adding()
        for i in range(15):
            panel.input.setText(f"层次 {i}")
            panel._add()
            panel.start_adding(panel.entry_parent.subtasks[-1])
        for _ in range(2):
            QTest.qWait(80)
            panel = w._timer_cards[1].checklist
            positions = [h.editor.x() for h in panel.handles]
            self.assertEqual(len(positions), 15)
            self.assertTrue(all(x < y for x, y in zip(positions, positions[1:])))
            self.assertTrue(all(h.editor.width() >= 60 for h in panel.handles))
            w._toggle_view_mode()

    def test_automatic_promotion_inherits_current_owner_category(self):
        from src.core.task_moves import Move
        w = self.window()
        source, target = w.board.roots()
        target.category_id = 2
        self.repo.update(target)
        panel = w._timer_cards[source.id].checklist
        panel.start_adding()
        for name in ("画册", "色卡"):
            panel.input.setText(name)
            panel._add()
        branch, leaf = source.subtasks
        w.board.apply(Move(branch.id, target.id, 0))
        w.board.apply(Move(leaf.id, branch.id, 0))
        w.board.apply(Move(source.id, branch.id, 1))
        with patch("src.ui.components.timer_card.EditTimerDialog") as dialog:
            dialog.return_value.exec.return_value = False
            w.board.edit_timer(leaf)
            self.assertEqual(dialog.call_args.args[0].category_id, target.category_id)
        w._on_card_stop(target.id)
        self.assertEqual(self.repo.get_by_id(branch.id).category_id, target.category_id)
        with patch.object(w.board, "choose", return_value=1):
            w.board.delete(branch)
        self.assertEqual(self.repo.get_by_id(leaf.id).category_id, target.category_id)
        self.assertEqual(self.repo.get_by_id(source.id).category_id, 1)
        self.assertEqual(w.board.roots(), self.repo.get_active())

    def test_stop_undo_resume_and_finish_counts_only_new_seconds(self):
        w = self.window()
        w._on_card_toggle(1)
        w._timer_cards[1].stop_btn.click()
        self.assertNotIn(1, w._timer_cards)
        w.board.toast.click()
        self.assertTrue(w.timer_engine._timers[1].isActive())
        w.timer_engine._on_tick(1)
        w._on_card_stop(1)
        w.task_tabs[TaskStatus.CANCELLED].click()
        row = w.archive.rows.itemAt(0).widget()
        next(b for b in row.findChildren(QPushButton) if b.text() == "恢复").click()
        self.assertEqual(w.board.roots()[0].status, TaskStatus.PAUSED)
        self.assertEqual(w.board.roots()[0].remaining_seconds, 1182)
        w._on_card_stop(1)
        w.board.toast.click()
        self.assertEqual(w.timer_engine.get_task(1).status, TaskStatus.PAUSED)
        w.timer_engine.get_task(1).duration_seconds = 19
        w._on_card_toggle(1)
        with patch.object(w.notification_service, "_start_continuous_alarm"), \
                patch.object(w.notification_service, "_send_system_notification"), \
                patch("src.ui.main_window.InAppNotificationDialog") as dialog:
            dialog.return_value.should_restart.return_value = False
            w.timer_engine._on_tick(1)
        stats = w.stats_engine.get_today_stats()
        self.assertEqual((stats.total_focus_seconds, stats.completed_tasks), (19, 1))
        self.assertEqual(w.stats_engine.get_task_time_distribution(days=1)[0].task_count, 1)
        self.assertEqual(self.repo.archived(TaskStatus.CANCELLED), [])
        w.task_tabs[TaskStatus.COMPLETED].click()
        self.assertEqual([t.id for t in w.archive.matches], [1])
        w._archive_action("restart", 1)
        new = w.board.roots()[0]
        self.assertNotIn(new.id, (1, 2))
        self.assertEqual((new.remaining_seconds, new.status), (19, TaskStatus.RUNNING))
        self.assertEqual(self.repo.get_by_id(1).status, TaskStatus.COMPLETED)

    def test_archive_search_linked_branch_restart_and_restore(self):
        w, panel, branch, leaf = self.tree()
        w._toggle_view_mode()
        w._on_card_toggle(2)
        w._on_card_stop(1)
        w.task_manager.save_timers()
        w.timer_engine.stop_all()
        w.hide()
        self.db.initialize()
        w = self.window()
        w.task_search_input.setText("读书 古地图")
        w.task_tabs[TaskStatus.CANCELLED].click()
        w.sidebar._on_category_clicked(w._categories[2])
        self.assertFalse(w.archive.matches)
        w.sidebar._on_category_clicked(w._categories[1])
        self.assertEqual([t.id for t in w.archive.matches], [1])
        w._archive_action("restore", 1)
        self.assertEqual(set(w._timer_cards), {1})
        first, second = w.board.roots()[0].subtasks
        self.assertTrue(first.checklist_only)
        self.assertEqual((first.id, second.id), (branch.id, leaf.id))
        self.assertIs(first.subtasks[1], w.timer_engine.get_task(2))
        self.assertTrue(w.timer_engine._timers[2].isActive())
        self.assertEqual(w.board.roots(), self.repo.get_active())

    def test_restore_does_not_steal_reassigned_child(self):
        from src.core.task_moves import Move
        self.repo.create(Task("图书馆", 60, 1, status=TaskStatus.PAUSED))
        w = self.window()
        w.board.apply(Move(2, 1, 0))
        w._on_card_stop(1)
        w.board.apply(Move(2, 3, 0))
        w._archive_action("restore", 1)
        self.assertFalse(w._timer_cards[1].task.subtasks)
        self.assertEqual(w.timer_engine.get_task(2).parent_id, 3)

    def test_old_stops_restart_delete_and_keep_stats(self):
        task = self.repo.get_by_id(1)
        task.status = TaskStatus.CANCELLED
        task.subtasks.append(task.new_item("借书证", True))
        self.repo.update(task)
        self.repo.save_items(task)
        self.db.initialize()
        w = self.window()
        w.task_tabs[TaskStatus.CANCELLED].click()
        w.task_search_input.setText("借书证")
        self.assertTrue(w.archive.matches[0].subtasks[0].done)
        w._archive_action("restart", 1)
        new = w.board.roots()[0]
        self.assertFalse(new.subtasks[0].done)
        self.assertNotEqual(new.subtasks[0].id, task.subtasks[0].id)
        self.assertEqual(new.elapsed_seconds, 0)
        w.task_tabs[TaskStatus.CANCELLED].click()
        w.archive.rows.itemAt(0).widget().findChild(QPushButton, "trash").click()
        w.task_tabs[TRASH].click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            w._archive_action("delete", 1)
        self.assertEqual(len(w.archive.matches), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w._archive_action("delete", 1)
        self.db.initialize()
        self.assertFalse(self.repo.archived(TaskStatus.CANCELLED))
        self.assertEqual(w.stats_engine.get_today_stats().total_focus_seconds, 17)
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_failed_stop_keeps_tree_and_clock(self):
        w, panel, branch, leaf = self.tree()
        w._on_card_toggle(1)
        self.db.execute("""CREATE TRIGGER block_stop BEFORE INSERT ON task_history
                           BEGIN SELECT RAISE(ABORT, 'busy'); END""")
        w._on_card_stop(1)
        self.assertTrue(w.timer_engine._timers[1].isActive())
        self.assertEqual(w.board.roots(), self.repo.get_active())
        self.assertFalse(self.db.execute("SELECT * FROM released_branches").fetchall())

    def test_cross_day_restore_and_undo_order(self):
        from datetime import datetime, timedelta
        w = self.window()
        yesterday = datetime.now() - timedelta(days=1)
        with patch("src.core.task_manager.datetime") as clock:
            clock.now.return_value = yesterday
            w._timer_cards[2].stop_btn.click()
        w.board.toast.click()
        self.assertEqual([t.id for t in w.board.roots()], [1, 2])
        w.task_manager.resume_task(2)
        self.assertTrue(w.timer_engine._timers[2].isActive())
        w.timer_engine._on_tick(2)
        w._on_card_stop(2)
        self.assertEqual(w.stats_engine.get_today_stats().total_focus_seconds, 1)
        self.assertEqual(w.stats_engine.get_task_time_distribution(days=2)[0].total_seconds, 18)
        self.assertEqual(self.repo.archived_task(2).elapsed_seconds, 18)

    def test_archive_pagination_details_and_menu(self):
        from PyQt6.QtWidgets import QPlainTextEdit
        for i in range(25):
            self.repo.create(Task(f"星座观测 {i}", 300, 1, status=TaskStatus.CANCELLED,
                                  notes="北斗七星", elapsed_seconds=0))
        w = self.window()
        w.task_tabs[TaskStatus.CANCELLED].click()
        self.assertEqual(w.archive.offset, 20)
        w.archive.more.click()
        self.assertEqual(w.archive.offset, 25)
        self.assertTrue(w.archive.more.isHidden())
        w.task_search_input.setText("星座 24")
        self.assertEqual(len(w.archive.matches), 1)
        buttons = w.archive.rows.itemAt(0).widget().findChildren(QPushButton)
        content = []

        def inspect_details():
            dialog = QApplication.activeModalWidget()
            content.append(dialog.findChild(QPlainTextEdit).toPlainText())
            dialog.accept()

        QTimer.singleShot(15, inspect_details)
        next(b for b in buttons if b.text() == "详情").click()
        self.assertIn("北斗七星", content[0])
        menu = next(b.menu() for b in buttons if b.menu())
        next(a for a in menu.actions() if a.text() == "重新开始").trigger()
        self.assertEqual(w.board.roots()[0].name, "星座观测 24")
        self.assertEqual(w.timer_engine.running_count, 1)
        self.assertEqual(len(self.repo.archived(TaskStatus.CANCELLED)), 25)

    def test_archive_order_write_failure_rolls_back_restore_and_restart(self):
        w = self.window()
        w._on_card_stop(1)
        w.task_tabs[TaskStatus.CANCELLED].click()
        self.db.execute("""CREATE TRIGGER block_reorder BEFORE UPDATE OF display_order ON tasks
                           WHEN OLD.id=2 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
        for action in ("restore", "restart"):
            w._archive_action(action, 1)
            self.assertEqual([t.id for t in self.repo.get_active()], [2])
            self.assertEqual(list(w._timer_cards), [2])
            self.assertEqual(w.timer_engine.running_count, 0)
            self.assertEqual(self.repo.archived_task(1).elapsed_seconds, 17)
            self.assertFalse(self.db.connection.in_transaction)
        self.db.execute("DROP TRIGGER block_reorder")
        w._archive_action("restore", 1)
        self.assertEqual(w.board.roots(), self.repo.get_active())

    def test_trash_keeps_page_scroll_and_undo(self):
        for i in range(55):
            self.repo.create(Task("森林观测", 300, 1, status=TaskStatus.CANCELLED))
        w = self.window()
        w.task_tabs[TaskStatus.CANCELLED].click()
        w.archive.more.click()
        bar = w._main_scroll.verticalScrollBar()
        # Cocoa can defer the scroll range update until a later layout pass.
        for _ in range(50):
            if bar.maximum() >= 1400:
                break
            QTest.qWait(20)
        bar.setValue(1400)
        scroll = bar.value()
        self.assertEqual(scroll, 1400)
        row = w.archive.rows.itemAt(25).widget()
        key = w.archive.matches[25].id
        button = row.findChild(QPushButton, "trash")
        for _ in range(20):
            QTest.mouseMove(row, row.rect().center())
            QTest.qWait(20)
            if button.isVisible():
                break
        self.assertTrue(button.isVisible())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        QTest.qWait(150)
        self.assertEqual((bar.value(), w.archive.offset), (scroll, 40))
        self.assertEqual([t.id for t in self.repo.archived(TRASH)], [key])
        w.board.toast.click()
        self.assertFalse(self.repo.archived(TRASH))
        self.assertEqual(w.archive.matches[25].id, key)

    def test_trash_survives_restart_and_preserves_live_branch(self):
        w, panel, branch, leaf = self.tree()
        w._on_card_toggle(2)
        w._on_card_stop(1)
        w.task_tabs[TaskStatus.CANCELLED].click()
        w.archive.rows.itemAt(0).widget().findChild(QPushButton, "trash").click()
        with self.assertRaises(ValueError):
            w.task_manager.restore_task(1)
        self.assertTrue(w.timer_engine._timers[2].isActive())
        w.task_manager.save_timers()
        w.timer_engine.stop_all()
        w.hide()
        self.db.initialize()
        w = self.window()
        w.task_tabs[TRASH].click()
        w.task_search_input.setText("古地图")
        self.assertEqual([t.id for t in w.archive.matches], [1])
        row = w.archive.rows.itemAt(0).widget()
        next(b for b in row.findChildren(QPushButton) if b.text() == "还原").click()
        self.assertFalse(w.archive.matches)
        w._archive_action("restore", 1)
        self.assertEqual(w.timer_engine.get_task(2).parent_id, branch.id)
        self.assertTrue(w.timer_engine._timers[2].isActive())
        self.assertEqual(w.stats_engine.get_today_stats().total_focus_seconds, 17)

    def test_completed_trash_restore_and_failed_purge(self):
        w = self.window()
        w.board.complete(w.board.roots()[0], True)
        w._on_card_stop(1)
        w.task_tabs[TaskStatus.COMPLETED].click()
        w._archive_action("trash", 1)
        self.assertFalse(w.archive.matches)
        self.assertFalse(self.repo.get_by_status(TaskStatus.COMPLETED))
        self.assertFalse(self.repo.get_today_completed())
        self.repo.set_trashed(1, False)
        self.assertTrue(self.repo.archived_task(1).done)
        self.repo.set_trashed(1, True)
        self.db.execute("""CREATE TRIGGER block_purge BEFORE INSERT ON hidden_tasks
                           BEGIN SELECT RAISE(ABORT, 'busy'); END""")
        w.task_tabs[TRASH].click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w._archive_action("delete", 1)
        self.assertEqual([t.id for t in self.repo.archived(TRASH)], [1])
        self.assertEqual(w.stats_engine.get_today_stats().completed_tasks, 1)
        with self.assertRaises(ValueError):
            self.repo.set_trashed(2, True)

    def test_archive_trash_hover_color_and_stable_layout(self):
        w = self.window()
        w.raise_()
        w.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(w, 2000))
        w._on_card_stop(1)
        w.board.complete(w.board.roots()[0], True)
        w._on_card_stop(2)

        def hover(widget):
            for _ in range(10):
                QTest.mouseMove(widget, widget.rect().center())
                QTest.qWait(25)
                if widget.underMouse():
                    break
            self.assertTrue(widget.underMouse())

        def has_red_icon(button):
            image = button.grab().toImage()
            return any(image.pixelColor(x, y).red() - image.pixelColor(x, y).green() > 100
                       for y in range(image.height()) for x in range(image.width()))

        for status in (TaskStatus.CANCELLED, TaskStatus.COMPLETED):
            w.task_tabs[status].click()
            QTest.qWait(50)
            hover(w.task_search_input)
            row = w.archive.rows.itemAt(0).widget()
            button = row.findChild(QPushButton, "trash")
            self.assertTrue(button.isVisible())
            details = next(b for b in row.findChildren(QPushButton) if b.text() == "详情")
            before = row.geometry(), details.geometry()
            for _ in range(2):
                hover(details)
                self.assertTrue(button.isVisible())
                self.assertFalse(has_red_icon(button))
                self.assertEqual(button.palette().buttonText().color().name(), "#8e8e93")
                hover(button)
                self.assertTrue(has_red_icon(button))
                self.assertEqual((row.geometry(), details.geometry()), before)
                hover(w.task_search_input)
                self.assertTrue(button.isVisible())
                self.assertEqual((row.geometry(), details.geometry()), before)
                self.assertFalse(has_red_icon(button))
                w._toggle_theme()

    def test_archive_trash_double_click_does_not_delete_next_row(self):
        w = self.window()
        w._on_card_stop(1)
        w._on_card_stop(2)
        w.task_tabs[TaskStatus.CANCELLED].click()
        QTest.qWait(50)

        def click_first():
            row = w.archive.rows.itemAt(0).widget()
            button = row.findChild(QPushButton, "trash")
            QTest.mouseMove(row, row.rect().center())
            QTest.qWait(25)
            QTest.mouseMove(button, button.rect().center())
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            QTest.qWait(30)

        click_first()
        click_first()
        self.assertEqual([t.id for t in self.repo.archived(TRASH)], [2])
        self.assertEqual([t.id for t in w.archive.matches], [1])
        QTest.qWait(QApplication.doubleClickInterval() + 10)
        click_first()
        self.assertEqual([t.id for t in self.repo.archived(TRASH)], [1, 2])
        w.board.toast.click()
        self.assertEqual([t.id for t in w.archive.matches], [1])

    def test_undo_trash_restores_last_partial_page(self):
        for i in range(41):
            self.repo.create(Task(f"林地观测 {i}", 300, 1, status=TaskStatus.CANCELLED))
        w = self.window()
        archive = w.archive
        w.task_tabs[TaskStatus.CANCELLED].click()
        archive.more.click()
        archive.more.click()
        last = archive.matches[-1]
        archive.rows.itemAt(40).widget().trash.click()
        self.assertEqual(archive.offset, 40)
        w.board.toast.click()
        self.assertEqual(archive.offset, 41)
        self.assertEqual(archive.rows.itemAt(40).widget().task.id, last.id)
        self.assertTrue(archive.more.isHidden())
        w.task_search_input.setText("林地")
        self.assertEqual(archive.offset, 20)
