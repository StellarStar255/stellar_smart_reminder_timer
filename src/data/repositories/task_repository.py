"""Task data repository."""

from typing import List, Optional
from datetime import datetime, date

from src.models import Task, TaskStatus
from src.data.database import Database


class TaskRepository:
    """Repository for task data operations."""

    def __init__(self, db: Database):
        self.db = db

    def create(self, task: Task) -> Task:
        with self.db.connection:
            task.display_order = self.db.execute(
                """SELECT COALESCE(MAX(display_order), -1)+1 FROM tasks
                   WHERE parent_id IS NULL AND (status IN ('running','paused') OR pinned)"""
            ).fetchone()[0]
            self.write(task)
            for child in task.subtasks:
                child.parent_id = task.id
                self.write(child)
        return task

    def write(self, task: Task):
        """Save one row inside the caller's transaction. Never rewrite descendants."""
        values = task.to_dict()
        del values["subtasks"], values["id"]
        if task.id is None:
            fields = ", ".join(values)
            params = ", ".join(":" + key for key in values)
            task.id = self.db.execute(
                f"INSERT INTO tasks ({fields}) VALUES ({params})", values).lastrowid
        else:
            fields = ", ".join(f"{key}=:{key}" for key in values)
            if not self.db.execute(f"UPDATE tasks SET {fields} WHERE id=:id",
                                   dict(values, id=task.id)).rowcount:
                raise ValueError("任务已不存在")

    def update(self, task: Task):
        with self.db.connection:
            self.write(task)

    def save_items(self, task):
        with self.db.connection:
            existing = {row[0] for row in self.db.execute(
                "SELECT id FROM tasks WHERE parent_id=? AND checklist_only", (task.id,))}
            for index, item in enumerate(task.subtasks):
                item.display_order = index
                self.write(item)
                existing.discard(item.id)
            for removed in existing:
                self.db.execute("DELETE FROM tasks WHERE id=?", (removed,))

    def delete(self, task_id: int):
        """Delete a task."""
        with self.db.connection:
            self.db.execute("DELETE FROM tasks WHERE parent_id=? AND checklist_only", (task_id,))
            self.db.execute("DELETE FROM tasks WHERE id=?", (task_id,))

    def get_by_id(self, task_id: int) -> Optional[Task]:
        """Get task by ID."""
        cursor = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,))
        row = cursor.fetchone()
        if row:
            return self._row_to_task(row)
        return None

    def get_all(self) -> List[Task]:
        """Get all tasks."""
        cursor = self.db.execute("SELECT * FROM tasks WHERE parent_id IS NULL ORDER BY created_at DESC")
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_active(self) -> List[Task]:
        """Get all active tasks (running or paused), ordered by display_order."""
        cursor = self.db.execute(
            "SELECT * FROM tasks WHERE parent_id IS NULL AND (status IN (?, ?) OR pinned) ORDER BY display_order, id",
            (TaskStatus.RUNNING.value, TaskStatus.PAUSED.value)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_by_category(self, category_id: int) -> List[Task]:
        """Get tasks by category."""
        cursor = self.db.execute(
            "SELECT * FROM tasks WHERE parent_id IS NULL AND category_id=? ORDER BY created_at DESC",
            (category_id,)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_by_status(self, status: TaskStatus) -> List[Task]:
        """Get tasks by status."""
        cursor = self.db.execute(
            "SELECT * FROM tasks WHERE parent_id IS NULL AND status=? ORDER BY created_at DESC",
            (status.value,)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_today_completed(self) -> List[Task]:
        """Get tasks completed today."""
        today = date.today().isoformat()
        cursor = self.db.execute(
            """SELECT * FROM tasks
               WHERE status=? AND date(completed_at)=?
               ORDER BY completed_at DESC""",
            (TaskStatus.COMPLETED.value, today)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_completed_between(self, start_date: date, end_date: date) -> List[Task]:
        """Get tasks completed between two dates."""
        cursor = self.db.execute(
            """SELECT * FROM tasks
               WHERE status=? AND date(completed_at) BETWEEN ? AND ?
               ORDER BY completed_at DESC""",
            (TaskStatus.COMPLETED.value, start_date.isoformat(), end_date.isoformat())
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def record_completion(self, task: Task):
        """Record task completion in history."""
        today = date.today().isoformat()
        self.db.execute(
            """INSERT INTO task_history (task_id, category_id, duration_seconds,
               elapsed_seconds, completed_at, date)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (task.id, task.category_id, task.duration_seconds,
             task.elapsed_seconds, task.completed_at.isoformat(), today)
        )

        # Update daily stats
        self.db.execute(
            """INSERT INTO daily_stats (date, total_tasks, completed_tasks, total_focus_seconds)
               VALUES (?, 0, 1, ?)
               ON CONFLICT(date) DO UPDATE SET
               completed_tasks = completed_tasks + 1,
               total_focus_seconds = total_focus_seconds + ?""",
            (today, task.elapsed_seconds, task.elapsed_seconds)
        )
        self.db.commit()

    def record_stop(self, task: Task):
        """Record a manually-stopped task's focus time in history.

        Unlike record_completion, the elapsed time counts toward history and
        daily focus stats, but the completed-task counter is left untouched
        (the task wasn't finished).
        """
        if task.elapsed_seconds <= 0:
            return
        today = date.today().isoformat()
        ended_at = (task.completed_at or datetime.now()).isoformat()
        self.db.execute(
            """INSERT INTO task_history (task_id, category_id, duration_seconds,
               elapsed_seconds, completed_at, date)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (task.id, task.category_id, task.duration_seconds,
             task.elapsed_seconds, ended_at, today)
        )

        self.db.execute(
            """INSERT INTO daily_stats (date, total_tasks, completed_tasks, total_focus_seconds)
               VALUES (?, 0, 0, ?)
               ON CONFLICT(date) DO UPDATE SET
               total_focus_seconds = total_focus_seconds + ?""",
            (today, task.elapsed_seconds, task.elapsed_seconds)
        )
        self.db.commit()

    def update_display_orders(self, order_mapping: list):
        """Batch update display_order for multiple tasks.

        Args:
            order_mapping: list of (display_order, task_id) tuples
        """
        self.db.executemany(
            "UPDATE tasks SET display_order = ? WHERE id = ?",
            order_mapping
        )
        self.db.commit()

    def _row_to_task(self, row) -> Task:
        """Convert database row to Task object."""
        data = dict(row)
        data["notes"] = data["notes"] or ""
        data["subtasks"] = []
        task = Task.from_dict(data)
        if task.parent_id is None:
            task.subtasks = [self._row_to_task(child) for child in self.db.execute(
                "SELECT * FROM tasks WHERE parent_id=? ORDER BY display_order, id", (task.id,))]
        return task
