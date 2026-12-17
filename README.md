# Codebase Explainer

Turn a GitHub repository URL or a local checkout into one self-contained HTML field guide for a developer who is new to the codebase: what it does, how it is structured, where to start reading, and how to run it. Every statement cites a file path and line range, and a verification pass removes claims that the source does not support.

## Requirements

- [pixi](https://pixi.sh) — creates a locked Python 3.12 environment from `pixi.toml` / `pixi.lock`.

Runtime dependencies are deliberately small: `tree-sitter` plus the JavaScript, TypeScript, Go and Rust grammars for import parsing (Python uses the standard-library `ast`). HTML, CSS and JavaScript for the report are hand-written and inlined, so there is no template or web dependency, and nothing is fetched when the report is opened.

## Quick start

```bash
pixi run explain fixtures/tasklite -o reports/tasklite-explained.html --offline
pixi run test
```

`pixi run explain <repo>` works with:

- a local directory: `pixi run explain ./path/to/repo`
- a GitHub URL: `pixi run explain https://github.com/org/project`

Shallow cloning is used for remote repositories. Without a configured model, the tool runs in **offline** mode: a deterministic extractive writer summarises files, modules and the repository from the source itself, and the report labels the mode. This is the default when no API key is configured.

### Using a model

The model layer is one small interface (`LLMProvider.complete`) with one OpenAI-compatible HTTP adapter, so any endpoint that speaks the OpenAI chat-completions API can be used via CLI flags, environment variables or `.codebase-explainer.toml`:

```bash
OPENAI_API_KEY=... pixi run explain https://github.com/org/project \
  --provider openai-compatible \
  --base-url https://api.openai.com/v1 \
  --model <model-name> \
  --api-key-env OPENAI_API_KEY
```

Before any model call the tool prints a token and cost estimate. Use `--dry-run` to see the estimate without making calls, `--yes` to skip confirmation, and `--max-usd`, `--token-budget` or `--confirm-over-usd` to bound spending. When the token budget is too small for the selected files, the tool trims the file selection and reports how many files were summarised.

Run `pixi run explain --help` for all options. Exit codes: `0` success, `1` failure (bad repo, provider error, budget exceeded), `2` invalid configuration or usage, `130` cancelled.

## Configuration

Settings can be given as CLI flags or in `.codebase-explainer.toml` in the current directory (see `config.py` for the full schema). Precedence: CLI flags override the config file, which overrides defaults. Limits include maximum ingest size, files to summarise, per-file context, module count, token budget and USD caps.

The summary cache is SQLite at `.codebase-explainer/cache.sqlite3`. Keys combine content hash, summary kind, model and prompt version, so reruns only call the model for changed files.

## Pipeline

1. **Ingest** (`ingest.py`) — shallow clone or local read; skips lockfiles, build output, vendored/dependency directories, binaries, symlinks and oversized files, and records every skip with a reason. Detects languages, frameworks, entry points, test tools, CI systems and monorepo packages.
2. **Map** (`parsers.py`, `graph.py`) — parses imports, builds a dependency graph, clusters files into modules by directory and coupling, and ranks files by centrality, entry-point status, size and git churn.
3. **Explain bottom-up** (`synthesis.py`, `offline.py`, `llm.py`) — summarises each file, then each module, then the repository, caching each summary by content hash.
4. **Verify** (`verify.py`) — checks every citation against the source, removes invalid or unsupported claims, and flags uncertain ones. Both the deterministic citation check and an optional model verifier are applied.
5. **Report** (`report.py`) — renders a single HTML file with inlined CSS/JS and embedded report data.

## Report contents

Overview (purpose, audience, tech stack), an interactive architecture map, a ranked "start here" reading path, glossary, runbook (install, run, test), data flow, extension points, per-file summaries with citations, and a methodology/verification section showing coverage and skipped files. Works offline and on phone-sized screens, with a search box and light/dark themes.

## Repository layout

- `src/codebase_explainer/` — package source
- `fixtures/tasklite/` — small sample project used by tests
- `tests/` — pytest suite (ingest/map, cache/verify, pipeline with a local stub LLM, report)
- `reports/` — generated sample reports:
  - `reports/tasklite-explained.html` — fixture repository
  - `reports/itsdangerous-explained.html` — real OSS project ([pallets/itsdangerous](https://github.com/pallets/itsdangerous)), generated offline
- `examples/fixture-report.html` — copy of the fixture report

## Tests

```bash
pixi run test
```

The pipeline tests point the real HTTP adapter at a local stub server, so no network or API key is needed.
