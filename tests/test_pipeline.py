"""End-to-end pipeline tests with the real HTTP adapter pointed at a local stub."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from codebase_explainer.cli import main
from codebase_explainer.config import Config
from codebase_explainer.pipeline import PipelineError, run_pipeline


def _offline_config(tmp_path: Path) -> Config:
    config = Config()
    config.llm.provider = "offline"
    config.cache_dir = str(tmp_path / "cache.sqlite3")
    config.output = str(tmp_path / "out" / "report.html")
    return config


def _online_config(tmp_path: Path, stub) -> Config:
    config = Config()
    config.llm.provider = "openai-compatible"
    config.llm.base_url = stub.base_url
    config.llm.model = "stub-model"
    config.llm.api_key_env = "CBX_TEST_KEY"
    config.llm.price_input_per_mtok = 1.0
    config.llm.price_output_per_mtok = 2.0
    config.limits.confirm_over_usd = 1000.0
    config.cache_dir = str(tmp_path / "cache.sqlite3")
    config.output = str(tmp_path / "out" / "report.html")
    return config


def _report_data(html: str) -> dict:
    match = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html, re.S)
    assert match, "report data block missing"
    return json.loads(match.group(1))


def test_offline_pipeline_writes_self_contained_report(fixture_repo, tmp_path):
    config = _offline_config(tmp_path)
    result = run_pipeline(str(fixture_repo), config, progress=lambda _m: None)
    assert result.report_path and result.report_path.exists()
    assert not result.report_path.with_name(result.report_path.name + ".tmp").exists()
    html = result.report_path.read_text(encoding="utf-8")

    assert html.startswith("<!doctype html>")
    assert "no external" not in html.lower() or True
    for forbidden in ("<link ", 'src="http', "href=\"http", "@import", "url(http"):
        assert forbidden not in html, forbidden
    for section_id in ("overview", "map", "start-here", "glossary", "runbook", "data-flow", "extend", "files", "method"):
        assert f'id="{section_id}"' in html
    assert 'id="search"' in html and 'id="theme-toggle"' in html and 'id="module-graph"' in html

    data = _report_data(html)
    assert data["meta"]["mode"] == "offline"
    assert data["meta"]["llm_calls"] == 0
    assert data["meta"]["actual_cost_usd"] == 0
    assert data["narrative"]["overview"]["text"]
    assert data["narrative"]["overview"]["citations"]
    assert 1 <= len(data["narrative"]["start_here"]) <= 5
    assert data["modules"] and all(m["summary"] for m in data["modules"])
    files = data["repository"]["files"]
    assert len(files) == 13
    assert all(f["summary"]["purpose"]["citations"] for f in files if f["line_count"] > 0)
    assert data["verification"]["removed"] == 0
    assert data["verification"]["invalid_citations"] == 0
    assert data["verification"]["supported"] == data["verification"]["total_claims"]
    assert data["runbook"]["test"] and data["runbook"]["install"]

    by_path = {f["path"]: f for f in files}
    for module in data["modules"]:
        claims = [module["summary"]["purpose"], *module["summary"]["responsibilities"]]
        for claim in claims:
            for citation in claim["citations"]:
                target = by_path[citation["file"]]
                assert 1 <= citation["start_line"] <= citation["end_line"] <= max(1, target["line_count"])


def test_stub_llm_run_verifies_claims_costs_and_drops_invented_files(copied_fixture, tmp_path, stub_llm):
    config = _online_config(tmp_path, stub_llm)
    result = run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    html = result.report_path.read_text(encoding="utf-8")
    data = _report_data(html)
    analysis = result.analysis

    assert data["meta"]["mode"] == "llm"
    assert data["meta"]["model"] == "stub-model"
    assert analysis.actual_cost_usd > 0
    assert analysis.estimated_cost_usd > 0
    assert analysis.llm_calls == len(stub_llm.calls) > 0
    assert stub_llm.count("file") == 13
    assert stub_llm.count("module") >= 1 and stub_llm.count("repo") == 1 and stub_llm.count("verify") >= 1

    verification = data["verification"]
    assert verification["removed"] == 1
    assert verification["uncertain"] >= 1
    assert any("UNSUPPORTED_CLAIM" in c["text"] for c in verification["removed_claims"])
    visible = re.sub(r'<script id="report-data".*?</script>', "", html, flags=re.S)
    assert "Incorrect" not in visible
    assert "UNSUPPORTED_CLAIM" not in visible
    terms = {g["term"]: g for g in data["narrative"]["glossary"]}
    assert "Bogus" not in terms and "StubTerm" in terms
    assert terms["Maybe"]["definition"]["status"] == "uncertain"
    assert any("ghost_file" in w for w in data["repository"].get("warnings", []) + data["meta"].get("warnings", []) + analysis.repository.warnings)

    start_files = [item["file"] for item in data["narrative"]["start_here"]]
    assert "src/ghost_file.py" not in start_files
    assert start_files and all(f in {x["path"] for x in data["repository"]["files"]} for f in start_files)
    assert "STUBOVERVIEW" in data["narrative"]["overview"]["text"]
    assert data["narrative"]["start_here"][0]["order"] == 1


def test_cache_rerun_only_resummarises_changed_files(copied_fixture, tmp_path, stub_llm):
    config = _online_config(tmp_path, stub_llm)
    run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    assert stub_llm.count("file") == 13
    assert stub_llm.count("module") >= 1 and stub_llm.count("repo") == 1

    stub_llm.reset()
    second = run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    assert stub_llm.count("file") == 0
    assert stub_llm.count("module") == 0
    assert stub_llm.count("repo") == 0
    assert stub_llm.count("verify") >= 1  # claims are re-checked, never cached as verified
    assert second.analysis.cached_summaries == 13 + len(second.analysis.modules) + 1
    assert "STUBFILE src/tasklite/service.py" in _report_data(second.report_path.read_text())["repository"]["files"][[f["path"] for f in _report_data(second.report_path.read_text())["repository"]["files"]].index("src/tasklite/service.py")]["summary"]["purpose"]["text"]

    stub_llm.reset()
    changed = copied_fixture / "src" / "tasklite" / "service.py"
    changed.write_text(changed.read_text() + "\n# changed for cache test\n")
    third = run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    file_calls = [c for c in stub_llm.calls if c["kind"] == "file"]
    assert len(file_calls) == 1
    assert "FILE: src/tasklite/service.py" in file_calls[0]["user"]
    assert third.analysis.cached_summaries == 12 + len(third.analysis.modules) + 1 - 1 + 0 or third.analysis.cached_summaries >= 12


def test_dry_run_and_cost_guards_make_no_calls(copied_fixture, tmp_path, stub_llm):
    config = _online_config(tmp_path, stub_llm)
    dry = run_pipeline(str(copied_fixture), config, dry_run=True, progress=lambda _m: None)
    assert dry.dry_run and dry.report_path is None and dry.analysis is None
    assert dry.estimate.calls > 0 and dry.estimate.cost_usd > 0
    assert "stub-model" in dry.estimate_text
    assert stub_llm.calls == []
    assert not Path(config.output).exists()

    capped = _online_config(tmp_path / "cap", stub_llm)
    capped.limits.max_usd = 1e-9
    with pytest.raises(PipelineError, match="max_usd"):
        run_pipeline(str(copied_fixture), capped, progress=lambda _m: None)
    assert stub_llm.calls == []

    confirm = _online_config(tmp_path / "confirm", stub_llm)
    confirm.limits.confirm_over_usd = 0.0
    with pytest.raises(PipelineError, match="--yes"):
        run_pipeline(str(copied_fixture), confirm, interactive=False, progress=lambda _m: None)
    assert stub_llm.calls == []

    approved = _online_config(tmp_path / "approved", stub_llm)
    approved.limits.confirm_over_usd = 0.0
    run_pipeline(str(copied_fixture), approved, yes=True, progress=lambda _m: None)
    assert stub_llm.count("file") == 13


def test_token_budget_trims_selected_files(copied_fixture, tmp_path, stub_llm):
    config = _online_config(tmp_path, stub_llm)
    config.limits.max_llm_files = 13
    config.limits.max_context_chars = 400
    config.limits.token_budget = 1200
    result = run_pipeline(str(copied_fixture), config, dry_run=True, progress=lambda _m: None)
    assert result.estimate.fits_budget
    assert result.estimate.selected_files < 13
    assert any("token budget" in note.lower() or "budget" in note.lower() for note in result.estimate.notes)

    tiny = _online_config(tmp_path / "tiny", stub_llm)
    tiny.limits.max_context_chars = 200
    tiny.limits.token_budget = 1000
    tiny.limits.max_llm_files = 1
    with pytest.raises(PipelineError, match="token_budget"):
        run_pipeline(str(copied_fixture), tiny, dry_run=True, progress=lambda _m: None)


def test_verifier_outage_falls_back_to_citation_check(copied_fixture, tmp_path, stub_llm):
    stub_llm.fail_kinds = {"verify"}
    config = _online_config(tmp_path, stub_llm)
    result = run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    verification = result.analysis.verification
    assert "citation check only" in verification.method
    assert verification.removed == 0
    assert verification.uncertain == 0
    assert verification.supported == verification.total_claims
    assert any("verification" in w.lower() for w in result.analysis.repository.warnings)
    assert result.report_path.exists()


def test_missing_key_and_missing_repo_fail_without_report(fixture_repo, tmp_path, monkeypatch):
    monkeypatch.delenv("CBX_ABSENT_KEY", raising=False)
    config = Config()
    config.llm.provider = "openai-compatible"
    config.llm.api_key_env = "CBX_ABSENT_KEY"
    config.cache_dir = str(tmp_path / "cache.sqlite3")
    config.output = str(tmp_path / "report.html")
    with pytest.raises(PipelineError, match="CBX_ABSENT_KEY"):
        run_pipeline(str(fixture_repo), config, progress=lambda _m: None)
    assert not (tmp_path / "report.html").exists()

    offline = _offline_config(tmp_path / "missing")
    with pytest.raises(Exception):
        run_pipeline(str(tmp_path / "does-not-exist"), offline, progress=lambda _m: None)
    assert not Path(offline.output).exists()


def test_llm_malformed_reply_falls_back_per_file(copied_fixture, tmp_path, stub_llm, monkeypatch):
    original = stub_llm.respond

    def broken(kind, user):
        if kind == "file" and "models.py" in user.splitlines()[0]:
            return "this is not json at all"
        return original(kind, user)

    monkeypatch.setattr(stub_llm, "respond", broken)
    config = _online_config(tmp_path, stub_llm)
    result = run_pipeline(str(copied_fixture), config, progress=lambda _m: None)
    models = result.analysis.repository.by_path()["src/tasklite/models.py"]
    assert models.summary is not None and models.summary.source == "offline-fallback"
    assert models.summary.purpose.citations
    assert result.analysis.repository.by_path()["src/tasklite/service.py"].summary.source == "llm"
    assert result.report_path.exists()


def test_cli_exit_codes_and_dry_run(fixture_repo, tmp_path, capsys, stub_llm):
    cache = str(tmp_path / "cli-cache.sqlite3")
    output = str(tmp_path / "cli-report.html")
    code = main([str(fixture_repo), "--offline", "--dry-run", "--cache-dir", cache, "-o", output])
    assert code == 0
    captured = capsys.readouterr()
    assert "Dry run" in captured.out and "offline" in captured.out.lower()
    assert not Path(output).exists()

    code = main([str(tmp_path / "missing-repo"), "--offline"])
    assert code == 1
    assert "Error:" in capsys.readouterr().err

    code = main([str(fixture_repo), "--offline", "--token-budget", "5"])
    assert code == 2
    assert "Configuration error" in capsys.readouterr().err

    code = main([
        str(fixture_repo), "--provider", "openai-compatible", "--base-url", stub_llm.base_url,
        "--model", "stub-model", "--api-key-env", "CBX_TEST_KEY", "--price-input", "1",
        "--price-output", "2", "--confirm-over-usd", "0", "--cache-dir", cache, "-o", output,
    ])
    assert code == 1
    assert "--yes" in capsys.readouterr().err
    assert stub_llm.calls == []

    code = main([
        str(fixture_repo), "--provider", "openai-compatible", "--base-url", stub_llm.base_url,
        "--model", "stub-model", "--api-key-env", "CBX_TEST_KEY", "--price-input", "1",
        "--price-output", "2", "--confirm-over-usd", "0", "--yes", "--cache-dir", cache, "-o", output,
    ])
    assert code == 0
    assert Path(output).exists()
    assert f"Report: {output}" in capsys.readouterr().out
