"""Tests for Git DAG extraction, merge diffs, mailmap, limits, SQLite persistence, and metro lanes."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess

import pytest

from app.ingestion.git_extractor import (
    ExtractedRepoData,
    extract_git_history,
    parse_merged_branch_hint,
    persist_git_history,
)
from app.ingestion.lane_layout import compute_metro_lanes
from app.storage.db import RepoDatabase


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout


def test_merge_diff_mailmap_non_ascii_rename_orphan_and_lanes(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True, text=True).stdout

    git("init", "-b", "main")
    git("config", "user.email", "alice@old.com")
    git("config", "user.name", "Alice Old")
    (work / ".mailmap").write_text("Alice Canonical <alice@new.com> <alice@old.com>\n")
    (work / "base.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-m", "initial commit")

    git("checkout", "-b", "feat/café")
    (work / "café file.py").write_text("print('hi')\n")
    git("add", ".")
    git("commit", "-m", "add spaced utf8 file")
    git("mv", "café file.py", "café renamed.py")
    git("commit", "-m", "rename utf8 file")

    git("checkout", "-b", "feat/other", "main")
    (work / "other.py").write_text("y = 2\n")
    git("add", ".")
    git("commit", "-m", "other side branch")

    git("checkout", "--orphan", "docs-orphan")
    git("rm", "-rf", ".")
    (work / "GUIDE.md").write_text("# Orphan docs\n")
    git("add", ".")
    git("commit", "-m", "orphan branch root")

    git("checkout", "main")
    git("merge", "--no-ff", "feat/café", "feat/other", "-m", "Merge branch 'feat/café'")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True)
    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)

    assert data.default_branch == "main"
    merge_commit = next(c for c in data.commits if c["subject"].startswith("Merge branch"))
    assert len(merge_commit["parents"]) == 3  # octopus merge preserves all parents
    assert all(c["author_email"] == "alice@new.com" for c in data.commits)
    merge_files = [f for f in data.commit_files if f["commit_sha"] == merge_commit["sha"]]
    assert any(f["path"] == "café renamed.py" for f in merge_files)
    assert merge_commit["merged_branch_hint"] == "feat/café"
    assert parse_merged_branch_hint("Merge pull request #12 from org/feat-x") == "feat-x"
    orphan = next(c for c in data.commits if c["subject"] == "orphan branch root")
    assert orphan["parents"] == []

    lanes = compute_metro_lanes(data.commits, {c["sha"]: c["parents"] for c in data.commits})
    assert len(lanes) == len(data.commits)


@pytest.mark.parametrize(
    "subject,expected",
    [
        ("Merge branch 'feat/café'", "feat/café"),
        ("Merge branch 'feat/auth' into main", "feat/auth"),
        ("Merge branches 'feat/a' and 'feat/b'", "feat/a"),
        ("Merge remote-tracking branch 'origin/feat/remote'", "feat/remote"),
        ("Merge pull request #12 from org/feat-x", "feat-x"),
        ("Merge pull request #99 from org/feat/nested-slash", "feat/nested-slash"),
        ("Merged in fix/login-bug (pull request #42)", "fix/login-bug"),
        ("Regular commit without merge", None),
    ],
)
def test_parse_merged_branch_hint_patterns(subject: str, expected: str | None):
    assert parse_merged_branch_hint(subject) == expected


def test_side_branch_lane_coloring_and_topo_rows(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev")

    (work / "main.py").write_text("v = 0\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "root")

    _git(work, "checkout", "-b", "feat/alpha")
    (work / "alpha.py").write_text("a = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "alpha 1")
    (work / "alpha.py").write_text("a = 2\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "alpha 2")

    _git(work, "checkout", "main")
    _git(work, "checkout", "-b", "feat/beta")
    (work / "beta.py").write_text("b = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "beta 1")

    _git(work, "checkout", "main")
    _git(work, "merge", "--no-ff", "feat/alpha", "-m", "Merge branch 'feat/alpha'")
    _git(work, "merge", "--no-ff", "feat/beta", "-m", "Merge branch 'feat/beta'")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)

    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    parents_map = {c["sha"]: c["parents"] for c in data.commits}
    lanes = compute_metro_lanes(data.commits, parents_map)

    by_subject = {c["subject"]: c for c in data.commits}
    row_by_sha = {sha: info[0] for sha, info in lanes.items()}

    # Every commit must appear strictly before all of its parents in row_index.
    assert sorted(row_by_sha.values()) == list(range(len(data.commits)))
    for commit in data.commits:
        for parent_sha in commit["parents"]:
            assert row_by_sha[commit["sha"]] < row_by_sha[parent_sha]

    # Mainline merge commits stay on lane 0 / primary color 0.
    merge_beta = by_subject["Merge branch 'feat/beta'"]
    merge_alpha = by_subject["Merge branch 'feat/alpha'"]
    root_commit = by_subject["root"]
    assert lanes[merge_beta["sha"]][1:] == (0, 0)
    assert lanes[merge_alpha["sha"]][1:] == (0, 0)
    assert lanes[root_commit["sha"]][1:] == (0, 0)

    # Side branch commits stay off lane 0 and propagate distinct colors per branch lineage.
    alpha_1 = by_subject["alpha 1"]
    alpha_2 = by_subject["alpha 2"]
    beta_1 = by_subject["beta 1"]
    assert lanes[alpha_2["sha"]][1] >= 1
    assert lanes[alpha_1["sha"]][1:] == lanes[alpha_2["sha"]][1:]
    assert lanes[alpha_2["sha"]][2] != 0
    assert lanes[beta_1["sha"]][1] >= 1
    assert lanes[beta_1["sha"]][2] != 0
    assert lanes[beta_1["sha"]][2] != lanes[alpha_2["sha"]][2]


def test_root_binary_rename_empty_commit_and_mailmap_normalization(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "Alice.Old@Example.COM")
    _git(work, "config", "user.name", "Alice Old")

    (work / ".mailmap").write_text("Alice Canonical <ALICE.CANON@EXAMPLE.COM> <alice.old@example.com>\n")
    (work / "café file.py").write_text("line1\nline2\n")
    (work / "logo.bin").write_bytes(b"\x00\x01\x02\xff\xfe")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "root with binary and utf8")

    _git(work, "commit", "--allow-empty", "-m", "empty milestone")
    _git(work, "mv", "café file.py", "café renamed.py")
    _git(work, "commit", "-m", "rename utf8")

    _git(work, "rm", "logo.bin")
    _git(work, "commit", "-m", "delete binary")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)
    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)

    assert data.limits_applied == []
    assert all(c["author_name"] == "Alice Canonical" for c in data.commits)
    assert all(c["author_email"] == "alice.canon@example.com" for c in data.commits)

    by_subject = {c["subject"]: c for c in data.commits}
    files_by_sha: dict[str, dict[str, dict]] = {}
    for entry in data.commit_files:
        files_by_sha.setdefault(entry["commit_sha"], {})[entry["path"]] = entry

    root_files = files_by_sha[by_subject["root with binary and utf8"]["sha"]]
    assert root_files["café file.py"]["status"] == "A"
    assert root_files["café file.py"]["additions"] == 2
    assert root_files["café file.py"]["deletions"] == 0
    assert root_files["logo.bin"]["status"] == "A"
    assert root_files["logo.bin"]["additions"] == 0
    assert root_files["logo.bin"]["deletions"] == 0

    empty_sha = by_subject["empty milestone"]["sha"]
    assert by_subject["empty milestone"]["file_count"] == 0
    assert files_by_sha.get(empty_sha, {}) == {}

    rename_files = files_by_sha[by_subject["rename utf8"]["sha"]]
    assert rename_files["café renamed.py"]["status"] == "R"
    assert rename_files["café renamed.py"]["old_path"] == "café file.py"

    del_files = files_by_sha[by_subject["delete binary"]["sha"]]
    assert del_files["logo.bin"]["status"] == "D"


def test_persist_git_history_and_fts_commits_atomicity(tmp_path: Path, repo_db: RepoDatabase):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "Dev@Example.com")
    _git(work, "config", "user.name", "Dev User")

    (work / "src").mkdir()
    (work / "src" / "retry_v1.py").write_text("RETRY = 3\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "Add retry backoff", "-m", "Handles 429 burst limits.")

    _git(work, "checkout", "-b", "feat/clean")
    _git(work, "mv", "src/retry_v1.py", "src/retry_handler.py")
    _git(work, "commit", "-m", "Rename retry module")

    _git(work, "checkout", "main")
    _git(work, "merge", "--no-ff", "feat/clean", "-m", "Merge branch 'feat/clean'")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)
    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)

    persist_git_history(repo_db, data)
    # Re-persisting must be cleanly idempotent.
    persist_git_history(repo_db, data)

    with repo_db.connect() as conn:
        branches = conn.execute("SELECT name, head_sha, is_default FROM branches ORDER BY name").fetchall()
        assert {b["name"]: b["is_default"] for b in branches} == {"feat/clean": 0, "main": 1}

        commits = conn.execute("SELECT * FROM commits ORDER BY row_index").fetchall()
        assert len(commits) == len(data.commits)
        merge_row = next(r for r in commits if r["subject"].startswith("Merge branch"))
        assert merge_row["merged_branch_hint"] == "feat/clean"
        assert merge_row["file_count"] >= 1
        assert json.loads(merge_row["branches_json"]) == ["main"]
        assert merge_row["author_email"] == "dev@example.com"
        assert merge_row["author_date"] and merge_row["committer_date"]

        root_row = next(r for r in commits if r["subject"] == "Add retry backoff")
        assert set(json.loads(root_row["branches_json"])) == {"main", "feat/clean"}

        parent_rows = conn.execute("SELECT * FROM commit_parents").fetchall()
        assert len(parent_rows) == len(data.commit_parents)

        file_rows = conn.execute("SELECT * FROM commit_files").fetchall()
        assert len(file_rows) == len(data.commit_files)

    # FTS5 searches across subject/body, author, and renamed/current file paths.
    assert len(repo_db.search_commits_fts("burst", limit=10)) == 1
    assert len(repo_db.search_commits_fts("retry_v1", limit=10)) >= 1
    assert len(repo_db.search_commits_fts("retry_handler", limit=10)) >= 1
    assert len(repo_db.search_commits_fts("Dev User", limit=10)) == len(data.commits)

    # Verify rollback on DB failure inside persist_git_history leaves existing rows untouched.
    bad_data = ExtractedRepoData(
        default_branch="main",
        branches=[
            {"name": "main", "head_sha": "x", "is_default": True},
            {"name": "main", "head_sha": "y", "is_default": False},
        ],
        commits=[],
        commit_parents=[],
        commit_files=[],
        limits_applied=[],
    )
    with pytest.raises(sqlite3.IntegrityError):
        persist_git_history(repo_db, bad_data)

    with repo_db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM commits").fetchone()[0] == len(data.commits)


def test_limits_and_baseline_warnings(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev")

    for i in range(6):
        (work / "counter.txt").write_text(f"{i}\n")
        _git(work, "add", ".")
        _git(work, "commit", "-m", f"main commit {i}")

    for b_idx in range(11):
        _git(work, "checkout", "-b", f"feat/b{b_idx:02d}", "main")
        (work / f"b{b_idx}.txt").write_text("x\n")
        _git(work, "add", ".")
        _git(work, "commit", "-m", f"branch {b_idx}")

    _git(work, "checkout", "main")
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)

    # Case 1: 12 branches > 10 baseline, within max_branches=25 (no truncation, baseline note present).
    within_cap = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    assert len(within_cap.branches) == 12
    assert any("10" in msg and "branch" in msg.lower() for msg in within_cap.limits_applied)

    # Case 2: max_branches=4 truncates branches while retaining default_branch 'main'.
    branch_capped = extract_git_history(bare, max_branches=4, max_commits_per_branch=500, max_total_commits=2000)
    assert len(branch_capped.branches) == 4
    assert any(b["name"] == "main" and b["is_default"] for b in branch_capped.branches)
    assert any("branch" in msg.lower() and "4" in msg for msg in branch_capped.limits_applied)

    # Case 3: max_commits_per_branch=3 truncates per-branch history.
    per_branch_capped = extract_git_history(bare, max_branches=2, max_commits_per_branch=3, max_total_commits=2000)
    assert len(per_branch_capped.commits) <= 6
    assert any("per-branch" in msg.lower() or "commits/branch" in msg.lower() or "commit" in msg.lower() for msg in per_branch_capped.limits_applied)

    # Case 4: max_total_commits=5 enforces global commit limit while keeping main's tip.
    total_capped = extract_git_history(bare, max_branches=12, max_commits_per_branch=500, max_total_commits=5)
    assert len(total_capped.commits) == 5
    main_head = next(b["head_sha"] for b in total_capped.branches if b["name"] == "main")
    assert any(c["sha"] == main_head for c in total_capped.commits)
    assert any("total" in msg.lower() and "5" in msg for msg in total_capped.limits_applied)


def test_baseline_100_commits_per_branch_warning(tmp_path: Path):
    bare = tmp_path / "many.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)

    # Create 105 linear commits quickly via git fast-import.
    stream_lines: list[str] = []
    for i in range(1, 106):
        ts = 1700000000 + i * 60
        payload = f"commit refs/heads/main\nmark :{i}\ncommitter Dev <dev@example.com> {ts} +0000\ndata {len(f'commit {i}')}\ncommit {i}\n"
        if i > 1:
            payload += f"from :{i - 1}\n"
        content = f"v={i}\n"
        payload += f"M 100644 inline file.txt\ndata {len(content)}\n{content}\n"
        stream_lines.append(payload)

    subprocess.run(
        ["git", "-C", str(bare), "fast-import", "--quiet"],
        input="".join(stream_lines),
        text=True,
        check=True,
        capture_output=True,
    )

    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    assert len(data.commits) == 105
    assert any("100" in msg and "commit" in msg.lower() for msg in data.limits_applied)


def test_distinct_author_committer_dates_and_shared_tip_branches(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev")

    (work / "app.py").write_text("x = 1\n")
    _git(work, "add", ".")
    custom_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-01-10T08:00:00+00:00",
        "GIT_COMMITTER_DATE": "2026-02-20T12:30:00+00:00",
    }
    _git(work, "commit", "-m", "rebased commit", env=custom_env)
    # Create second branch pointing to the exact same commit SHA.
    _git(work, "branch", "release/v1")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)

    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    assert len(data.commits) == 1
    commit = data.commits[0]
    assert commit["author_date"] == "2025-01-10T08:00:00Z"
    assert commit["committer_date"] == "2026-02-20T12:30:00Z"
    assert commit["author_date"] != commit["committer_date"]
    assert commit["branches"] == ["main", "release/v1"]


def test_tag_sharing_branch_name_does_not_corrupt_branch_names(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev")

    (work / "app.py").write_text("x = 1\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "initial on main")
    _git(work, "tag", "main")

    _git(work, "checkout", "-b", "feat/v1")
    (work / "feat.py").write_text("y = 2\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feat commit")
    _git(work, "tag", "feat/v1")
    _git(work, "checkout", "main")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True)

    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    assert data.default_branch == "main"
    branch_names = [b["name"] for b in data.branches]
    assert set(branch_names) == {"main", "feat/v1"}
    assert not any(name.startswith("heads/") for name in branch_names)
    tip_by_subject = {c["subject"]: c for c in data.commits}
    assert "feat/v1" in tip_by_subject["feat commit"]["branches"]
    assert "main" in tip_by_subject["initial on main"]["branches"]
