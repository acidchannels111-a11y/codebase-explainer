"""Stage 4 — validate citations and verify claims against the source.

Two layers:
1. Deterministic citation check for every claim in every mode: the file must
   exist, the line range must be inside it, and the cited excerpt is refreshed
   from the source.
2. Semantic second pass for model-written reports: claims are sent back to the
   verifier prompt with only their cited excerpts; unsupported claims are
   removed and uncertain ones are flagged. Offline (extractive) summaries skip
   this layer because they are constructed directly from the cited lines, and
   the report says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .llm import LLMError, LLMProvider, Usage
from .models import Analysis, Citation, Claim, VerificationReport
from .prompts import SYSTEM_VERIFY, claims_for_verification, extract_json, verification_prompt


@dataclass
class _Item:
    section: str
    claim: Any  # Claim, or DataFlowStep which shares text/citations/status/note-like fields
    remove: Callable[[], None]
    status: str = "unverified"
    note: str = ""

    def display_text(self) -> str:
        return " ".join(str(getattr(self.claim, "text", "")).split())


def _clean_citation(citation: Citation, by_path: dict) -> Citation | None:
    record = by_path.get(citation.file)
    if record is None:
        return None
    try:
        start, end = int(citation.start_line), int(citation.end_line)
    except (TypeError, ValueError):
        return None
    if record.line_count <= 0:
        if start == 1 and end == 1:
            return Citation(file=record.path, start_line=1, end_line=1, excerpt="(empty file)")
        return None
    if start < 1 or end < start or end > record.line_count:
        return None
    return Citation(file=record.path, start_line=start, end_line=end, excerpt=record.excerpt(start, end))


def _validate_claim_citations(claim: Any, by_path: dict) -> int:
    """Replace citations with validated copies; return the number dropped."""
    original = list(getattr(claim, "citations", []) or [])
    valid: list[Citation] = []
    seen: set[tuple[str, int, int]] = set()
    dropped = 0
    for citation in original:
        if not isinstance(citation, Citation):
            dropped += 1
            continue
        cleaned = _clean_citation(citation, by_path)
        if cleaned is None:
            dropped += 1
            continue
        key = (cleaned.file, cleaned.start_line, cleaned.end_line)
        if key in seen:
            continue
        seen.add(key)
        valid.append(cleaned)
    claim.citations = valid
    return dropped


def _collect_items(analysis: Analysis) -> list[_Item]:
    items: list[_Item] = []
    repo = analysis.repository
    narrative = analysis.narrative
    runbook = analysis.runbook

    def add(section: str, claim: Any, remove: Callable[[], None]) -> None:
        if claim is None or not str(getattr(claim, "text", "")).strip():
            return
        items.append(_Item(section=section, claim=claim, remove=remove))

    for record in repo.files:
        summary = record.summary
        if summary is None:
            continue

        def remove_purpose(s=summary) -> None:
            s.purpose = Claim("", [])

        add(f"file:{record.path}:purpose", summary.purpose, remove_purpose)
        for point in list(summary.key_points):
            add(
                f"file:{record.path}:point",
                point,
                lambda p=point, s=summary: s.key_points.remove(p) if p in s.key_points else None,
            )

    for module in analysis.modules:
        summary = module.summary
        if summary is None:
            continue

        def remove_module_purpose(s=summary) -> None:
            s.purpose = Claim("", [])

        add(f"module:{module.id}:purpose", summary.purpose, remove_module_purpose)
        for resp in list(summary.responsibilities):
            add(
                f"module:{module.id}:responsibility",
                resp,
                lambda r=resp, s=summary: s.responsibilities.remove(r) if r in s.responsibilities else None,
            )

    add("overview", narrative.overview, lambda: setattr(narrative, "overview", Claim("", [])))
    for claim in list(narrative.audience):
        add("audience", claim, lambda c=claim: narrative.audience.remove(c) if c in narrative.audience else None)
    for claim in list(narrative.tech_stack):
        add("tech_stack", claim, lambda c=claim: narrative.tech_stack.remove(c) if c in narrative.tech_stack else None)
    for item in list(narrative.start_here):
        add("start_here", item.why, lambda i=item: _remove_start_here(narrative, i))
    for entry in list(narrative.glossary):
        add(
            f"glossary:{entry.term}",
            entry.definition,
            lambda e=entry: narrative.glossary.remove(e) if e in narrative.glossary else None,
        )

    for flow in list(narrative.data_flow):
        add("data_flow", flow.summary, lambda f=flow: narrative.data_flow.remove(f) if f in narrative.data_flow else None)
        for step in list(flow.steps):
            add(f"data_flow:{flow.title}", step, lambda s=step, f=flow: _remove_flow_step(narrative, f, s))

    for extension in list(narrative.where_to_add):
        add("where_to_add", extension.how, lambda e=extension: narrative.where_to_add.remove(e) if e in narrative.where_to_add else None)

    for bucket in ("install", "run", "build", "test", "notes"):
        claims = getattr(runbook, bucket)
        for claim in list(claims):
            add(f"runbook:{bucket}", claim, lambda c=claim, b=bucket: getattr(runbook, b).remove(c) if c in getattr(runbook, b) else None)

    return items


def _remove_start_here(narrative, item) -> None:
    if item in narrative.start_here:
        narrative.start_here.remove(item)
        for index, remaining in enumerate(narrative.start_here, start=1):
            remaining.order = index


def _remove_flow_step(narrative, flow, step) -> None:
    if step in flow.steps:
        flow.steps.remove(step)
    if not flow.steps and flow in narrative.data_flow:
        narrative.data_flow.remove(flow)


def _verifier_batches(items: list[_Item], max_chars: int = 12000, max_items: int = 8) -> list[list[_Item]]:
    batches: list[list[_Item]] = []
    current: list[_Item] = []
    size = 0
    for item in items:
        payload = claims_for_verification([item.claim])[0]
        length = len(str(payload))
        if current and (size + length > max_chars or len(current) >= max_items):
            batches.append(current)
            current, size = [], 0
        current.append(item)
        size += length
    if current:
        batches.append(current)
    return batches


def _parse_verdicts(text: str) -> dict[int, tuple[str, str]]:
    data = extract_json(text)
    if not isinstance(data, dict) or not isinstance(data.get("verdicts"), list):
        raise ValueError("verifier reply has no verdicts list")
    out: dict[int, tuple[str, str]] = {}
    for entry in data["verdicts"]:
        if not isinstance(entry, dict):
            continue
        try:
            idx = int(entry.get("id"))
        except (TypeError, ValueError):
            continue
        verdict = str(entry.get("verdict", "")).strip().lower()
        if verdict not in {"supported", "uncertain", "unsupported"}:
            verdict = "uncertain"
        out[idx] = (verdict, str(entry.get("reason", "")).strip()[:300])
    return out


def verify_analysis(
    analysis: Analysis,
    provider: LLMProvider | None = None,
    verifier_model: str = "",
    usage: Usage | None = None,
) -> VerificationReport:
    report = VerificationReport()
    by_path = analysis.repository.by_path()
    items = _collect_items(analysis)
    report.total_claims = len(items)

    # Pass 1: deterministic citation validation for every claim, every mode.
    with_citations: list[_Item] = []
    for item in items:
        dropped = _validate_claim_citations(item.claim, by_path)
        report.invalid_citations += dropped
        if not getattr(item.claim, "citations", None):
            report.removed += 1
            report.removed_claims.append({
                "section": item.section,
                "text": item.display_text()[:240],
                "reason": "no valid citation after checking file paths and line ranges",
            })
            item.remove()
            continue
        with_citations.append(item)

    if provider is None:
        report.method = "offline structural check: every claim has a valid file path and line range in this repository; claims are built directly from those lines"
        for item in with_citations:
            item.claim.status = "supported"
            report.supported += 1
        return report

    # Pass 2: semantic verifier for model-written claims.
    model_label = verifier_model or getattr(provider, "name", "model")
    report.verifier_model = model_label
    report.method = f"model verifier ({model_label}) checking each claim against its cited excerpts, plus deterministic citation validation"
    try:
        for batch in _verifier_batches(with_citations):
            payload = claims_for_verification([item.claim for item in batch])
            prompt = verification_prompt(payload)
            verdicts: dict[int, tuple[str, str]] | None = None
            last_error = ""
            full_prompt = prompt
            for attempt in range(2):
                try:
                    response = provider.complete(SYSTEM_VERIFY, full_prompt)
                    if usage is not None:
                        usage.add(response)
                    verdicts = _parse_verdicts(response.text)
                    break
                except (LLMError, ValueError, TypeError) as exc:
                    last_error = str(exc)
                    full_prompt = (
                        prompt
                        + "\n\nYour previous reply could not be used. "
                        + f"Error: {last_error}. Reply again with ONLY valid JSON in the required shape."
                    )
            if verdicts is None:
                raise LLMError(f"Verifier reply was unusable after a retry: {last_error}")
            for index, item in enumerate(batch, start=1):
                verdict, reason = verdicts.get(index, ("uncertain", "verifier returned no verdict for this claim"))
                if verdict == "supported":
                    item.claim.status = "supported"
                    report.supported += 1
                elif verdict == "uncertain":
                    item.claim.status = "uncertain"
                    if hasattr(item.claim, "note"):
                        item.claim.note = reason or "verifier was not certain"
                    report.uncertain += 1
                else:
                    item.claim.status = "unsupported"
                    item.remove()
                    report.removed += 1
                    report.removed_claims.append({
                        "section": item.section,
                        "text": item.display_text()[:240],
                        "reason": reason or "verifier judged the claim unsupported by its citations",
                    })
    except LLMError as exc:
        # Never throw away a finished report because the verifier endpoint is
        # unavailable: keep citation-valid claims, label the weaker check, warn.
        for item in with_citations:
            if item.claim.status == "unverified":
                item.claim.status = "supported"
        report.supported = sum(1 for item in with_citations if item.claim.status == "supported")
        report.uncertain = sum(1 for item in with_citations if item.claim.status == "uncertain")
        report.method = (
            "citation check only: the model verifier was unavailable "
            f"({str(exc)[:180]}); every remaining claim has a valid file path and line range"
        )
        analysis.repository.warnings.append(
            "The model verifier could not be reached, so the report passed citation checks but not semantic verification."
        )
    return report
