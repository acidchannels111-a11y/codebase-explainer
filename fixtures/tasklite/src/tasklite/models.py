"""Data model shared by storage, service and the CLI."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Task:
    """A single to-do item.

    Attributes:
        id: Stable numeric identifier assigned by TaskStore.
        title: Short human-readable description.
        done: Whether the task has been completed.
        tags: Free-form labels used for filtering.
    """

    title: str
    id: int = 0
    done: bool = False
    tags: list[str] = field(default_factory=list)

    def complete(self) -> None:
        """Mark the task as done."""
        self.done = True

    def to_dict(self) -> dict:
        """Return a JSON-serialisable representation."""
        return {"id": self.id, "title": self.title, "done": self.done, "tags": list(self.tags)}

    @classmethod
    def from_dict(cls, data: dict) -> "Task":
        """Rebuild a task from stored JSON."""
        return cls(
            id=int(data.get("id", 0)),
            title=str(data["title"]),
            done=bool(data.get("done", False)),
            tags=[str(tag) for tag in data.get("tags", [])],
        )
