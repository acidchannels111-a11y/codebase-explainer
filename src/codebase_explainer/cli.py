"""Command-line entry point for the codebase explainer."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .config import Config, ConfigError, load_config, validate_config
from .ingest import IngestError
from .llm import LLMError
from .pipeline import CancelledError, PipelineError, run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="explain",
        description="Generate a verified, self-contained HTML guide to a codebase.",
    )
    parser.add_argument("source", help="GitHub repository URL or path to a local checkout")
    parser.add_argument("-o", "--output", help="Output HTML path (default: from config or codebase-report.html)")
    parser.add_argument("--config", metavar="FILE", help="TOML config file (default: .codebase-explainer.toml if present)")
    parser.add_argument("--provider", choices=["offline", "openai-compatible", "openai"], help="Summary provider")
    parser.add_argument("--offline", action="store_true", help="Shortcut for --provider offline (no model calls)")
    parser.add_argument("--model", help="Model name sent to the provider")
    parser.add_argument("--base-url", help="Base URL of an OpenAI-compatible endpoint")
    parser.add_argument("--api-key-env", metavar="VAR", help="Environment variable holding the API key")
    parser.add_argument("--temperature", type=float, help="Sampling temperature (0-2)")
    parser.add_argument("--price-input", type=float, metavar="USD_PER_MTOK", help="Input token price per million tokens")
    parser.add_argument("--price-output", type=float, metavar="USD_PER_MTOK", help="Output token price per million tokens")
    parser.add_argument("--max-files", type=int, help="Maximum files to ingest")
    parser.add_argument("--max-llm-files", type=int, help="Maximum files to summarise")
    parser.add_argument("--max-file-bytes", type=int, help="Skip files larger than this")
    parser.add_argument("--max-context-chars", type=int, help="Per-file prompt budget in characters")
    parser.add_argument("--max-modules", type=int, help="Maximum module clusters in the map")
    parser.add_argument("--token-budget", type=int, help="Total token budget for model calls")
    parser.add_argument("--max-usd", type=float, help="Refuse to run when the estimate exceeds this (USD)")
    parser.add_argument("--confirm-over-usd", type=float, help="Ask for confirmation above this estimate (USD)")
    parser.add_argument("--clone-depth", type=int, help="Shallow clone depth for remote repositories")
    parser.add_argument("--cache-dir", help="Path to the summary cache file")
    parser.add_argument("--dry-run", action="store_true", help="Ingest, map and print the estimate; make no model calls")
    parser.add_argument("-y", "--yes", action="store_true", help="Approve the printed cost estimate without prompting")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _apply_args(config: Config, args: argparse.Namespace) -> None:
    llm = config.llm
    limits = config.limits
    if args.offline:
        llm.provider = "offline"
    if args.provider:
        llm.provider = args.provider
    pairs = [
        (args.model, llm, "model"),
        (args.base_url, llm, "base_url"),
        (args.api_key_env, llm, "api_key_env"),
        (args.temperature, llm, "temperature"),
        (args.price_input, llm, "price_input_per_mtok"),
        (args.price_output, llm, "price_output_per_mtok"),
        (args.max_files, limits, "max_files"),
        (args.max_llm_files, limits, "max_llm_files"),
        (args.max_file_bytes, limits, "max_file_bytes"),
        (args.max_context_chars, limits, "max_context_chars"),
        (args.max_modules, limits, "max_modules"),
        (args.token_budget, limits, "token_budget"),
        (args.max_usd, limits, "max_usd"),
        (args.confirm_over_usd, limits, "confirm_over_usd"),
        (args.clone_depth, limits, "clone_depth"),
    ]
    for value, target, name in pairs:
        if value is not None:
            setattr(target, name, value)
    if args.cache_dir:
        config.cache_dir = args.cache_dir
    if args.output:
        config.output = args.output


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        _apply_args(config, args)
        validate_config(config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        result = run_pipeline(
            args.source,
            config,
            output=config.output,
            dry_run=args.dry_run,
            yes=args.yes,
        )
    except CancelledError as exc:
        print(str(exc), file=sys.stderr)
        return 130
    except (PipelineError, IngestError, LLMError, ConfigError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted; no report was written.", file=sys.stderr)
        return 130
    if result.dry_run:
        print("Dry run: no model calls made, no report written.")
        print(result.estimate_text)
        return 0
    print(f"Report: {result.report_path}")
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
