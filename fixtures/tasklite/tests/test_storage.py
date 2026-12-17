from tasklite.models import Task
from tasklite.storage import TaskStore


def test_round_trip(tmp_path):
    store = TaskStore(tmp_path / "nested" / "tasks.json")
    assert store.load() == []
    store.save([Task(title="one", id=1, tags=["a"])])
    loaded = store.load()
    assert loaded[0].title == "one"
    assert loaded[0].tags == ["a"]
    assert store.next_id(loaded) == 2
