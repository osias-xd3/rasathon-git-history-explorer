"""Unit and integration tests for Evolution Studio analytics, Guided Learning Path, and /insights/* APIs."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from app.analysis.evolution_and_path import (
    compare_branches,
    compute_learning_path,
    get_file_timeline,
    get_module_evolution,
)
from app.config import Settings
from app.ingestion.pipeline import IngestionManager
from app.main import create_app
from app.storage.db import RepoDatabase


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def _commit_env(dt: datetime, name: str = "Alice", email: str = "alice@example.com") -> dict[str, str]:
    iso = dt.isoformat()
    return {
        **os.environ,
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
        "GIT_AUTHOR_DATE": iso,
        "GIT_COMMITTER_DATE": iso,
    }


def _build_rich_repo_with_rename_and_cycle(tmp_path: Path) -> tuple[Path, RepoDatabase]:
    """Create and ingest a local repo with branch divergence, file rename, dotfile, and circular modules."""
    work = tmp_path / "rich_repo"
    work.mkdir(parents=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.name", "Alice")
    _git(work, "config", "user.email", "alice@example.com")

    base_dt = datetime(2026, 4, 1, 10, 0, 0, tzinfo=timezone.utc)

    # Commit 1: initial modules with circular src/app <-> src/core -> src/utils
    (work / "src" / "app").mkdir(parents=True)
    (work / "src" / "core").mkdir(parents=True)
    (work / "src" / "utils").mkdir(parents=True)

    (work / "src" / "utils" / "helpers.py").write_text("def clean(v: str) -> str:\n    return v.strip()\n")
    (work / "src" / "core" / "engine.py").write_text(
        "from src.utils.helpers import clean\n"
        "from src.app.main import APP_NAME\n\n"
        "def run_core(x: str) -> str:\n    return f'{APP_NAME}:{clean(x)}'\n"
    )
    (work / "src" / "app" / "main.py").write_text(
        "from src.core.engine import run_core\n\n"
        "APP_NAME = 'explorer'\n\n"
        "def main() -> str:\n    return run_core('ok')\n"
    )

    _git(work, "add", ".")
    _git(work, "commit", "-m", "feat: initial architecture", env=_commit_env(base_dt))

    # Branch feat/unmerged: create src/old_name.py, rename to src/renamed_new.py, and modify core
    _git(work, "checkout", "-b", "feat/unmerged")
    (work / "src" / "old_name.py").write_text(
        "VALUE = 1\n"
        "def compute(x: int) -> int:\n"
        "    return x + VALUE\n"
        "def helper(y: int) -> int:\n"
        "    return y * 2\n"
    )
    _git(work, "add", ".")
    _git(
        work,
        "commit",
        "-m",
        "feat: add old_name on feature branch",
        env=_commit_env(base_dt + timedelta(days=1), "Bob", "bob@example.com"),
    )

    _git(work, "mv", "src/old_name.py", "src/renamed_new.py")
    (work / "src" / "renamed_new.py").write_text(
        "VALUE = 1\n"
        "EXTRA = True\n"
        "def compute(x: int) -> int:\n"
        "    return x + VALUE\n"
        "def helper(y: int) -> int:\n"
        "    return y * 2\n"
    )
    (work / "src" / "core" / "engine.py").write_text(
        "from src.utils.helpers import clean\n"
        "from src.app.main import APP_NAME\n\n"
        "def run_core(x: str) -> str:\n    return f'{APP_NAME}:{clean(x)}!'\n"
    )
    _git(work, "add", ".")
    _git(
        work,
        "commit",
        "-m",
        "refactor: rename old_name to renamed_new",
        env=_commit_env(base_dt + timedelta(days=2), "Bob", "bob@example.com"),
    )
    (work / "src" / "renamed_new.py").write_text(
        "VALUE = 3\n"
        "EXTRA = True\n"
        "def compute(x: int) -> int:\n"
        "    return x + VALUE\n"
        "def helper(y: int) -> int:\n"
        "    return y * 2\n"
    )
    _git(work, "add", ".")
    _git(
        work,
        "commit",
        "-m",
        "feat: bump value in renamed_new on feature",
        env=_commit_env(base_dt + timedelta(days=3), "Bob", "bob@example.com"),
    )

    # Advance main so main and feat/unmerged diverge (behind_count >= 1 as well)
    _git(work, "checkout", "main")
    (work / "src" / "utils" / "helpers.py").write_text(
        "def clean(v: str) -> str:\n    return v.strip().lower()\n"
    )
    _git(work, "add", ".")
    _git(
        work,
        "commit",
        "-m",
        "fix: normalize whitespace case in utils",
        env=_commit_env(base_dt + timedelta(days=4), "Alice", "alice@example.com"),
    )

    manager = IngestionManager(Settings(data_dir=tmp_path / "data"))
    repo_id = manager.ingest_local_bare_sync(work)
    return manager.get_bare_dir(repo_id), manager.get_db(repo_id)


def test_branch_compare_file_rename_timeline_and_cycle_safe_learning_path(tmp_path: Path):
    # Create local bare repo with: main -> feat/unmerged, rename src/old_name.py -> src/renamed_new.py,
    # and modules src/app (entrypoint) <-> src/core (circular) -> src/utils
    bare_dir, db = _build_rich_repo_with_rename_and_cycle(tmp_path)
    comp = compare_branches(bare_dir, db, "main", "feat/unmerged")
    assert comp["ahead_count"] >= 1 and comp["merge_base"]
    assert comp["behind_count"] >= 1
    assert any(f["path"] == "src/core/engine.py" for f in comp["diff_files"])
    assert any(m["module_id"] == "src/core" for m in comp["touched_modules"])

    tl = get_file_timeline(bare_dir, db, "src/renamed_new.py")
    assert tl["first_introduced"]["old_path"] == "src/old_name.py"
    assert len(tl["timeline"]) >= 2
    assert len(tl["rename_history"]) == 1
    assert tl["rename_history"][0]["old_path"] == "src/old_name.py"
    assert tl["rename_history"][0]["new_path"] == "src/renamed_new.py"

    top_down = compute_learning_path(db, order="entrypoint_first")
    bottom_up = compute_learning_path(db, order="bottom_up")
    assert len(top_down) == 3 and len(bottom_up) == 3  # terminates cleanly despite src/app <-> src/core cycle
    assert top_down[0]["module_id"] == "src/app"
    assert bottom_up[0]["module_id"] == "src/utils"
    assert top_down[0]["is_entrypoint"] is True
    assert "src/app/main.py" in top_down[0]["entrypoint_files"]
    assert top_down[0]["step_index"] == 1
    assert len(top_down[0]["milestone_commits"]) >= 1


def test_module_evolution_dotfile_timeline_and_package_json_entrypoint(tmp_path: Path):
    bare_dir, db = _build_rich_repo_with_rename_and_cycle(tmp_path)

    mod_evo = get_module_evolution(db, "src/core", "submodule")
    assert mod_evo["module_id"] == "src/core"
    assert mod_evo["summary"]["total_commits"] >= 2
    dates = [c["author_date"] for c in mod_evo["timeline"]]
    assert dates == sorted(dates)
    assert len(mod_evo["contributors"]) >= 1

    # Dotfile path normalization must preserve ".github/..." (test in js_repo below)
    # Test package.json "main" entrypoint detection & dotfile preservation in a synthetic JS repo
    js_work = tmp_path / "js_repo"
    js_work.mkdir(parents=True)
    _git(js_work, "init", "-b", "main")
    _git(js_work, "config", "user.name", "Dev")
    _git(js_work, "config", "user.email", "dev@example.com")
    (js_work / ".github" / "workflows").mkdir(parents=True)
    (js_work / ".github" / "workflows" / "ci.yml").write_text("name: CI\non: [push]\n")
    (js_work / "packages" / "web").mkdir(parents=True)
    (js_work / "packages" / "shared").mkdir(parents=True)
    (js_work / "packages" / "web" / "package.json").write_text('{"name": "web", "main": "boot.js"}\n')
    (js_work / "packages" / "web" / "boot.js").write_text("import { util } from '../shared/lib.js';\nexport default util;\n")
    (js_work / "packages" / "shared" / "lib.js").write_text("export function util() { return 1; }\n")
    _git(js_work, "add", ".")
    _git(js_work, "commit", "-m", "init js", env=_commit_env(datetime(2026, 5, 1, tzinfo=timezone.utc)))

    manager = IngestionManager(Settings(data_dir=tmp_path / "js_data"))
    js_repo_id = manager.ingest_local_bare_sync(js_work)
    js_bare = manager.get_bare_dir(js_repo_id)
    js_db = manager.get_db(js_repo_id)

    dot_tl = get_file_timeline(js_bare, js_db, "./.github/workflows/ci.yml")
    assert dot_tl["file_path"] == ".github/workflows/ci.yml"
    assert dot_tl["first_introduced"]["old_path"] is None
    assert len(dot_tl["timeline"]) == 1

    js_path = compute_learning_path(js_db, granularity="submodule", order="entrypoint_first", persist=False)
    assert js_path[0]["module_id"] == "packages/web"
    assert js_path[0]["is_entrypoint"] is True


def test_insights_evolution_and_learning_path_endpoints(tmp_path: Path):
    work = tmp_path / "api_repo"
    work.mkdir(parents=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.name", "Alice")
    _git(work, "config", "user.email", "alice@example.com")

    base_dt = datetime(2026, 5, 1, 9, 0, 0, tzinfo=timezone.utc)
    (work / "src" / "app").mkdir(parents=True)
    (work / "src" / "utils").mkdir(parents=True)
    (work / "src" / "utils" / "fmt.py").write_text("def fmt(s: str) -> str: return s\n")
    (work / "src" / "app" / "main.py").write_text("from src.utils.fmt import fmt\nprint(fmt('hi'))\n")
    (work / "legacy.py").write_text(
        "X = 1\n"
        "def alpha() -> int:\n"
        "    return 1\n"
        "def beta() -> int:\n"
        "    return 2\n"
    )
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init", env=_commit_env(base_dt))

    _git(work, "mv", "legacy.py", "modern.py")
    (work / "modern.py").write_text(
        "X = 1\n"
        "Y = 2\n"
        "def alpha() -> int:\n"
        "    return 1\n"
        "def beta() -> int:\n"
        "    return 2\n"
    )
    _git(work, "add", ".")
    _git(work, "commit", "-m", "rename legacy to modern", env=_commit_env(base_dt + timedelta(days=1)))

    _git(work, "checkout", "-b", "feat/branch")
    (work / "src" / "app" / "main.py").write_text("from src.utils.fmt import fmt\nprint(fmt('bye'))\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "feat branch commit", env=_commit_env(base_dt + timedelta(days=2)))
    _git(work, "checkout", "main")

    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)
    db = app.state.ingestion_manager.get_db(repo_id)

    # Pipeline computing_insights stage should have persisted learning_path rows
    with db.connect() as conn:
        lp_before = conn.execute(
            "SELECT granularity, order_mode, step_index, module_id, rationale FROM learning_path ORDER BY granularity, order_mode, step_index"
        ).fetchall()
    assert len(lp_before) >= 4

    with TestClient(app) as client:
        cmp_resp = client.get(
            f"/api/repos/{repo_id}/insights/branches/compare",
            params={"base": "main", "target": "feat/branch"},
        )
        assert cmp_resp.status_code == 200
        cmp_json = cmp_resp.json()
        assert cmp_json["repo_id"] == repo_id
        assert cmp_json["ahead_count"] == 1
        assert cmp_json["behind_count"] == 0

        # Invalid branch ref rejected with 400; unknown branch -> 404
        assert (
            client.get(
                f"/api/repos/{repo_id}/insights/branches/compare",
                params={"base": "--upload-pack=bad", "target": "feat/branch"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/repos/{repo_id}/insights/branches/compare",
                params={"base": "main", "target": "does-not-exist"},
            ).status_code
            == 404
        )

        mod_resp = client.get(
            f"/api/repos/{repo_id}/insights/modules/src/app/evolution",
            params={"granularity": "submodule"},
        )
        assert mod_resp.status_code == 200
        assert mod_resp.json()["module_id"] == "src/app"
        assert mod_resp.json()["summary"]["total_commits"] == 2

        assert (
            client.get(f"/api/repos/{repo_id}/insights/modules/missing_mod/evolution").status_code
            == 404
        )

        tl_resp = client.get(
            f"/api/repos/{repo_id}/insights/files/timeline",
            params={"path": "modern.py"},
        )
        assert tl_resp.status_code == 200
        assert tl_resp.json()["first_introduced"]["old_path"] == "legacy.py"

        assert (
            client.get(
                f"/api/repos/{repo_id}/insights/files/timeline",
                params={"path": "../etc/passwd"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/repos/{repo_id}/insights/files/timeline",
                params={"path": "-badflag"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/repos/{repo_id}/insights/files/timeline",
                params={"path": "nonexistent.py"},
            ).status_code
            == 404
        )

        lp_top = client.get(
            f"/api/repos/{repo_id}/insights/learning-path",
            params={"order": "entrypoint_first", "granularity": "submodule"},
        )
        assert lp_top.status_code == 200
        assert lp_top.json()["steps"][0]["module_id"] == "src/app"

        lp_bot = client.get(
            f"/api/repos/{repo_id}/insights/learning-path",
            params={"order": "bottom_up", "granularity": "submodule"},
        )
        assert lp_bot.status_code == 200
        assert lp_bot.json()["steps"][0]["module_id"] == "src/utils"

        # GET /insights/learning-path must NOT mutate SQLite
        with db.connect() as conn:
            lp_after = conn.execute(
                "SELECT granularity, order_mode, step_index, module_id, rationale FROM learning_path ORDER BY granularity, order_mode, step_index"
            ).fetchall()
        assert [tuple(r) for r in lp_after] == [tuple(r) for r in lp_before]


def test_module_evolution_excludes_child_submodules_from_parent(tmp_path: Path):
    db = RepoDatabase(tmp_path / "parent_child_mod.db")
    db.init_schema()

    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO modules (id, granularity, name, parsing_mode, parser_engine, file_count) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("src", "submodule", "src", "ast", "tree-sitter", 1),
                ("src/app", "submodule", "app", "ast", "tree-sitter", 1),
                ("src/core", "submodule", "core", "ast", "tree-sitter", 1),
            ],
        )
        conn.executemany(
            "INSERT INTO module_files (module_id, granularity, path, language, parser_engine, symbols_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("src", "submodule", "src/index.ts", "typescript", "tree-sitter", "[]"),
                ("src/app", "submodule", "src/app/main.ts", "typescript", "tree-sitter", "[]"),
                ("src/core", "submodule", "src/core/engine.ts", "typescript", "tree-sitter", "[]"),
            ],
        )
        conn.executemany(
            """
            INSERT INTO commits (
                sha, author_name, author_email, author_date, committer_date,
                subject, body, merged_branch_hint, row_index, lane_index,
                color_index, file_count, branches_json
            ) VALUES (?, ?, ?, ?, ?, ?, '', NULL, ?, 0, 0, 1, '["main"]')
            """,
            [
                ("c1", "Alice", "alice@example.com", "2026-05-01T10:00:00Z", "2026-05-01T10:00:00Z", "touch src index", 4),
                ("c2", "Bob", "bob@example.com", "2026-05-02T10:00:00Z", "2026-05-02T10:00:00Z", "touch child app", 3),
                ("c3", "Bob", "bob@example.com", "2026-05-03T10:00:00Z", "2026-05-03T10:00:00Z", "touch child core", 2),
                ("c4", "Alice", "alice@example.com", "2026-05-04T10:00:00Z", "2026-05-04T10:00:00Z", "touch historical src root file", 1),
                ("c5", "Bob", "bob@example.com", "2026-05-05T10:00:00Z", "2026-05-05T10:00:00Z", "touch historical child app file", 0),
            ],
        )
        conn.executemany(
            "INSERT INTO commit_files (commit_sha, path, old_path, status, additions, deletions) VALUES (?, ?, NULL, 'M', ?, ?)",
            [
                ("c1", "src/index.ts", 10, 2),
                ("c2", "src/app/main.ts", 20, 5),
                ("c3", "src/core/engine.ts", 15, 1),
                ("c4", "src/other_top_file.ts", 5, 0),
                ("c5", "src/app/legacy.ts", 8, 0),
            ],
        )

    evo = get_module_evolution(db, "src", "submodule")
    shas = [c["sha"] for c in evo["timeline"]]
    assert shas == ["c1", "c4"]
    assert evo["summary"]["total_commits"] == 2
    assert evo["summary"]["total_additions"] == 15
    assert evo["summary"]["total_deletions"] == 2

