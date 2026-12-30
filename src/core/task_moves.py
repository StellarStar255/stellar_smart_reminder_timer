"""Tree operations. Positions are gaps in the unfiltered sibling list."""

from dataclasses import dataclass, replace

from src.models import TaskStatus


PROMOTED_SECONDS = 20 * 60


def as_timer(item, owner):
    """Plain checklist items inherit the nearest timer's category on conversion."""
    if not item.checklist_only:
        return item
    return replace(item, checklist_only=False, category_id=owner.category_id,
                   duration_seconds=PROMOTED_SECONDS,
                   status=TaskStatus.COMPLETED if item.done else TaskStatus.PAUSED)


def timer_owner(tasks, item):
    while item.checklist_only:
        item = tasks[item.parent_id]
    return item


@dataclass(frozen=True)
class Move:
    task_id: int
    parent_id: int | None
    index: int
    promotion_categories: tuple[int, int] | None = None  # original, inherited


class TaskMoves:
    def __init__(self, repository, engine):
        self.repo = repository
        self.engine = engine
        self.history = []

    def move(self, roots, move, *, undo=False):
        tasks = {node.id: node for root in roots for node in root.walk()}
        task = tasks.get(move.task_id)
        dest = move.parent_id
        if not task or (dest is not None and dest not in tasks):
            raise ValueError("任务位置已变化，请重新拖动")
        if dest is not None and any(node.id == dest for node in task.walk()):
            raise ValueError("不能移入自身或自己的子任务")
        source = task.parent_id
        groups = {key: list(roots if key is None else tasks[key].subtasks)
                  for key in {source, dest}}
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
        categories = None
        if promoted:
            moved = changed[task.id] = as_timer(moved, timer_owner(tasks, tasks[source]))
            categories = (task.category_id, moved.category_id)
        if (move.promotion_categories and dest is not None and not task.started_at
                and not task.elapsed_seconds and task.duration_seconds == PROMOTED_SECONDS
                and task.category_id == move.promotion_categories[1]):
            moved.category_id = move.promotion_categories[0]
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
            tasks[parent].subtasks = groups[parent]
        if promoted:
            self.engine.add_task(task)
        elif moved.checklist_only and self.engine.get_task(task.id):
            self.engine.remove_task(task.id)
        if not undo:
            self.history.append(Move(task.id, source, old, categories))
            self.history = self.history[-100:]
        return groups.get(None, roots)

    def undo(self, roots):
        if not self.history:
            return None
        result = self.move(roots, self.history[-1], undo=True)
        self.history.pop()
        return result

    def delete(self, roots, item, keep):
        """Splice children into the deleted node's slot, or remove the whole branch."""
        nodes = {node.id: node for root in roots for node in root.walk()}
        if nodes.get(item.id) is not item:
            raise ValueError("任务已变化，请重新选择")
        parent = nodes.get(item.parent_id)
        siblings = list(parent.subtasks if parent else roots)
        index = siblings.index(item)
        siblings[index:index+1] = item.subtasks if keep else []
        removed = [item] if keep else list(item.walk())
        changes = []
        for order, child in enumerate(siblings):
            copy = replace(child, parent_id=item.parent_id, display_order=order)
            if not parent:
                copy.pinned = child.done
                copy = as_timer(copy, item)
            changes.append((child, copy))
        db = self.repo.db
        with db.connection:
            for _, copy in changes:
                self.repo.write(copy)
            for node in reversed(removed):
                # Completed timers can be referenced by immutable history entries.
                if db.execute("SELECT 1 FROM task_history WHERE task_id=?", (node.id,)).fetchone():
                    db.execute("UPDATE tasks SET parent_id=NULL,pinned=0 WHERE id=?", (node.id,))
                else:
                    db.execute("DELETE FROM tasks WHERE id=?", (node.id,))
        for child, copy in changes:
            vars(child).update(vars(copy))
            if not child.checklist_only:
                self.engine.add_task(child)
        for node in removed:
            self.engine.remove_task(node.id)
        if parent:
            parent.subtasks = siblings
        return roots if parent else siblings
