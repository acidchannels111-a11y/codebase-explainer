"""Prompt construction and tolerant JSON extraction for the LLM path."""

from __future__ import annotations

import json
from typing import Any

from .models import Claim, FileRecord, Module, Repository, Runbook

CITATION_RULES = """Every statement must be an object with:
  "text": one clear sentence,
  "citations": [{"file": "<repo-relative path>", "start_line": <int>, "end_line": <int>}]
Use inclusive 1-based line numbers that really exist in that file, taken only from the context below.
Cite the fewest lines that actually support the statement. Never invent files, functions, commands or
behaviour. If the context does not support a statement, omit it. Return JSON only, no markdown fences."""

SYSTEM_FILE = f"""You are a precise codebase guide writing one file summary for a new developer.
{CITATION_RULES}
Return one JSON object with this exact shape:
{{
  "purpose": {{"text": "one sentence on what this file is for", "citations": [...]}},
  "key_points": [{{"text": "specific, useful fact a newcomer needs", "citations": [...]}}],
  "role": "entry point | core logic | data model | API surface | test | documentation | configuration | support"
}}
Write 2 to 4 key_points. Do not describe code that is not shown. If the file is truncated, do not claim
anything about the omitted lines."""

SYSTEM_MODULE = f"""You are a precise codebase guide summarising one module (a cluster of related files).
{CITATION_RULES}
Return one JSON object:
{{
  "purpose": {{"text": "one sentence on the module's job", "citations": [...]}},
  "responsibilities": [{{"text": "one responsibility or notable design fact", "citations": [...]}}],
  "key_files": ["path", "..."]
}}
key_files must be existing paths from the module, most important first (2 to 4). responsibilities: 2 to 4.
Base every statement on the supplied file summaries and facts; do not guess hidden behaviour."""

SYSTEM_REPO = f"""You are a senior engineer writing the orientation guide for a new developer joining this repository.
{CITATION_RULES}
Return one JSON object with exactly these keys:
{{
  "overview": {{"text": "2-3 sentences: what the project does and how it is organised", "citations": [...]}},
  "audience": [{{"text": "who it is for and what they use it for", "citations": [...]}}],
  "tech_stack": [{{"text": "technology and its role here, e.g. 'Python: implementation language'", "citations": [...]}}],
  "start_here": [{{"file": "existing path", "why": {{"text": "why read this file first", "citations": [...]}}}}],
  "glossary": [{{"term": "project-specific term", "definition": {{"text": "what it means here", "citations": [...]}}}}],
  "data_flow": [{{"title": "short title", "summary": {{"text": "what the trace shows", "citations": [...]}},
                 "steps": [{{"text": "what happens at this file", "file": "existing path", "citations": [...]}}]}}],
  "where_to_add": [{{"task": "common change, e.g. 'Add a new CLI command'", "where": "file or directory",
                      "how": {{"text": "what to change and how to verify it", "citations": [...]}}}}]
}}
Rules:
- start_here: at most 5 real files in reading order, implementation code before tests/config, each with a citation.
- audience: 1-3 statements grounded in the README/manifests; empty list if the sources do not say.
- tech_stack: one entry per important language/framework/tool, each grounded in a manifest or file.
- glossary: 4-8 genuinely project-specific terms (not generic programming words); definitions grounded in code/docs.
- data_flow: 1-2 concrete traces. Prefer a real command or request from the README/entry points, following the
  import graph and summaries. Each trace has 3-6 steps. If the evidence only supports a static import trace, say so.
- where_to_add: 4-6 extension points (new command, endpoint, test, dependency, config, docs...).
- Never cite a path that is not listed in the context."""

SYSTEM_VERIFY = """You are a strict fact-checking editor. For each numbered CLAIM you receive its text and the
exact source EXCERPTS its citations point to. Decide whether the excerpts support the whole claim:
- "supported": every factual part of the claim is stated or directly shown in the excerpts.
- "uncertain": partly supported, or the excerpts are related but do not establish the claim.
- "unsupported": contradicted, or the excerpts do not support the claim.
Be conservative: plausible-sounding but unproven claims are "uncertain" or "unsupported". Do not use outside
knowledge about the project. Return JSON only:
{"verdicts": [{"id": <int>, "verdict": "supported|uncertain|unsupported", "reason": "short reason"}]}
Include exactly one verdict per claim id."""


def estimation_block(record: FileRecord, max_chars: int) -> str:
    """Render a file with line numbers, keeping head and tail when too large."""
    lines = record.lines()
    if not lines:
        return "(empty file)"
    full = "\n".join(f"{i + 1}: {line}" for i, line in enumerate(lines))
    if len(full) <= max_chars:
        return full
    # Keep roughly 65% from the top and 25% from the bottom, split on line boundaries.
    head_budget = int(max_chars * 0.65)
    tail_budget = int(max_chars * 0.25)
    head: list[str] = []
    used = 0
    head_end = 0
    for i, line in enumerate(lines):
        row = f"{i + 1}: {line}"
        if used + len(row) + 1 > head_budget:
            break
        head.append(row)
        used += len(row) + 1
        head_end = i + 1
    tail: list[str] = []
    used = 0
    tail_start = len(lines)
    for i in range(len(lines) - 1, head_end, -1):
        row = f"{i + 1}: {lines[i]}"
        if used + len(row) + 1 > tail_budget:
            break
        tail.append(row)
        used += len(row) + 1
        tail_start = i
    tail.reverse()
    omitted = max(0, tail_start - head_end)
    if not head and tail:
        return "\n".join(tail)
    if not tail:
        return "\n".join(head)
    return "\n".join(head) + f"\n... [{omitted} lines omitted] ...\n" + "\n".join(tail)


def _list(values: list[str], limit: int = 20) -> str:
    if not values:
        return "(none)"
    shown = ", ".join(values[:limit])
    return shown + (f" (+{len(values) - limit} more)" if len(values) > limit else "")


def file_prompt(record: FileRecord, max_chars: int) -> str:
    return f"""FILE: {record.path}
LANGUAGE: {record.language}
LINES: {record.line_count}
SIZE: {record.size} bytes
TOP-LEVEL SYMBOLS: {_list(record.symbols)}
LOCAL IMPORTS: {_list(record.imports)}
EXTERNAL IMPORTS: {_list(record.external_imports, 12)}
IS TEST FILE: {"yes" if record.is_test else "no"}
IS ENTRY POINT: {"yes" if record.is_entry_point else "no"}

CONTENT (line number: source):
{estimation_block(record, max_chars)}"""


def _claims_as_lines(claims: list[Claim], indent: str = "  ") -> str:
    out = []
    for claim in claims:
        labels = ", ".join(c.label() for c in claim.citations) or "no citation"
        out.append(f"{indent}- {claim.text} [{labels}]")
    return "\n".join(out) if out else f"{indent}- (none)"


def module_prompt(module: Module, modules_by_id: dict[str, Module], by_path: dict[str, FileRecord]) -> str:
    parts = [
        f"MODULE: {module.name}",
        f"MODULE ID: {module.id}",
        f"PACKAGE GROUP: {module.group or '(single-package repository)'}",
        f"FILES IN MODULE ({len(module.files)}):",
    ]
    for path in module.files[:60]:
        record = by_path[path]
        flags = []
        if record.is_entry_point:
            flags.append("entry point")
        if record.is_test:
            flags.append("test")
        parts.append(
            f"  - {path} ({record.language}, {record.line_count} lines, rank {record.rank}, score {record.score:.2f}"
            + (", " + ", ".join(flags) if flags else "") + ")"
        )
    if len(module.files) > 60:
        parts.append(f"  ... and {len(module.files) - 60} more files")
    parts.append("")
    parts.append("FILE SUMMARIES (use these and cite their source files/lines):")
    count = 0
    budget = 0
    for path in module.files:
        record = by_path[path]
        if record.summary is None or count >= 30 or budget > 24000:
            continue
        block = f"  FILE {path}:\n    purpose: {record.summary.purpose.text} [{', '.join(c.label() for c in record.summary.purpose.citations) or 'no citation'}]\n"
        if record.summary.key_points:
            block += _claims_as_lines(record.summary.key_points, "    - ") + "\n"
        parts.append(block.rstrip())
        budget += len(block)
        count += 1
    dependencies = []
    for target_id, weight in module.depends_on.items():
        target = modules_by_id.get(target_id)
        if target:
            dependencies.append(f"  - {target.name} ({target.id}): {weight} import edge(s)")
    parts.append("")
    parts.append("DEPENDS ON MODULES:")
    parts.extend(dependencies or ["  (none)"])
    return "\n".join(parts)


def _compact_summary(record: FileRecord, limit: int = 2) -> str:
    if record.summary is None:
        return "  (no summary)"
    lines = [f"  purpose: {record.summary.purpose.text} [{', '.join(c.label() for c in record.summary.purpose.citations) or 'no citation'}]"]
    for claim in record.summary.key_points[:limit]:
        lines.append(f"  - {claim.text} [{', '.join(c.label() for c in claim.citations) or 'no citation'}]")
    return "\n".join(lines)


def repo_prompt(
    repo: Repository,
    modules: list[Module],
    runbook: Runbook,
    selected: list[FileRecord],
    max_chars: int = 3200,
) -> str:
    by_path = repo.by_path()
    d = repo.detection
    parts: list[str] = []
    parts.append(f"REPOSITORY: {repo.name}")
    parts.append("LANGUAGE COUNTS: " + (", ".join(f"{k}: {v}" for k, v in d.languages.items()) or "(none)"))
    parts.append("FRAMEWORKS: " + (", ".join(f"{f['name']} ({f['evidence']})" for f in d.frameworks) or "(none detected)"))
    parts.append("PACKAGE MANAGER: " + (d.package_manager or "(not detected)"))
    parts.append("ENTRY POINTS: " + _list(d.entry_points))
    parts.append("TEST TOOLS: " + _list(d.test_tools))
    parts.append("CI: " + (", ".join(f"{c['system']} ({', '.join(c['files'])})" for c in d.ci_systems) or "(none)"))
    parts.append("MONOREPO: " + ("yes — " + ", ".join(f"{p['name']} at {p['path']}" for p in d.packages) if d.monorepo else "no"))
    parts.append(f"GIT: {repo.git_commits_examined} commit(s) examined" + (" (shallow clone)" if repo.is_shallow else ""))
    parts.append(
        "RUNBOOK COMMANDS: "
        + " | ".join(f"{name}: {', '.join(c.text for c in getattr(runbook, name)) or '(none)'}" for name in ("install", "run", "build", "test"))
    )

    if repo.readme_path and repo.readme_path in by_path:
        readme = by_path[repo.readme_path]
        parts.append("")
        parts.append(f"README ({repo.readme_path}, numbered):")
        parts.append(estimation_block(readme, max_chars))
    else:
        parts.append("")
        parts.append("README: none found at the repository root.")

    parts.append("")
    parts.append("MODULES (clusters of files; use exact ids/paths):")
    modules_by_id = {m.id: m for m in modules}
    for module in modules:
        parts.append(f"  MODULE {module.id} | name={module.name} | group={module.group or '(single package)'} | {len(module.files)} files")
        if module.summary:
            parts.append(f"    purpose: {module.summary.purpose.text} [{', '.join(c.label() for c in module.summary.purpose.citations) or 'no citation'}]")
            for claim in module.summary.responsibilities:
                parts.append(f"    - {claim.text} [{', '.join(c.label() for c in claim.citations) or 'no citation'}]")
            parts.append("    key files: " + _list(module.summary.key_files, 6))
        if module.depends_on:
            ids = [f"{modules_by_id[mid].name} ({mid})" for mid in module.depends_on if mid in modules_by_id]
            parts.append("    depends on: " + ", ".join(ids))
    parts.append("")
    parts.append(f"TOP FILES ({len(selected)} analysed, ordered by importance):")
    for record in selected[:24]:
        parts.append(f"  FILE {record.path} (rank {record.rank}, {record.language}, {record.line_count} lines" + (", entry point" if record.is_entry_point else "") + (", test" if record.is_test else "") + "):")
        parts.append(_compact_summary(record, 2))
    parts.append("")
    parts.append("Every path mentioned above exists in the repository. Cite only those files and line numbers that exist for them.")
    return "\n".join(parts)


def claims_for_verification(claims: list[Claim], limit_chars: int = 900) -> list[dict[str, Any]]:
    out = []
    for index, claim in enumerate(claims, start=1):
        excerpts = []
        for citation in claim.citations:
            excerpts.append({"file": citation.file, "lines": f"{citation.start_line}-{citation.end_line}", "excerpt": citation.excerpt[:limit_chars]})
        out.append({"id": index, "claim": claim.text, "excerpts": excerpts})
    return out


def verification_prompt(batch: list[dict[str, Any]]) -> str:
    return "Verify these claims against their cited excerpts.\n\n" + json.dumps(batch, ensure_ascii=False, indent=1)


def extract_json(text: str) -> Any:
    """Parse a JSON object out of a model reply, tolerating fences and chatter."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty model reply")
    cleaned = text.strip()
    fence = cleaned.find("```")
    if fence != -1:
        end = cleaned.find("```", fence + 3)
        if end != -1:
            block = cleaned[fence + 3 : end]
            block = block.split("\n", 1)[1] if "\n" in block and block.split("\n", 1)[0].strip().lower() in {"json", "jsonc", ""} else block
            try:
                return json.loads(block.strip())
            except json.JSONDecodeError:
                pass
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for start in [i for i, ch in enumerate(cleaned) if ch in "{["]:
        try:
            value, _end = decoder.raw_decode(cleaned[start:])
            if isinstance(value, (dict, list)):
                return value
        except json.JSONDecodeError:
            continue
    raise ValueError("no valid JSON object found in model reply")
