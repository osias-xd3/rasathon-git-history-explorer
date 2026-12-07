"""Unit and integration tests for Code Health analytics engine and /insights/health API."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from app.analysis.code_health import compute_code_health
from app.config import Settings
from app.main import create_app
from app.storage.db import RepoDatabase


def _iso(base: datetime, days_offset: int) -> str:
    return (base + timedelta(days=days_offset)).isoformat()


def _seed_health_commits(db: RepoDatabase) -> None:
    """Seed commits covering hotspots, co-change pairs, bulk commits, and ownership thresholds."""
    head_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    # Seed submodule inventory for silo_mod, tiny_mod, shared_mod, and root files
    modules = [
        ("silo_mod", "submodule", "silo_mod", "ast", "stdlib-ast", 1),
        ("tiny_mod", "submodule", "tiny_mod", "ast", "stdlib-ast", 1),
        ("shared_mod", "submodule", "shared_mod", "ast", "stdlib-ast", 1),
        ("(root)", "submodule", "(root)", "folder", "folder-fallback", 4),
    ]
    module_files = [
        ("silo_mod", "submodule", "silo_mod/core.py", "python", "stdlib-ast", "[]"),
        ("tiny_mod", "submodule", "tiny_mod/helper.py", "python", "stdlib-ast", "[]"),
        ("shared_mod", "submodule", "shared_mod/service.py", "python", "stdlib-ast", "[]"),
        ("(root)", "submodule", "a.py", "python", "stdlib-ast", "[]"),
        ("(root)", "submodule", "b.py", "python", "stdlib-ast", "[]"),
        ("(root)", "submodule", "once_a.py", "python", "stdlib-ast", "[]"),
        ("(root)", "submodule", "once_b.py", "python", "stdlib-ast", "[]"),
    ]

    commits: list[tuple] = []
    commit_files: list[tuple] = []

    def add_commit(
        sha: str,
        author_name: str,
        author_email: str,
        days_from_head: int,
        files: list[tuple[str, int, int]],
        branches: list[str] | None = None,
    ) -> None:
        dt = _iso(head_dt, days_from_head)
        branch_list = branches if branches is not None else ["main"]
        commits.append(
            (
                sha,
                author_name,
                author_email,
                dt,
                dt,
                f"commit {sha}",
                "",
                None,
                len(commits),
                0,
                0,
                len(files),
                json.dumps(branch_list),
            )
        )
        for path, add, dele in files:
            commit_files.append((sha, path, None, "M", add, dele))

    # 1. Two commits touching (a.py, b.py) -> support=2; one commit touching (once_a.py, once_b.py)
    add_commit("c_pair_1", "Alice", "alice@example.com", -5, [("a.py", 10, 2), ("b.py", 5, 1)])
    add_commit("c_pair_2", "Alice", "ALICE@example.com", -45, [("b.py", 8, 3), ("a.py", 12, 4)])
    add_commit("c_once_1", "Bob", "bob@example.com", -10, [("once_a.py", 3, 0), ("once_b.py", 4, 0)])

    # 2. One bulk commit touching 35 files (> 30 limit), including once_a.py and once_b.py
    bulk_files = [(f"bulk/f_{i:02d}.py", 1, 0) for i in range(33)] + [
        ("once_a.py", 1, 0),
        ("once_b.py", 1, 0),
    ]
    add_commit("c_bulk_1", "Bot", "bot@example.com", -20, bulk_files)

    # 3. 2 commits in tiny_mod by 1 author (below min_owner_commits=5)
    add_commit("c_tiny_1", "Solo", "solo@example.com", -15, [("tiny_mod/helper.py", 20, 5)])
    add_commit("c_tiny_2", "Solo", "solo@example.com", -120, [("tiny_mod/helper.py", 10, 2)])

    # 4. 5 commits in silo_mod by 1 author (including a historical prefix file silo_mod/legacy.py)
    add_commit("c_silo_1", "Silo Owner", "silo@example.com", -1, [("silo_mod/core.py", 30, 5)])
    add_commit("c_silo_2", "Silo Owner", "silo@example.com", -12, [("silo_mod/core.py", 15, 2)])
    add_commit("c_silo_3", "Silo Owner", "silo@example.com", -35, [("silo_mod/core.py", 20, 4)])
    add_commit("c_silo_4", "Silo Owner", "silo@example.com", -70, [("silo_mod/legacy.py", 40, 10)])
    add_commit("c_silo_5", "Silo Owner", "silo@example.com", -110, [("silo_mod/core.py", 10, 0)])

    # 5. 5 commits in shared_mod split 3/2 (60% < 80%), plus a feature-branch-only file
    add_commit("c_shared_1", "Alice", "alice@example.com", -2, [("shared_mod/service.py", 10, 1)])
    add_commit("c_shared_2", "Alice", "alice@example.com", -8, [("shared_mod/service.py", 12, 2)])
    add_commit("c_shared_3", "Alice", "alice@example.com", -25, [("shared_mod/service.py", 8, 1)])
    add_commit("c_shared_4", "Bob", "bob@example.com", -40, [("shared_mod/service.py", 14, 3)])
    add_commit("c_shared_5", "Bob", "bob@example.com", -85, [("shared_mod/service.py", 16, 4)])
    add_commit(
        "c_feat_only",
        "Bob",
        "bob@example.com",
        0,
        [("feat_only.py", 25, 0)],
        branches=["feat/experimental"],
    )

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO repos (id, url, owner, name, default_branch, bare_size_bytes, status, created_at)
            VALUES ('demo-1', 'https://github.com/acme/demo', 'acme', 'demo', 'main', 1024, 'ready', ?)
            """,
            (head_dt.isoformat(),),
        )
        conn.execute(
            "INSERT INTO branches (name, head_sha, is_default) VALUES ('main', 'c_silo_1', 1)"
        )
        conn.execute(
            "INSERT INTO branches (name, head_sha, is_default) VALUES ('feat/experimental', 'c_feat_only', 0)"
        )
        conn.executemany(
            "INSERT INTO modules (id, granularity, name, parsing_mode, parser_engine, file_count) VALUES (?, ?, ?, ?, ?, ?)",
            modules,
        )
        conn.executemany(
            "INSERT INTO module_files (module_id, granularity, path, language, parser_engine, symbols_json) VALUES (?, ?, ?, ?, ?, ?)",
            module_files,
        )
        conn.executemany(
            """
            INSERT INTO commits (
                sha, author_name, author_email, author_date, committer_date,
                subject, body, merged_branch_hint, row_index, lane_index,
                color_index, file_count, branches_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            commits,
        )
        conn.executemany(
            "INSERT INTO commit_files (commit_sha, path, old_path, status, additions, deletions) VALUES (?, ?, ?, ?, ?, ?)",
            commit_files,
        )


def test_cochange_support_and_single_owner_thresholds(tmp_path: Path):
    db = RepoDatabase(tmp_path / "health.db")
    db.init_schema()
    _seed_health_commits(db)

    res = compute_code_health(db)

    assert res["metadata"]["bulk_commit_file_limit"] == 30
    assert res["metadata"]["excluded_bulk_commits"] == 1
    assert res["metadata"]["min_co_change_support"] == 2
    assert res["metadata"]["min_owner_commits"] == 5
    assert res["metadata"]["single_owner_threshold"] == 0.80

    pairs = {(p["file_a"], p["file_b"]): p for p in res["co_changes"]}
    assert ("a.py", "b.py") in pairs and pairs[("a.py", "b.py")]["support"] >= 2
    assert pairs[("a.py", "b.py")]["confidence"] == 1.0
    assert pairs[("a.py", "b.py")]["jaccard"] == 1.0
    assert ("once_a.py", "once_b.py") not in pairs

    flagged = {o["module_id"]: o for o in res["single_owner_areas"]}
    assert "tiny_mod" not in flagged
    assert "shared_mod" not in flagged
    assert "silo_mod" in flagged
    assert flagged["silo_mod"]["total_commits"] == 5
    assert flagged["silo_mod"]["top_author_share"] == 1.0
    assert flagged["silo_mod"]["label"] == "Single-Owner Area"

    # File hotspots: verify 30d/90d windows relative to repo head commit date (c_silo_1 = 2026-06-01 - 1d = 2026-05-31)
    file_hotspots = {f["path"]: f for f in res["file_hotspots"]}
    assert file_hotspots["silo_mod/core.py"]["commit_count"] == 4
    assert file_hotspots["silo_mod/core.py"]["additions"] == 75
    assert file_hotspots["silo_mod/core.py"]["deletions"] == 11
    assert file_hotspots["silo_mod/core.py"]["total_churn"] == 86
    assert file_hotspots["silo_mod/core.py"]["recent_30d_commits"] == 2
    assert file_hotspots["silo_mod/core.py"]["recent_90d_commits"] == 3
    assert file_hotspots["silo_mod/core.py"]["on_default_branch"] is True
    assert file_hotspots["silo_mod/legacy.py"]["module_id"] == "silo_mod"
    assert file_hotspots["feat_only.py"]["on_default_branch"] is False

    # Module hotspots
    module_hotspots = {m["module_id"]: m for m in res["module_hotspots"]}
    assert module_hotspots["silo_mod"]["commit_count"] == 5
    assert module_hotspots["silo_mod"]["total_churn"] == 136

    # Verify SQLite persistence into co_changes and ownership_stats
    with db.connect() as conn:
        co_rows = conn.execute("SELECT file_a, file_b, support, confidence FROM co_changes").fetchall()
        assert len(co_rows) == 1
        assert (co_rows[0]["file_a"], co_rows[0]["file_b"], co_rows[0]["support"]) == ("a.py", "b.py", 2)

        mod_own_rows = conn.execute(
            "SELECT scope_id, author_email, commits, lines_touched FROM ownership_stats WHERE scope_type = 'module' AND scope_id = 'silo_mod'"
        ).fetchall()
        assert len(mod_own_rows) == 1
        assert mod_own_rows[0]["author_email"] == "silo@example.com"
        assert mod_own_rows[0]["commits"] == 5
        assert mod_own_rows[0]["lines_touched"] == 136

        file_own_rows = conn.execute(
            "SELECT author_email, commits FROM ownership_stats WHERE scope_type = 'file' AND scope_id = 'a.py'"
        ).fetchall()
        assert len(file_own_rows) == 1
        assert file_own_rows[0]["author_email"] == "alice@example.com"
        assert file_own_rows[0]["commits"] == 2


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def test_insights_health_endpoint_and_pipeline_integration(tmp_path: Path):
    work = tmp_path / "sample_repo"
    work.mkdir(parents=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.name", "Owner One")
    _git(work, "config", "user.email", "owner@example.com")

    (work / "src" / "auth").mkdir(parents=True)
    base_dt = datetime(2026, 5, 1, 10, 0, 0, tzinfo=timezone.utc)
    for idx in range(5):
        (work / "src" / "auth" / "login.py").write_text(f"def login(): return {idx}\n")
        (work / "src" / "auth" / "tokens.py").write_text(f"TOKEN_V = {idx}\n")
        _git(work, "add", ".")
        dt = (base_dt + timedelta(days=idx)).isoformat()
        env = {**os.environ, "GIT_AUTHOR_DATE": dt, "GIT_COMMITTER_DATE": dt}
        _git(work, "commit", "-m", f"auth step {idx}", env=env)

    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)

    # Pipeline computing_insights stage should have persisted co_changes and ownership_stats
    db = app.state.ingestion_manager.get_db(repo_id)
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM co_changes").fetchone()[0] >= 1
        assert conn.execute("SELECT COUNT(*) FROM ownership_stats").fetchone()[0] >= 1

    with TestClient(app) as client:
        resp = client.get(f"/api/repos/{repo_id}/insights/health")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["repo_id"] == repo_id
        assert len(payload["file_hotspots"]) >= 2
        assert len(payload["co_changes"]) >= 1
        assert any(area["module_id"] == "src/auth" for area in payload["single_owner_areas"])
        assert all(area["label"] == "Single-Owner Area" for area in payload["single_owner_areas"])

        # Custom threshold query override should NOT mutate persisted SQLite rows
        with db.connect() as conn:
            before_co = conn.execute(
                "SELECT file_a, file_b, support, confidence FROM co_changes ORDER BY file_a, file_b"
            ).fetchall()
            before_own = conn.execute(
                "SELECT scope_type, scope_id, author_email, commits FROM ownership_stats ORDER BY scope_type, scope_id, author_email"
            ).fetchall()

        resp_relaxed = client.get(
            f"/api/repos/{repo_id}/insights/health",
            params={"min_owner_commits": 99, "min_co_change_support": 99},
        )
        assert resp_relaxed.status_code == 200
        assert resp_relaxed.json()["single_owner_areas"] == []
        assert resp_relaxed.json()["co_changes"] == []

        with db.connect() as conn:
            after_co = conn.execute(
                "SELECT file_a, file_b, support, confidence FROM co_changes ORDER BY file_a, file_b"
            ).fetchall()
            after_own = conn.execute(
                "SELECT scope_type, scope_id, author_email, commits FROM ownership_stats ORDER BY scope_type, scope_id, author_email"
            ).fetchall()
        assert [tuple(r) for r in after_co] == [tuple(r) for r in before_co]
        assert [tuple(r) for r in after_own] == [tuple(r) for r in before_own]

        missing = client.get("/api/repos/nonexistent-repo/insights/health")
        assert missing.status_code == 404
