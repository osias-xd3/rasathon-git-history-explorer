from pathlib import Path
import sqlite3
import pytest
from app.config import Settings, PROMPT_VERSION
from app.storage.db import RepoDatabase


def test_provider_profiles_scale_by_provider(tmp_path: Path):
    s_small = Settings(data_dir=tmp_path, llm_provider="ollama", llm_model="qwen2.5-coder:3b")
    p_small = s_small.active_profile()
    assert p_small.max_diff_chars == 6000
    assert p_small.num_ctx == 4096
    assert p_small.max_concurrent == 1

    s_ext = Settings(data_dir=tmp_path, llm_provider="openai_compatible", llm_model="gpt-4o-mini")
    p_ext = s_ext.active_profile()
    assert p_ext.max_diff_chars == 24000
    assert p_ext.max_concurrent == 3


def test_sqlite_schema_fts5_and_prompt_version_cache(tmp_path: Path):
    db = RepoDatabase(tmp_path / "repo.db")
    db.init_schema()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO fts_commits(sha, author, subject, body, files) VALUES (?, ?, ?, ?, ?)",
            ("abc1234", "alice@example.com", "Add retry backoff", "Handles 429 limits", "src/http/retry.py"),
        )
    hits = db.search_commits_fts("retry", limit=5)
    assert len(hits) == 1 and hits[0]["sha"] == "abc1234"

    db.set_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION, {"what": "added retry"})
    assert db.get_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION) == {"what": "added retry"}
    assert db.get_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", "v2") is None


def test_settings_defaults_have_no_hardcoded_secrets(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    assert settings.llm_api_key is None
    assert settings.max_repo_size_mb == 50
    assert settings.allow_oversized_repos is False
    assert settings.hard_max_repo_size_mb == 250
    assert settings.max_branches == 25
    assert settings.max_commits_per_branch == 500
    assert settings.max_total_commits == 2000


def test_schema_has_all_required_tables_and_fts_files_search(repo_db: RepoDatabase):
    expected_tables = {
        "repos": {"id", "url", "owner", "name", "default_branch", "requested_branch", "bare_size_bytes", "status", "limits_applied", "created_at"},
        "branches": {"name", "head_sha", "is_default"},
        "commits": {"sha", "author_name", "author_email", "author_date", "committer_date", "subject", "body", "merged_branch_hint", "row_index", "lane_index", "color_index", "file_count", "branches_json"},
        "commit_parents": {"commit_sha", "parent_sha", "parent_order"},
        "commit_files": {"commit_sha", "path", "old_path", "status", "additions", "deletions"},
        "modules": {"id", "granularity", "name", "parsing_mode", "parser_engine", "file_count"},
        "module_files": {"module_id", "granularity", "path", "language", "parser_engine", "symbols_json"},
        "module_dependencies": {"source_module", "target_module", "granularity", "weight", "evidence_json"},
        "co_changes": {"file_a", "file_b", "support", "confidence"},
        "ownership_stats": {"scope_type", "scope_id", "author_email", "author_name", "commits", "lines_touched", "last_commit_at"},
        "learning_path": {"granularity", "order_mode", "step_index", "module_id", "rationale"},
        "ai_cache": {"target_type", "target_key", "provider", "model", "prompt_version", "payload_json", "created_at"},
        "ingestion_jobs": {"repo_id", "stage", "percent", "detail", "error_code", "updated_at"},
        "fts_commits": {"sha", "author", "subject", "body", "files"},
        "fts_files": {"path", "module_id", "content_preview", "symbols"},
    }

    with repo_db.connect() as conn:
        for table_name, expected_cols in expected_tables.items():
            cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
            assert cols == expected_cols, f"Column mismatch for {table_name}"

        conn.execute(
            "INSERT INTO fts_files(path, module_id, content_preview, symbols) VALUES (?, ?, ?, ?)",
            ("src/http/retry.py", "src/http", "def retry_with_backoff(): pass", "retry_with_backoff RetryPolicy"),
        )

    file_hits = repo_db.search_files_fts("RetryPolicy", limit=5)
    assert len(file_hits) == 1
    assert file_hits[0]["path"] == "src/http/retry.py"
    assert repo_db.search_files_fts("///---", limit=5) == []

    repo_db.set_ai_cache("module", "src/http", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION, {"summary": "v1"})
    repo_db.set_ai_cache("module", "src/http", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION, {"summary": "v2"})
    assert repo_db.get_ai_cache("module", "src/http", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION) == {"summary": "v2"}


def test_connect_context_manager_closes_connection_and_rolls_back_on_error(repo_db: RepoDatabase):
    with repo_db.connect() as conn:
        conn.execute(
            "INSERT INTO branches(name, head_sha, is_default) VALUES (?, ?, ?)",
            ("main", "deadbeef", 1),
        )
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    with pytest.raises(RuntimeError, match="boom"):
        with repo_db.connect() as conn_err:
            conn_err.execute(
                "INSERT INTO branches(name, head_sha, is_default) VALUES (?, ?, ?)",
                ("feature", "cafebabe", 0),
            )
            raise RuntimeError("boom")
    with pytest.raises(sqlite3.ProgrammingError):
        conn_err.execute("SELECT 1")

    with repo_db.connect() as check_conn:
        names = [row["name"] for row in check_conn.execute("SELECT name FROM branches").fetchall()]
        assert names == ["main"]
