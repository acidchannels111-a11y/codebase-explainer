"""HTML report rendering: self-containment, escaping and report-data integrity."""

from __future__ import annotations

import json
import re
from pathlib import Path

from codebase_explainer.config import Config
from codebase_explainer.models import Citation, Claim
from codebase_explainer.pipeline import run_pipeline
from codebase_explainer.report import claim_html, esc, render_report

DATA_RE = re.compile(r'<script id="report-data" type="application/json">(.*?)</script>', re.S)


def _analysis(tmp_path: Path, repo: Path):
    config = Config()
    config.llm.provider = "offline"
    config.cache_dir = str(tmp_path / "cache.sqlite3")
    config.output = str(tmp_path / "out" / "report.html")
    return run_pipeline(str(repo), config, progress=lambda _m: None).analysis


def _data(html: str) -> dict:
    match = DATA_RE.search(html)
    assert match, "report-data script is missing"
    return json.loads(match.group(1))


def test_report_is_one_self_contained_html_file(tmp_path, fixture_repo):
    analysis = _analysis(tmp_path, fixture_repo)
    html = render_report(analysis)
    assert html.startswith("<!doctype html>")
    assert html.rstrip().endswith("</html>")
    assert "<style>" in html and "<script>" in html
    assert "data:image" not in html
    for forbidden in ("<link ", "<iframe", "@import", "src=\"http", "href=\"http", "url(http"):
        assert forbidden not in html, forbidden
    visible = DATA_RE.sub("", html)
    visible = re.sub(r"<script>.*?</script>", "", visible, flags=re.S)
    for section_id in (
        "overview", "map", "start-here", "glossary", "runbook",
        "data-flow", "extend", "files", "method",
    ):
        assert f'id="{section_id}"' in visible, section_id
    assert 'name="viewport"' in visible
    assert "width=device-width" in visible


def test_report_data_round_trips_analysis(tmp_path, fixture_repo):
    analysis = _analysis(tmp_path, fixture_repo)
    html = render_report(analysis)
    data = _data(html)
    assert data["repository"]["name"] == "tasklite"
    assert data["modules"]
    assert data["repository"]["files"]
    verification = data["verification"]
    assert verification["supported"] + verification["uncertain"] + verification["removed"] == verification["total_claims"]
    by_path = {f["path"]: f for f in data["repository"]["files"]}
    for module in data["modules"]:
        assert module["files"]
        assert set(module["files"]) <= set(by_path)
    for entry in data["narrative"]["start_here"]:
        assert entry["file"] in by_path


def test_visible_citations_point_to_real_files_and_lines(tmp_path, fixture_repo):
    analysis = _analysis(tmp_path, fixture_repo)
    html = render_report(analysis)
    data = _data(html)
    by_path = {f["path"]: f for f in data["repository"]["files"]}
    buttons = re.findall(
        r'class="cite" data-file="([^"]+)" data-start="(\d+)" data-end="(\d+)"', html
    )
    assert buttons
    for path, start, end in buttons:
        assert path in by_path, path
        start_i, end_i = int(start), int(end)
        assert 1 <= start_i <= end_i <= max(1, by_path[path]["line_count"]), (path, start, end)


def test_report_escapes_untrusted_repository_text(tmp_path, fixture_repo):
    analysis = _analysis(tmp_path, fixture_repo)
    payload = '<script>alert("x")</script></script><!-- & -->'
    analysis.narrative.overview.text = payload
    analysis.narrative.glossary[0].term = payload
    analysis.repository.name = payload
    html = render_report(analysis)
    assert "<script>alert" not in html
    assert "<!-- & -->" not in html
    assert esc(payload) in html
    data = _data(html)
    assert data["narrative"]["overview"]["text"] == payload
    assert data["repository"]["name"] == payload


def test_claim_flags_render_for_uncertain_and_unsupported():
    cite = [Citation(file="src/a.py", start_line=1, end_line=2, excerpt="x = 1")]
    uncertain = claim_html(Claim(text="Maybe true.", citations=cite, status="uncertain", note="weak support"))
    assert "Uncertain" in uncertain and "weak support" in uncertain
    unsupported = claim_html(Claim(text="Not true.", citations=cite, status="unsupported"))
    assert "Removed" in unsupported
    empty = claim_html(Claim(text=""))
    assert "No verified statement" in empty
