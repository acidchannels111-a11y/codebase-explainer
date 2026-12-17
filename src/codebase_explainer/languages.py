"""Language tables and small path predicates shared by ingest and parsers."""

from __future__ import annotations

import posixpath
import re

# Extension -> display language. The first four code languages also have
# import parsers in parsers.py; adding one there is the extension point.
EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".tsx": "TSX",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".scala": "Scala",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".c": "C",
    ".h": "C/C++ header",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C/C++ header",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".mm": "Objective-C++",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".ps1": "PowerShell",
    ".sql": "SQL",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sass": "Sass",
    ".less": "Less",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".astro": "Astro",
    ".lua": "Lua",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".erl": "Erlang",
    ".dart": "Dart",
    ".r": "R",
    ".R": "R",
    ".proto": "Protocol Buffers",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".md": "Markdown",
    ".mdx": "MDX",
    ".rst": "reStructuredText",
    ".txt": "Text",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".json": "JSON",
    ".jsonc": "JSON",
    ".xml": "XML",
    ".ini": "INI",
    ".cfg": "INI",
    ".lock": "Lockfile",
    ".dockerfile": "Dockerfile",
}

SPECIAL_FILENAMES: dict[str, str] = {
    "Dockerfile": "Dockerfile",
    "Makefile": "Makefile",
    "GNUmakefile": "Makefile",
    "Justfile": "Just",
    "Rakefile": "Ruby",
    "Gemfile": "Ruby",
    "Procfile": "Procfile",
    "Jenkinsfile": "Groovy",
    "CMakeLists.txt": "CMake",
    "BUILD": "Starlark",
    "BUILD.bazel": "Starlark",
    "WORKSPACE": "Starlark",
}

# Languages that count as implementation code for the "tech stack" bar.
CODE_LANGUAGES = {
    "Python", "JavaScript", "TypeScript", "TSX", "Go", "Rust", "Java", "Kotlin",
    "Scala", "Ruby", "PHP", "C#", "C", "C++", "C/C++ header", "Swift",
    "Objective-C", "Objective-C++", "Shell", "PowerShell", "SQL", "Vue",
    "Svelte", "Astro", "Dart", "Elixir", "Erlang", "Lua", "R", "Starlark",
}

TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs|testing|e2e)(/|$)"
    r"|(^|/)test_[^/]+\.py$"
    r"|_test\.(py|go|rb|rs)$"
    r"|\.(test|spec)\.[cm]?[jt]sx?$"
    r"|(^|/)conftest\.py$",
    re.IGNORECASE,
)


def language_for(path: str) -> str:
    name = posixpath.basename(path)
    if name in SPECIAL_FILENAMES:
        return SPECIAL_FILENAMES[name]
    if name.startswith("Dockerfile"):
        return "Dockerfile"
    lower = name.lower()
    # Dotfiles such as .gitignore have no useful extension for our purpose.
    if lower in {".gitignore", ".gitattributes", ".editorconfig", ".dockerignore"}:
        return "Config"
    ext = posixpath.splitext(name)[1]
    if ext in EXTENSION_LANGUAGES:
        return EXTENSION_LANGUAGES[ext]
    return "Other"


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def is_docs_path(path: str) -> bool:
    lower = path.lower()
    return (
        lower.startswith("docs/")
        or lower.endswith(".md")
        or lower.endswith(".mdx")
        or lower.endswith(".rst")
    )


def is_code_language(language: str) -> bool:
    return language in CODE_LANGUAGES


def is_ci_path(path: str) -> bool:
    return (
        path.startswith(".github/workflows/")
        or path in {
            ".gitlab-ci.yml", ".circleci/config.yml", "azure-pipelines.yml",
            ".travis.yml", "Jenkinsfile", "bitbucket-pipelines.yml", "appveyor.yml",
            "cirrus.yml",
        }
        or path.startswith(".buildkite/")
    )


def top_level_dir(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else ""
