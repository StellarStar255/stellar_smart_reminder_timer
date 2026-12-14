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
