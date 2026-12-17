"""Ingest, detection, parsing, graph and ranking tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from codebase_explainer.config import Limits
from codebase_explainer.detect import detect_repository
from codebase_explainer.graph import build_dependencies, build_graph, rank_files
from codebase_explainer.ingest import IngestError, ingest_repository, is_remote
from codebase_explainer.parsers import analyze_imports
from codebase_explainer.runbook import build_runbook


def _analyze(path: Path, **limit_kwargs):
    repo = ingest_repository(str(path), Limits(**limit_kwargs), progress=lambda _m: None)
    analyze_imports(repo)
    deps = build_dependencies(repo)
    rank_files(repo, deps)
    modules = build_graph(repo)
    return repo, deps, modules


def test_fixture_ingest_detects_languages_entry_points_and_ci(fixture_repo):
    repo, _deps, _modules = _analyze(fixture_repo)
    paths = {f.path for f in repo.files}
    assert "src/tasklite/cli.py" in paths
    assert "README.md" in paths
    assert ".github/workflows/ci.yml" in paths
    assert repo.readme_path == "README.md"
    assert repo.detection.languages.get("Python", 0) == 9
    assert "src/tasklite/cli.py" in repo.detection.entry_points
    assert "pytest" in repo.detection.test_tools
    assert any(c["system"] == "GitHub Actions" for c in repo.detection.ci_systems)
    entry = repo.by_path()["src/tasklite/cli.py"]
    assert entry.is_entry_point and not entry.is_test
    assert repo.by_path()["tests/test_cli.py"].is_test


def test_imports_resolve_to_local_files(fixture_repo):
    repo, deps, _modules = _analyze(fixture_repo)
    by_path = repo.by_path()
    assert "src/tasklite/service.py" in by_path["src/tasklite/cli.py"].imports
    assert "src/tasklite/storage.py" in by_path["src/tasklite/cli.py"].imports
    assert set(by_path["src/tasklite/service.py"].imports) == {"src/tasklite/models.py", "src/tasklite/storage.py"}
    assert by_path["src/tasklite/cli.py"].external_imports == ["argparse", "sys"] or "argparse" in by_path["src/tasklite/cli.py"].external_imports
    pairs = {(d.source, d.target) for d in deps}
    assert ("src/tasklite/cli.py", "src/tasklite/service.py") in pairs


def test_modules_and_ranking_put_core_files_first(fixture_repo):
    repo, _deps, modules = _analyze(fixture_repo)
    by_path = repo.by_path()
    assert by_path["src/tasklite/models.py"].rank <= 3
    assert by_path["src/tasklite/models.py"].rank_reasons
    assert by_path["tests/test_service.py"].rank > by_path["src/tasklite/storage.py"].rank
    names = {m.name for m in modules}
    assert "src/tasklite" in names
    core = next(m for m in modules if m.name == "src/tasklite")
    assert "src/tasklite/models.py" in core.files and "src/tasklite/service.py" in core.files
    tests = next(m for m in modules if m.name == "tests")
    assert any(target == core.id for target in tests.depends_on)


def test_runbook_commands_come_from_readme_makefile_and_ci(fixture_repo):
    repo, _deps, _modules = _analyze(fixture_repo)
    runbook = build_runbook(repo)
    install = [c.text for c in runbook.install]
    test = [c.text for c in runbook.test]
    assert "pip install -e ." in install
    assert "make test" in test and "pytest -q" in test
    for bucket in (runbook.install, runbook.run, runbook.build, runbook.test):
        for claim in bucket:
            assert claim.citations, claim.text
            assert claim.citations[0].file in repo.by_path()


def test_skips_binary_lockfiles_large_files_and_symlinks(tmp_path):
    (tmp_path / "app.py").write_text("import os\nprint('hi')\n")
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.js").write_text("module.exports = 1\n")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02\x00binary")
    (tmp_path / "large.py").write_text("x = 1\n" * 5000)
    (tmp_path / "latin.py").write_bytes("name = 'caf\xe9'\n".encode("latin-1"))
    os.symlink(tmp_path / "app.py", tmp_path / "link.py")

    repo = ingest_repository(str(tmp_path), Limits(max_file_bytes=2000), progress=lambda _m: None)
    kept = {f.path for f in repo.files}
    skipped = {entry["path"]: entry["reason"] for entry in repo.skipped}
    assert "app.py" in kept and "latin.py" in kept
    assert "package-lock.json" not in kept and "lockfile" in skipped["package-lock.json"]
    assert "node_modules" not in kept and skipped.get("node_modules") == "vendored or dependency directory"
    assert "blob.bin" not in kept and skipped["blob.bin"] == "binary file"
    assert "large.py" not in kept and "larger than" in skipped["large.py"]
    assert "link.py" not in kept and skipped["link.py"] == "symbolic link"
    assert "caf" in repo.by_path()["latin.py"].text


def test_missing_path_and_remote_detection(tmp_path):
    assert is_remote("https://github.com/pallets/itsdangerous")
    assert is_remote("git@github.com:pallets/itsdangerous.git")
    assert not is_remote(str(tmp_path))
    with pytest.raises(IngestError):
        ingest_repository(str(tmp_path / "nope"), Limits(), progress=lambda _m: None)


def test_monorepo_packages_are_detected_and_grouped(tmp_path):
    for name in ("alpha", "beta"):
        pkg = tmp_path / "packages" / name
        (pkg / "src").mkdir(parents=True)
        (pkg / "package.json").write_text(f'{{"name": "@demo/{name}"}}\n')
        (pkg / "src" / "index.js").write_text(f"import './other.js';\nexport const {name} = 1;\n")
        (pkg / "src" / "other.js").write_text("export const value = 1;\n")
    repo = ingest_repository(str(tmp_path), Limits(), progress=lambda _m: None)
    assert repo.detection.monorepo
    assert {p["name"] for p in repo.detection.packages} == {"@demo/alpha", "@demo/beta"}
    analyze_imports(repo)
    deps = build_dependencies(repo)
    rank_files(repo, deps)
    modules = build_graph(repo)
    groups = {m.group for m in modules}
    assert "@demo/alpha" in groups and "@demo/beta" in groups
    alpha = next(m for m in modules if m.group == "@demo/alpha")
    assert "packages/alpha/src/index.js" in alpha.files


def test_typescript_and_relative_imports(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.ts").write_text("import { helper } from './helper';\nconsole.log(helper());\n")
    (tmp_path / "web" / "helper.ts").write_text("export function helper() { return 1; }\n")
    repo = ingest_repository(str(tmp_path), Limits(), progress=lambda _m: None)
    analyze_imports(repo)
    assert "web/helper.ts" in repo.by_path()["web/index.ts"].imports
