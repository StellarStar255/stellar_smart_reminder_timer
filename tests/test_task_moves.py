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

    def test_move_subtree_and_reject_cycles(self):
        roots = self.moves.move(self.repo.get_active(), Move(3, 1, 0))
        roots = self.moves.move(roots, Move(1, 2, 0))
        self.assertEqual([t.id for t in roots[0].walk()], [2, 1, 3])
        self.assertEqual([t.id for t in self.repo.get_by_id(1).walk()], [1, 3])
        for move in [Move(1, 1, 0), Move(1, 3, 0), Move(2, 3, 0)]:
            with self.assertRaises(ValueError):
                self.moves.move(roots, move)
        self.assertEqual(roots, self.repo.get_active())

    def test_deep_branch_move_delete_and_reopen(self):
        root = Task("天文图册", 60, 1, status=TaskStatus.PAUSED)
        parent = root
        for i in range(1100):
            child = parent.new_item(f"图层{i}", done=i == 1099)
            parent.subtasks.append(child)
            parent = child
        self.repo.create(root)
        self.db.close()
        roots = self.repo.get_active()
        roots = self.moves.move(roots, Move(root.id, 2, 0))
        branch = self.repo.get_by_id(2)
        self.assertEqual(len(list(branch.walk())), 1102)
        self.assertEqual(branch.counts()[2], (1, 1, 0))
        self.assertEqual(len(list(Task.from_dict(branch.to_dict()).walk())), 1102)
        with self.assertRaises(ValueError):
            self.moves.move(roots, Move(2, parent.id, 0))
        roots = self.moves.undo(roots)
        self.moves.delete(roots, roots[-1], keep=False)
        self.assertIsNone(self.repo.get_by_id(parent.id))
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_nested_delete_failure_is_atomic(self):
        roots = self.moves.move(self.repo.get_active(), Move(3, 2, 0))
        roots = self.moves.move(roots, Move(2, 1, 0))
        self.db.execute("""CREATE TRIGGER reject_delete BEFORE DELETE ON tasks
            WHEN OLD.id=2 BEGIN SELECT RAISE(ABORT, 'blocked'); END""")
        with self.assertRaises(sqlite3.Error):
            self.moves.delete(roots, roots[0].subtasks[0], keep=False)
        self.assertEqual(roots, self.repo.get_active())
        self.assertEqual([n.id for n in roots[0].walk()], [1, 2, 3])

    def test_promotion_through_plain_branch_and_reverse_category(self):
        roots = self.repo.get_active()
        first, second, third = roots
        second.category_id = 2
        self.repo.update(second)
        first.subtasks = [first.new_item("索引"), first.new_item("封面")]
        self.repo.save_items(first)
        branch, leaf = first.subtasks
        original = self.repo.get_active()
        roots = self.moves.move(roots, Move(branch.id, second.id, 0))
        roots = self.moves.move(roots, Move(leaf.id, branch.id, 0))
        roots = self.moves.move(roots, Move(leaf.id, None, 1))
        self.assertEqual(leaf.category_id, second.category_id)
        for _ in range(3):
            roots = self.moves.undo(roots)
        self.assertEqual(roots, original)
        self.assertEqual(self.repo.get_active(), original)
