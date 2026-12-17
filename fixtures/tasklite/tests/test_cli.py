from tasklite.cli import main


def test_cli_add_and_list(tmp_path, capsys):
    data = str(tmp_path / "tasks.json")
    assert main(["--file", data, "add", "Ship it"]) == 0
    assert main(["--file", data, "list"]) == 0
    output = capsys.readouterr().out
    assert "Added #1: Ship it" in output
    assert "[ ] 1 Ship it" in output
