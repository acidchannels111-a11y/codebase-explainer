# Codebase Explainer — build plan

## Goal and users

A command-line tool for developers who are about to work in an unfamiliar repository. It turns a GitHub URL or local checkout into one self-contained HTML guide: what the project is, how it is put together, where to start reading, and how to run it. "Working" means `pixi run explain <repo>` produces a report whose statements are traceable to real file paths and line ranges, and `pixi run test` passes.

## Scope

In scope: shallow clone or local ingest, language/framework/entry-point/test/CI detection, import graph and module clustering, importance ranking with churn, cached bottom-up explanations, claim verification, cost estimate and token budget, an interactive offline HTML report, a fixture-backed test suite, and a sample report.

Out of scope for now: a hosted service or web UI, pull-request review comments, writing code changes, semantic embeddings/vector search, and language servers. Search is lexical over generated summaries.

## Design brief

- Who: a developer joining a codebase and reading on a laptop or phone.
- Job of the single screen: make the repository legible in ten minutes and point to the next file to open.
- Mood: editorial, technical, reassuring.
- Direction: an annotated field guide. Warm paper and ink serif display type, plain sans body, one rust accent, numbered plates, generous whitespace.
- Memorable moment: the zoomable architecture map; selecting a module opens a field note with its summary, key files and dependencies.

## Architecture

- Python 3.12, managed with pixi. Runtime dependencies are `tree-sitter` plus the JavaScript, TypeScript, Go and Rust grammars. Python files use the standard-library `ast` parser. HTML, CSS and JS are hand-written and inlined, so no template or web dependency is needed. Tests use `pytest` (dev only).
- `ingest.py` produces a `Repository` manifest; `parsers.py` extracts imports and symbols; `graph.py` clusters modules and ranks files; `synthesis.py` builds file, module and repository summaries through the LLM layer or the deterministic offline writer (`offline.py`); `verify.py` checks citations and claim support; `report.py` renders one HTML file.
- LLM boundary: `LLMProvider.complete(system, prompt) -> str` in `llm.py`, with one real adapter (`OpenAICompatibleProvider`) for any OpenAI-compatible endpoint. Tests use an in-memory fake. When no model is configured the pipeline uses the openly labelled offline extractive writer, not a pretend model.
- Cache: SQLite at `.codebase-explainer/cache.sqlite3`, keyed by content hash + kind + model + prompt version.
- Data model: `Repository → FileRecord → Module → Claim → Citation`; all narrative claims carry `{file, start_line, end_line}`.
- CLI: `codebase-explainer <repo> [--dry-run] [--yes] [options]` (also `python -m codebase_explainer <repo>`, wired as `pixi run explain <repo>`); config in `.codebase-explainer.toml`.
- No server, auth or external storage: the output is a static HTML document.

## Risks and assumptions

- Repositories can be huge: default file caps and a token budget bound the work; coverage is reported honestly.
- Model output can be malformed or cite lines that do not exist: JSON extraction is tolerant, and the verifier removes invalid citations and unsupported claims.
- A shallow clone has little history: churn is computed from available commits and is explicitly noted.
- Offline mode is extractive and less insightful than an LLM; the report labels it.
- No LLM key is available in this workspace, so the sample report is generated offline from a real public repository.

## Phase 1: Vertical slice
Goal: ingest, rank and explain a small repository, then render its report.

- [x] Package, config, models, pixi environment
- [x] Ingest, detection, parsers, graph and ranking
- [x] File/module/repo summaries with cache, offline writer and OpenAI-compatible adapter
- [x] Verification, HTML report and CLI

Acceptance: `pixi run explain fixtures/tasklite -o report.html --provider offline` writes an openable report.

## Phase 2: Hardening and trust
Goal: make the tool safe on real repositories and honest in its claims.

- [x] Citation and claim verification pass, including an LLM verifier for model mode
- [x] Cost estimate, confirmation, token budget, progress output and clear failures
- [x] Monorepo groups, churn, skip rules, encoding and symlink handling

Acceptance: tests cover unsupported claims, bad citations, token limits and a missing README.

## Phase 3: Report, tests and sample
Goal: ship a report people can actually use and prove it.

- [x] Search, graph explorer, light/dark themes and mobile layout
- [x] Fixture repository, mocked-LLM pipeline tests and cache rerun tests
- [x] README, extension notes and a sample report from a real open-source project

Acceptance: `pixi run test` passes, `reports/tasklite-explained.html` (fixture) and `reports/itsdangerous-explained.html` (pallets/itsdangerous, offline) open with no external requests, and `examples/fixture-report.html` holds the fixture sample.
