"""Shared fixtures: the sample repository and a local stub for the LLM adapter."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures" / "tasklite"


@pytest.fixture
def fixture_repo() -> Path:
    return FIXTURE


@pytest.fixture
def copied_fixture(tmp_path: Path) -> Path:
    import shutil

    target = tmp_path / "tasklite"
    shutil.copytree(FIXTURE, target)
    return target


def _classify(system: str) -> str:
    if "one file summary" in system:
        return "file"
    if "summarising one module" in system:
        return "module"
    if "orientation guide" in system:
        return "repo"
    if "fact-checking editor" in system:
        return "verify"
    return "unknown"


class StubState:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []
        self.fail_kinds: set[str] = set()
        self.omit_start_here = False

    def count(self, kind: str) -> int:
        return sum(1 for call in self.calls if call["kind"] == kind)

    def reset(self) -> None:
        self.calls.clear()

    def respond(self, kind: str, user: str) -> str:
        if kind == "file":
            path = re.search(r"^FILE: (.+)$", user, re.M).group(1)
            line_count = int(re.search(r"^LINES: (\d+)$", user, re.M).group(1))
            content = user.split("CONTENT (line number: source):\n", 1)[1]
            first = content.splitlines()[0][:60] if content.splitlines() else ""
            cite = [{"file": path, "start_line": 1, "end_line": min(2, max(1, line_count))}]
            return json.dumps({
                "purpose": {"text": f"STUBFILE {path} starts with: {first}", "citations": cite},
                "key_points": [{"text": f"STUBPOINT {path} contains {line_count} lines.", "citations": cite}],
                "role": "support",
            })
        if kind == "module":
            match = re.search(r"^  - (\S+) \(", user, re.M)
            path = match.group(1) if match else "README.md"
            name = re.search(r"^MODULE: (.+)$", user, re.M).group(1)
            cite = [{"file": path, "start_line": 1, "end_line": 1}]
            return json.dumps({
                "purpose": {"text": f"STUBMODULE {name} groups {path}.", "citations": cite},
                "responsibilities": [
                    {"text": f"STUBRESP {name} includes {path}.", "citations": cite},
                    {"text": f"STUBRESP2 {name} keeps related files together.", "citations": cite},
                ],
                "key_files": [path],
            })
        if kind == "repo":
            readme = re.search(r"^README \((.+?), numbered\):", user, re.M)
            top = re.findall(r"^  FILE (\S+) \(rank", user, re.M)
            ref = readme.group(1) if readme else (top[0] if top else "README.md")
            cite = [{"file": ref, "start_line": 1, "end_line": 1}]
            code = [p for p in top if p.endswith(".py")][:2]
            start_here = [{"file": p, "why": {"text": f"STUBWHY read {p} first.", "citations": [{"file": p, "start_line": 1, "end_line": 1}]}} for p in code]
            if not self.omit_start_here:
                start_here.insert(0, {"file": "src/ghost_file.py", "why": {"text": "STUBGHOST invented file.", "citations": cite}})
            return json.dumps({
                "overview": {"text": "STUBOVERVIEW the stub model describes this project.", "citations": cite},
                "audience": [{"text": "STUB audience: developers reading this repository.", "citations": cite}],
                "tech_stack": [{"text": "STUB stack: Python implementation language.", "citations": cite}],
                "start_here": start_here,
                "glossary": [
                    {"term": "StubTerm", "definition": {"text": "STUB glossary definition.", "citations": cite}},
                    {"term": "Bogus", "definition": {"text": "UNSUPPORTED_CLAIM this feature does not exist.", "citations": cite}},
                    {"term": "Maybe", "definition": {"text": "UNCERTAIN_CLAIM partly supported.", "citations": cite}},
                ],
                "data_flow": [{
                    "title": "STUB flow",
                    "summary": {"text": "STUB flow summary.", "citations": cite},
                    "steps": [{"text": "STUB step one.", "file": ref, "citations": cite}],
                }],
                "where_to_add": [{"task": "Add a feature", "where": ref, "how": {"text": "STUB how to add it.", "citations": cite}}],
            })
        if kind == "verify":
            items = json.loads(user.split("\n\n", 1)[1])
            verdicts = []
            for item in items:
                text = item["claim"]
                if "UNSUPPORTED_CLAIM" in text:
                    verdict = "unsupported"
                elif "UNCERTAIN_CLAIM" in text:
                    verdict = "uncertain"
                else:
                    verdict = "supported"
                verdicts.append({"id": item["id"], "verdict": verdict, "reason": "stub verdict"})
            return json.dumps({"verdicts": verdicts})
        return "{}"


def _make_handler(state: StubState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence test output
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            system = body["messages"][0]["content"]
            user = body["messages"][1]["content"]
            kind = _classify(system)
            state.calls.append({"kind": kind, "user": user})
            if kind in state.fail_kinds:
                payload = json.dumps({"error": {"message": "stub failure"}}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            content = state.respond(kind, user)
            payload = json.dumps({
                "id": "stub-completion",
                "object": "chat.completion",
                "model": body.get("model", "stub"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": max(1, len(user) // 4), "completion_tokens": max(1, len(content) // 4)},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Handler


@pytest.fixture
def stub_llm(monkeypatch):
    state = StubState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CBX_TEST_KEY", "test-key-not-real")
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
