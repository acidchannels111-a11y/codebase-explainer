# Tasklite

Tasklite is a small offline task tracker for people who want a plain-text to-do list
stored as a JSON file. It is meant for demos and for testing repository-analysis tools.

## Install

```bash
pip install -e .
```

## Usage

Add a task and list your tasks:

```bash
tasklite add "Write the report"
tasklite list
```

Mark a task as done with its numeric id:

```bash
tasklite done 1
```

## Run tests

```bash
make test
```

The test suite uses pytest and does not touch the network.
