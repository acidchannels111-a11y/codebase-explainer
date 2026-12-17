"""JSON-file persistence for tasks."""

from __future__ import annotations

import json
from pathlib import Path

from .models import Task


class TaskStore:
    """Read and write tasks as a JSON list on disk.

    The file is loaded on demand and rewritten atomically through a temporary
    file so an interrupted write never truncates the task list.
    """

    def __init__(self, path: str | Path = "tasks.json") -> None:
        self.path = Path(path)

    def load(self) -> list[Task]:
        """Load every task, returning an empty list when the file is missing."""
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"Task file {self.path} is not valid JSON: {exc}") from exc
        return [Task.from_dict(item) for item in raw]

    def save(self, tasks: list[Task]) -> None:
        """Write all tasks atomically."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps([task.to_dict() for task in tasks], indent=2), encoding="utf-8")
        temp.replace(self.path)

    def next_id(self, tasks: list[Task]) -> int:
        """Return one more than the largest task id."""
        return max((task.id for task in tasks), default=0) + 1
