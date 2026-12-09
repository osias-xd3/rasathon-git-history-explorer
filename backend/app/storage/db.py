"""Per-repository SQLite and FTS5 schema, caching, and search helpers."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS repos (
    id TEXT PRIMARY KEY,
    url TEXT,
    owner TEXT,
    name TEXT,
    default_branch TEXT,
    requested_branch TEXT,
    bare_size_bytes INTEGER,
    status TEXT,
    limits_applied TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS branches (
    name TEXT PRIMARY KEY,
    head_sha TEXT,
    is_default INTEGER
);

CREATE TABLE IF NOT EXISTS commits (
    sha TEXT PRIMARY KEY,
    author_name TEXT,
    author_email TEXT,
    author_date TEXT,
    committer_date TEXT,
    subject TEXT,
    body TEXT,
    merged_branch_hint TEXT,
    row_index INTEGER,
    lane_index INTEGER,
    color_index INTEGER,
    file_count INTEGER,
    branches_json TEXT
);

CREATE TABLE IF NOT EXISTS commit_parents (
    commit_sha TEXT,
    parent_sha TEXT,
    parent_order INTEGER,
    PRIMARY KEY (commit_sha, parent_order)
);

CREATE TABLE IF NOT EXISTS commit_files (
    commit_sha TEXT,
    path TEXT,
    old_path TEXT,
    status TEXT,
    additions INTEGER,
    deletions INTEGER,
    PRIMARY KEY (commit_sha, path)
);

CREATE TABLE IF NOT EXISTS modules (
    id TEXT,
    granularity TEXT,
    name TEXT,
    parsing_mode TEXT,
    parser_engine TEXT,
    file_count INTEGER,
    PRIMARY KEY (id, granularity)
);

CREATE TABLE IF NOT EXISTS module_files (
    module_id TEXT,
    granularity TEXT,
    path TEXT,
    language TEXT,
    parser_engine TEXT,
    symbols_json TEXT,
    PRIMARY KEY (module_id, granularity, path)
);

CREATE TABLE IF NOT EXISTS module_dependencies (
    source_module TEXT,
    target_module TEXT,
    granularity TEXT,
    weight INTEGER,
    evidence_json TEXT,
    PRIMARY KEY (source_module, target_module, granularity)
);

CREATE TABLE IF NOT EXISTS co_changes (
    file_a TEXT,
    file_b TEXT,
    support INTEGER,
    confidence REAL,
    PRIMARY KEY (file_a, file_b)
);

CREATE TABLE IF NOT EXISTS ownership_stats (
    scope_type TEXT,
    scope_id TEXT,
    author_email TEXT,
    author_name TEXT,
    commits INTEGER,
    lines_touched INTEGER,
    last_commit_at TEXT,
    PRIMARY KEY (scope_type, scope_id, author_email)
);

CREATE TABLE IF NOT EXISTS learning_path (
    granularity TEXT,
    order_mode TEXT,
    step_index INTEGER,
    module_id TEXT,
    rationale TEXT,
    PRIMARY KEY (granularity, order_mode, step_index)
);

CREATE TABLE IF NOT EXISTS ai_cache (
    target_type TEXT,
    target_key TEXT,
    provider TEXT,
    model TEXT,
    prompt_version TEXT,
    payload_json TEXT,
    created_at TEXT,
    PRIMARY KEY (target_type, target_key, provider, model, prompt_version)
);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    repo_id TEXT PRIMARY KEY,
    stage TEXT,
    percent INTEGER,
    detail TEXT,
    error_code TEXT,
    updated_at TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_commits USING fts5(
    sha UNINDEXED,
    author,
    subject,
    body,
    files,
    tokenize='porter unicode61'
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_files USING fts5(
    path UNINDEXED,
    module_id UNINDEXED,
    content_preview,
    symbols,
    tokenize='porter unicode61'
);

CREATE INDEX IF NOT EXISTS idx_commits_row_index ON commits(row_index);
CREATE INDEX IF NOT EXISTS idx_commits_author_email ON commits(author_email);
CREATE INDEX IF NOT EXISTS idx_commit_files_path ON commit_files(path);
CREATE INDEX IF NOT EXISTS idx_module_files_path ON module_files(path);
"""


def _sanitize_fts_query(query: str) -> str | None:
    """Convert raw user search text into a safe FTS5 MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return None
    return " ".join(f'"{token}"' for token in tokens)


class RepoDatabase:
    """Per-repo SQLite database wrapper providing schema setup, cache, and FTS5 search."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection, committing/rolling back and closing on exit."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create all repository, analytics, cache, and FTS5 tables if missing."""
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_SCHEMA_SQL)

    def get_ai_cache(
        self,
        target_type: str,
        target_key: str,
        provider: str,
        model: str,
        prompt_version: str,
    ) -> dict[str, Any] | None:
        """Fetch a cached AI payload keyed by target, provider, model, and prompt version."""
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT payload_json
                FROM ai_cache
                WHERE target_type = ?
                  AND target_key = ?
                  AND provider = ?
                  AND model = ?
                  AND prompt_version = ?
                """,
                (target_type, target_key, provider, model, prompt_version),
            ).fetchone()
            if row is None:
                return None
            return json.loads(row["payload_json"])

    def set_ai_cache(
        self,
        target_type: str,
        target_key: str,
        provider: str,
        model: str,
        prompt_version: str,
        payload: dict[str, Any],
    ) -> None:
        """Store or overwrite an AI response payload in ai_cache."""
        created_at = datetime.now(timezone.utc).isoformat()
        payload_json = json.dumps(payload)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO ai_cache (
                    target_type, target_key, provider, model, prompt_version, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_type, target_key, provider, model, prompt_version)
                DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (
                    target_type,
                    target_key,
                    provider,
                    model,
                    prompt_version,
                    payload_json,
                    created_at,
                ),
            )

    def _search_fts(
        self,
        table: str,
        columns: str,
        query: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        fts_query = _sanitize_fts_query(query)
        if fts_query is None or limit <= 0:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT {columns}, bm25({table}) AS rank
                FROM {table}
                WHERE {table} MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def search_commits_fts(self, query: str, limit: int | None = 20) -> list[dict[str, Any]]:
        """Search indexed commits using FTS5 BM25 ranking."""
        if limit is None:
            fts_query = _sanitize_fts_query(query)
            if fts_query is None:
                return []
            with self.connect() as conn:
                rows = conn.execute(
                    "SELECT sha FROM fts_commits WHERE fts_commits MATCH ?", (fts_query,)
                ).fetchall()
            return [dict(row) for row in rows]
        return self._search_fts(
            "fts_commits", "sha, author, subject, body, files", query, limit
        )

    def search_files_fts(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search indexed HEAD files and symbols using FTS5 BM25 ranking."""
        return self._search_fts(
            "fts_files", "path, module_id, content_preview, symbols", query, limit
        )
