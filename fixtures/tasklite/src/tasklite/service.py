"""Business rules for adding, listing and completing tasks."""

from __future__ import annotations

from .models import Task
from .storage import TaskStore


class TaskNotFound(LookupError):
    """Raised when no task has the requested id."""


class TaskService:
    """Coordinates TaskStore and Task for callers such as the CLI."""

    def __init__(self, store: TaskStore) -> None:
        self.store = store

    def add(self, title: str, tags: list[str] | None = None) -> Task:
        """Create and persist a new task."""
        if not title.strip():
            raise ValueError("Task title must not be empty")
        tasks = self.store.load()
        task = Task(title=title.strip(), id=self.store.next_id(tasks), tags=list(tags or []))
        tasks.append(task)
        self.store.save(tasks)
        return task

    def list(self, include_done: bool = True) -> list[Task]:
        """Return stored tasks, optionally hiding completed ones."""
        tasks = self.store.load()
        if include_done:
            return tasks
        return [task for task in tasks if not task.done]

    def done(self, task_id: int) -> Task:
        """Mark a task complete and return it."""
        tasks = self.store.load()
        for task in tasks:
            if task.id == task_id:
                task.complete()
                self.store.save(tasks)
                return task
        raise TaskNotFound(f"No task with id {task_id}")
