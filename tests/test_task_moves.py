import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.core.task_moves import Move, TaskMoves
from src.core.timer_engine import TimerEngine
from src.data.database import Database
from src.data.repositories import TaskRepository
from src.models import Task, TaskStatus


class TaskHierarchyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.db = Database(str(self.path / "board.db"))
        self.addCleanup(self.db.close)
        self.db.initialize()
        self.repo = TaskRepository(self.db)
        for name in ["山顶", "码头", "森林"]:
            self.repo.create(Task(name, 240, 1, status=TaskStatus.PAUSED, notes="地图"))
        self.moves = TaskMoves(self.repo, TimerEngine())

    def legacy(self, value):
        with self.db.connection:
            self.db.execute("DROP INDEX task_children")
            for column in ("parent_id", "checklist_only", "pinned"):
                self.db.execute("ALTER TABLE tasks DROP COLUMN " + column)
            self.db.execute("UPDATE tasks SET subtasks=? WHERE id=1", (value,))

    def test_migrate_once_and_verify_backup(self):
        raw = json.dumps([dict(name="河流", done=True), dict(name="河流", done=False)])
        self.legacy(raw)
        self.db.initialize()
        self.db.initialize()
        backup, = self.path.glob("*.bak")
        original = sqlite3.connect(backup)
        self.addCleanup(original.close)
        self.assertEqual(original.execute("SELECT subtasks FROM tasks WHERE id=1").fetchone()[0], raw)
        first, second = self.repo.get_by_id(1).subtasks
        self.assertNotEqual(first.id, second.id)
        self.assertTrue(first.done and not second.done)
        self.assertEqual(first.parent_id, 1)
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_invalid_migration_rolls_back_schema_and_data(self):
        self.legacy("[")
        with self.assertRaises(ValueError):
            self.db.initialize()
        self.assertNotIn("parent_id", [r[1] for r in self.db.execute("PRAGMA table_info(tasks)")])
        self.assertEqual(self.db.execute("SELECT subtasks FROM tasks WHERE id=1").fetchone()[0], "[")

    def test_100_moves_restart_and_reverse(self):
        roots = self.repo.get_active()
        for i in range(100):
            roots = self.moves.move(roots, Move(3, (1, 2, None)[i % 3], 0))
            self.db.close()
            self.assertEqual(roots, self.repo.get_active())
        for _ in range(100):
            roots = self.moves.undo(roots)
        self.assertEqual([t.id for t in roots], [1, 2, 3])
        self.assertEqual(roots, self.repo.get_active())
        self.assertEqual(self.db.execute("SELECT count(*) FROM tasks").fetchone()[0], 3)

    def test_reject_cycles_and_nested_parents(self):
        roots = self.moves.move(self.repo.get_active(), Move(3, 1, 0))
        for move in [Move(1, 1, 0), Move(1, 2, 0), Move(1, 3, 0), Move(2, 3, 0)]:
            with self.assertRaises(ValueError):
                self.moves.move(roots, move)
        self.assertEqual(roots, self.repo.get_active())
