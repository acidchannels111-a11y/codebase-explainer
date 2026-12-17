"""Shared data model for every pipeline stage.

Narrative data is made of ``Claim`` objects. A claim is only useful if it
carries citations to real file paths and inclusive line ranges, so the verifier
can check it against the source and the report can render it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Citation:
    file: str
    start_line: int
    end_line: int
    excerpt: str = ""

    def label(self) -> str:
        if self.start_line == self.end_line:
            return f"{self.file}:{self.start_line}"
        return f"{self.file}:{self.start_line}-{self.end_line}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "excerpt": self.excerpt,
            "label": self.label(),
        }


@dataclass
class Claim:
    text: str
    citations: list[Citation] = field(default_factory=list)
    # Filled in by the verifier: supported | uncertain | unsupported | unverified
    status: str = "unverified"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "citations": [c.to_dict() for c in self.citations],
            "status": self.status,
            "note": self.note,
        }


@dataclass
class FileSummary:
    purpose: Claim
    key_points: list[Claim] = field(default_factory=list)
    role: str = ""
    source: str = "offline"  # offline | llm | cache

    def to_dict(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose.to_dict(),
            "key_points": [c.to_dict() for c in self.key_points],
            "role": self.role,
            "source": self.source,
        }


@dataclass
class ModuleSummary:
    purpose: Claim
    responsibilities: list[Claim] = field(default_factory=list)
    key_files: list[str] = field(default_factory=list)
    source: str = "offline"

    def to_dict(self) -> dict[str, Any]:
        return {
            "purpose": self.purpose.to_dict(),
            "responsibilities": [c.to_dict() for c in self.responsibilities],
            "key_files": self.key_files,
            "source": self.source,
        }


@dataclass
class FileRecord:
    path: str
    language: str
    size: int
    sha256: str
    line_count: int
    encoding: str = "utf-8"
    text: str = ""
    symbols: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    external_imports: list[str] = field(default_factory=list)
    is_entry_point: bool = False
    is_test: bool = False
    churn: int = 0
    churn_commits: int = 0
    score: float = 0.0
    rank: int = 0
    rank_reasons: list[str] = field(default_factory=list)
    selected: bool = True
    summary: FileSummary | None = None

    def line(self, number: int) -> str:
        if 1 <= number <= len(self.lines()):
            return self.lines()[number - 1]
        return ""

    def lines(self) -> list[str]:
        # Keep the line split identical to how citations are counted.
        return self.text.splitlines()

    def excerpt(self, start: int, end: int, limit: int = 600) -> str:
        chunk = "\n".join(self.lines()[start - 1 : end])
        if len(chunk) > limit:
            chunk = chunk[: limit - 1].rstrip() + "…"
        return chunk

    def public_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "language": self.language,
            "size": self.size,
            "line_count": self.line_count,
            "sha256": self.sha256,
            "encoding": self.encoding,
            "symbols": self.symbols,
            "imports": self.imports,
            "external_imports": self.external_imports,
            "is_entry_point": self.is_entry_point,
            "is_test": self.is_test,
            "churn": self.churn,
            "score": round(self.score, 4),
            "rank": self.rank,
            "rank_reasons": self.rank_reasons,
            "selected": self.selected,
        }


@dataclass
class Dependency:
    source: str
    target: str
    weight: int = 1
    kind: str = "import"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "weight": self.weight,
            "kind": self.kind,
        }


@dataclass
class Module:
    id: str
    name: str
    group: str
    files: list[str] = field(default_factory=list)
    summary: ModuleSummary | None = None
    depends_on: dict[str, int] = field(default_factory=dict)
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "files": self.files,
            "depends_on": self.depends_on,
            "score": round(self.score, 4),
            "summary": self.summary.to_dict() if self.summary else None,
        }


@dataclass
class Runbook:
    install: list[Claim] = field(default_factory=list)
    run: list[Claim] = field(default_factory=list)
    build: list[Claim] = field(default_factory=list)
    test: list[Claim] = field(default_factory=list)
    notes: list[Claim] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "install": [c.to_dict() for c in self.install],
            "run": [c.to_dict() for c in self.run],
            "build": [c.to_dict() for c in self.build],
            "test": [c.to_dict() for c in self.test],
            "notes": [c.to_dict() for c in self.notes],
        }


@dataclass
class StartHereItem:
    order: int
    file: str
    why: Claim


@dataclass
class GlossaryItem:
    term: str
    definition: Claim


@dataclass
class DataFlowStep:
    text: str
    file: str = ""
    citations: list[Citation] = field(default_factory=list)
    status: str = "unverified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "file": self.file,
            "citations": [c.to_dict() for c in self.citations],
            "status": self.status,
        }


@dataclass
class DataFlow:
    title: str
    summary: Claim
    steps: list[DataFlowStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "summary": self.summary.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
        }


@dataclass
class ExtensionPoint:
    task: str
    where: str
    how: Claim

    def to_dict(self) -> dict[str, Any]:
        return {"task": self.task, "where": self.where, "how": self.how.to_dict()}


@dataclass
class Detection:
    languages: dict[str, int] = field(default_factory=dict)
    frameworks: list[dict[str, str]] = field(default_factory=list)
    entry_points: list[str] = field(default_factory=list)
    test_tools: list[str] = field(default_factory=list)
    ci_systems: list[dict[str, Any]] = field(default_factory=list)
    package_manager: str = ""
    manifest_files: list[str] = field(default_factory=list)
    monorepo: bool = False
    packages: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "languages": self.languages,
            "frameworks": self.frameworks,
            "entry_points": self.entry_points,
            "test_tools": self.test_tools,
            "ci_systems": self.ci_systems,
            "package_manager": self.package_manager,
            "manifest_files": self.manifest_files,
            "monorepo": self.monorepo,
            "packages": self.packages,
            "notes": self.notes,
        }


@dataclass
class VerificationReport:
    method: str = "offline citation + lexical support"
    total_claims: int = 0
    supported: int = 0
    uncertain: int = 0
    removed: int = 0
    removed_claims: list[dict[str, str]] = field(default_factory=list)
    invalid_citations: int = 0
    verifier_model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "total_claims": self.total_claims,
            "supported": self.supported,
            "uncertain": self.uncertain,
            "removed": self.removed,
            "removed_claims": self.removed_claims,
            "invalid_citations": self.invalid_citations,
            "verifier_model": self.verifier_model,
        }


@dataclass
class Repository:
    root: str
    source: str
    name: str
    files: list[FileRecord] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_files_seen: int = 0
    total_bytes_seen: int = 0
    git_commits_examined: int = 0
    is_shallow: bool = False
    readme_path: str = ""
    detection: Detection = field(default_factory=Detection)

    def by_path(self) -> dict[str, FileRecord]:
        return {f.path: f for f in self.files}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "files": [f.public_dict() for f in self.files],
            "skipped": self.skipped,
            "warnings": self.warnings,
            "total_files_seen": self.total_files_seen,
            "total_bytes_seen": self.total_bytes_seen,
            "git_commits_examined": self.git_commits_examined,
            "is_shallow": self.is_shallow,
            "readme_path": self.readme_path,
            "detection": self.detection.to_dict(),
        }


@dataclass
class Narrative:
    overview: Claim = field(default_factory=lambda: Claim(""))
    audience: list[Claim] = field(default_factory=list)
    tech_stack: list[Claim] = field(default_factory=list)
    start_here: list[StartHereItem] = field(default_factory=list)
    glossary: list[GlossaryItem] = field(default_factory=list)
    data_flow: list[DataFlow] = field(default_factory=list)
    where_to_add: list[ExtensionPoint] = field(default_factory=list)
    source: str = "offline"
    dropped_start_here: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overview": self.overview.to_dict(),
            "audience": [c.to_dict() for c in self.audience],
            "tech_stack": [c.to_dict() for c in self.tech_stack],
            "start_here": [
                {"order": i.order, "file": i.file, "why": i.why.to_dict()}
                for i in self.start_here
            ],
            "glossary": [
                {"term": g.term, "definition": g.definition.to_dict()}
                for g in self.glossary
            ],
            "data_flow": [d.to_dict() for d in self.data_flow],
            "where_to_add": [w.to_dict() for w in self.where_to_add],
            "source": self.source,
            "dropped_start_here": self.dropped_start_here,
        }


@dataclass
class Analysis:
    repository: Repository
    dependencies: list[Dependency] = field(default_factory=list)
    modules: list[Module] = field(default_factory=list)
    narrative: Narrative = field(default_factory=Narrative)
    runbook: Runbook = field(default_factory=Runbook)
    verification: VerificationReport = field(default_factory=VerificationReport)
    generated_at: str = ""
    mode: str = "offline"
    model: str = ""
    duration_seconds: float = 0.0
    cached_summaries: int = 0
    llm_calls: int = 0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    actual_cost_usd: float = 0.0
    selected_files: int = 0
    total_files: int = 0

    def _repository_payload(self) -> dict[str, Any]:
        payload = self.repository.to_dict()
        summaries = {f.path: f.summary.to_dict() for f in self.repository.files if f.summary is not None}
        for item in payload["files"]:
            item["summary"] = summaries.get(item["path"])
        return payload

    def to_report_dict(self) -> dict[str, Any]:
        return {
            "meta": {
                "tool": "Codebase Explainer",
                "generated_at": self.generated_at,
                "mode": self.mode,
                "model": self.model,
                "duration_seconds": round(self.duration_seconds, 2),
                "cached_summaries": self.cached_summaries,
                "llm_calls": self.llm_calls,
                "llm_input_tokens": self.llm_input_tokens,
                "llm_output_tokens": self.llm_output_tokens,
                "estimated_cost_usd": round(self.estimated_cost_usd, 4),
                "actual_cost_usd": round(self.actual_cost_usd, 4),
                "selected_files": self.selected_files,
                "total_files": self.total_files,
            },
            "repository": self._repository_payload(),
            "dependencies": [d.to_dict() for d in self.dependencies],
            "modules": [m.to_dict() for m in self.modules],
            "narrative": self.narrative.to_dict(),
            "runbook": self.runbook.to_dict(),
            "verification": self.verification.to_dict(),
        }
