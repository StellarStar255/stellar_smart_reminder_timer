"""Two-level board operations. Positions are gaps in the unfiltered sibling list."""

from dataclasses import dataclass, replace

from src.models import TaskStatus


PROMOTED_SECONDS = 20 * 60


@dataclass(frozen=True)
class Move:
    task_id: int
    parent_id: int | None
    index: int
    restore_plain: bool = False


class TaskMoves:
    def __init__(self, repository, engine):
        self.repo = repository
        self.engine = engine
        self.history = []

    def move(self, roots, move, *, undo=False):
        parents = {task.id: task for task in roots}
        groups = {None: list(roots), **{t.id: list(t.subtasks) for t in roots}}
        tasks = {t.id: t for group in groups.values() for t in group}
        task = tasks.get(move.task_id)
        dest = move.parent_id
        if not task or dest not in groups or dest == task.id:
            raise ValueError("任务位置已变化，请重新拖动")
        if dest is not None and task.subtasks:
            raise ValueError("该任务包含子任务，请先移出子任务")
        if dest is not None and parents[dest].done:
            raise ValueError("不能添加到已完成的任务")
        source = task.parent_id
        old = groups[source].index(task)
        index = move.index
        if not undo and source == dest and old < index:
            index -= 1
        if source == dest and old == index:
            return None
        groups[source].pop(old)
        groups[dest].insert(max(0, index), task)

        # Stage changes on copies. Even a failed COMMIT must leave live timers intact.
        changed = {}
        for parent in {source, dest}:
            for order, item in enumerate(groups[parent]):
                if item.display_order != order or item is task:
                    changed[item.id] = replace(item, display_order=order, parent_id=parent)
        moved = changed[task.id]
        promoted = task.checklist_only and dest is None
        if promoted:
            moved.checklist_only = False
            moved.category_id = parents[source].category_id
            moved.duration_seconds = PROMOTED_SECONDS
            if not task.done:
                moved.status = TaskStatus.PAUSED
        if (move.restore_plain and dest is not None and not task.started_at
                and not task.elapsed_seconds and task.duration_seconds == PROMOTED_SECONDS
                and task.category_id == parents[dest].category_id):
            moved.checklist_only = True
            moved.duration_seconds = 0
            if not task.done:
                moved.status = TaskStatus.PENDING
        moved.pinned = moved.done and dest is None
        with self.repo.db.connection:
            for item in changed.values():
                self.repo.write(item)
        for key, item in changed.items():
            vars(tasks[key]).update(vars(item))
        for parent in {source, dest} - {None}:
            parents[parent].subtasks = groups[parent]
        if promoted:
            self.engine.add_task(task)
        elif moved.checklist_only and self.engine.get_task(task.id):
            self.engine.remove_task(task.id)
        if not undo:
            self.history.append(Move(task.id, source, old, promoted))
            self.history = self.history[-100:]
        return groups[None]

    def undo(self, roots):
        if not self.history:
            return None
        result = self.move(roots, self.history[-1], undo=True)
        self.history.pop()
        return result
