"""SQLite summary cache keyed by content hash, kind, model and prompt version."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class CacheError(RuntimeError):
    pass


def content_key(*parts: str) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8", errors="replace"))
        digest.update(b"\x00")
    return digest.hexdigest()


def make_key(kind: str, content_hash: str, model: str, prompt_version: str) -> str:
    return content_key(kind, content_hash, model, prompt_version)


class SummaryCache:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._db = sqlite3.connect(str(self.path))
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS summaries (
                    key TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    model TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._db.commit()
        except sqlite3.Error as exc:
            raise CacheError(
                f"Could not open cache database {self.path}: {exc}. "
                "Delete the file or pass --cache-dir to use another location."
            ) from exc

    def get(self, key: str) -> dict | None:
        try:
            row = self._db.execute("SELECT payload FROM summaries WHERE key = ?", (key,)).fetchone()
        except sqlite3.Error as exc:
            raise CacheError(f"Cache read failed: {exc}") from exc
        if not row:
            return None
        try:
            return json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None

    def put(self, key: str, kind: str, content_hash: str, model: str, prompt_version: str, payload: dict) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            self._db.execute(
                "INSERT OR REPLACE INTO summaries (key, kind, content_hash, model, prompt_version, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, kind, content_hash, model, prompt_version, json.dumps(payload, ensure_ascii=False), now),
            )
            self._db.commit()
        except sqlite3.Error as exc:
            raise CacheError(f"Cache write failed: {exc}") from exc

    def close(self) -> None:
        try:
            self._db.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "SummaryCache":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
