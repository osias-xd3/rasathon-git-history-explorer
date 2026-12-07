"""Integration tests for ingestion pipeline, repo lifecycle, graph/range/dependency, and settings APIs."""

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import threading

from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import Settings
from app.ingestion.clone_runner import IngestionError, bare_clone_with_watchdog, preflight_ls_remote
from app.ingestion.git_extractor import resolve_commit_range
from app.main import create_app


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def _init_divergent_sample_repo(work: Path) -> dict[str, str]:
    """Create a multi-branch, multi-author repo with genuinely divergent branches and merge commit."""
    work.mkdir(parents=True, exist_ok=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "dev@example.com")
    _git(work, "config", "user.name", "Dev One")

    (work / "src").mkdir()
    (work / "src" / "pkg").mkdir()
    (work / "src" / "main.py").write_text("from src.util import ok\n")
    (work / "src" / "util.py").write_text("ok = True\n")
    (work / "src" / "pkg" / "helper.py").write_text("VALUE = 1\n")
    _git(work, "add", ".")
    env_c1 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-01-01T10:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-01-01T10:00:00+00:00",
    }
    _git(work, "commit", "-m", "init codebase", env=env_c1)
    init_sha = _git(work, "rev-parse", "HEAD")

    # Feature branch commit
    _git(work, "checkout", "-b", "feat/a")
    (work / "src" / "a.py").write_text("from src.pkg.helper import VALUE\nx = VALUE\n")
    _git(work, "add", ".")
    env_c2 = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Bob Reviewer",
        "GIT_AUTHOR_EMAIL": "bob@example.com",
        "GIT_COMMITTER_NAME": "Bob Reviewer",
        "GIT_COMMITTER_EMAIL": "bob@example.com",
        "GIT_AUTHOR_DATE": "2025-01-05T12:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-01-05T12:30:00+00:00",
    }
    _git(
        work,
        "commit",
        "-m",
        "add feat a\n\nNeeded to expose helper value for feature workflows.",
        env=env_c2,
    )
    feat_sha = _git(work, "rev-parse", "HEAD")

    # Advance main independently so main and feat/a are genuinely divergent
    _git(work, "checkout", "main")
    (work / "src" / "main_extra.py").write_text("MAIN_FLAG = True\n")
    _git(work, "add", ".")
    env_c3 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-01-10T09:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-01-10T09:00:00+00:00",
    }
    _git(work, "commit", "-m", "main progress", env=env_c3)
    main_c2_sha = _git(work, "rev-parse", "HEAD")

    # Merge feat/a into main
    env_merge = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-01-12T15:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-01-12T16:00:00+00:00",
    }
    _git(work, "merge", "--no-ff", "feat/a", "-m", "Merge branch 'feat/a'", env=env_merge)
    merge_sha = _git(work, "rev-parse", "HEAD")

    return {
        "init": init_sha,
        "feat": feat_sha,
        "main_c2": main_c2_sha,
        "merge": merge_sha,
    }


def _parse_sse_events(raw_text: str) -> list[dict]:
    events: list[dict] = []
    for block in raw_text.strip().split("\n\n"):
        data_lines = [
            line[len("data:") :].strip()
            for line in block.splitlines()
            if line.startswith("data:")
        ]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def test_graph_range_and_dependency_endpoints(tmp_path: Path):
    work = tmp_path / "sample"
    shas = _init_divergent_sample_repo(work)

    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)
    client = TestClient(app)

    commits_res = client.get(f"/api/repos/{repo_id}/commits?limit=50")
    assert commits_res.status_code == 200
    commits = commits_res.json()
    assert commits["total"] == 4
    merge_c = next(c for c in commits["items"] if len(c["parents"]) == 2)
    assert merge_c["sha"] == shas["merge"]
    assert merge_c["parents"] == [shas["main_c2"], shas["feat"]]
    assert merge_c["merged_branch_hint"] == "feat/a"

    # Full SHA commit detail
    detail_res = client.get(f"/api/repos/{repo_id}/commits/{merge_c['sha']}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["parents"] == [shas["main_c2"], shas["feat"]]
    assert detail["author_date"] != detail["committer_date"]
    assert detail["branches"] == ["main"]
    assert len(detail["changed_files"]) >= 1
    assert any(f["path"] == "src/a.py" for f in detail["changed_files"])

    # 7-char unambiguous SHA prefix lookup
    short_detail_res = client.get(f"/api/repos/{repo_id}/commits/{shas['feat'][:7]}")
    assert short_detail_res.status_code == 200
    assert short_detail_res.json()["sha"] == shas["feat"]

    # Divergent range between merge parents
    div_res = client.get(
        f"/api/repos/{repo_id}/ranges/resolve",
        params={"start": merge_c["parents"][0], "end": merge_c["parents"][1]},
    )
    assert div_res.status_code == 200
    div_range = div_res.json()
    assert div_range["mode"] == "divergent"
    assert div_range["merge_base"] == shas["init"]
    assert [c["sha"] for c in div_range["left_commits"]] == [shas["main_c2"]]
    assert [c["sha"] for c in div_range["right_commits"]] == [shas["feat"]]
    assert div_range["commits"] == []
    assert any(f["path"] == "src/a.py" for f in div_range["combined_files"])

    # Linear range (both ancestor->descendant and reversed descendant->ancestor)
    lin_res = client.get(
        f"/api/repos/{repo_id}/ranges/resolve",
        params={"start": shas["init"], "end": shas["merge"]},
    )
    assert lin_res.status_code == 200
    lin_range = lin_res.json()
    assert lin_range["mode"] == "linear"
    assert lin_range["ancestor"] == shas["init"]
    assert lin_range["descendant"] == shas["merge"]
    assert lin_range["left_commits"] == [] and lin_range["right_commits"] == []
    assert {c["sha"] for c in lin_range["commits"]} == {
        shas["main_c2"],
        shas["feat"],
        shas["merge"],
    }
    assert any(f["path"] == "src/a.py" for f in lin_range["combined_files"])

    rev_lin = client.get(
        f"/api/repos/{repo_id}/ranges/resolve",
        params={"start": shas["merge"], "end": shas["init"]},
    ).json()
    assert rev_lin["mode"] == "linear"
    assert rev_lin["ancestor"] == shas["init"]
    assert rev_lin["descendant"] == shas["merge"]

    # Completed repo SSE progress returns terminal snapshot and closes
    with client.stream("GET", f"/api/repos/{repo_id}/progress") as done_sse:
        assert done_sse.status_code == 200
        done_events = _parse_sse_events("".join(done_sse.iter_text()))
        assert [e["stage"] for e in done_events] == ["ready"]

    # Direct shared helper check
    db = app.state.ingestion_manager.get_db(repo_id)
    bare_dir = app.state.ingestion_manager.get_bare_dir(repo_id)
    direct = resolve_commit_range(bare_dir, db, shas["main_c2"], shas["feat"])
    assert direct["mode"] == "divergent" and direct["merge_base"] == shas["init"]

    # Dual-granularity dependency endpoints
    deps_top = client.get(f"/api/repos/{repo_id}/dependencies?granularity=top_level").json()
    assert "modules" in deps_top and "dependencies" in deps_top
    assert any(m["id"] == "src" for m in deps_top["modules"])

    deps_sub = client.get(f"/api/repos/{repo_id}/dependencies?granularity=submodule").json()
    assert any(m["id"] == "src/pkg" for m in deps_sub["modules"])
    assert any(
        d["source_module"] == "src" and d["target_module"] == "src/pkg"
        for d in deps_sub["dependencies"]
    )
    assert client.get(f"/api/repos/{repo_id}/dependencies?granularity=invalid").status_code == 422


def test_commit_filtering_pagination_and_not_found(tmp_path: Path):
    work = tmp_path / "filter_sample"
    shas = _init_divergent_sample_repo(work)
    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)
    client = TestClient(app)

    # Filter by branch
    feat_only = client.get(f"/api/repos/{repo_id}/commits", params={"branch": "feat/a"}).json()
    assert {c["sha"] for c in feat_only["items"]} == {shas["init"], shas["feat"]}

    # Filter by author_email
    bob_only = client.get(
        f"/api/repos/{repo_id}/commits", params={"author_email": "bob@example.com"}
    ).json()
    assert [c["sha"] for c in bob_only["items"]] == [shas["feat"]]

    # Filter by date range
    mid_window = client.get(
        f"/api/repos/{repo_id}/commits",
        params={"date_from": "2025-01-04", "date_to": "2025-01-11"},
    ).json()
    assert {c["sha"] for c in mid_window["items"]} == {shas["feat"], shas["main_c2"]}

    # Filter by file_path (merge diff relative to p1 includes src/a.py from feat/a)
    by_file = client.get(
        f"/api/repos/{repo_id}/commits", params={"file_path": "src/a.py"}
    ).json()
    assert {c["sha"] for c in by_file["items"]} == {shas["feat"], shas["merge"]}

    by_main_file = client.get(
        f"/api/repos/{repo_id}/commits", params={"file_path": "src/main_extra.py"}
    ).json()
    assert {c["sha"] for c in by_main_file["items"]} == {shas["main_c2"]}

    # Filter by FTS query q
    by_q = client.get(f"/api/repos/{repo_id}/commits", params={"q": "workflows"}).json()
    assert [c["sha"] for c in by_q["items"]] == [shas["feat"]]

    # Pagination
    page1 = client.get(f"/api/repos/{repo_id}/commits", params={"limit": 2, "offset": 0}).json()
    page2 = client.get(f"/api/repos/{repo_id}/commits", params={"limit": 2, "offset": 2}).json()
    assert page1["total"] == 4 and len(page1["items"]) == 2
    assert page2["total"] == 4 and len(page2["items"]) == 2
    assert {c["sha"] for c in page1["items"]}.isdisjoint({c["sha"] for c in page2["items"]})

    # Unknown commit & invalid option injection range
    assert client.get(f"/api/repos/{repo_id}/commits/deadbeef1234").status_code == 404
    assert (
        client.get(
            f"/api/repos/{repo_id}/ranges/resolve",
            params={"start": "--all", "end": shas["merge"]},
        ).status_code
        in (400, 404)
    )


def test_repo_lifecycle_url_validation_and_sse_progress(tmp_path: Path, monkeypatch):
    work = tmp_path / "remote_src"
    _init_divergent_sample_repo(work)
    data_dir = tmp_path / "data"
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)

    # Security guardrail: reject non-GitHub, SSH, local file://, and malformed URLs synchronously
    for bad_url in [
        "file://" + str(work),
        "git@github.com:org/repo.git",
        "https://gitlab.com/org/repo",
        str(work),
        "",
    ]:
        bad_res = client.post("/api/repos", json={"url": bad_url})
        assert bad_res.status_code in (400, 422), f"Expected rejection for {bad_url}"

    # Verify external URL ingestion passes allow_local_file_scheme=False to clone_runner
    observed_flags: list[tuple[str, bool]] = []

    async def fake_preflight(clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True):
        observed_flags.append(("preflight", allow_local_file_scheme))
        assert allow_local_file_scheme is False
        assert clone_url == "https://github.com/acme/demo.git"
        return await preflight_ls_remote(f"file://{work}", timeout_s=timeout_s, allow_local_file_scheme=True)

    async def fake_clone(
        clone_url: str,
        dest_dir: Path,
        max_size_mb: int,
        progress_cb=None,
        *,
        allow_local_file_scheme: bool = True,
    ):
        observed_flags.append(("clone", allow_local_file_scheme))
        assert allow_local_file_scheme is False
        assert clone_url == "https://github.com/acme/demo.git"
        return await bare_clone_with_watchdog(
            f"file://{work}",
            dest_dir,
            max_size_mb=max_size_mb,
            progress_cb=progress_cb,
            allow_local_file_scheme=True,
        )

    import app.ingestion.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", fake_preflight)
    monkeypatch.setattr(pipeline_mod, "bare_clone_with_watchdog", fake_clone)

    create_res = client.post("/api/repos", json={"url": "https://github.com/acme/demo/tree/feat/a"})
    assert create_res.status_code == 202
    repo_id = create_res.json()["repo_id"]

    with client.stream("GET", f"/api/repos/{repo_id}/progress") as sse_res:
        assert sse_res.status_code == 200
        assert "text/event-stream" in sse_res.headers["content-type"]
        raw_sse = "".join(sse_res.iter_text())

    events = _parse_sse_events(raw_sse)
    stages = [e["stage"] for e in events]
    expected_order = [
        "validating",
        "cloning",
        "extracting_git_history",
        "mapping_dependencies",
        "computing_insights",
        "indexing_search",
        "ready",
    ]
    pos = 0
    for expected in expected_order:
        assert expected in stages[pos:], f"Missing stage {expected} in {stages}"
        pos = stages.index(expected, pos) + 1
    assert stages[-1] == "ready"
    assert ("preflight", False) in observed_flags
    assert ("clone", False) in observed_flags

    # Repo discovery & detail
    listing = client.get("/api/repos").json()
    assert any(r["id"] == repo_id and r["status"] == "ready" for r in listing["items"])

    repo_detail = client.get(f"/api/repos/{repo_id}").json()
    assert repo_detail["owner"] == "acme"
    assert repo_detail["name"] == "demo"
    assert repo_detail["requested_branch"] == "feat/a"
    assert repo_detail["default_branch"] == "main"
    assert repo_detail["bare_size_bytes"] > 0

    # Disk persistence discovery across a fresh create_app instance
    fresh_client = TestClient(create_app(Settings(data_dir=data_dir)))
    fresh_listing = fresh_client.get("/api/repos").json()
    assert any(r["id"] == repo_id for r in fresh_listing["items"])

    # Delete removes bare repo dir and sqlite file cleanly
    bare_parent = data_dir / "repos" / repo_id
    db_file = data_dir / "index" / f"{repo_id}.db"
    assert bare_parent.exists() and db_file.exists()
    del_res = client.delete(f"/api/repos/{repo_id}")
    assert del_res.status_code == 200
    assert not bare_parent.exists()
    assert not db_file.exists()
    assert client.get(f"/api/repos/{repo_id}").status_code == 404


def test_sse_error_event_on_failed_preflight(tmp_path: Path, monkeypatch):
    app = create_app(Settings(data_dir=tmp_path / "data"))
    client = TestClient(app)

    async def failing_preflight(clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True):
        raise IngestionError("inaccessible", "Repository not found or private.")

    import app.ingestion.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", failing_preflight)

    repo_id = client.post("/api/repos", json={"url": "https://github.com/acme/private-repo"}).json()["repo_id"]
    with client.stream("GET", f"/api/repos/{repo_id}/progress") as sse_res:
        assert sse_res.status_code == 200
        events = _parse_sse_events("".join(sse_res.iter_text()))

    assert events[-1]["stage"] == "error"
    assert events[-1]["error_code"] == "inaccessible"
    assert client.get(f"/api/repos/{repo_id}").json()["status"] == "error"


def test_llm_settings_masking_offline_ollama_and_model_discovery(tmp_path: Path, monkeypatch):
    # Pick an unused local port to guarantee Ollama is offline
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]

    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            ollama_base_url=f"http://127.0.0.1:{unused_port}",
        )
    )
    client = TestClient(app)

    # Offline Ollama returns reachable=False, models=[] without erroring
    get_res = client.get("/api/settings/llm")
    assert get_res.status_code == 200
    body = get_res.json()
    assert body["ollama_reachable"] is False
    assert body["models"] == []
    assert body["has_api_key"] is False
    assert "llm_api_key" not in body

    # PUT runtime settings including secret key; response must mask key via has_api_key
    secret = "sk-test-secret-do-not-leak"
    put_res = client.put(
        "/api/settings/llm",
        json={
            "llm_provider": "openai_compatible",
            "llm_base_url": "https://api.example.com/v1",
            "llm_model": "gpt-4o-mini",
            "llm_api_key": secret,
            "allow_oversized_repos": True,
        },
    )
    assert put_res.status_code == 200
    assert secret not in put_res.text
    put_json = put_res.json()
    assert put_json["llm_provider"] == "openai_compatible"
    assert put_json["llm_model"] == "gpt-4o-mini"
    assert put_json["has_api_key"] is True
    assert put_json["allow_oversized_repos"] is True
    assert "llm_api_key" not in put_json
    assert app.state.settings.llm_api_key == secret
    assert app.state.settings.allow_oversized_repos is True

    # Verify subsequent GET never leaks plaintext API key
    after_get = client.get("/api/settings/llm")
    assert secret not in after_get.text
    assert after_get.json()["has_api_key"] is True

    # Mock reachable Ollama /api/tags
    def fake_ollama_transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5-coder:3b"}, {"name": "llama3.2:3b"}]},
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake_ollama_transport)
        return real_async_client(*args, **kwargs)

    import app.routers.settings as settings_router

    monkeypatch.setattr(settings_router.httpx, "AsyncClient", patched_async_client)
    online_get = client.get("/api/settings/llm").json()
    assert online_get["ollama_reachable"] is True
    assert online_get["models"] == ["qwen2.5-coder:3b", "llama3.2:3b"]


def test_health_and_optional_spa_static_mount(tmp_path: Path):
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>Git Explorer SPA</body></html>")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');")

    app = create_app(Settings(data_dir=tmp_path / "data", frontend_dist_dir=dist_dir))
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"

    # Unknown API paths must return 404 JSON rather than falling back to index.html
    assert client.get("/api/nonexistent").status_code == 404

    # Root and client-side SPA routes serve index.html; static assets serve cleanly
    assert "Git Explorer SPA" in client.get("/").text
    assert "Git Explorer SPA" in client.get("/repos/demo/graph").text
    assert "console.log('ok')" in client.get("/assets/app.js").text


def test_lifespan_active_job_cancel_on_delete_and_edge_errors(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    app = create_app(Settings(data_dir=data_dir))

    started_event = threading.Event()

    async def slow_preflight(clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True):
        started_event.set()
        await asyncio.sleep(30)
        return {}

    import app.ingestion.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", slow_preflight)

    with TestClient(app) as client:
        assert client.get("/api/repos/does-not-exist/progress").status_code == 404
        assert client.get("/api/repos/does-not-exist/dependencies").status_code == 404
        assert client.get("/api/repos/../escape").status_code in (400, 404)

        create_res = client.post("/api/repos", json={"url": "https://github.com/acme/slow-repo"})
        assert create_res.status_code == 202
        repo_id = create_res.json()["repo_id"]
        assert started_event.wait(timeout=2.0)

        del_res = client.delete(f"/api/repos/{repo_id}")
        assert del_res.status_code == 200
        assert not (data_dir / "repos" / repo_id).exists()
        assert not (data_dir / "index" / f"{repo_id}.db").exists()
        assert client.get(f"/api/repos/{repo_id}").status_code == 404

        # Verify invalid settings URL rejection & API key clearing
        bad_url_res = client.put("/api/settings/llm", json={"ollama_base_url": "file:///etc/passwd"})
        assert bad_url_res.status_code == 400

        client.put("/api/settings/llm", json={"llm_api_key": "sk-temp"})
        assert client.get("/api/settings/llm").json()["has_api_key"] is True
        cleared = client.put("/api/settings/llm", json={"clear_api_key": True}).json()
        assert cleared["has_api_key"] is False
        assert app.state.settings.llm_api_key is None


def test_ambiguous_sha_prefix_orphan_range_and_oversized_limit(tmp_path: Path, monkeypatch):
    work = tmp_path / "orphan_repo"
    _init_divergent_sample_repo(work)
    _git(work, "checkout", "--orphan", "docs-orphan")
    _git(work, "rm", "-rf", ".")
    (work / "README.md").write_text("# Docs\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "orphan root")
    orphan_sha = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "main")
    main_sha = _git(work, "rev-parse", "HEAD")

    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)
    client = TestClient(app)

    # Disconnected orphan branch range resolves cleanly without merge-base
    orphan_range = client.get(
        f"/api/repos/{repo_id}/ranges/resolve",
        params={"start": main_sha, "end": orphan_sha},
    )
    assert orphan_range.status_code == 200
    orphan_json = orphan_range.json()
    assert orphan_json["mode"] == "divergent"
    assert orphan_json["merge_base"] is None
    assert [c["sha"] for c in orphan_json["right_commits"]] == [orphan_sha]

    # Ambiguous SHA prefix returns 409
    db = app.state.ingestion_manager.get_db(repo_id)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO commits (
                sha, author_name, author_email, author_date, committer_date,
                subject, body, merged_branch_hint, row_index, lane_index,
                color_index, file_count, branches_json
            ) VALUES (?, 'Test', 't@e.com', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z',
                      'dup1', '', NULL, 998, 0, 0, 0, '[]'),
                     (?, 'Test', 't@e.com', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z',
                      'dup2', '', NULL, 999, 0, 0, 0, '[]')
            """,
            ("deadbeef00000000000000000000000000000001", "deadbeef00000000000000000000000000000002"),
        )
    assert client.get(f"/api/repos/{repo_id}/commits/deadbeef").status_code == 409

    # allow_oversized passes hard_max_repo_size_mb to bare_clone_with_watchdog
    seen_limits: list[int] = []

    async def fake_preflight(clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True):
        return {"HEAD": main_sha, "refs/heads/main": main_sha}

    async def fake_clone(
        clone_url: str,
        dest_dir: Path,
        max_size_mb: int,
        progress_cb=None,
        *,
        allow_local_file_scheme: bool = True,
    ):
        seen_limits.append(max_size_mb)
        return await bare_clone_with_watchdog(
            f"file://{work}",
            dest_dir,
            max_size_mb=max_size_mb,
            progress_cb=progress_cb,
            allow_local_file_scheme=True,
        )

    import app.ingestion.pipeline as pipeline_mod

    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", fake_preflight)
    monkeypatch.setattr(pipeline_mod, "bare_clone_with_watchdog", fake_clone)

    res = client.post(
        "/api/repos",
        json={"url": "https://github.com/acme/large-repo", "allow_oversized": True},
    )
    assert res.status_code == 202
    repo2 = res.json()["repo_id"]
    with client.stream("GET", f"/api/repos/{repo2}/progress") as sse:
        events = _parse_sse_events("".join(sse.iter_text()))
    assert events[-1]["stage"] == "ready"
    assert seen_limits == [250]


def test_delete_repo_cancels_worker_before_loop_init_without_running_preflight(
    tmp_path: Path, monkeypatch
):
    data_dir = tmp_path / "data"
    app = create_app(Settings(data_dir=data_dir))
    client = TestClient(app)  # Non-lifespan mode exercises the _worker thread fallback

    import app.ingestion.pipeline as pipeline_mod

    worker_entered = threading.Event()
    allow_worker_continue = threading.Event()
    preflight_ran = threading.Event()
    real_new_event_loop = asyncio.new_event_loop

    def gated_new_event_loop():
        if threading.current_thread().name.startswith("ingest-"):
            worker_entered.set()
            allow_worker_continue.wait(timeout=2.0)
        return real_new_event_loop()

    async def spy_preflight(
        clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True
    ):
        preflight_ran.set()
        return {}

    monkeypatch.setattr(pipeline_mod.asyncio, "new_event_loop", gated_new_event_loop)
    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", spy_preflight)

    create_res = client.post("/api/repos", json={"url": "https://github.com/acme/startup-race"})
    assert create_res.status_code == 202
    repo_id = create_res.json()["repo_id"]
    assert worker_entered.wait(timeout=2.0)

    release_timer = threading.Timer(0.05, allow_worker_continue.set)
    release_timer.start()
    try:
        del_res = client.delete(f"/api/repos/{repo_id}")
    finally:
        allow_worker_continue.set()
        release_timer.join(timeout=1.0)

    assert del_res.status_code == 200
    assert not preflight_ran.is_set()
    assert not (data_dir / "repos" / repo_id).exists()
    assert not (data_dir / "index" / f"{repo_id}.db").exists()


def test_delete_repo_waits_for_inflight_thread_persistence_without_orphaned_db(
    tmp_path: Path, monkeypatch
):
    work = tmp_path / "inflight_src"
    shas = _init_divergent_sample_repo(work)
    data_dir = tmp_path / "data"
    app = create_app(Settings(data_dir=data_dir))

    import app.ingestion.pipeline as pipeline_mod

    real_persist_deps = pipeline_mod.persist_dependencies_and_fts
    persist_entered = threading.Event()
    persist_finished = threading.Event()
    allow_persist_write = threading.Event()

    async def fake_preflight(
        clone_url: str, timeout_s: float = 15.0, *, allow_local_file_scheme: bool = True
    ):
        return {"HEAD": shas["merge"], "refs/heads/main": shas["merge"]}

    async def fake_clone(
        clone_url: str,
        dest_dir: Path,
        max_size_mb: int,
        progress_cb=None,
        *,
        allow_local_file_scheme: bool = True,
    ):
        return await bare_clone_with_watchdog(
            f"file://{work}",
            dest_dir,
            max_size_mb=max_size_mb,
            progress_cb=progress_cb,
            allow_local_file_scheme=True,
        )

    def slow_persist_deps(db, maps, blobs):
        persist_entered.set()
        allow_persist_write.wait(timeout=2.0)
        try:
            real_persist_deps(db, maps, blobs)
        finally:
            persist_finished.set()

    monkeypatch.setattr(pipeline_mod, "preflight_ls_remote", fake_preflight)
    monkeypatch.setattr(pipeline_mod, "bare_clone_with_watchdog", fake_clone)
    monkeypatch.setattr(pipeline_mod, "persist_dependencies_and_fts", slow_persist_deps)

    with TestClient(app) as client:
        create_res = client.post("/api/repos", json={"url": "https://github.com/acme/inflight-race"})
        assert create_res.status_code == 202
        repo_id = create_res.json()["repo_id"]
        assert persist_entered.wait(timeout=5.0)

        release_timer = threading.Timer(0.15, allow_persist_write.set)
        release_timer.start()
        try:
            del_res = client.delete(f"/api/repos/{repo_id}")
        finally:
            allow_persist_write.set()
            release_timer.join(timeout=1.0)

        assert persist_finished.wait(timeout=2.0)
        assert del_res.status_code == 200
        assert not (data_dir / "repos" / repo_id).exists()
        for suffix in ("", "-wal", "-shm"):
            assert not (data_dir / "index" / f"{repo_id}.db{suffix}").exists()
