import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

from src.data.database import Database
from src.data.repositories import TaskRepository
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

        def choose_add():
            menu = self.app.activePopupWidget()
            action = next((a for a in menu.actions() if a.text() == "添加子任务"), None)
            if not action:
                menu.close()
                return
            menu.setActiveAction(action)
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, choose_add)
        card._show_context_menu(card.rect().center())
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
        new = window._timer_cards[3]
        self.assertEqual(new.task.status, TaskStatus.RUNNING)
        self.assertEqual(new.toggle_btn.text(), "暂停")
        self.assertEqual(new.task.subtasks, card.task.subtasks)
        self.assertEqual(self.repo.get_by_id(3).subtasks, card.task.subtasks)
        new.checklist.findChildren(QPushButton, "check")[0].click()
        self.assertTrue(card.task.subtasks[0].done)
        self.assertTrue(self.repo.get_by_id(1).subtasks[0].done)
        window._on_card_stop(3)
        self.assertEqual(self.db.execute("SELECT SUM(elapsed_seconds) FROM task_history").fetchone()[0], 18)

    def test_hover_add_only_for_empty_collapsed_checklist(self):
        window = self.window()
        window.resize(1100, 960)
        for mode in ("card", "list"):
            if window._view_mode != mode:
                window._toggle_view_mode()
            QTest.qWait(50)
            card = window._timer_cards[1]
            panel = card.checklist
            outside = window.task_search_input

            def hover(widget):
                QTest.mouseMove(widget, widget.rect().center())
                QTest.qWait(40)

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
