"""Cache keying and the verification pass."""

from __future__ import annotations

from pathlib import Path

import pytest

from codebase_explainer import PROMPT_VERSION
from codebase_explainer.cache import SummaryCache, content_key, make_key
from codebase_explainer.config import Config
from codebase_explainer.llm import LLMError, LLMResponse
from codebase_explainer.models import Claim, Citation, GlossaryItem
from codebase_explainer.pipeline import run_pipeline
from codebase_explainer.verify import verify_analysis


def test_cache_round_trip_and_key_sensitivity(tmp_path):
    path = tmp_path / "cache.sqlite3"
    with SummaryCache(str(path)) as cache:
        key = make_key("file", "hash-a", "model-x", PROMPT_VERSION)
        assert cache.get(key) is None
        cache.put(key, "file", "hash-a", "model-x", PROMPT_VERSION, {"purpose": {"text": "hello"}})
        assert cache.get(key) == {"purpose": {"text": "hello"}}
        assert cache.get(make_key("file", "hash-b", "model-x", PROMPT_VERSION)) is None
        assert cache.get(make_key("file", "hash-a", "model-y", PROMPT_VERSION)) is None
        assert cache.get(make_key("file", "hash-a", "model-x", "other-prompt")) is None
        assert cache.get(make_key("module", "hash-a", "model-x", PROMPT_VERSION)) is None
    with SummaryCache(str(path)) as reopened:
        assert reopened.get(key) == {"purpose": {"text": "hello"}}
    assert content_key("a", "b") == content_key("a", "b")
    assert content_key("a", "b") != content_key("b", "a")


class RaisingProvider:
    name = "raising"

    def complete(self, system, prompt, *, max_output_tokens=None):
        raise LLMError("provider is down")


class VerdictProvider:
    name = "verdict"

    def __init__(self, verdict: str):
        self.verdict = verdict
        self.calls = 0

    def complete(self, system, prompt, *, max_output_tokens=None):
        self.calls += 1
        import json
        import re

        items = json.loads(prompt.split("\n\n", 1)[1])
        reply = json.dumps({"verdicts": [{"id": it["id"], "verdict": self.verdict, "reason": "test"} for it in items]})
        return LLMResponse(text=reply, input_tokens=10, output_tokens=5, model="fake")


def _offline_analysis(fixture_repo: Path, tmp_path: Path):
    config = Config()
    config.llm.provider = "offline"
    config.cache_dir = str(tmp_path / "cache.sqlite3")
    config.output = str(tmp_path / "report.html")
    return run_pipeline(str(fixture_repo), config, progress=lambda _m: None).analysis


def test_invalid_citations_are_dropped_and_recorded(fixture_repo, tmp_path):
    analysis = _offline_analysis(fixture_repo, tmp_path)
    # Inject bad claims into existing structures.
    analysis.narrative.glossary.append(
        GlossaryItem(term="MissingFile", definition=Claim("Something about a missing file.", [Citation("src/nope.py", 1, 1)], status="unverified"))
    )
    analysis.narrative.glossary.append(
        GlossaryItem(term="BeyondEnd", definition=Claim("Something past the last line.", [Citation("src/tasklite/cli.py", 900, 905)], status="unverified"))
    )
    analysis.narrative.glossary.append(
        GlossaryItem(term="Reversed", definition=Claim("A reversed range.", [Citation("src/tasklite/cli.py", 8, 3)], status="unverified"))
    )
    analysis.narrative.glossary.append(
        GlossaryItem(term="NoCitation", definition=Claim("No citation at all.", [], status="unverified"))
    )
    analysis.narrative.glossary.append(
        GlossaryItem(term="ModelMoot", definition=Claim("A model-mooted claim.", [Citation("README.md", 1, 1)], status="unverified"))
    )
    analysis.narrative.glossary.append(
        GlossaryItem(term="ZeroLine", definition=Claim("Line zero does not exist.", [Citation("README.md", 0, 1)], status="unverified"))
    )
    report = verify_analysis(analysis)
    assert report.invalid_citations >= 4
    remaining = {g.term for g in analysis.narrative.glossary}
    assert not ({"MissingFile", "BeyondEnd", "Reversed", "NoCitation", "ZeroLine"} & remaining)
    removed_terms = {c["section"] + ":" + c["text"] for c in report.removed_claims}
    assert any("MissingFile" in text for text in removed_terms)
    # Offline verification checks citations only; a claim with a valid citation
    # (like ModelMoot) is kept and marked supported rather than removed.
    assert "ModelMoot" in remaining
    moot = next(g for g in analysis.narrative.glossary if g.term == "ModelMoot")
    assert moot.definition.status == "supported"
    assert report.method.startswith("offline")
    assert report.total_claims >= report.supported + report.uncertain + report.removed


def test_llm_verifier_removes_unsupported_and_flags_uncertain(fixture_repo, tmp_path):
    analysis = _offline_analysis(fixture_repo, tmp_path)
    for item in analysis.narrative.glossary:
        item.definition = Claim("GOOD " + item.definition.text, item.definition.citations, status="unverified")
    analysis.narrative.glossary[0].definition.text = "BAD this is not supported."
    provider = VerdictProvider("unsupported")
    report = verify_analysis(analysis, provider, verifier_model="fake-verifier")
    assert provider.calls >= 1
    assert report.removed >= 1
    assert any("BAD" in c["text"] for c in report.removed_claims)
    assert "fake-verifier" in report.method
    assert report.supported == 0

    analysis2 = _offline_analysis(fixture_repo, tmp_path / "second")
    uncertain_provider = VerdictProvider("uncertain")
    report2 = verify_analysis(analysis2, uncertain_provider, verifier_model="fake-verifier")
    assert report2.uncertain > 0 and report2.removed == 0 and report2.supported == 0


def test_verifier_outage_keeps_valid_citations_and_warns(fixture_repo, tmp_path):
    analysis = _offline_analysis(fixture_repo, tmp_path)
    report = verify_analysis(analysis, RaisingProvider(), verifier_model="down-model")
    assert "citation check only" in report.method
    assert report.removed == 0
    assert report.supported == report.total_claims
    assert any("verification" in w.lower() for w in analysis.repository.warnings)
