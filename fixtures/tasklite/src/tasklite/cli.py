"""Command-line interface for Tasklite."""

from __future__ import annotations

import argparse
import sys

from .service import TaskNotFound, TaskService
from .storage import TaskStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tasklite", description="Offline task tracker")
    parser.add_argument("--file", default="tasks.json", help="Path to the JSON task file")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="Add a task")
    add.add_argument("title")
    add.add_argument("--tag", action="append", default=[])
    sub.add_parser("list", help="List tasks")
    done = sub.add_parser("done", help="Complete a task")
    done.add_argument("id", type=int)
    return parser


def run(args: argparse.Namespace) -> int:
    service = TaskService(TaskStore(args.file))
    if args.command == "add":
        task = service.add(args.title, args.tag)
        print(f"Added #{task.id}: {task.title}")
    elif args.command == "list":
        for task in service.list():
            mark = "x" if task.done else " "
            print(f"[{mark}] {task.id} {task.title}")
    elif args.command == "done":
        try:
            task = service.done(args.id)
        except TaskNotFound as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Completed #{task.id}: {task.title}")
    return 0


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
