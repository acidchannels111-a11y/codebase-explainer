"""Extract run/build/test instructions from README, Makefile and CI config.

Commands are copied, never composed: each one is a real line (or backslash
continuation) from a file in the repository, with a citation to that line.
"""

from __future__ import annotations

import posixpath
import re

from .models import Citation, Claim, FileRecord, Repository, Runbook

SHELL_FENCES = {"", "sh", "bash", "shell", "console", "zsh", "terminal", "text", "plain", "text-only"}
SHELL_CONTINUATION = "\\"
MAX_PER_SECTION = 6


def _claim(record: FileRecord, start: int, end: int, text: str) -> Claim:
    citation = Citation(file=record.path, start_line=start, end_line=max(start, end), excerpt=record.excerpt(start, max(start, end)))
    return Claim(text=text.strip(), citations=[citation])


def _classify(command: str, hint: str = "") -> str | None:
    cmd = command.strip()
    lower = cmd.lower()
    if not cmd or cmd.startswith("#"):
        return None
    # Remove common prompt prefixes and leading env assignments for matching.
    probe = re.sub(r"^(\$\s*|>\s*)", "", lower)
    probe = re.sub(r"^[a-z_][a-z0-9_]*=\S+\s+", "", probe)
    first = probe.split()[0] if probe.split() else ""
    test_patterns = [
        r"\bpytest\b", r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?test\b", r"\bcargo\s+test\b",
        r"\bgo\s+test\b", r"\bmake\s+test\b", r"\btox\b", r"\bnox\b", r"\bvitest\b",
        r"\bjest\b", r"\bplaywright\s+test\b", r"\bctest\b", r"\bmvn\s+test\b",
        r"\bgradle\w*\s+test\b", r"\brspec\b", r"\bphpunit\b", r"\bdotnet\s+test\b",
        r"\bunittest\b", r"\bpixi\s+run\s+test\b", r"\bjust\s+test\b",
    ]
    install_patterns = [
        r"\bpip3?\s+install\b", r"\buv\s+(sync|pip\s+install|venv)\b", r"\bpoetry\s+install\b",
        r"\bpipenv\s+install\b", r"\bpixi\s+install\b", r"\b(npm|pnpm|yarn|bun)\s+(install|ci|i)\b",
        r"^yarn$", r"\bbundle\s+install\b", r"\bcomposer\s+install\b", r"\bgo\s+mod\s+download\b",
        r"\bcargo\s+fetch\b", r"\bconda\s+env\s+create\b", r"\bmamba\s+env\s+create\b",
        r"\bmake\s+install\b", r"\bjust\s+install\b", r"\bdotnet\s+restore\b",
    ]
    build_patterns = [
        r"\bmake(\s+build)?$", r"\bmake\s+build\b", r"\bcargo\s+build\b", r"\bgo\s+build\b",
        r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?build\b", r"\bvite\s+build\b", r"\bwebpack\b",
        r"^tsc(\s|$)", r"\bmvn\s+(package|install)\b", r"\bgradle\w*\s+build\b",
        r"\bdotnet\s+build\b", r"\bcmake\s+--build\b", r"\bdocker\s+build\b",
        r"\bjust\s+build\b", r"\bpixi\s+run\s+build\b",
    ]
    run_patterns = [
        r"\bcargo\s+run\b", r"\bgo\s+run\b", r"\bmake\s+(run|dev|start|serve)\b",
        r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?(start|dev|serve)\b", r"\bjust\s+(run|dev)\b",
        r"\bpixi\s+run\s+(?!test\b|build\b|install\b)\w", r"\b(uv|poetry|pipenv)\s+run\b",
        r"\bflask\s+run\b", r"\buvicorn\b", r"\bgunicorn\b", r"\bstreamlit\s+run\b",
        r"\bdocker(\s+compose|-compose)\s+up\b", r"\bdocker\s+run\b", r"\bpython3?\s+-m\b",
        r"\bpython3?\s+\S+\.py\b", r"\bnode\s+\S+", r"\bdeno\s+run\b", r"\bbun\s+run\s+\S+\.\w+",
        r"^python3?(\s|$)",
    ]
    if any(re.search(p, probe) for p in test_patterns):
        return "test"
    if any(re.search(p, probe) for p in install_patterns):
        return "install"
    if any(re.search(p, probe) for p in build_patterns):
        return "build"
    if any(re.search(p, probe) for p in run_patterns):
        return "run"
    if hint in {"test", "install", "build", "run"}:
        if hint == "run" and first in {"pytest", "tox", "nox"}:
            return "test"
        return hint
    return None


def _heading_hint(text: str) -> str:
    lower = text.lower()
    if re.search(r"\b(test|tests|testing|pytest|spec)\b", lower):
        return "test"
    if re.search(r"\b(install|installation|setup|set up|requirements|dependencies|getting started)\b", lower):
        return "install"
    if re.search(r"\b(build|compile|package|release|distribution)\b", lower):
        return "build"
    if re.search(r"\b(run|usage|using|start|quickstart|quick start|develop|development|serve|launch|example)\b", lower):
        return "run"
    return ""


def _add(bucket: list[Claim], seen: set[str], claim: Claim) -> None:
    key = " ".join(claim.text.split())
    if not key or key in seen:
        return
    if len(bucket) >= MAX_PER_SECTION:
        return
    seen.add(key)
    bucket.append(claim)


def _readme_commands(record: FileRecord, buckets: dict[str, list[Claim]], seen: set[str]) -> None:
    lines = record.lines()
    heading = ""
    hint = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading_match:
            heading = heading_match.group(2).strip().strip("#").strip()
            hint = _heading_hint(heading)
            i += 1
            continue
        # Setext heading (underline of === or ---).
        if i + 1 < len(lines) and stripped and re.match(r"^(=+|-+)\s*$", lines[i + 1].strip()) and len(lines[i + 1].strip()) >= 3:
            heading = stripped
            hint = _heading_hint(heading)
            i += 2
            continue
        fence = re.match(r"^\s*(```+|~~~+)\s*([\w+-]*)\s*$", line)
        if fence:
            marker = fence.group(1)
            lang = fence.group(2).lower()
            block: list[tuple[int, str]] = []
            j = i + 1
            while j < len(lines) and not re.match(rf"^\s*{re.escape(marker[0])}{{{len(marker)},}}\s*$", lines[j]):
                block.append((j + 1, lines[j]))
                j += 1
            if lang in SHELL_FENCES:
                _commands_from_block(record, block, hint, buckets, seen)
            i = j + 1
            continue
        # A README line that is itself a command (for example "Run `pixi run test`").
        for inline in re.findall(r"`([^`\n]{2,120})`", line):
            if _looks_like_command(inline):
                kind = _classify(inline, hint)
                if kind:
                    _add(buckets[kind], seen, _claim(record, i + 1, i + 1, inline))
        i += 1


def _looks_like_command(text: str) -> bool:
    first = text.strip().split()[0] if text.strip() else ""
    return bool(re.match(r"^(pixi|python3?|pytest|uv|poetry|pip3?|npm|pnpm|yarn|bun|cargo|go|make|just|tox|nox|node|flask|uvicorn|docker|bundle|composer|dotnet|mvn|gradle|\./)\b", first))


def _commands_from_block(
    record: FileRecord,
    block: list[tuple[int, str]],
    hint: str,
    buckets: dict[str, list[Claim]],
    seen: set[str],
) -> None:
    buf: list[str] = []
    start = 0
    end = 0

    def flush() -> None:
        nonlocal buf
        if not buf:
            return
        command = " ".join(part.strip() for part in buf)
        command = re.sub(r"^(\$\s*|>\s*)", "", command)
        command = command.replace(SHELL_CONTINUATION, "").strip()
        kind = _classify(command, hint)
        if kind:
            _add(buckets[kind], seen, _claim(record, start, end, command))
        buf = []

    for number, raw in block:
        text = raw.rstrip()
        stripped = text.strip()
        if not stripped:
            flush()
            continue
        if not buf:
            if stripped.startswith("#"):
                continue
            if stripped.startswith(("$ ", "> ")):
                stripped = stripped[2:]
                text = stripped
            start = number
            buf = [text]
        else:
            buf.append(text)
        end = number
        if not text.rstrip().endswith(SHELL_CONTINUATION):
            flush()
    flush()


def _makefile_commands(record: FileRecord, buckets: dict[str, list[Claim]], seen: set[str]) -> None:
    lines = record.lines()
    i = 0
    targets: list[tuple[str, list[tuple[int, str]]]] = []
    while i < len(lines):
        line = lines[i]
        target_match = re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", line)
        if target_match and not line.startswith("\t"):
            name = target_match.group(1)
            number = i + 1
            j = i + 1
            recipe: list[tuple[int, str]] = []
            while j < len(lines) and not re.match(r"^[A-Za-z0-9_.%-]+\s*:(?!=)", lines[j]):
                if lines[j].startswith("\t"):
                    recipe.append((j + 1, lines[j].strip()))
                j += 1
            targets.append((name, recipe or [(number, "")]))
            i = j
            continue
        i += 1
    for name, recipe in targets:
        hint = _heading_hint(name)
        if hint not in {"test", "install", "build", "run"}:
            continue
        target_line = recipe[0][0]
        command = f"make {name}"
        _add(buckets[hint], seen, _claim(record, target_line, target_line, command))
        if len(recipe) == 1 and recipe[0][1]:
            inner = recipe[0][1]
            if not inner.startswith("@") and _classify(inner, hint) == hint:
                _add(buckets[hint], seen, _claim(record, recipe[0][0], recipe[0][0], inner))


def _ci_commands(record: FileRecord, buckets: dict[str, list[Claim]], seen: set[str]) -> None:
    lines = record.lines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        value = m.group(2).strip()
        number = i + 1
        if value in {"|", "|-", ">", ">-"} or value == "":
            j = i + 1
            block: list[tuple[int, str]] = []
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= indent:
                    break
                if nxt.strip():
                    block.append((j + 1, nxt.strip()))
                j += 1
            _commands_from_block(record, block, "", buckets, seen)
            i = j
            continue
        command = value.strip("'\"")
        kind = _classify(command, "")
        if kind:
            _add(buckets[kind], seen, _claim(record, number, number, command))
        i += 1


def build_runbook(repo: Repository) -> Runbook:
    buckets: dict[str, list[Claim]] = {"install": [], "run": [], "build": [], "test": []}
    seen: set[str] = set()
    by_path = repo.by_path()

    if repo.readme_path and repo.readme_path in by_path:
        _readme_commands(by_path[repo.readme_path], buckets, seen)

    makefiles = [r for r in repo.files if posixpath.basename(r.path) in {"Makefile", "GNUmakefile", "makefile"} and r.path.count("/") == 0]
    for record in makefiles:
        _makefile_commands(record, buckets, seen)

    ci_files = []
    for system in repo.detection.ci_systems:
        for path in system["files"]:
            if path in by_path and path not in ci_files:
                ci_files.append(path)
    for path in ci_files:
        _ci_commands(by_path[path], buckets, seen)

    notes: list[Claim] = []
    if not repo.readme_path:
        anchor = (makefiles[0] if makefiles else (by_path[repo.detection.manifest_files[0]] if repo.detection.manifest_files else None))
        if anchor is not None:
            notes.append(_claim(anchor, 1, 1, "No README was found at the repository root; commands below come from manifests, Makefile and CI configuration."))
    return Runbook(install=buckets["install"], run=buckets["run"], build=buckets["build"], test=buckets["test"], notes=notes)
