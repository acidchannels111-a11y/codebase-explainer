"""End-to-end orchestration: ingest → map → explain → verify → report."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .budget import Estimate, estimate_run, format_estimate
from .cache import CacheError, SummaryCache
from .config import Config
from .graph import build_dependencies, build_graph
from .ingest import IngestError, clone_repository, ingest_repository, is_remote
from .llm import LLMError, build_provider
from .models import Analysis
from .parsers import analyze_imports
from .report import render_report
from .runbook import build_runbook
from .synthesis import SynthesisEngine
from .verify import verify_analysis

Progress = Callable[[str], None]


class PipelineError(RuntimeError):
    """A failure with a message meant for the person running the tool."""


class CancelledError(PipelineError):
    """The user declined the cost confirmation."""


@dataclass
class PipelineResult:
    analysis: Analysis | None
    report_path: Path | None
    estimate: Estimate
    estimate_text: str
    dry_run: bool = False


def _stderr(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _select_top(repo, count: int) -> None:
    ranked = sorted(repo.files, key=lambda f: (f.rank if f.rank > 0 else 10**9, f.path))
    for index, record in enumerate(ranked):
        record.selected = index < count


def _check_budget_estimate(
    repo,
    modules,
    runbook,
    cache: SummaryCache,
    config: Config,
    online: bool,
    candidate_count: int,
    progress: Progress,
) -> Estimate:
    """Find the largest file selection whose estimate fits the token budget."""
    count = candidate_count
    _select_top(repo, count)
    estimate = estimate_run(repo, modules, runbook, cache, config, online)
    if not online:
        return estimate
    if estimate.budget_tokens_used > config.limits.token_budget and count > 1:
        original = count
        while count > 1 and estimate.budget_tokens_used > config.limits.token_budget:
            step = max(1, count // 8)
            count = max(1, count - step)
            _select_top(repo, count)
            estimate = estimate_run(repo, modules, runbook, cache, config, online)
        if estimate.budget_tokens_used > config.limits.token_budget:
            raise PipelineError(
                f"The token budget ({config.limits.token_budget:,}) is too small even for one file plus module and "
                f"repository summaries (estimated {estimate.budget_tokens_used:,}). Raise limits.token_budget."
            )
        repo.warnings.append(
            f"Token budget kept the top {count} of {original} candidate files; lower-ranked files were left out of "
            "the generated summaries. Raise limits.token_budget or limits.max_llm_files to include more."
        )
        progress(f"Token budget: selected top {count} of {original} files.")
        estimate.notes.append(f"Budget reduced the analysed files from {original} to {count}.")
    elif estimate.budget_tokens_used > config.limits.token_budget:
        raise PipelineError(
            f"The token budget ({config.limits.token_budget:,}) is too small for the estimated "
            f"{estimate.budget_tokens_used:,} tokens. Raise limits.token_budget."
        )
    return estimate


def run_pipeline(
    source: str,
    config: Config,
    *,
    output: str | Path | None = None,
    dry_run: bool = False,
    yes: bool = False,
    interactive: bool | None = None,
    progress: Progress | None = None,
) -> PipelineResult:
    log = progress or _stderr
    started = time.monotonic()
    output_path = Path(output or config.output)
    temp_root: Path | None = None
    cache: SummaryCache | None = None

    try:
        try:
            provider = build_provider(config.llm)
        except LLMError as exc:
            raise PipelineError(str(exc)) from exc
        online = provider is not None
        model_label = config.llm.model if online else "offline"

        # 1. Ingest -----------------------------------------------------------
        log("[1/5] Ingesting repository…")
        root_override = None
        display_source = source
        if is_remote(source):
            try:
                checkout, temp_root = clone_repository(source, config.limits.clone_depth, log)
            except IngestError as exc:
                raise PipelineError(str(exc)) from exc
            root_override = checkout
        try:
            repo = ingest_repository(display_source, config.limits, log, root_override=root_override)
        except IngestError as exc:
            raise PipelineError(str(exc)) from exc
        log(
            f"      {len(repo.files)} text file(s) ingested, {len(repo.skipped)} skipped"
            + (f", {repo.git_commits_examined} commit(s) examined" if repo.git_commits_examined else "")
        )
        for warning in repo.warnings:
            log(f"      warning: {warning}")

        # 2. Map --------------------------------------------------------------
        log("[2/5] Parsing imports, clustering modules and ranking files…")
        analyze_imports(repo)
        dependencies = build_dependencies(repo)
        modules = build_graph(repo, config.limits.max_modules)
        total_files = len(repo.files)
        candidate_count = min(total_files, config.limits.max_llm_files)
        if total_files > candidate_count:
            repo.warnings.append(
                f"Analysed the top {candidate_count} of {total_files} files by importance; raise limits.max_llm_files "
                "to summarise more. All files still count toward module structure and ranking."
            )
        runbook = build_runbook(repo)
        log(f"      {len(modules)} module(s), {len(dependencies)} import edge(s) between files")

        # 3. Estimate ---------------------------------------------------------
        try:
            cache = SummaryCache(config.cache_dir)
        except CacheError as exc:
            raise PipelineError(str(exc)) from exc
        estimate = _check_budget_estimate(repo, modules, runbook, cache, config, online, candidate_count, log)
        estimate_text = format_estimate(estimate, config)
        log(estimate_text)

        if config.limits.max_usd is not None and estimate.cost_usd > config.limits.max_usd:
            raise PipelineError(
                f"Estimated cost ${estimate.cost_usd:.4f} exceeds limits.max_usd=${config.limits.max_usd:.4f}. "
                "Lower the file count or token budget, or raise the cap."
            )
        if dry_run:
            log("Dry run: stopping before summarisation. No model calls were made and no report was written.")
            return PipelineResult(analysis=None, report_path=None, estimate=estimate, estimate_text=estimate_text, dry_run=True)

        if online and estimate.calls > 0 and estimate.cost_usd > config.limits.confirm_over_usd and not yes:
            should_prompt = sys.stdin.isatty() if interactive is None else interactive
            if not should_prompt:
                raise PipelineError(
                    f"Estimated cost is ${estimate.cost_usd:.4f}, above the confirmation threshold "
                    f"(${config.limits.confirm_over_usd:.4f}). Re-run with --yes to approve this estimate, "
                    "or pass --dry-run to only see it."
                )
            try:
                answer = input(f"Estimated cost ${estimate.cost_usd:.4f}. Proceed with model calls? [y/N] ").strip().lower()
            except EOFError:
                answer = ""
            if answer not in {"y", "yes"}:
                raise CancelledError("Cancelled at the cost confirmation; no model calls were made.")

        # 4. Explain bottom-up ------------------------------------------------
        log("[3/5] Summarising files, modules and repository…")
        engine = SynthesisEngine(
            repo, modules, dependencies, runbook, cache, provider, model_label,
            max_context_chars=config.limits.max_context_chars, progress=log,
        )
        try:
            engine.summarize_files()
            engine.summarize_modules()
            narrative = engine.synthesize_repository()
        except LLMError as exc:
            raise PipelineError(f"Model call failed: {exc}") from exc
        if narrative.dropped_start_here:
            repo.warnings.append(
                "The model listed Start-here file(s) that do not exist, so they were dropped: "
                + ", ".join(narrative.dropped_start_here)
            )
        analysis = Analysis(
            repository=repo,
            dependencies=dependencies,
            modules=modules,
            narrative=narrative,
            runbook=runbook,
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            mode="llm" if online else "offline",
            model=model_label if online else "offline extractive (no model)",
            selected_files=sum(1 for f in repo.files if f.selected),
            total_files=total_files,
        )

        # 5. Verify -----------------------------------------------------------
        log("[4/5] Verifying claims against the source…")
        try:
            verification = verify_analysis(analysis, provider, model_label if online else "", usage=engine.usage)
        except LLMError as exc:
            raise PipelineError(f"Verification failed unexpectedly: {exc}") from exc
        analysis.verification = verification
        log(
            f"      {verification.supported} supported, {verification.uncertain} flagged uncertain, "
            f"{verification.removed} removed, {verification.invalid_citations} invalid citation(s) dropped"
        )
        if verification.removed_claims:
            log(f"      removed unsupported claims ({len(verification.removed_claims)}): "
                + "; ".join(c["section"] for c in verification.removed_claims[:5])
                + ("…" if len(verification.removed_claims) > 5 else ""))
        # 6. Report -----------------------------------------------------------
        log("[5/5] Rendering the self-contained HTML report…")
        analysis.cached_summaries = engine.cached
        analysis.llm_calls = engine.usage.calls
        analysis.llm_input_tokens = engine.usage.input_tokens
        analysis.llm_output_tokens = engine.usage.output_tokens
        analysis.estimated_cost_usd = estimate.cost_usd
        analysis.actual_cost_usd = engine.usage.cost(config.llm.price_input_per_mtok, config.llm.price_output_per_mtok)
        analysis.duration_seconds = time.monotonic() - started
        try:
            html = render_report(analysis)
        except Exception as exc:  # rendering bugs should not masquerade as success
            raise PipelineError(f"Report rendering failed: {type(exc).__name__}: {exc}") from exc
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp = output_path.with_name(output_path.name + ".tmp")
        temp.write_text(html, encoding="utf-8")
        temp.replace(output_path)
        log(f"Wrote {output_path} ({len(html.encode('utf-8')):,} bytes) in {analysis.duration_seconds:.1f}s")
        return PipelineResult(analysis=analysis, report_path=output_path, estimate=estimate, estimate_text=estimate_text)
    finally:
        if cache is not None:
            cache.close()
        if temp_root is not None:
            import shutil

            shutil.rmtree(temp_root, ignore_errors=True)
