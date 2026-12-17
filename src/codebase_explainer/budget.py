"""Cost and token estimates before any model call is made."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import PROMPT_VERSION
from .cache import SummaryCache, make_key
from .config import Config
from .llm import estimate_tokens
from .models import Module, Repository, Runbook
from .prompts import file_prompt, module_prompt, repo_prompt
from .synthesis import FILE_MAX_OUTPUT, MODULE_MAX_OUTPUT, REPO_MAX_OUTPUT, module_content_hash, repo_content_hash

# Typical (not maximum) output sizes used for the estimate; budget checks use
# the same numbers so the budget means "expected tokens", not worst case.
FILE_OUTPUT_EST = 80
MODULE_OUTPUT_EST = 100
REPO_OUTPUT_EST = 180
VERIFY_OUTPUT_PER_CLAIM = 90


@dataclass
class EstimateLine:
    label: str
    calls: int
    cached: int
    input_tokens: int
    output_tokens: int
    budgeted: bool = True

    @property
    def usd(self) -> float:
        return 0.0


@dataclass
class Estimate:
    model: str
    online: bool
    lines: list[EstimateLine] = field(default_factory=list)
    cost_usd: float = 0.0
    selected_files: int = 0
    total_files: int = 0
    budget_tokens: int = 0
    fits_budget: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def input_tokens(self) -> int:
        return sum(line.input_tokens for line in self.lines)

    @property
    def output_tokens(self) -> int:
        return sum(line.output_tokens for line in self.lines)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def budget_tokens_used(self) -> int:
        return sum(line.input_tokens + line.output_tokens for line in self.lines if line.budgeted)

    @property
    def calls(self) -> int:
        return sum(line.calls for line in self.lines)

    @property
    def cached(self) -> int:
        return sum(line.cached for line in self.lines)


def _cache_key_hit(cache: SummaryCache | None, kind: str, content_hash: str, model: str) -> bool:
    if cache is None:
        return False
    try:
        return cache.get(make_key(kind, content_hash, model, PROMPT_VERSION)) is not None
    except Exception:
        return False


def estimate_run(
    repo: Repository,
    modules: list[Module],
    runbook: Runbook,
    cache: SummaryCache | None,
    config: Config,
    online: bool,
) -> Estimate:
    model_label = config.llm.model if online else "offline"
    estimate = Estimate(
        model=model_label,
        online=online,
        selected_files=sum(1 for f in repo.files if f.selected),
        total_files=len(repo.files),
        budget_tokens=config.limits.token_budget,
    )
    if not online:
        estimate.notes.append("Offline mode makes no model calls and costs nothing. Summaries are extractive.")
        return estimate

    by_path = repo.by_path()
    selected = [f for f in repo.files if f.selected]
    file_in = file_out = 0
    file_calls = file_cached = 0
    for record in selected:
        if _cache_key_hit(cache, "file", record.sha256, model_label):
            file_cached += 1
            continue
        file_calls += 1
        file_in += estimate_tokens(file_prompt(record, config.limits.max_context_chars))
        file_out += FILE_OUTPUT_EST
    estimate.lines.append(EstimateLine("File summaries", file_calls, file_cached, file_in, file_out))

    by_id = {m.id: m for m in modules}
    mod_in = mod_out = 0
    mod_calls = mod_cached = 0
    selected_paths = {f.path for f in selected}
    for module in modules:
        members = [p for p in module.files if p in selected_paths]
        if not members:
            continue
        if _cache_key_hit(cache, "module", module_content_hash(module, by_path), model_label):
            mod_cached += 1
            continue
        mod_calls += 1
        # The real prompt includes the generated file summaries; add a fixed
        # allowance per member because they do not exist yet at estimate time.
        base = estimate_tokens(module_prompt(module, by_id, by_path))
        mod_in += base + min(30, len(members)) * 55
        mod_out += MODULE_OUTPUT_EST
    estimate.lines.append(EstimateLine("Module summaries", mod_calls, mod_cached, mod_in, mod_out))

    active_modules = sum(1 for m in modules if any(p in selected_paths for p in m.files))
    repo_cached = _cache_key_hit(cache, "repo", repo_content_hash(modules, by_path), model_label)
    if repo_cached:
        estimate.lines.append(EstimateLine("Repository guide", 0, 1, 0, 0))
    else:
        base = estimate_tokens(repo_prompt(repo, modules, runbook, selected))
        repo_in = base + active_modules * 20 + min(24, len(selected)) * 10
        estimate.lines.append(EstimateLine("Repository guide", 1, 0, repo_in, REPO_OUTPUT_EST))

    # Verification (second pass) processes every claim in batches of up to 8.
    # It depends on the generated summaries and is reported but not capped by
    # limits.token_budget, which controls the summarisation stages.
    claims = len(selected) * 4 + active_modules * 3 + 12
    batches = max(1, (claims + 7) // 8)
    verify_in = claims * 120 + batches * 120
    verify_out = claims * VERIFY_OUTPUT_PER_CLAIM + batches * 40
    estimate.lines.append(EstimateLine("Verification pass", batches, 0, verify_in, verify_out, budgeted=False))

    estimate.cost_usd = (
        estimate.input_tokens / 1_000_000 * config.llm.price_input_per_mtok
        + estimate.output_tokens / 1_000_000 * config.llm.price_output_per_mtok
    )
    estimate.fits_budget = estimate.budget_tokens_used <= config.limits.token_budget
    if config.llm.price_input_per_mtok == 0 and config.llm.price_output_per_mtok == 0:
        estimate.notes.append(
            "Token prices are both 0, so the estimate in USD is 0. Set llm.price_input_per_mtok and "
            "llm.price_output_per_mtok (or --price-in/--price-out) for a dollar estimate."
        )
    return estimate


def format_estimate(estimate: Estimate, config: Config) -> str:
    lines = [
        f"Cost estimate ({estimate.model}, {'LLM' if estimate.online else 'offline extractive'})",
        f"  Files to analyse: {estimate.selected_files} of {estimate.total_files}",
    ]
    if not estimate.online:
        lines.append("  No model calls; cost $0.00. No API key needed.")
        return "\n".join(lines)
    lines.append(f"  {'Stage':<20}{'Calls':>6}{'Cached':>8}{'Input tok':>12}{'Output tok':>12}{'USD':>10}")
    pin, pout = config.llm.price_input_per_mtok, config.llm.price_output_per_mtok
    for line in estimate.lines:
        usd = line.input_tokens / 1e6 * pin + line.output_tokens / 1e6 * pout
        lines.append(
            f"  {line.label:<20}{line.calls:>6}{line.cached:>8}{line.input_tokens:>12,}{line.output_tokens:>12,}{usd:>10.4f}"
        )
    lines.append(
        f"  {'Total (estimated)':<20}{estimate.calls:>6}{estimate.cached:>8}{estimate.input_tokens:>12,}{estimate.output_tokens:>12,}{estimate.cost_usd:>10.4f}"
    )
    lines.append(f"  Token budget: {estimate.budget_tokens_used:,} estimated of {estimate.budget_tokens:,} allowed")
    for note in estimate.notes:
        lines.append(f"  Note: {note}")
    return "\n".join(lines)
