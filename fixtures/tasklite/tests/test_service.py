from tasklite.service import TaskNotFound, TaskService
from tasklite.storage import TaskStore


def test_add_list_and_done(tmp_path):
    service = TaskService(TaskStore(tmp_path / "tasks.json"))
    first = service.add("Write the report", ["docs"])
    second = service.add("Review the report")
    assert [task.id for task in service.list()] == [first.id, second.id]
    service.done(first.id)
    assert [task.title for task in service.list(include_done=False)] == ["Review the report"]


def test_done_rejects_unknown_id(tmp_path):
    service = TaskService(TaskStore(tmp_path / "tasks.json"))
    try:
        service.done(99)
    except TaskNotFound:
        pass
    else:
        raise AssertionError("expected TaskNotFound")
