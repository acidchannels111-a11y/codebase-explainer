"""Deterministic offline writer.

This is not a language model. It builds summaries and a repo narrative
extractively from the manifest, parsed symbols, README prose and cited source
lines. Reports generated this way are labelled "offline extractive" so nobody
mistakes them for model-written analysis. Every statement is constructed from
the cited source; the verifier still checks every citation.
"""

from __future__ import annotations

import ast
import posixpath
import re
import tomllib

from .languages import is_code_language, is_docs_path
from .models import (
    Citation, Claim, DataFlow, DataFlowStep, ExtensionPoint, FileRecord, FileSummary,
    GlossaryItem, Module, ModuleSummary, Narrative, Repository, Runbook, StartHereItem,
)

GENERIC_TERMS = {
    "Error", "Exception", "BaseException", "ValueError", "TypeError", "Test", "TestCase",
    "Config", "Options", "Option", "Result", "Response", "Request", "Client", "Server",
    "App", "Main", "State", "Node", "Item", "Model", "Base", "Meta", "Credentials",
}
MANIFEST_BASENAMES = {
    "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json",
    "Cargo.toml", "go.mod", "Gemfile", "composer.json", "pom.xml", "build.gradle",
    "build.gradle.kts", "Makefile", "pixi.toml", "CMakeLists.txt",
}


def cite(record: FileRecord, start: int, end: int | None = None) -> Citation:
    end = end if end is not None else start
    if record.line_count <= 0:
        return Citation(file=record.path, start_line=1, end_line=1, excerpt="(empty file)")
    start = max(1, min(start, record.line_count))
    end = max(start, min(end, record.line_count))
    return Citation(file=record.path, start_line=start, end_line=end, excerpt=record.excerpt(start, end))


def first_sentence(text: str, limit: int = 280) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    match = re.search(r"(.+?[.!?])(\s|$)", text)
    sentence = match.group(1) if match else text
    if len(sentence) > limit:
        sentence = sentence[: limit - 1].rsplit(" ", 1)[0] + "…"
    return sentence


def _find_line(record: FileRecord, patterns: list[str], start: int = 1) -> int | None:
    for i, line in enumerate(record.lines(), start=1):
        if i < start:
            continue
        if any(re.search(p, line, re.IGNORECASE) for p in patterns):
            return i
    return None


def _strip_markdown(text: str) -> str:
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(?<!\w)[*_]([^*_]+)[*_](?!\w)", r"\1", text)
    text = text.replace("`", "")
    return " ".join(text.split()).strip()


def role_for(record: FileRecord) -> str:
    base = posixpath.basename(record.path)
    lower = record.path.lower()
    if record.is_test:
        return "test"
    if record.language in {"Markdown", "reStructuredText", "Text", "MDX"} or lower.startswith("docs/"):
        return "documentation"
    if record.is_entry_point:
        return "entry point"
    if base in MANIFEST_BASENAMES or record.language in {"TOML", "JSON", "YAML", "INI", "Makefile", "Dockerfile", "XML"} or base.startswith(".") or lower.startswith(".github/"):
        return "configuration"
    if "/cli" in lower or base.startswith("cli."):
        return "API surface"
    return "implementation"


# --------------------------------------------------------------------------- docstrings / comments


def _python_module_docstring(record: FileRecord) -> tuple[str, int, int] | None:
    try:
        tree = ast.parse(record.text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    body = getattr(tree, "body", [])
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        node = body[0]
        text = " ".join(str(node.value.value).split())
        if text:
            return text, node.lineno, getattr(node, "end_lineno", node.lineno)
    return None


def _leading_comment(record: FileRecord) -> tuple[str, int, int] | None:
    lines = record.lines()
    i = 0
    while i < len(lines) and (not lines[i].strip() or lines[i].startswith("#!")):
        i += 1
    if i >= len(lines):
        return None
    collected: list[str] = []
    start = i + 1
    if lines[i].lstrip().startswith("/*"):
        j = i
        while j < len(lines) and j < i + 40:
            collected.append(lines[j].strip().lstrip("/*").rstrip("*/").strip())
            if "*/" in lines[j]:
                break
            j += 1
        text = " ".join(part for part in collected if part and not part.startswith("@"))
        return (text, start, min(j + 1, len(lines))) if text else None
    while i < len(lines) and re.match(r"^\s*(//|#(?!\s*include)|--|;)", lines[i]):
        cleaned = re.sub(r"^\s*(//+|#+|--+|;+)\s?", "", lines[i]).strip()
        if cleaned and not cleaned.startswith(("eslint", "prettier", "ts-", "noqa", "type:", "pylint", "ruff", "flake8", "Copyright", "SPDX", "Copyright")):
            collected.append(cleaned)
        i += 1
    if collected:
        return " ".join(collected), start, max(start, i)
    return None


def _markdown_paragraphs(record: FileRecord) -> list[tuple[str, int, int]]:
    """Prose paragraphs in a markdown/rst file with line ranges."""
    paragraphs: list[tuple[str, int, int]] = []
    lines = record.lines()
    buffer: list[str] = []
    start = 0
    end = 0
    in_fence = False
    fence_char = ""

    def flush() -> None:
        nonlocal buffer
        if buffer:
            text = _strip_markdown(" ".join(buffer))
            if text and len(text.split()) >= 2:
                paragraphs.append((text, start, end))
        buffer = []

    for i, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if in_fence:
            if stripped.startswith(fence_char * 3):
                in_fence = False
            continue
        if stripped.startswith(("```", "~~~")):
            flush()
            in_fence = True
            fence_char = stripped[0]
            continue
        if not stripped:
            flush()
            continue
        if stripped.startswith(("#", "<!--", "|", "![", "[![")) or re.match(r"^[-*_]{3,}$", stripped):
            flush()
            continue
        if re.match(r"^(=+|-+|\^+|~+)$", stripped) and len(stripped) >= 3:
            flush()
            continue
        if stripped.startswith(".. ") or stripped.startswith(":"):
            flush()
            continue
        stripped = re.sub(r"^(>\s?|[-*+]\s+|\d+[.)]\s+)", "", stripped)
        if stripped.lower().startswith(("badge", "build status", "coverage status", "license:")) and "http" in stripped:
            continue
        if not buffer:
            start = i
        buffer.append(stripped)
        end = i
    flush()
    return paragraphs


def _headings(record: FileRecord) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    lines = record.lines()
    in_fence = False
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
        if m:
            out.append((m.group(2).strip(), i))
            continue
        nxt = lines[i].strip() if i < len(lines) else ""
        if stripped and re.match(r"^(=+|-+)$", nxt) and len(nxt) >= 3 and len(stripped) < 90 and not stripped.startswith(("-", "*", "|")):
            out.append((stripped, i))
    return out


# --------------------------------------------------------------------------- file summaries


def _symbol_locations(record: FileRecord) -> list[tuple[str, int]]:
    lines = record.lines()
    out: list[tuple[str, int]] = []
    for symbol in record.symbols:
        clean = symbol.split(".")[-1].replace("impl ", "").strip()
        if not clean:
            continue
        escaped = re.escape(clean)
        patterns = [
            rf"^\s*(?:async\s+)?def\s+{escaped}\b", rf"^\s*class\s+{escaped}\b",
            rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+{escaped}\b",
            rf"^\s*(?:export\s+)?(?:abstract\s+)?(?:class|interface|type|enum)\s+{escaped}\b",
            rf"^\s*(?:export\s+)?(?:const|let|var)\s+{escaped}\b",
            rf"^\s*func\s+(?:\([^)]*\)\s*)?{escaped}\b", rf"^\s*type\s+{escaped}\b",
            rf"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|type|const)\s+{escaped}\b",
            rf"\b{escaped}\b",
        ]
        for index, line in enumerate(lines, start=1):
            if any(re.search(p, line) for p in patterns):
                out.append((symbol, index))
                break
    return out


def _manifest_summary(record: FileRecord) -> tuple[str, str, list[Claim]] | None:
    """Purpose, role and points for common configuration/manifest files."""
    base = posixpath.basename(record.path)
    lines = record.lines()
    if not lines:
        return None
    points: list[Claim] = []

    if base == "pyproject.toml":
        try:
            data = tomllib.loads(record.text)
        except (tomllib.TOMLDecodeError, ValueError):
            data = {}
        project = data.get("project") if isinstance(data.get("project"), dict) else {}
        tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
        poetry = tool.get("poetry") if isinstance(tool.get("poetry"), dict) else {}
        name = project.get("name") or poetry.get("name")
        desc = project.get("description") if isinstance(project, dict) else ""
        purpose = "Python project manifest" + (f" for {name}" if name else "") + (f": {first_sentence(str(desc))}" if desc else ".")
        anchor = _find_line(record, [r"^\[project\]", r"^\[tool\.poetry\]", r"^\[build-system\]"]) or 1
        if isinstance(project.get("dependencies"), list) and project["dependencies"]:
            line = _find_line(record, [r"^\s*dependencies\s*="]) or anchor
            points.append(Claim(f"Declares dependencies: {', '.join(str(d) for d in project['dependencies'][:6])}.", [cite(record, line)]))
        scripts = project.get("scripts") if isinstance(project.get("scripts"), dict) else {}
        if scripts:
            line = _find_line(record, [r"^\[project\.scripts\]", r"^\s*" + re.escape(next(iter(scripts))) + r"\s*="]) or anchor
            points.append(Claim(f"Defines console scripts: {', '.join(scripts)}.", [cite(record, line)]))
        if project.get("requires-python"):
            line = _find_line(record, [r"requires-python"]) or anchor
            points.append(Claim(f"Requires Python {project['requires-python']}.", [cite(record, line)]))
        return purpose, "configuration", points

    if base == "package.json":
        import json

        try:
            data = json.loads(record.text)
        except (json.JSONDecodeError, ValueError):
            data = {}
        name = data.get("name") if isinstance(data, dict) else None
        purpose = "Node package manifest" + (f" for {name}" if name else "") + "."
        anchor = _find_line(record, [r'"name"\s*:', r'"scripts"\s*:', r"^\{"]) or 1
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if isinstance(scripts, dict) and scripts:
            line = _find_line(record, [r'"scripts"\s*:']) or anchor
            points.append(Claim(f"Defines npm scripts: {', '.join(list(scripts)[:8])}.", [cite(record, line)]))
        for section in ("dependencies", "devDependencies"):
            deps = data.get(section) if isinstance(data, dict) else None
            if isinstance(deps, dict) and deps:
                line = _find_line(record, [rf'"{section}"\s*:']) or anchor
                points.append(Claim(f"{section}: {', '.join(list(deps)[:8])}.", [cite(record, line)]))
        main = data.get("main") if isinstance(data, dict) else None
        if isinstance(main, str):
            line = _find_line(record, [r'"main"\s*:']) or anchor
            points.append(Claim(f"Declares the package entry file as {main}.", [cite(record, line)]))
        return purpose, "configuration", points

    if record.language == "Makefile":
        targets = [m.group(1) for m in (re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", ln) for ln in lines) if m and not m.group(1).startswith(".")]
        base_line = _find_line(record, [r"^[A-Za-z0-9_.-]+\s*:(?!=)"]) or 1
        purpose = "Makefile of task shortcuts" + (f" ({', '.join(targets[:8])})." if targets else ".")
        cites = [cite(record, ln) for ln, line in enumerate(lines, start=1) if re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", line)][:4]
        if cites:
            points.append(Claim(f"Defines targets: {', '.join(targets[:10])}.", cites))
        if not cites:
            cites = [cite(record, base_line)]
        return purpose, "configuration", points

    if record.path.startswith(".github/workflows/") and record.language in {"YAML", "JSON"}:
        runs = [(i, m.group(1).strip()) for i, line in enumerate(lines, start=1) for m in [re.match(r"^\s*(?:-\s+)?run:\s*(.+)$", line)] if m]
        jobs = [(i, m.group(1).strip()) for i, line in enumerate(lines, start=1) for m in [re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)] if m]
        purpose = "CI workflow" + (f" with jobs {', '.join(j[1] for j in jobs[:5])}" if jobs else "") + "."
        anchor = _find_line(record, [r"^name:\s*", r"^on:\s*", r"^jobs:\s*"]) or 1
        if runs:
            points.append(Claim(f"Runs commands including: {'; '.join(r[1] for r in runs[:3])}.", [cite(record, r[0]) for r in runs[:3]]))
        elif jobs:
            points.append(Claim(f"Defines jobs: {', '.join(j[1] for j in jobs[:6])}.", [cite(record, j[0]) for j in jobs[:4]]))
        return purpose, "configuration", points

    if base in {"requirements.txt", "requirements-dev.txt"} and record.path.count("/") == 0:
        entries = [(i, line.strip()) for i, line in enumerate(lines, start=1) if line.strip() and not line.strip().startswith(("#", "-"))]
        names = [re.split(r"[<>=!~\[\s]", e[1], 1)[0] for e in entries]
        purpose = f"Python requirements file listing {len(entries)} package(s)."
        points = [Claim(f"Lists packages: {', '.join(names[:8])}.", [cite(record, e[0]) for e in entries[:4]])] if entries else []
        return purpose, "configuration", points

    if base == "Dockerfile":
        purpose = "Container image definition."
        from_line = _find_line(record, [r"^FROM\s+"]) or 1
        cmd_line = _find_line(record, [r"^(CMD|ENTRYPOINT)\s+"])
        points = [Claim(f"Builds from {lines[from_line - 1].strip()}.", [cite(record, from_line)])]
        if cmd_line:
            points.append(Claim(f"Starts the container with {lines[cmd_line - 1].strip()}.", [cite(record, cmd_line)]))
        return purpose, "configuration", points

    if base == "Cargo.toml":
        try:
            data = tomllib.loads(record.text)
        except (tomllib.TOMLDecodeError, ValueError):
            data = {}
        name = data.get("package", {}).get("name") if isinstance(data.get("package"), dict) else None
        purpose = "Rust package manifest" + (f" for {name}" if name else "") + "."
        anchor = _find_line(record, [r"^\[package\]", r"^\[workspace\]"]) or 1
        if isinstance(data.get("dependencies"), dict) and data["dependencies"]:
            line = _find_line(record, [r"^\[dependencies\]"]) or anchor
            points.append(Claim(f"Declares dependencies: {', '.join(list(data['dependencies'])[:8])}.", [cite(record, line)]))
        return purpose, "configuration", points

    if base == "go.mod":
        mod_line = _find_line(record, [r"^module\s+"]) or 1
        module = lines[mod_line - 1].strip()
        purpose = f"Go module manifest ({module})."
        require_line = _find_line(record, [r"^require\b", r"^\s+[a-z0-9.-]+\.[a-z]+/"])
        points = [Claim(f"Declares module path {module.split()[-1]}.", [cite(record, mod_line)])]
        if require_line:
            points.append(Claim("Lists module requirements.", [cite(record, require_line)]))
        return purpose, "configuration", points

    return None


def _doc_purpose(record: FileRecord) -> tuple[str, int, int] | None:
    paragraphs = _markdown_paragraphs(record)
    if paragraphs:
        text, start, end = paragraphs[0]
        return first_sentence(text, 300), start, end
    headings = _headings(record)
    if headings:
        return f"Documentation page titled {headings[0][0]}.", headings[0][1], headings[0][1]
    return None


def offline_file_summary(record: FileRecord) -> FileSummary:
    role = role_for(record)
    lines = record.lines()
    base = posixpath.basename(record.path)
    points: list[Claim] = []
    purpose_claim: Claim | None = None

    if record.language == "Python":
        doc = _python_module_docstring(record)
        if doc:
            purpose_claim = Claim(first_sentence(doc[0], 300), [cite(record, doc[1], doc[2])])
    if purpose_claim is None and role != "documentation" and record.language in {"JavaScript", "TypeScript", "TSX", "Go", "Rust", "Java", "C", "C++", "Shell"}:
        lead = _leading_comment(record)
        if lead:
            purpose_claim = Claim(first_sentence(lead[0], 300), [cite(record, lead[1], lead[2])])
    if purpose_claim is None and role == "documentation":
        doc = _doc_purpose(record)
        if doc:
            purpose_claim = Claim(doc[0], [cite(record, doc[1], doc[2])])

    manifest = _manifest_summary(record) if role == "configuration" else None
    if manifest:
        purpose, manifest_role, manifest_points = manifest
        role = manifest_role
        purpose_claim = Claim(purpose.rstrip(".") + "." if purpose and not purpose.endswith(".") else purpose, [cite(record, _find_line(record, [r"^\[", r"^\{", r"^name\s*:", r"^module\s+", r"^FROM\s+", r"^[A-Za-z0-9_.-]+\s*:(?!=)"]) or 1)])
        points.extend(manifest_points)

    if purpose_claim is None:
        if not lines:
            purpose_claim = Claim(f"{base} is an empty {record.language} file.", [cite(record, 1)])
        else:
            # Fall back to the first meaningful non-comment line as the anchor;
            # the wording stays descriptive rather than guessing intent.
            anchor = _find_line(record, [r"^\S"]) or 1
            purpose_claim = Claim(f"{base} is a {record.language} {role} file with {record.line_count} lines.", [cite(record, anchor)])

    # Symbols.
    if record.symbols and len(points) < 4:
        locations = _symbol_locations(record)
        shown = locations[:8]
        names = [name for name, _ in shown] or record.symbols[:8]
        cites = [cite(record, ln) for _, ln in shown] or [cite(record, 1)]
        verb = "Defines" if role != "test" else "Tests"
        points.append(Claim(f"{verb} top-level symbols: {', '.join(names)}.", cites))

    # Local imports.
    if record.imports and len(points) < 4:
        targets = record.imports[:6]
        names = [posixpath.splitext(posixpath.basename(t))[0] for t in targets]
        cites: list[Citation] = []
        for target in targets[:3]:
            stem = posixpath.splitext(posixpath.basename(target))[0]
            parent = posixpath.basename(posixpath.dirname(target))
            line = _find_line(record, [re.escape(stem), re.escape(parent) if parent else r"$^"])
            cites.append(cite(record, line or 1))
        points.append(Claim(f"Imports local modules: {', '.join(names)}.", cites))

    # External packages.
    if record.external_imports and len(points) < 4:
        names = record.external_imports[:6]
        probe = names[0].split("/")[0].lstrip("@")
        line = _find_line(record, [re.escape(probe)]) or 1
        points.append(Claim(f"Imports external packages: {', '.join(names)}.", [cite(record, line)]))

    # Document sections.
    if role == "documentation" and record.language in {"Markdown", "MDX", "reStructuredText"} and len(points) < 4:
        heads = _headings(record)[:6]
        if heads:
            points.append(Claim(f"Covers sections: {', '.join(h[0] for h in heads)}.", [cite(record, h[1]) for h in heads[:4]]))

    if not points:
        anchor = next((i for i, ln in enumerate(lines, start=1) if ln.strip()), 1)
        points.append(Claim(f"Contains {record.line_count} line(s) of {record.language}; no top-level symbols or local imports were detected.", [cite(record, anchor)]))

    return FileSummary(purpose=purpose_claim, key_points=points[:4], role=role, source="offline")


# --------------------------------------------------------------------------- module summaries


def offline_module_summary(module: Module, by_path: dict[str, FileRecord], selected_only: bool = False) -> ModuleSummary:
    files = [by_path[p] for p in module.files if p in by_path and (by_path[p].selected or not selected_only)]
    if not files:
        files = [by_path[p] for p in module.files if p in by_path]
    files_by_rank = sorted(files, key=lambda f: (f.rank if f.rank > 0 else 10**6, f.path))
    with_summaries = [f for f in files_by_rank if f.summary is not None]
    if not with_summaries:
        return ModuleSummary(
            purpose=Claim(f"{module.name} is a module of {len(files)} file(s).", [cite(files[0], 1)]),
            responsibilities=[], key_files=[f.path for f in files_by_rank[:4]], source="offline",
        )
    top = with_summaries[0]
    purpose = Claim(f"{module.name} centres on {top.path}: {top.summary.purpose.text}", list(top.summary.purpose.citations))
    responsibilities: list[Claim] = []
    seen_texts = {purpose.text}
    for record in with_summaries[1:]:
        summary = record.summary
        if summary is None:
            continue
        claim = Claim(f"{record.path}: {summary.purpose.text}", list(summary.purpose.citations))
        if claim.text not in seen_texts and claim.citations:
            responsibilities.append(claim)
            seen_texts.add(claim.text)
        if len(responsibilities) >= 3:
            break
    key_files = [f.path for f in files_by_rank[:4]]
    return ModuleSummary(purpose=purpose, responsibilities=responsibilities, key_files=key_files, source="offline")


# --------------------------------------------------------------------------- repo narrative


AUDIENCE_RE = re.compile(
    r"\b(for (developers|users|teams|engineers|anyone|python|people)|designed for|intended for|aimed at|"
    r"lets you|helps you|makes it (easy|simple)|used (by|to)|use it (to|when)|if you (need|want))\b",
    re.IGNORECASE,
)


def _readme_sentences(paragraphs: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for text, start, end in paragraphs:
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z`\"'(])", text):
            sentence = sentence.strip()
            if len(sentence.split()) >= 4:
                out.append((sentence, start, end))
    return out


def _first(items: list[FileRecord], predicate) -> FileRecord | None:
    return next((f for f in items if predicate(f)), None)


def _count_dependencies(record: FileRecord) -> int | None:
    base = posixpath.basename(record.path)
    try:
        if base == "package.json":
            import json

            data = json.loads(record.text)
            total = 0
            for key in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(data.get(key), dict):
                    total += len(data[key])
            return total
        if base == "pyproject.toml":
            data = tomllib.loads(record.text)
            project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
            deps = project.get("dependencies") if isinstance(project.get("dependencies"), list) else []
            optional = project.get("optional-dependencies") if isinstance(project.get("optional-dependencies"), dict) else {}
            return len(deps) + sum(len(v) for v in optional.values() if isinstance(v, list))
        if base == "requirements.txt":
            return sum(1 for ln in record.lines() if ln.strip() and not ln.strip().startswith(("#", "-")))
    except (ValueError, tomllib.TOMLDecodeError, TypeError):
        return None
    return None


def _class_terms(repo: Repository, ordered: list[FileRecord]) -> list[GlossaryItem]:
    terms: list[GlossaryItem] = []
    seen: set[str] = set()
    # Python classes first, with their real docstrings.
    for record in ordered:
        if record.language != "Python" or record.is_test:
            continue
        try:
            tree = ast.parse(record.text)
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in getattr(tree, "body", []):
            if not isinstance(node, ast.ClassDef) or node.name in GENERIC_TERMS or len(node.name) < 4:
                continue
            if node.name in seen:
                continue
            doc = ast.get_docstring(node)
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]
            citations = [cite(record, node.lineno, min(record.line_count, node.lineno + 1))]
            if doc:
                doc_node = node.body[0]
                citations = [cite(record, getattr(doc_node, "lineno", node.lineno), getattr(doc_node, "end_lineno", node.lineno))]
                definition = first_sentence(doc, 260)
            else:
                definition = f"Class in {record.path}" + (f" with public methods {', '.join(methods[:5])}." if methods else ".")
            terms.append(GlossaryItem(term=node.name, definition=Claim(definition, citations)))
            seen.add(node.name)
            if len(terms) >= 8:
                return terms
    # Type declarations in other languages, without inventing docstrings.
    for record in ordered:
        if record.is_test or record.language not in {"JavaScript", "TypeScript", "TSX", "Go", "Rust"}:
            continue
        for symbol, line in _symbol_locations(record):
            name = symbol.split(".")[-1].replace("impl ", "").strip()
            if not re.match(r"^[A-Z][A-Za-z0-9]{3,}$", name) or name in GENERIC_TERMS or name in seen:
                continue
            terms.append(GlossaryItem(term=name, definition=Claim(f"Type named {name} defined in {record.path}.", [cite(record, line)])))
            seen.add(name)
            if len(terms) >= 8:
                return terms
    return terms


class OfflineNarrator:
    def __init__(self, repo: Repository, modules: list[Module], dependencies: list[dict], runbook: Runbook):
        self.repo = repo
        self.modules = modules
        self.dependencies = dependencies
        self.runbook = runbook
        self.by_path = repo.by_path()
        self.selected = [f for f in repo.files if f.selected]
        self.ordered = sorted(self.selected or repo.files, key=lambda f: (f.rank or 10**6, f.path))
        self.readme = self.by_path.get(repo.readme_path) if repo.readme_path else None
        self.paragraphs = _markdown_paragraphs(self.readme) if self.readme else []

    # ---- individual sections

    def _overview(self) -> Claim:
        if self.paragraphs:
            text = ""
            start, end = self.paragraphs[0][1], self.paragraphs[0][2]
            for para, p_start, p_end in self.paragraphs[:2]:
                candidate = (text + " " + para).strip()
                if text and (len(candidate) > 360 or len(text) >= 160):
                    break
                text, end = candidate, p_end
            sentences = re.split(r"(?<=[.!?])\s+", text)
            overview = " ".join(sentences[:4]).strip()
            if len(overview) > 620:
                overview = overview[:617].rsplit(" ", 1)[0] + "…"
            if overview and self.readme:
                return Claim(overview, [cite(self.readme, start, end)])
        if self.ordered:
            top = self.ordered[0]
            if top.summary:
                return Claim(
                    f"{self.repo.name} is organised around {top.path}: {top.summary.purpose.text}",
                    list(top.summary.purpose.citations),
                )
        if self.readme and self.readme.line_count:
            return Claim(f"{self.repo.name} has a README but no prose overview could be extracted.", [cite(self.readme, 1)])
        return Claim("", [])

    def _audience(self) -> list[Claim]:
        claims: list[Claim] = []
        if self.readme:
            for sentence, start, end in _readme_sentences(self.paragraphs):
                if AUDIENCE_RE.search(sentence) and len(claims) < 3:
                    claims.append(Claim(sentence, [cite(self.readme, start, end)]))
        if claims:
            return claims
        for record in self.repo.files:
            base = posixpath.basename(record.path)
            if base not in {"pyproject.toml", "package.json"}:
                continue
            line = _find_line(record, [r'^description\s*=', r'"description"\s*:'])
            if not line:
                continue
            raw = record.lines()[line - 1]
            match = re.search(r'(?:description\s*=\s*|"description"\s*:\s*)"([^"]+)"', raw)
            if match:
                claims.append(Claim(f"The package describes itself as: {match.group(1)}", [cite(record, line)]))
                break
        return claims

    def _tech_stack(self) -> list[Claim]:
        claims: list[Claim] = []
        d = self.repo.detection
        for language, count in list(d.languages.items())[:5]:
            first = next((f for f in self.repo.files if f.language == language), None)
            if first is None:
                continue
            anchor = next((i for i, ln in enumerate(first.lines(), start=1) if ln.strip()), 1)
            claims.append(Claim(f"{language}: {count} source file{'s' if count != 1 else ''} in this repository.", [cite(first, anchor)]))
        for framework in d.frameworks[:6]:
            evidence = self.by_path.get(framework["evidence"])
            if evidence is None:
                continue
            probe = framework["name"].split()[0].lower().rstrip(".")
            probe = {"next.js": "next", "tailwind": "tailwind", "aws": "aws"}.get(probe, probe)
            line = _find_line(evidence, [re.escape(probe)]) or 1
            claims.append(Claim(f"{framework['name']}: declared in {framework['evidence']}.", [cite(evidence, line)]))
        if d.package_manager and len(claims) < 9:
            anchor = None
            for record in self.repo.files:
                if posixpath.basename(record.path) in {"pixi.toml", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", "Gemfile", "composer.json"}:
                    anchor = record
                    break
            if anchor:
                claims.append(Claim(f"Package manager: {d.package_manager}.", [cite(anchor, 1)]))
        return claims[:9]

    def _start_here(self) -> list[StartHereItem]:
        code = [f for f in self.ordered if is_code_language(f.language) and not f.is_test and not is_docs_path(f.path) and f.language not in {"Shell", "SQL"}]
        extra = [f for f in self.ordered if f not in code and not f.is_test]
        picks: list[FileRecord] = []
        for record in code + extra:
            if len(picks) >= 5:
                break
            picks.append(record)
        items: list[StartHereItem] = []
        for index, record in enumerate(picks, start=1):
            if record.summary is None:
                continue
            summary = record.summary
            cites = list(summary.purpose.citations)
            if record.is_entry_point:
                why_text = f"Read this first because it is a detected entry point. {summary.purpose.text}"
                first = next((i for i, ln in enumerate(record.lines(), start=1) if ln.strip()), 1)
                cites.append(cite(record, first))
            elif record.rank and record.rank <= 5:
                reasons = [r for r in record.rank_reasons if r not in ("test file", "documentation")]
                basis = f" ({'; '.join(reasons)})" if reasons else ""
                why_text = f"Ranked #{record.rank} on the repository map{basis}. {summary.purpose.text}"
            else:
                why_text = summary.purpose.text
            items.append(StartHereItem(order=index, file=record.path, why=Claim(why_text, cites)))
        return items[:5]

    def _glossary(self) -> list[GlossaryItem]:
        ordered = [self.by_path[p] for p in [f.path for f in self.ordered] if p in self.by_path]
        return _class_terms(self.repo, ordered)

    def _trace(self, start: str, ordinal: int = 1) -> DataFlow | None:
        by_path = self.by_path
        if start not in by_path or by_path[start].summary is None:
            return None
        chain = [start]
        cursor = start
        while len(chain) < 6:
            record = by_path[cursor]
            candidates = [
                (target, by_path[target].score)
                for target in record.imports
                if target in by_path and target not in chain and by_path[target].summary is not None and not by_path[target].is_test
            ]
            if not candidates:
                break
            target = max(candidates, key=lambda item: (item[1], item[0]))[0]
            chain.append(target)
            cursor = target
        summary_cites: list[Citation] = []
        for path in chain[:3]:
            cites = by_path[path].summary.purpose.citations
            if cites:
                summary_cites.extend(cites[:1])
        entry = by_path[start]
        if len(chain) == 1:
            text = f"Static trace: no local imports follow from {start}; the entry point's own summary describes the behaviour that could be traced."
        else:
            text = (
                f"Static import trace from {start}: the strongest import chain runs through "
                f"{' → '.join(chain)}. This follows import edges, not a recorded runtime call."
            )
        steps: list[DataFlowStep] = []
        for index, path in enumerate(chain, start=1):
            record = by_path[path]
            summary = record.summary
            assert summary is not None
            label = "Entry point" if index == 1 else f"Step {index}"
            steps.append(
                DataFlowStep(
                    text=f"{label}: {summary.purpose.text}",
                    file=path,
                    citations=list(summary.purpose.citations),
                    status="unverified",
                )
            )
        title = f"Static trace from {posixpath.basename(start)}" if ordinal == 1 else f"Second static trace from {posixpath.basename(start)}"
        return DataFlow(title=title, summary=Claim(text, summary_cites), steps=steps)

    def _data_flows(self) -> list[DataFlow]:
        flows: list[DataFlow] = []
        seen_chains: set[tuple[str, ...]] = set()
        candidates = [f for f in self.ordered if is_code_language(f.language) and not f.is_test]
        entry_first = [f for f in candidates if f.is_entry_point] + [f for f in candidates if not f.is_entry_point]
        for record in entry_first:
            if len(flows) >= 2:
                break
            flow = self._trace(record.path, len(flows) + 1)
            if flow is None:
                continue
            key = tuple(step.file for step in flow.steps)
            if key in seen_chains:
                continue
            seen_chains.add(key)
            flows.append(flow)
        return flows

    def _where_to_add(self) -> list[ExtensionPoint]:
        out: list[ExtensionPoint] = []
        by_path = self.by_path
        candidates = [f for f in self.ordered if is_code_language(f.language) and not f.is_test]

        entry = next((f for f in candidates if f.is_entry_point), None)
        if entry and entry.summary:
            first_symbol_line = None
            if entry.symbols:
                locs = _symbol_locations(entry)
                first_symbol_line = locs[0][1] if locs else 1
            cites = list(entry.summary.purpose.citations)
            if first_symbol_line:
                cites.append(cite(entry, first_symbol_line))
            symbol = entry.symbols[0] if entry.symbols else "existing entry logic"
            out.append(ExtensionPoint(
                task=f"Add a new command or entry action in {posixpath.basename(entry.path)}",
                where=entry.path,
                how=Claim(f"Extend the detected entry point {entry.path} near {symbol}; it is where execution starts today.", cites),
            ))

        tests = [f for f in self.ordered if f.is_test]
        if tests:
            example = tests[0]
            anchor = next((i for i, ln in enumerate(example.lines(), start=1) if ln.strip()), 1)
            tools = ", ".join(self.repo.detection.test_tools) or "the project's test runner"
            out.append(ExtensionPoint(
                task="Add a test",
                where=posixpath.dirname(example.path) or example.path,
                how=Claim(f"Place new tests beside existing examples such as {example.path}; the detected test tooling is {tools}.", [cite(example, anchor, anchor + 2)]),
            ))
        elif self.repo.detection.test_tools:
            ci_record = None
            ci_claim = None
            for bucket in (self.runbook.test,):
                if bucket:
                    ci_claim = bucket[0]
            if ci_claim and ci_claim.citations:
                first = ci_claim.citations[0]
                ci_record = by_path.get(first.file)
                if ci_record is not None:
                    out.append(ExtensionPoint(
                        task="Add a test",
                        where=ci_record.path,
                        how=Claim(f"Tests are run with `{ci_claim.text}`; add tests using {', '.join(self.repo.detection.test_tools)} and keep this command working.", [cite(ci_record, first.start_line, first.end_line)]),
                    ))

        manifest = next((f for f in self.repo.files if f.path.count("/") == 0 and posixpath.basename(f.path) in {"pyproject.toml", "package.json", "Cargo.toml", "requirements.txt", "Gemfile", "composer.json", "pom.xml"}), None)
        if manifest:
            count = _count_dependencies(manifest)
            line = _find_line(manifest, [r"dependencies", r'"devDependencies"', r'"dependencies"', r"\[dependencies\]"]) or 1
            detail = f" It currently declares {count} dependencies." if count is not None else ""
            out.append(ExtensionPoint(
                task="Add or change a dependency",
                where=manifest.path,
                how=Claim(f"Declare dependencies in {manifest.path} using {self.repo.detection.package_manager or 'its package manager'}.{detail}", [cite(manifest, line)]),
            ))

        code_modules = []
        for module in self.modules:
            files = [by_path[p] for p in module.files if p in by_path and by_path[p].summary and by_path[p].selected]
            if any(is_code_language(f.language) and not f.is_test for f in files):
                code_modules.append((module, sorted(files, key=lambda f: -f.score)))
        if code_modules:
            module, files = max(code_modules, key=lambda item: (len(item[0].files), item[0].score))
            top = files[0]
            out.append(ExtensionPoint(
                task=f"Add a feature to the {module.name} module",
                where=module.name,
                how=Claim(f"Start near {top.path}, a central file in {module.name}: {top.summary.purpose.text}", list(top.summary.purpose.citations) + [cite(top, 1)]),
            ))

        ci = self.repo.detection.ci_systems[0] if self.repo.detection.ci_systems else None
        if ci and ci["files"]:
            ci_path = ci["files"][0]
            ci_record = by_path.get(ci_path)
            if ci_record is not None:
                run_lines = [i for i, ln in enumerate(ci_record.lines(), start=1) if re.match(r"^\s*(?:-\s+)?run:\s*\S", ln)]
                line = run_lines[0] if run_lines else 1
                out.append(ExtensionPoint(
                    task="Add or change continuous integration",
                    where=ci_path,
                    how=Claim(f"Edit the {ci['system']} configuration in {ci_path}; it defines {len(run_lines)} run step(s) today.", [cite(ci_record, line, line + 1)]),
                ))

        readme = self.readme
        if readme:
            heads = _headings(readme)
            line = heads[0][1] if heads else 1
            titles = ", ".join(h[0] for h in heads[1:5])
            detail = f" Its sections include {titles}." if titles else ""
            out.append(ExtensionPoint(
                task="Update user-facing documentation",
                where=readme.path,
                how=Claim(f"Document user-facing changes in {readme.path}.{detail}", [cite(readme, line)]),
            ))
        return out[:6]

    def narrative(self) -> Narrative:
        return Narrative(
            overview=self._overview(),
            audience=self._audience(),
            tech_stack=self._tech_stack(),
            start_here=self._start_here(),
            glossary=self._glossary(),
            data_flow=self._data_flows(),
            where_to_add=self._where_to_add(),
            source="offline",
        )
