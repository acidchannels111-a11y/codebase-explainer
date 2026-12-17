"""Stage 1 — ingest a local checkout or shallow-clone a Git URL."""

from __future__ import annotations

import codecs
import hashlib
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from .config import Limits
from .languages import language_for
from .models import Detection, FileRecord, Repository
from .detect import detect_repository

Progress = Callable[[str], None]


class IngestError(RuntimeError):
    """A problem the user can act on: bad path, unreachable repo, clone failed."""


SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "vendor",
    "third_party", "third-party", "dist", "build", "out", "target", ".next",
    ".nuxt", ".svelte-kit", ".turbo", ".parcel-cache", ".venv", "venv", "env",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
    ".nox", ".eggs", "coverage", "htmlcov", "site-packages", "Pods",
    ".gradle", ".idea", ".vscode", "DerivedData", ".cache", ".pixi",
    ".yarn", ".terraform", ".serverless", "storybook-static", "playwright-report",
}

SKIP_FILES = {
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
    "bun.lockb", "bun.lock", "poetry.lock", "Pipfile.lock", "uv.lock",
    "pixi.lock", "Cargo.lock", "go.sum", "Gemfile.lock", "composer.lock",
    "flake.lock", "mix.lock", "Podfile.lock", "pubspec.lock", "gradle.lockfile",
    "packages.lock.json", "conan.lock", "renv.lock", "conda-lock.yml",
}

BINARY_FILE_PATTERNS = [
    re.compile(r"\.(map|snap|pyc|pyo|class|o|so|dylib|dll|exe|bin|wasm)$", re.IGNORECASE),
    re.compile(r"\.(png|jpe?g|gif|webp|ico|bmp|tiff?|pdf|zip|tar|gz|tgz|bz2|xz|7z|rar)$", re.IGNORECASE),
    re.compile(r"\.(mp3|mp4|wav|ogg|flac|mov|avi|mkv|woff2?|ttf|otf|eot)$", re.IGNORECASE),
    re.compile(r"\.(jar|war|ear|nupkg|whl|egg|db|sqlite3?|parquet|arrow|npy|npz|pkl|h5|pt|onnx)$", re.IGNORECASE),
]
SKIP_FILE_PATTERNS = [
    re.compile(r"\.min\.(js|css)$", re.IGNORECASE),
    *BINARY_FILE_PATTERNS,
    re.compile(r"(_pb2(_grpc)?\.py|\.generated\.[a-z]+)$", re.IGNORECASE),
    re.compile(r"(^|/)(\.DS_Store|Thumbs\.db)$"),
]

REMOTE_RE = re.compile(r"^(https?://|git@|ssh://|git://)", re.IGNORECASE)
GITHUB_TREE_RE = re.compile(r"^(https?://github\.com/[^/]+/[^/]+)/(?:tree|blob)/.*$", re.IGNORECASE)


def is_remote(source: str) -> bool:
    return bool(REMOTE_RE.match(source)) and not Path(source).expanduser().exists()


def _repo_name_from_url(url: str) -> str:
    cleaned = url.rstrip("/")
    cleaned = re.sub(r"\.git$", "", cleaned)
    tail = cleaned.rsplit("/", 1)[-1]
    if ":" in tail and "@" in cleaned.split(":", 1)[0]:
        tail = tail.rsplit(":", 1)[-1]
    return tail or "repository"


def clone_repository(source: str, depth: int = 50, progress: Progress | None = None) -> tuple[Path, Path]:
    """Shallow-clone a remote repository into a fresh temporary directory.

    Returns ``(checkout_path, temp_root)``; the caller removes ``temp_root``.
    The remote URL is never echoed with credentials.
    """
    if shutil.which("git") is None:
        raise IngestError("git is required to clone a repository but was not found on PATH.")
    url = source.strip()
    match = GITHUB_TREE_RE.match(url)
    if match:
        url = match.group(1)
    temp_root = Path(tempfile.mkdtemp(prefix="codebase-explainer-"))
    checkout = temp_root / "repo"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="echo")
    cmd = [
        "git", "clone", "--depth", str(max(1, depth)), "--single-branch",
        "--no-tags", "--quiet", "--", url, str(checkout),
    ]
    if progress:
        progress(f"Cloning {_repo_name_from_url(url)} (shallow, depth {max(1, depth)})…")
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300, env=env, check=False
        )
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(temp_root, ignore_errors=True)
        raise IngestError(f"Cloning timed out after 300 seconds: {source}") from exc
    if proc.returncode != 0:
        shutil.rmtree(temp_root, ignore_errors=True)
        detail = _sanitize_git_error(proc.stderr.strip() or proc.stdout.strip())
        raise IngestError(
            f"Could not clone {source}. Check that the URL is a reachable public "
            f"repository (or set up Git credentials for private ones).\n  git: {detail}"
        )
    return checkout, temp_root


def _sanitize_git_error(text: str) -> str:
    text = re.sub(r"https?://[^@\s/]+@", "https://", text)
    text = re.sub(r"(https?://)[^@\s/]+@", r"\1", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(lines[-3:])[:500] if lines else "unknown git error"


def _decode(data: bytes) -> tuple[str, str] | None:
    """Decode text, or return None when the bytes look binary.

    Handles UTF-8/16/32 BOMs, strict UTF-8, then Windows-1252 and Latin-1 so an
    odd comment in one file never aborts a run.
    """
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    if data.startswith(codecs.BOM_UTF32_LE) or data.startswith(codecs.BOM_UTF32_BE):
        return data.decode("utf-32", errors="replace"), "utf-32"
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16", errors="replace"), "utf-16"
    sample = data[:8192]
    if b"\x00" in sample:
        return None
    try:
        text = data.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
            encoding = "cp1252"
        except UnicodeDecodeError:
            text = data.decode("latin-1")
            encoding = "latin-1"
    # Control characters other than tab/newline/carriage return/form feed/escape
    # indicate a binary file with a misleading extension.
    control = sum(1 for ch in text[:8192] if ord(ch) < 32 and ch not in "\t\n\r\f\x1b")
    if text and control / max(1, len(text[:8192])) > 0.1:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n"), encoding


def _should_skip_file(rel: str) -> bool:
    name = posixpath.basename(rel)
    if name in SKIP_FILES:
        return True
    return any(p.search(rel) for p in SKIP_FILE_PATTERNS)


def git_churn(root: Path, depth: int) -> tuple[dict[str, int], int, bool]:
    """Count commits touching each path in the available history."""
    if not (root / ".git").exists() or shutil.which("git") is None:
        return {}, 0, False
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        shallow = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-shallow-repository"],
            capture_output=True, text=True, timeout=20, env=env, check=False,
        ).stdout.strip() == "true"
        count = subprocess.run(
            ["git", "-C", str(root), "rev-list", "--count", "--no-merges", "HEAD"],
            capture_output=True, text=True, timeout=20, env=env, check=False,
        )
        try:
            commits = int(count.stdout.strip() or "0")
        except ValueError:
            commits = 0
        log = subprocess.run(
            [
                "git", "-C", str(root), "log", "--no-merges", "--name-only",
                "--pretty=format:", "-n", str(max(1, depth)), "HEAD",
            ],
            capture_output=True, text=True, timeout=60, env=env, check=False,
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OSError):
        return {}, 0, False
    counts: dict[str, int] = {}
    for raw in log.stdout.splitlines():
        path = raw.strip().strip('"')
        if not path or " -> " in path:
            continue
        counts[path] = counts.get(path, 0) + 1
    return counts, commits, shallow


def _read_script_text(root: Path, rel: str) -> str:
    try:
        raw = (root / rel).read_bytes()
    except OSError:
        return ""
    decoded = _decode(raw)
    return decoded[0] if decoded else ""


def ingest_repository(
    source: str,
    limits: Limits,
    progress: Progress | None = None,
    root_override: Path | None = None,
) -> Repository:
    """Walk a prepared checkout and produce the manifest.

    ``root_override`` lets callers that already cloned (e.g. the pipeline) pass
    the checkout directory while keeping the original *source* for display.
    """
    if root_override is not None:
        root = root_override
    else:
        candidate = Path(source).expanduser()
        if not candidate.exists():
            raise IngestError(
                f"Repository path not found: {source}. Pass a local directory or a Git URL."
            )
        root = candidate.resolve()
    if not root.is_dir():
        raise IngestError(f"Not a directory: {source}")

    records: list[FileRecord] = []
    skipped: list[dict[str, str]] = []
    seen_files = 0
    seen_bytes = 0
    truncated = False

    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        rel_dir = current_path.relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir

        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            full = current_path / dirname
            rel = f"{rel_dir}/{dirname}" if rel_dir else dirname
            if dirname in SKIP_DIRS:
                skipped.append({"path": rel, "reason": "vendored or dependency directory"})
            elif full.is_symlink():
                skipped.append({"path": rel, "reason": "symbolic link"})
            else:
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            full = current_path / filename
            rel = f"{rel_dir}/{filename}" if rel_dir else filename
            if full.is_symlink():
                skipped.append({"path": rel, "reason": "symbolic link"})
                continue
            if _should_skip_file(rel):
                binary = any(p.search(rel) for p in BINARY_FILE_PATTERNS)
                skipped.append({"path": rel, "reason": "binary file" if binary else "lockfile or generated asset"})
                continue
            try:
                st = full.stat()
            except OSError as exc:
                skipped.append({"path": rel, "reason": f"unreadable: {exc.strerror or exc}"})
                continue
            if not full.is_file():
                skipped.append({"path": rel, "reason": "not a regular file"})
                continue
            seen_files += 1
            seen_bytes += st.st_size
            if st.st_size > limits.max_file_bytes:
                skipped.append({"path": rel, "reason": f"larger than {limits.max_file_bytes} bytes"})
                continue
            if len(records) >= limits.max_files:
                truncated = True
                skipped.append({"path": rel, "reason": f"beyond max_files={limits.max_files}"})
                continue
            try:
                data = full.read_bytes()
            except OSError as exc:
                skipped.append({"path": rel, "reason": f"unreadable: {exc.strerror or exc}"})
                continue
            decoded = _decode(data)
            if decoded is None:
                skipped.append({"path": rel, "reason": "binary file"})
                continue
            text, encoding = decoded
            records.append(
                FileRecord(
                    path=rel,
                    language=language_for(rel),
                    size=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                    line_count=len(text.splitlines()),
                    encoding=encoding,
                    text=text,
                )
            )

    repo = Repository(
        root=str(root),
        source=source,
        name=root.name,
        files=records,
        skipped=skipped,
        total_files_seen=seen_files,
        total_bytes_seen=seen_bytes,
    )
    if not records:
        repo.warnings.append(
            "No text files were ingested. The repository may be empty or contain only binaries and generated assets."
        )
    if truncated:
        repo.warnings.append(
            f"Stopped after {limits.max_files} files; the rest were skipped. "
            "Raise limits.max_files to cover the whole repository."
        )
    if not (root / ".git").exists():
        repo.warnings.append("No Git metadata found; churn scores are zero.")
    churn, commits, shallow = git_churn(root, limits.clone_depth)
    repo.git_commits_examined = commits
    repo.is_shallow = shallow
    for record in records:
        record.churn = churn.get(record.path, 0)

    readme = _find_readme(records)
    if readme:
        repo.readme_path = readme.path
    else:
        repo.warnings.append(
            "No README found at the repository root; run instructions were taken from manifests, Makefiles and CI where available."
        )

    repo.detection = detect_repository(repo, _read_script_text, root)
    return repo


def _find_readme(records: list[FileRecord]) -> FileRecord | None:
    preferred = ["README.md", "README.rst", "README.txt", "README", "Readme.md", "readme.md"]
    by_path = {r.path: r for r in records}
    for name in preferred:
        if name in by_path:
            return by_path[name]
    root_readmes = sorted(
        (r for r in records if "/" not in r.path and r.path.lower().startswith("readme")),
        key=lambda r: r.path,
    )
    return root_readmes[0] if root_readmes else None
