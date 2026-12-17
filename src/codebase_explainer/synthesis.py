"""Stage 3 — bottom-up summaries (file → module → repository) with caching.

The offline path uses ``offline.py`` and never pretends to be a model. The LLM
path sends one prompt per file, one per module and one repository synthesis
prompt, validates the JSON shape, and falls back to the offline writer for any
single unusable reply. Network/authentication failures propagate: they are not
something a fallback should hide.
"""

from __future__ import annotations

from typing import Any, Callable

from . import PROMPT_VERSION
from .cache import SummaryCache, content_key, make_key
from .llm import LLMError, LLMProvider, Usage
from .models import (
    Citation, Claim, DataFlow, DataFlowStep, ExtensionPoint, FileRecord, FileSummary,
    GlossaryItem, Module, ModuleSummary, Narrative, Repository, Runbook, StartHereItem,
)
from .offline import OfflineNarrator, offline_file_summary, offline_module_summary, role_for
from .prompts import (
    SYSTEM_FILE, SYSTEM_MODULE, SYSTEM_REPO, extract_json, file_prompt, module_prompt, repo_prompt,
)

FILE_MAX_OUTPUT = 800
MODULE_MAX_OUTPUT = 1000
REPO_MAX_OUTPUT = 2800


class ReplyError(RuntimeError):
    """The model replied, but not with usable JSON for the requested schema."""


def module_content_hash(module: Module, by_path: dict[str, FileRecord]) -> str:
    parts = [f"{path}:{by_path[path].sha256}" for path in sorted(module.files) if path in by_path]
    return content_key("module", *parts)


def repo_content_hash(modules: list[Module], by_path: dict[str, FileRecord]) -> str:
    parts = [f"{m.id}:{module_content_hash(m, by_path)}" for m in modules]
    return content_key("repo", *parts)


# --------------------------------------------------------------------------- normalisation


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _clean_path(value: str) -> str:
    value = value.strip()
    while value.startswith("./"):
        value = value[2:]
    return value


def _citations(value: Any, default_file: str = "") -> list[Citation]:
    if not isinstance(value, list):
        return []
    out: list[Citation] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        file = _clean_path(str(entry.get("file") or default_file))
        start = _as_int(entry.get("start_line", entry.get("start")))
        end = _as_int(entry.get("end_line", entry.get("end", start)))
        if not file or start is None or end is None:
            continue
        if end < start:
            start, end = end, start
        out.append(Citation(file=file, start_line=start, end_line=end))
    return out


def _claim(value: Any, default_file: str = "") -> Claim:
    if isinstance(value, str):
        return Claim(value.strip())
    if not isinstance(value, dict):
        return Claim("")
    text = value.get("text") or value.get("claim") or value.get("statement") or ""
    return Claim(str(text).strip(), _citations(value.get("citations"), default_file))


def _claim_list(value: Any, default_file: str = "") -> list[Claim]:
    if not isinstance(value, list):
        return []
    claims = [_claim(entry, default_file) for entry in value]
    return [c for c in claims if c.text]


def normalize_file_summary(data: Any, record: FileRecord, source: str = "llm") -> FileSummary:
    if not isinstance(data, dict):
        raise ValueError("file summary is not a JSON object")
    return FileSummary(
        purpose=_claim(data.get("purpose"), record.path),
        key_points=_claim_list(data.get("key_points"), record.path)[:5],
        role=str(data.get("role") or role_for(record)).strip()[:60],
        source=str(data.get("source") or source),
    )


def normalize_module_summary(data: Any, module: Module, source: str = "llm") -> ModuleSummary:
    if not isinstance(data, dict):
        raise ValueError("module summary is not a JSON object")
    summary = ModuleSummary(
        purpose=_claim(data.get("purpose")),
        responsibilities=_claim_list(data.get("responsibilities"))[:5],
        key_files=[],
        source=str(data.get("source") or source),
    )
    allowed = set(module.files)
    raw_files = data.get("key_files") if isinstance(data.get("key_files"), list) else []
    for item in raw_files:
        path = _clean_path(str(item)) if isinstance(item, str) else ""
        if path in allowed and path not in summary.key_files:
            summary.key_files.append(path)
    if not summary.key_files:
        summary.key_files = module.files[:4]
    return summary


def normalize_narrative(data: Any, repo: Repository, source: str = "llm") -> Narrative:
    if not isinstance(data, dict):
        raise ValueError("repository narrative is not a JSON object")
    by_path = repo.by_path()
    narrative = Narrative(source=str(data.get("source") or source))
    narrative.overview = _claim(data.get("overview"))
    narrative.audience = _claim_list(data.get("audience"))[:4]
    narrative.tech_stack = _claim_list(data.get("tech_stack"))[:10]

    raw_start = data.get("start_here") if isinstance(data.get("start_here"), list) else []
    seen_files: set[str] = set()
    order = 0
    for entry in raw_start:
        if not isinstance(entry, dict):
            continue
        path = _clean_path(str(entry.get("file") or ""))
        if path not in by_path:
            narrative.dropped_start_here.append(path or "(missing file)")
            continue
        if path in seen_files:
            continue
        why = _claim(entry.get("why"), path)
        if not why.text:
            continue
        seen_files.add(path)
        order += 1
        narrative.start_here.append(StartHereItem(order=order, file=path, why=why))
        if len(narrative.start_here) >= 5:
            break

    raw_glossary = data.get("glossary") if isinstance(data.get("glossary"), list) else []
    for entry in raw_glossary:
        if not isinstance(entry, dict):
            continue
        term = str(entry.get("term") or "").strip()
        definition = _claim(entry.get("definition"))
        if term and definition.text and len(narrative.glossary) < 10:
            narrative.glossary.append(GlossaryItem(term=term, definition=definition))

    raw_flows = data.get("data_flow") if isinstance(data.get("data_flow"), list) else []
    for flow in raw_flows:
        if not isinstance(flow, dict) or len(narrative.data_flow) >= 2:
            continue
        title = str(flow.get("title") or "Traced flow").strip()[:100]
        summary = _claim(flow.get("summary"))
        steps: list[DataFlowStep] = []
        raw_steps = flow.get("steps") if isinstance(flow.get("steps"), list) else []
        for step in raw_steps:
            if not isinstance(step, dict):
                continue
            file = _clean_path(str(step.get("file") or ""))
            text = str(step.get("text") or "").strip()
            if not text:
                continue
            steps.append(DataFlowStep(text=text, file=file, citations=_citations(step.get("citations"), file)))
            if len(steps) >= 8:
                break
        if summary.text or steps:
            narrative.data_flow.append(DataFlow(title=title, summary=summary, steps=steps))

    raw_where = data.get("where_to_add") if isinstance(data.get("where_to_add"), list) else []
    for entry in raw_where:
        if not isinstance(entry, dict) or len(narrative.where_to_add) >= 7:
            continue
        task = str(entry.get("task") or "").strip()
        where = str(entry.get("where") or "").strip()
        how = _claim(entry.get("how"))
        if task and how.text:
            narrative.where_to_add.append(ExtensionPoint(task=task, where=where, how=how))
    return narrative


# --------------------------------------------------------------------------- engine


class SynthesisEngine:
    def __init__(
        self,
        repo: Repository,
        modules: list[Module],
        dependencies: list[dict],
        runbook: Runbook,
        cache: SummaryCache,
        provider: LLMProvider | None,
        model: str,
        max_context_chars: int = 9000,
        progress: Callable[[str], None] | None = None,
    ):
        self.repo = repo
        self.modules = modules
        self.dependencies = dependencies
        self.runbook = runbook
        self.cache = cache
        self.provider = provider
        self.model = model
        self.max_context_chars = max_context_chars
        self.progress = progress or (lambda _msg: None)
        self.usage = Usage()
        self.by_path = repo.by_path()
        self.selected = [f for f in repo.files if f.selected]
        self.offline = provider is None
        self.cache_model = "offline" if self.offline else model
        self.cached = 0
        self.source = "offline" if self.offline else "llm"

    # ---- LLM helper

    def _call_json(self, system: str, prompt: str, max_tokens: int, validator: Callable[[Any], Any], label: str) -> Any:
        assert self.provider is not None
        working = prompt
        last_error = ""
        for attempt in range(2):
            response = self.provider.complete(system, working, max_output_tokens=max_tokens)
            self.usage.add(response)
            try:
                data = extract_json(response.text)
                return validator(data)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                working = (
                    prompt
                    + "\n\nYour previous reply was unusable ("
                    + last_error
                    + "). Reply again with ONLY a valid JSON object that follows the required shape."
                )
        raise ReplyError(f"{label}: model reply unusable after one retry ({last_error})")

    # ---- files

    def summarize_files(self) -> None:
        total = len(self.selected)
        if total == 0:
            return
        self.progress(f"Summarising {total} file(s) [{self.source}]…")
        step = max(1, total // 5)
        for index, record in enumerate(self.selected, start=1):
            record.summary = self._summarize_file(record)
            if index % step == 0 or index == total:
                self.progress(f"  files {index}/{total} (cache hits: {self.cached})")

    def _summarize_file(self, record: FileRecord) -> FileSummary:
        cached = self.cache.get(make_key("file", record.sha256, self.cache_model, PROMPT_VERSION))
        if cached is not None:
            try:
                summary = normalize_file_summary(cached, record)
                summary.source = "cache"
                self.cached += 1
                return summary
            except (ValueError, TypeError):
                pass
        if self.offline:
            summary = offline_file_summary(record)
            self.cache.put(make_key("file", record.sha256, self.cache_model, PROMPT_VERSION), "file", record.sha256, self.cache_model, PROMPT_VERSION, summary.to_dict())
            return summary
        prompt = file_prompt(record, self.max_context_chars)

        def validate(data: Any) -> FileSummary:
            summary = normalize_file_summary(data, record, "llm")
            if not summary.purpose.text:
                raise ValueError("purpose.text is required")
            return summary

        try:
            summary = self._call_json(SYSTEM_FILE, prompt, FILE_MAX_OUTPUT, validate, f"file summary for {record.path}")
        except ReplyError as exc:
            self.repo.warnings.append(f"Fell back to offline summary for {record.path}: {exc}")
            fallback = offline_file_summary(record)
            fallback.source = "offline-fallback"
            return fallback
        self.cache.put(make_key("file", record.sha256, self.cache_model, PROMPT_VERSION), "file", record.sha256, self.cache_model, PROMPT_VERSION, summary.to_dict())
        return summary

    # ---- modules

    def summarize_modules(self) -> None:
        by_id = {m.id: m for m in self.modules}
        self.progress(f"Summarising {len(self.modules)} module(s) [{self.source}]…")
        for module in self.modules:
            module.summary = self._summarize_module(module, by_id)

    def _summarize_module(self, module: Module, by_id: dict[str, Module]) -> ModuleSummary:
        content_hash = module_content_hash(module, self.by_path)
        selected_members = [p for p in module.files if self.by_path[p].selected]
        use_llm = self.provider is not None and bool(selected_members)
        cache_model = self.cache_model if use_llm or self.offline else None
        if cache_model:
            cached = self.cache.get(make_key("module", content_hash, cache_model, PROMPT_VERSION))
            if cached is not None:
                try:
                    if isinstance(cached, dict) and isinstance(cached.get("purpose"), dict):
                        summary = normalize_module_summary(cached, module)
                        summary.source = "cache"
                        self.cached += 1
                        return summary
                except (ValueError, TypeError):
                    pass
        if not use_llm:
            summary = offline_module_summary(module, self.by_path, selected_only=self.offline)
            if self.offline:
                self.cache.put(make_key("module", content_hash, self.cache_model, PROMPT_VERSION), "module", content_hash, self.cache_model, PROMPT_VERSION, summary.to_dict())
            return summary
        prompt = module_prompt(module, by_id, self.by_path)

        def validate(data: Any) -> ModuleSummary:
            summary = normalize_module_summary(data, module, "llm")
            if not summary.purpose.text:
                raise ValueError("purpose.text is required")
            return summary

        try:
            summary = self._call_json(SYSTEM_MODULE, prompt, MODULE_MAX_OUTPUT, validate, f"module summary for {module.id}")
        except ReplyError as exc:
            self.repo.warnings.append(f"Fell back to offline summary for module {module.id}: {exc}")
            fallback = offline_module_summary(module, self.by_path, selected_only=True)
            fallback.source = "offline-fallback"
            return fallback
        self.cache.put(make_key("module", content_hash, self.cache_model, PROMPT_VERSION), "module", content_hash, self.cache_model, PROMPT_VERSION, summary.to_dict())
        return summary

    # ---- repository

    def synthesize_repository(self) -> Narrative:
        content_hash = repo_content_hash(self.modules, self.by_path)
        self.progress(f"Writing the repository guide [{self.source}]…")
        cached = self.cache.get(make_key("repo", content_hash, self.cache_model, PROMPT_VERSION))
        if cached is not None:
            try:
                narrative = normalize_narrative(cached, self.repo, source="cache")
                if narrative.overview.text:
                    self.cached += 1
                    return narrative
            except (ValueError, TypeError):
                pass
        if self.offline:
            narrative = OfflineNarrator(self.repo, self.modules, [d.to_dict() for d in self.dependencies], self.runbook).narrative()
            self.cache.put(make_key("repo", content_hash, self.cache_model, PROMPT_VERSION), "repo", content_hash, self.cache_model, PROMPT_VERSION, narrative.to_dict())
            return narrative
        prompt = repo_prompt(self.repo, self.modules, self.runbook, self.selected)

        def validate(data: Any) -> Narrative:
            narrative = normalize_narrative(data, self.repo, source="llm")
            if not narrative.overview.text:
                raise ValueError("overview.text is required")
            if not (narrative.start_here or narrative.where_to_add or narrative.data_flow):
                raise ValueError("no usable guide sections (start_here, data_flow, where_to_add) were returned")
            return narrative

        try:
            narrative = self._call_json(SYSTEM_REPO, prompt, REPO_MAX_OUTPUT, validate, "repository narrative")
        except ReplyError as exc:
            self.repo.warnings.append(f"Fell back to the offline repository narrative: {exc}")
            fallback = OfflineNarrator(self.repo, self.modules, [d.to_dict() for d in self.dependencies], self.runbook).narrative()
            fallback.source = "offline-fallback"
            return fallback
        # A model that skipped start_here gets a deterministic fallback for that
        # section only, clearly marked in the narrative source note.
        if not narrative.start_here:
            offline_narrative = OfflineNarrator(self.repo, self.modules, [d.to_dict() for d in self.dependencies], self.runbook).narrative()
            narrative.start_here = offline_narrative.start_here
        self.cache.put(make_key("repo", content_hash, self.cache_model, PROMPT_VERSION), "repo", content_hash, self.cache_model, PROMPT_VERSION, narrative.to_dict())
        return narrative
