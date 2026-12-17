"""Detect languages, frameworks, entry points, tests, CI and monorepo packages.

Everything here is manifest- and path-based: a framework is reported only when
its name appears in a real dependency file, never guessed from a file name.
"""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
from pathlib import Path
from typing import Callable

from .languages import CODE_LANGUAGES, is_code_language, is_test_path
from .models import Detection, Repository

JS_FRAMEWORKS: dict[str, str] = {
    "next": "Next.js", "react": "React", "react-dom": "React", "react-native": "React Native",
    "vue": "Vue", "nuxt": "Nuxt", "svelte": "Svelte", "@sveltejs/kit": "SvelteKit",
    "@angular/core": "Angular", "astro": "Astro", "express": "Express", "fastify": "Fastify",
    "koa": "Koa", "@nestjs/core": "NestJS", "hono": "Hono", "vite": "Vite",
    "webpack": "Webpack", "typescript": "TypeScript", "tailwindcss": "Tailwind CSS",
    "prisma": "Prisma", "drizzle-orm": "Drizzle ORM", "jest": "Jest", "vitest": "Vitest",
    "mocha": "Mocha", "@playwright/test": "Playwright", "playwright": "Playwright",
    "cypress": "Cypress", "eslint": "ESLint", "prettier": "Prettier", "electron": "Electron",
    "three": "Three.js", "@remotion/cli": "Remotion",
}

PY_FRAMEWORKS: list[tuple[str, str]] = [
    ("django", "Django"), ("flask", "Flask"), ("fastapi", "FastAPI"), ("starlette", "Starlette"),
    ("pytest", "pytest"), ("sqlalchemy", "SQLAlchemy"), ("pydantic", "Pydantic"),
    ("pandas", "pandas"), ("numpy", "NumPy"), ("torch", "PyTorch"), ("tensorflow", "TensorFlow"),
    ("click", "Click"), ("typer", "Typer"), ("rich", "Rich"), ("requests", "Requests"),
    ("httpx", "HTTPX"), ("scrapy", "Scrapy"), ("celery", "Celery"), ("streamlit", "Streamlit"),
    ("gradio", "Gradio"), ("mkdocs", "MkDocs"), ("sphinx", "Sphinx"), ("ruff", "Ruff"),
    ("mypy", "mypy"), ("uvicorn", "Uvicorn"), ("gunicorn", "Gunicorn"),
]

RUST_FRAMEWORKS: list[tuple[str, str]] = [
    ("actix-web", "Actix Web"), ("axum", "Axum"), ("rocket", "Rocket"), ("tokio", "Tokio"),
    ("clap", "Clap"), ("serde", "Serde"), ("diesel", "Diesel"), ("sqlx", "SQLx"),
    ("bevy", "Bevy"), ("yew", "Yew"), ("leptos", "Leptos"), ("tauri", "Tauri"),
]

GO_FRAMEWORKS: list[tuple[str, str]] = [
    ("github.com/gin-gonic/gin", "Gin"), ("github.com/labstack/echo", "Echo"),
    ("github.com/gofiber/fiber", "Fiber"), ("github.com/gorilla/mux", "Gorilla Mux"),
    ("github.com/spf13/cobra", "Cobra"), ("github.com/spf13/viper", "Viper"),
    ("gorm.io/gorm", "GORM"), ("github.com/stretchr/testify", "Testify"),
]

MANIFEST_NAMES = {
    "package.json", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
    "requirements-dev.txt", "Pipfile", "pixi.toml", "Cargo.toml", "go.mod", "go.work",
    "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json",
    "Makefile", "CMakeLists.txt", "Dockerfile", "docker-compose.yml",
    "docker-compose.yaml", "compose.yml", "compose.yaml", "Package.swift", "mix.exs",
    "pubspec.yaml", "environment.yml", "tox.ini", "noxfile.py", "justfile", "Justfile",
}


def _load_json(text: str) -> dict:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, ValueError):
        return {}


def _load_toml(text: str) -> dict:
    try:
        data = tomllib.loads(text)
        return data if isinstance(data, dict) else {}
    except (tomllib.TOMLDecodeError, ValueError):
        return {}


def _join_sections(*sections: object) -> str:
    return "\n".join(str(s) for s in sections if s)


def _expand_workspace_patterns(root: Path, patterns: list[str]) -> set[str]:
    dirs: set[str] = set()
    for pattern in patterns:
        pattern = str(pattern).strip().strip("'\"")
        if not pattern or pattern.startswith("!"):
            continue
        pattern = pattern.rstrip("/")
        try:
            matches = list(root.glob(pattern))
        except (ValueError, OSError):
            continue
        for match in matches:
            if match.is_dir():
                try:
                    rel = match.resolve().relative_to(root.resolve()).as_posix()
                except ValueError:
                    continue
                if rel and rel != ".":
                    dirs.add(rel)
    return dirs


def _workspace_dirs(root: Path, by_path: dict[str, str], texts: dict[str, str]) -> tuple[set[str], bool]:
    """Return (declared workspace directories, whether declaration was explicit)."""
    dirs: set[str] = set()
    explicit = False
    pkg = _load_json(texts.get("package.json", ""))
    if pkg:
        ws = pkg.get("workspaces")
        patterns: list[str] = []
        if isinstance(ws, list):
            patterns = [str(p) for p in ws]
        elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
            patterns = [str(p) for p in ws["packages"]]
        if patterns:
            explicit = True
            dirs |= _expand_workspace_patterns(root, patterns)
    pnpm = texts.get("pnpm-workspace.yaml", "")
    if pnpm:
        in_packages = False
        patterns = []
        for line in pnpm.splitlines():
            if re.match(r"^packages\s*:", line):
                in_packages = True
                continue
            if in_packages:
                if re.match(r"^\S", line):
                    in_packages = False
                    continue
                m = re.match(r"^\s*-\s*['\"]?([^'\"#]+?)['\"]?\s*(#.*)?$", line)
                if m:
                    patterns.append(m.group(1).strip())
        if patterns:
            explicit = True
            dirs |= _expand_workspace_patterns(root, patterns)
    cargo = _load_toml(texts.get("Cargo.toml", ""))
    members = cargo.get("workspace", {}).get("members") if isinstance(cargo.get("workspace"), dict) else None
    if isinstance(members, list) and members:
        explicit = True
        dirs |= _expand_workspace_patterns(root, [str(m) for m in members])
    for manifest in ("pyproject.toml", "go.work"):
        text = texts.get(manifest, "")
        if manifest == "pyproject.toml" and text:
            data = _load_toml(text)
            uv_ws = data.get("tool", {}).get("uv", {}).get("workspace", {}) if isinstance(data.get("tool"), dict) else {}
            members = uv_ws.get("members") if isinstance(uv_ws, dict) else None
            if isinstance(members, list) and members:
                explicit = True
                dirs |= _expand_workspace_patterns(root, [str(m) for m in members])
        if manifest == "go.work" and text:
            uses = []
            in_use = False
            for line in text.splitlines():
                if re.match(r"^\s*use\s*\(", line):
                    in_use = True
                    continue
                if in_use:
                    if ")" in line:
                        in_use = False
                        continue
                    uses.append(line.strip())
                elif re.match(r"^\s*use\s+\S+", line):
                    uses.append(line.split(None, 1)[1].strip())
            if uses:
                explicit = True
                dirs |= _expand_workspace_patterns(root, uses)
    dirs = {d for d in dirs if (root / d).is_dir() and d not in {".", ""}}
    return dirs, explicit


def _package_name(root: Path, rel: str, texts: dict[str, str]) -> str:
    prefix = f"{rel}/" if rel else ""
    pkg = _load_json(texts.get(prefix + "package.json", ""))
    if isinstance(pkg.get("name"), str) and pkg["name"].strip():
        return pkg["name"].strip()
    py = _load_toml(texts.get(prefix + "pyproject.toml", ""))
    name = py.get("project", {}).get("name") if isinstance(py.get("project"), dict) else None
    if isinstance(name, str) and name.strip():
        return name.strip()
    cargo = _load_toml(texts.get(prefix + "Cargo.toml", ""))
    cname = cargo.get("package", {}).get("name") if isinstance(cargo.get("package"), dict) else None
    if isinstance(cname, str) and cname.strip():
        return cname.strip()
    return rel.rsplit("/", 1)[-1]


def _ecosystem(rel: str, texts: dict[str, str]) -> str:
    prefix = f"{rel}/" if rel else ""
    if prefix + "package.json" in texts:
        return "javascript"
    if prefix + "pyproject.toml" in texts or prefix + "setup.py" in texts:
        return "python"
    if prefix + "Cargo.toml" in texts:
        return "rust"
    if prefix + "go.mod" in texts:
        return "go"
    return "other"


def _detect_packages(
    root: Path, records: list, texts: dict[str, str]
) -> tuple[bool, list[dict]]:
    declared, explicit = _workspace_dirs(root, {}, texts)
    dirs = set(declared)
    if not explicit:
        manifest_names = {"package.json", "pyproject.toml", "Cargo.toml", "go.mod"}
        for record in records:
            if "/" not in record.path:
                continue
            base = posixpath.basename(record.path)
            depth = record.path.count("/")
            if base in manifest_names and depth <= 3:
                parent = posixpath.dirname(record.path)
                if not any(part in {"docs", "doc", "examples", "example", "fixtures", "tests", "__tests__"} for part in parent.split("/")):
                    dirs.add(parent)
    packages = []
    for rel in sorted(dirs):
        packages.append({
            "path": rel,
            "name": _package_name(root, rel, texts),
            "ecosystem": _ecosystem(rel, texts),
        })
    return (explicit or len(packages) >= 2), packages


def _find_ci(records: list) -> list[dict]:
    systems: dict[str, list[str]] = {}
    for record in records:
        path = record.path
        if path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml")):
            systems.setdefault("GitHub Actions", []).append(path)
        elif path == ".gitlab-ci.yml":
            systems.setdefault("GitLab CI", []).append(path)
        elif path == ".circleci/config.yml":
            systems.setdefault("CircleCI", []).append(path)
        elif path in {"azure-pipelines.yml", "azure-pipelines.yaml"}:
            systems.setdefault("Azure Pipelines", []).append(path)
        elif path == ".travis.yml":
            systems.setdefault("Travis CI", []).append(path)
        elif path == "Jenkinsfile":
            systems.setdefault("Jenkins", []).append(path)
        elif path == "bitbucket-pipelines.yml":
            systems.setdefault("Bitbucket Pipelines", []).append(path)
        elif path == "appveyor.yml":
            systems.setdefault("AppVeyor", []).append(path)
        elif path.startswith(".buildkite/") and path.endswith(".yml"):
            systems.setdefault("Buildkite", []).append(path)
    return [{"system": k, "files": sorted(v)} for k, v in sorted(systems.items())]


def _module_to_python_path(module: str, all_paths: set[str]) -> str | None:
    module = module.split(":", 1)[0].strip()
    if not module:
        return None
    rel = module.replace(".", "/")
    for candidate in (f"{rel}.py", f"src/{rel}.py", f"{rel}/__init__.py", f"src/{rel}/__init__.py"):
        if candidate in all_paths:
            return candidate
    return None


def _entry_points(
    repo: Repository, texts: dict[str, str], packages: list[dict]
) -> list[str]:
    by_path = repo.by_path()
    all_paths = set(by_path)
    found: dict[str, int] = {}

    def add(path: str | None, priority: int) -> None:
        if path and path in all_paths:
            found[path] = min(found.get(path, priority), priority)

    manifest_prefixes = [""] + [p["path"] + "/" for p in packages]
    for prefix in manifest_prefixes:
        pkg = _load_json(texts.get(prefix + "package.json", ""))
        for key in ("main", "module"):
            value = pkg.get(key)
            if isinstance(value, str):
                add(posixpath.normpath(prefix + posixpath.normpath(value)), 1)
        binary = pkg.get("bin")
        if isinstance(binary, str):
            add(posixpath.normpath(prefix + posixpath.normpath(binary)), 1)
        elif isinstance(binary, dict):
            for value in binary.values():
                if isinstance(value, str):
                    add(posixpath.normpath(prefix + posixpath.normpath(value)), 1)
        py = _load_toml(texts.get(prefix + "pyproject.toml", ""))
        scripts = py.get("project", {}).get("scripts") if isinstance(py.get("project"), dict) else None
        if isinstance(scripts, dict):
            for target in scripts.values():
                if isinstance(target, str):
                    add(_module_to_python_path(target, all_paths), 1)
        cargo = _load_toml(texts.get(prefix + "Cargo.toml", ""))
        if isinstance(cargo.get("bin"), list):
            for item in cargo["bin"]:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    add(posixpath.normpath(prefix + item["path"]), 1)
        if prefix + "src/main.rs" in all_paths:
            add(prefix + "src/main.rs", 1)

    for record in repo.files:
        path = record.path
        base = posixpath.basename(path)
        if record.language == "Python":
            if base == "__main__.py" or base in {"manage.py", "wsgi.py", "asgi.py"}:
                add(path, 1)
            elif re.search(r"^if\s+__name__\s*==\s*['\"]__main__['\"]\s*:", record.text, re.MULTILINE):
                add(path, 2)
            elif path in {"main.py", "app.py", "src/main.py", "src/app.py"}:
                add(path, 3)
        elif record.language == "Go":
            if re.search(r"^\s*package\s+main\b", record.text, re.MULTILINE) and re.search(r"^\s*func\s+main\s*\(", record.text, re.MULTILINE):
                add(path, 1)
        elif record.language == "Rust":
            if path.endswith("/src/main.rs") or path == "src/main.rs" or re.match(r"^src/bin/[^/]+\.rs$", path):
                add(path, 1)
        elif record.language in {"JavaScript", "TypeScript", "TSX"}:
            if path in {"src/main.ts", "src/main.tsx", "src/index.ts", "src/index.tsx", "src/app.ts", "src/app.tsx", "src/App.tsx"}:
                add(path, 3)
            elif path in {"index.js", "main.js", "server.js", "app.js", "index.ts", "main.ts", "server.ts"}:
                add(path, 4)
    ordered = sorted(found.items(), key=lambda kv: (kv[1], -by_path[kv[0]].size, kv[0]))
    return [path for path, _ in ordered[:20]]


def detect_repository(
    repo: Repository,
    read_text: Callable[[Path, str], str] | None = None,
    root: Path | None = None,
) -> Detection:
    detection = Detection()
    texts = {r.path: r.text for r in repo.files}
    paths = set(texts)
    by_path = repo.by_path()

    code = [r for r in repo.files if is_code_language(r.language)]
    counts: dict[str, int] = {}
    for record in code:
        counts[record.language] = counts.get(record.language, 0) + 1
    detection.languages = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    manifests = sorted(p for p in paths if posixpath.basename(p) in MANIFEST_NAMES)
    # Only root and shallow manifests are listed, to keep the report readable.
    detection.manifest_files = [m for m in manifests if m.count("/") <= 2][:40]

    if "pixi.lock" in paths or "pixi.toml" in paths:
        detection.package_manager = "pixi"
    elif "uv.lock" in paths:
        detection.package_manager = "uv"
    elif "poetry.lock" in paths:
        detection.package_manager = "Poetry"
    elif "pnpm-lock.yaml" in paths:
        detection.package_manager = "pnpm"
    elif "yarn.lock" in paths:
        detection.package_manager = "Yarn"
    elif "package-lock.json" in paths:
        detection.package_manager = "npm"
    elif "Cargo.lock" in paths or "Cargo.toml" in paths:
        detection.package_manager = "Cargo"
    elif "go.sum" in paths or "go.mod" in paths:
        detection.package_manager = "Go modules"
    elif "Pipfile.lock" in paths:
        detection.package_manager = "Pipenv"
    elif "Gemfile" in paths:
        detection.package_manager = "Bundler"
    elif "composer.json" in paths:
        detection.package_manager = "Composer"
    elif "package.json" in paths:
        detection.package_manager = "npm (no lockfile)"

    monorepo, packages = _detect_packages(root, repo.files, texts) if root else (False, [])
    detection.monorepo = monorepo
    detection.packages = packages

    seen: dict[str, str] = {}

    def add_framework(name: str, evidence: str) -> None:
        seen.setdefault(name, evidence)

    for record in repo.files:
        base = posixpath.basename(record.path)
        if base != "package.json":
            continue
        pkg = _load_json(record.text)
        deps: list[str] = []
        for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            value = pkg.get(section)
            if isinstance(value, dict):
                deps.extend(str(k) for k in value)
        for dep in deps:
            if dep in JS_FRAMEWORKS:
                add_framework(JS_FRAMEWORKS[dep], record.path)
            elif dep.startswith("@angular/"):
                add_framework("Angular", record.path)
            elif dep.startswith("@nestjs/"):
                add_framework("NestJS", record.path)
            elif dep.startswith("@playwright/"):
                add_framework("Playwright", record.path)
    py_dep_texts = []
    for record in repo.files:
        base = posixpath.basename(record.path)
        if base in {"pyproject.toml", "setup.cfg", "setup.py", "Pipfile", "requirements.txt", "tox.ini", "noxfile.py"} and record.path.count("/") == 0:
            py_dep_texts.append(record)
    for record in py_dep_texts:
        lower = record.text.lower()
        for key, name in PY_FRAMEWORKS:
            if name in seen:
                continue
            if re.search(rf"(^|[^a-z0-9_-]){re.escape(key)}([^a-z0-9_-]|$)", lower, re.MULTILINE):
                add_framework(name, record.path)
    cargo = _load_toml(texts.get("Cargo.toml", ""))
    cargo_blob = _join_sections(
        cargo.get("dependencies"), cargo.get("dev-dependencies"), cargo.get("workspace", {}).get("dependencies") if isinstance(cargo.get("workspace"), dict) else ""
    ).lower()
    for key, name in RUST_FRAMEWORKS:
        if name not in seen and re.search(rf"(^|[^a-z0-9_-]){re.escape(key)}([^a-z0-9_-]|$)", cargo_blob, re.MULTILINE):
            add_framework(name, "Cargo.toml")
    gomod = texts.get("go.mod", "")
    for key, name in GO_FRAMEWORKS:
        if name not in seen and key in gomod:
            add_framework(name, "go.mod")

    detection.frameworks = [{"name": name, "evidence": ev} for name, ev in sorted(seen.items())]

    test_tools: set[str] = set()
    framework_names = set(seen)
    for name in ("pytest", "Jest", "Vitest", "Mocha", "Playwright", "Cypress", "Testify"):
        if name in framework_names:
            test_tools.add(name)
    if any(r.language == "Python" for r in code) and ("pytest" in test_tools or any(is_test_path(r.path) and r.path.endswith(".py") for r in repo.files)):
        test_tools.add("pytest")
    if any(r.language == "Go" for r in code):
        test_tools.add("go test")
    if any(r.language == "Rust" for r in code):
        test_tools.add("cargo test")
    if any(r.language in {"JavaScript", "TypeScript", "TSX"} for r in code) and "Jest" not in test_tools and "Vitest" not in test_tools:
        if any(is_test_path(r.path) and re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", r.path) for r in repo.files):
            pkg = _load_json(texts.get("package.json", ""))
            scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
            if "test" in scripts:
                test_tools.add("npm test")
    if any(r.language == "Ruby" for r in code) and "Gemfile" in paths:
        test_tools.add("RSpec (if in Gemfile)")
    detection.test_tools = sorted(test_tools)

    entries = _entry_points(repo, texts, packages)
    for path in entries:
        by_path[path].is_entry_point = True
    detection.entry_points = entries

    detection.ci_systems = _find_ci(repo.files)

    for record in repo.files:
        record.is_test = is_test_path(record.path)

    if not detection.languages:
        detection.notes.append("No implementation code files were detected; the report covers documentation and configuration only.")
    if not detection.entry_points:
        detection.notes.append("No conventional entry point was found; Start here is based on graph importance instead.")
    if not detection.ci_systems:
        detection.notes.append("No CI configuration was found.")
    return detection
