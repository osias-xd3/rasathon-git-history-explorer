"""Offline unit tests for backend/scripts/smoke_eval.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import smoke_eval
from tests.fixtures.repo_factory import build_python_fixture, build_ts_fixture


def test_parse_args_defaults_and_overrides():
    default_args = smoke_eval.parse_args([])
    assert default_args.repos is None
    assert default_args.allow_oversized is False
    assert default_args.budget_seconds == 300.0

    custom_args = smoke_eval.parse_args(
        [
            "--repo",
            "/tmp/repo-a",
            "--repo",
            "https://github.com/org/repo-b",
            "--allow-oversized",
            "--budget-seconds",
            "120",
            "--json",
        ]
    )
    assert custom_args.repos == ["/tmp/repo-a", "https://github.com/org/repo-b"]
    assert custom_args.allow_oversized is True
    assert custom_args.budget_seconds == 120.0
    assert custom_args.json is True


@pytest.mark.asyncio
async def test_run_smoke_eval_offline_local_fixtures(tmp_path: Path):
    fixtures_dir = tmp_path / "fixtures"
    py_bare = build_python_fixture(fixtures_dir)
    ts_bare = build_ts_fixture(fixtures_dir)

    summary = await smoke_eval.run_smoke_eval(
        [str(py_bare), str(ts_bare)],
        data_dir=tmp_path / "smoke-data",
        budget_seconds=300.0,
        quiet=True,
    )

    assert summary["within_budget"] is True
    assert len(summary["repos"]) == 2
    for repo_report in summary["repos"]:
        assert repo_report["commit_count"] >= 3
        assert repo_report["branch_count"] >= 2
        assert repo_report["dependency_maps"]["submodule"]["modules"] >= 1
        assert repo_report["dependency_maps"]["top_level"]["modules"] >= 1
        assert repo_report["code_health_hotspots"] >= 1
        assert repo_report["learning_path_steps"] >= 1
        assert repo_report["module_evolution_commits"] >= 1
        assert repo_report["file_timeline_commits"] >= 1
        assert repo_report["branch_compared"] is not None
        assert repo_report["modes"]["scoped_commit_qa"] in {"fast_path", "llm", "retrieval_only"}
        assert repo_report["modes"]["scoped_module_qa"] in {"fast_path", "llm", "retrieval_only"}
        assert repo_report["modes"]["repo_wide_qa"] in {"fast_path", "llm", "retrieval_only"}


def test_smoke_eval_cli_main_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    py_bare = build_python_fixture(tmp_path / "fixtures")

    exit_code = smoke_eval.main(
        [
            "--repo",
            str(py_bare),
            "--data-dir",
            str(tmp_path / "cli-data"),
            "--json",
        ]
    )
    assert exit_code == 0

    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["within_budget"] is True
    assert len(parsed["repos"]) == 1
    assert parsed["repos"][0]["target"] == str(py_bare)
