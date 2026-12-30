"""Task lifecycle management."""

from typing import List, Optional
from dataclasses import replace
from datetime import datetime

from PyQt6.QtCore import QObject, pyqtSignal

from src.models import Task, TaskStatus, Preset
from src.data.database import Database
from src.data.repositories import TaskRepository, CategoryRepository, PresetRepository
from src.core.timer_engine import TimerEngine
from src.core.task_moves import PROMOTED_SECONDS


class TaskManager(QObject):
    """Manages task lifecycle and coordinates with timer engine."""

    # Signals
    task_created = pyqtSignal(object)  # Task
    task_updated = pyqtSignal(object)  # Task
    task_deleted = pyqtSignal(int)  # task_id
    task_completed = pyqtSignal(object)  # Task

    def __init__(self, db: Database, timer_engine: TimerEngine, parent=None):
        super().__init__(parent)
        self.db = db
        self.timer_engine = timer_engine

        self.task_repo = TaskRepository(db)
        self.category_repo = CategoryRepository(db)
        self.preset_repo = PresetRepository(db)

        # Connect timer engine signals
        self.timer_engine.task_completed.connect(self._on_timer_completed)
        self.timer_engine.tick.connect(self._on_timer_tick)

    def create_task(self, name: str, duration_seconds: int, category_id: int,
                    notes: str = "") -> Task:
        """Create a new task."""
        task = Task(
            name=name,
            duration_seconds=duration_seconds,
            category_id=category_id,
            notes=notes,
        )
        task = self.task_repo.create(task)
        self.timer_engine.add_task(task)
        self.task_created.emit(task)
        return task

    def create_from_preset(self, preset: Preset, name: Optional[str] = None) -> Task:
        """Create a task from a preset."""
        task_name = name or preset.name
        task = self.create_task(
            name=task_name,
            duration_seconds=preset.duration_seconds,
            category_id=preset.category_id,
        )
        # Increment preset usage
        self.preset_repo.increment_use_count(preset.id)
        return task

    def start_task(self, task_id: int):
        """Start a task timer."""
        self.timer_engine.start(task_id)
        task = self.timer_engine.get_task(task_id)
        if task:
            self.task_repo.update(task)
            self.task_updated.emit(task)

    def pause_task(self, task_id: int):
        """Pause a task timer."""
        self.timer_engine.pause(task_id)
        task = self.timer_engine.get_task(task_id)
        if task:
            self.task_repo.update(task)
            self.task_updated.emit(task)

    def resume_task(self, task_id: int):
        """Resume a paused task."""
        self.timer_engine.resume(task_id)
        task = self.timer_engine.get_task(task_id)
        if task:
            self.task_repo.update(task)
            self.task_updated.emit(task)

    def stop_task(self, task_id: int):
        """Stop a task timer, recording accumulated focus time in history."""
        task = self.timer_engine.get_task(task_id)
        was_active = task is not None and task.is_active
        self.timer_engine.stop(task_id)
        if not task:
            return
        # Only a stop that actually cancelled an active timer gets recorded,
        # so repeated stops can't double-count the elapsed time.
        if was_active and task.status == TaskStatus.CANCELLED:
            task.completed_at = datetime.now()
            self.task_repo.record_stop(task)
        self.task_repo.update(task)
        self.task_updated.emit(task)

    def toggle_task(self, task_id: int):
        """Toggle task between running and paused."""
        self.timer_engine.toggle(task_id)
        task = self.timer_engine.get_task(task_id)
        if task:
            self.task_repo.update(task)
            self.task_updated.emit(task)

    def delete_task(self, task_id: int):
        """Delete a task."""
        task = self.timer_engine.get_task(task_id)
        if task and task.parent_id is not None:
            raise ValueError("请先将计时子任务移为独立任务")
        if task:
            self.release_timers(task)
        self.task_repo.delete(task_id)
        self.timer_engine.remove_task(task_id)
        self.task_deleted.emit(task_id)

    def get_task(self, task_id: int) -> Optional[Task]:
        """Get a task by ID."""
        return self.timer_engine.get_task(task_id)

    def get_active_tasks(self) -> List[Task]:
        """Get all active tasks."""
        return self.timer_engine.active_tasks

    def get_all_tasks(self) -> List[Task]:
        """Get all tasks from database."""
        return self.task_repo.get_all()

    def get_tasks_by_category(self, category_id: int) -> List[Task]:
        """Get tasks by category."""
        return self.task_repo.get_by_category(category_id)

    def get_today_completed(self) -> List[Task]:
        """Get tasks completed today."""
        return self.task_repo.get_today_completed()

    def load_active_tasks(self):
        """Resume previously running timers without counting time outside the app."""
        # Recover a branch if the app quit while its root's alarm was open.
        for row in self.db.execute("""
                WITH RECURSIVE ancestors(id,parent_id) AS (
                    SELECT id,parent_id FROM tasks WHERE status IN ('running','paused')
                    UNION
                    SELECT t.id,t.parent_id FROM tasks t JOIN ancestors a ON t.id=a.parent_id
                )
                SELECT t.id FROM ancestors a JOIN tasks t ON t.id=a.id
                WHERE t.parent_id IS NULL AND t.status IN ('completed','cancelled') AND NOT t.pinned
                """).fetchall():
            self.release_timers(self.task_repo.get_by_id(row[0]))
        active_tasks = self.task_repo.get_active()
        for root in active_tasks:
            for task in root.walk():
                if task.checklist_only:
                    continue
                self.timer_engine.add_task(task)
                if task.status == TaskStatus.RUNNING:
                    task.status = TaskStatus.PAUSED
                    self.timer_engine.start(task.id)

        return active_tasks

    def save_timers(self):
        with self.db.connection:
            for task in self.timer_engine.active_tasks:
                self.task_repo.write(task)

    def release_timers(self, parent):
        """Keep independent timers accessible after their parent leaves the board."""
        timers = [child for child in parent.subtasks
                  if any(not node.checklist_only for node in child.walk())]
        if not timers:
            return []
        changes = []
        with self.db.connection:
            order = self.db.execute("""SELECT COALESCE(MAX(display_order),-1)+1 FROM tasks
                WHERE parent_id IS NULL AND (status IN ('running','paused') OR pinned)""").fetchone()[0]
            for i, item in enumerate(timers):
                copy = replace(item, parent_id=None, display_order=order+i, pinned=item.done)
                if item.checklist_only:
                    copy.checklist_only = False
                    copy.duration_seconds = PROMOTED_SECONDS
                    copy.status = TaskStatus.COMPLETED if item.done else TaskStatus.PAUSED
                self.task_repo.write(copy)
                changes.append((item, copy))
        for item, copy in changes:
            vars(item).update(vars(copy))
            self.timer_engine.add_task(item)
        released = {t.id for t in timers}
        parent.subtasks = [t for t in parent.subtasks if t.id not in released]
        return timers

    def next_interval(self, task, parent):
        """Transfer live branches without duplicating timers or changing their IDs."""
        new = Task(task.name, task.duration_seconds, task.category_id, notes=task.notes,
                   parent_id=task.parent_id, display_order=task.display_order,
                   status=TaskStatus.PAUSED)
        snapshots = []
        with self.db.connection:
            self.task_repo.write(new)
            self.task_repo.write(replace(task, parent_id=None))
            for child in task.subtasks:
                self.task_repo.write(replace(child, parent_id=new.id))
            # Save a separate checklist snapshot on the historical interval.
            pairs = [(task, snapshots, task.id)]
            while pairs:
                original, children, key = pairs.pop()
                for node in original.subtasks:
                    if node.checklist_only:
                        clone = replace(node, id=None, parent_id=key, subtasks=[])
                        self.task_repo.write(clone)
                        children.append(clone)
                        pairs.append((node, clone.subtasks, clone.id))
        if parent:
            parent.subtasks[parent.subtasks.index(task)] = new
        new.subtasks, task.subtasks = task.subtasks, snapshots
        for child in new.subtasks:
            child.parent_id = new.id
        task.parent_id = None
        self.timer_engine.add_task(new)
        self.start_task(new.id)
        return new

    def _on_timer_completed(self, task_id: int):
        """Handle timer completion."""
        task = self.timer_engine.get_task(task_id)
        if task:
            self.task_repo.update(task)
            self.task_repo.record_completion(task)
            self.task_completed.emit(task)

    def _on_timer_tick(self, task_id: int):
        """Handle timer tick - periodic save."""
        task = self.timer_engine.get_task(task_id)
        if task and task.elapsed_seconds % 30 == 0:  # Save every 30 seconds
            self.task_repo.update(task)
