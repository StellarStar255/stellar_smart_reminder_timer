"""Task data repository."""

from typing import List, Optional
from datetime import date

from src.models import Task, TaskStatus
from src.data.database import Database


TRASH = "trash"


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
            self.write_descendants(task)
        return task

    def write(self, task: Task):
        """Save one row inside the caller's transaction. Never rewrite descendants."""
        values = task.to_dict(children=False)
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
            # A later move, stop or completion supersedes any prior owner.
            if (not task.checklist_only and (task.parent_id is not None
                    or task.status == TaskStatus.CANCELLED or (task.done and not task.pinned))):
                self.db.execute("DELETE FROM released_branches WHERE child=?", (task.id,))

    def update(self, task: Task):
        with self.db.connection:
            self.write(task)

    def write_descendants(self, root):
        for parent in root.walk():
            for index, child in enumerate(parent.subtasks):
                child.parent_id = parent.id
                child.display_order = index
                self.write(child)

    def save_items(self, task):
        with self.db.connection:
            existing = {row[0] for row in self.db.execute(
                "SELECT id FROM tasks WHERE parent_id=? AND checklist_only", (task.id,))}
            self.write_descendants(task)
            existing.difference_update(item.id for item in task.subtasks)
            for removed in existing:
                self.db.execute("DELETE FROM tasks WHERE id=?", (removed,))

    def delete(self, task_id: int):
        """Delete a task."""
        with self.db.connection:
            root = self.get_by_id(task_id)
            if root:
                for node in reversed(list(root.walk())[1:]):
                    if not node.checklist_only:
                        raise ValueError("请先移出计时任务")
                    self.db.execute("DELETE FROM tasks WHERE id=?", (node.id,))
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
        cursor = self.db.execute("""SELECT * FROM tasks WHERE parent_id IS NULL
            AND id NOT IN (SELECT task_id FROM hidden_tasks UNION ALL SELECT task_id FROM task_trash)
            ORDER BY created_at DESC""")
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
            """SELECT * FROM tasks WHERE parent_id IS NULL AND category_id=?
               AND id NOT IN (SELECT task_id FROM hidden_tasks UNION ALL SELECT task_id FROM task_trash)
               ORDER BY created_at DESC""",
            (category_id,)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_by_status(self, status: TaskStatus) -> List[Task]:
        """Get tasks by status."""
        cursor = self.db.execute(
            """SELECT * FROM tasks WHERE parent_id IS NULL AND status=?
               AND id NOT IN (SELECT task_id FROM hidden_tasks UNION ALL SELECT task_id FROM task_trash)
               ORDER BY created_at DESC""",
            (status.value,)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_today_completed(self) -> List[Task]:
        """Get tasks completed today."""
        today = date.today().isoformat()
        cursor = self.db.execute(
            """SELECT * FROM tasks
               WHERE id NOT IN (SELECT task_id FROM hidden_tasks UNION ALL SELECT task_id FROM task_trash)
                 AND status=? AND date(completed_at)=?
               ORDER BY completed_at DESC""",
            (TaskStatus.COMPLETED.value, today)
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def get_completed_between(self, start_date: date, end_date: date) -> List[Task]:
        """Get tasks completed between two dates."""
        cursor = self.db.execute(
            """SELECT * FROM tasks
               WHERE id NOT IN (SELECT task_id FROM hidden_tasks UNION ALL SELECT task_id FROM task_trash)
                 AND status=? AND date(completed_at) BETWEEN ? AND ?
               ORDER BY completed_at DESC""",
            (TaskStatus.COMPLETED.value, start_date.isoformat(), end_date.isoformat())
        )
        return [self._row_to_task(row) for row in cursor.fetchall()]

    def record_interval(self, task: Task):
        """Write only new focus time, in the transaction saving this task."""
        recorded = self.db.execute(
            "SELECT COALESCE(SUM(elapsed_seconds),0) FROM task_history WHERE task_id=?",
            (task.id,)).fetchone()[0]
        seconds = max(0, task.elapsed_seconds - recorded)
        if not seconds and not task.done:
            return
        day = task.completed_at.date().isoformat()
        self.db.execute(
            """INSERT INTO task_history (task_id, category_id, duration_seconds,
               elapsed_seconds, completed_at, date) VALUES (?, ?, ?, ?, ?, ?)""",
            (task.id, task.category_id, task.duration_seconds, seconds,
             task.completed_at.isoformat(), day))
        self.db.execute(
            """INSERT INTO daily_stats (date, total_tasks, completed_tasks, total_focus_seconds)
               VALUES (?, 0, ?, ?)
               ON CONFLICT(date) DO UPDATE SET
               completed_tasks = completed_tasks + excluded.completed_tasks,
               total_focus_seconds = total_focus_seconds + excluded.total_focus_seconds""",
            (day, int(task.done), seconds))

    def archived(self, status):
        """Load a tab in one query, including attached checklists and live links."""
        state = None if status == TRASH else status.value
        rows = self.db.execute("""
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM tasks WHERE parent_id IS NULL AND NOT pinned
                  AND status IN ('completed','cancelled')
                  AND id NOT IN (SELECT task_id FROM hidden_tasks)
                  AND ((? IS NULL AND id IN (SELECT task_id FROM task_trash))
                       OR (status=? AND id NOT IN (SELECT task_id FROM task_trash)))
                UNION SELECT t.id FROM tasks t JOIN tree ON t.parent_id=tree.id
                UNION SELECT r.child FROM released_branches r JOIN tree ON r.owner=tree.id
            )
            SELECT t.*, r.owner, r.position, bin.sequence FROM tree JOIN tasks t ON tree.id=t.id
            LEFT JOIN task_trash bin ON bin.task_id=t.id
            LEFT JOIN released_branches r ON r.child=t.id AND r.owner IN (SELECT id FROM tree)
            ORDER BY COALESCE(r.position,t.display_order), t.id
        """, (state, state)).fetchall()
        nodes = {row["id"]: self._node(row) for row in rows}
        roots = []
        for row in rows:
            node = nodes[row["id"]]
            parent = node.parent_id or row["owner"]
            if parent:
                nodes[parent].subtasks.append(node)
            else:
                roots.append(node)
        if status == TRASH:
            order = {row["id"]: row["sequence"] for row in rows}
            return sorted(roots, key=lambda t: order[t.id], reverse=True)
        return sorted(roots, key=lambda t: (t.completed_at or t.started_at or t.created_at,
                                            t.id), reverse=True)

    def archived_task(self, key, *, trashed=False):
        row = self.db.execute("""SELECT * FROM tasks WHERE id=? AND parent_id IS NULL
            AND NOT pinned AND status IN ('completed','cancelled')
            AND id NOT IN (SELECT task_id FROM hidden_tasks)
            AND (id IN (SELECT task_id FROM task_trash))=?""", (key, trashed)).fetchone()
        if not row:
            raise ValueError("任务状态已改变，请重新选择")
        return self._row_to_task(row)

    def set_trashed(self, key, trashed):
        """Move a history entry without changing timers, checklists or focus totals."""
        with self.db.connection:
            task = self.archived_task(key, trashed=not trashed)
            if trashed:
                self.db.execute("INSERT INTO task_trash(task_id) VALUES (?)", (key,))
            else:
                self.db.execute("DELETE FROM task_trash WHERE task_id=?", (key,))
        return task.status

    def delete_archived(self, key):
        with self.db.connection:
            task = self.archived_task(key, trashed=True)
            self.db.execute("DELETE FROM task_trash WHERE task_id=?", (key,))
            self.db.execute("DELETE FROM released_branches WHERE owner=?", (key,))
            for item in reversed(list(task.walk())):
                self.remove_or_hide(item.id)

    def remove_or_hide(self, key):
        # Keep the identity needed by the statistics charts.
        if self.db.execute("SELECT 1 FROM task_history WHERE task_id=?", (key,)).fetchone():
            self.db.execute("INSERT OR IGNORE INTO hidden_tasks VALUES (?)", (key,))
            self.db.execute("DELETE FROM released_branches WHERE child=? OR owner=?", (key, key))
            self.db.execute("""UPDATE tasks SET parent_id=NULL,pinned=0,notes='',
                status=CASE WHEN status='completed' THEN status ELSE 'cancelled' END
                WHERE id=?""", (key,))
        else:
            self.db.execute("DELETE FROM tasks WHERE id=?", (key,))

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

    @staticmethod
    def _node(row):
        return Task.from_dict(dict(row, notes=row["notes"] or "", subtasks=[]))

    def _row_to_task(self, row) -> Task:
        root = self._node(row)
        nodes = {root.id: root}
        rows = self.db.execute("""
            WITH RECURSIVE branch(id) AS (
                SELECT ?
                UNION
                SELECT t.id FROM tasks t JOIN branch b ON t.parent_id=b.id
            )
            SELECT t.* FROM tasks t JOIN branch b ON t.id=b.id
            WHERE t.id != ? ORDER BY t.display_order, t.id
        """, (root.id, root.id))
        children = [self._node(child) for child in rows]
        nodes.update((child.id, child) for child in children)
        for child in children:
            nodes[child.parent_id].subtasks.append(child)
        return root
