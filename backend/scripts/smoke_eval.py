"""End-to-end smoke verification CLI for Git History Explorer.

Supports public GitHub URLs (via ``IngestionManager.start_ingestion`` + SSE progress)
and local bare/working Git repository paths (for offline verification).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.ai.grounding import (  # noqa: E402
    REFUSAL_MESSAGE,
    answer_chat,
    explain_commit,
    explain_module,
    explain_range,
)
from app.ai.llm_client import LLMClient  # noqa: E402
from app.analysis.code_health import compute_code_health  # noqa: E402
from app.analysis.evolution_and_path import (  # noqa: E402
    compare_branches,
    compute_learning_path,
    get_file_timeline,
    get_module_evolution,
)
from app.config import ProviderProfile, Settings  # noqa: E402
from app.ingestion.pipeline import IngestionManager  # noqa: E402

DEFAULT_REPOS: tuple[str, ...] = (
    "https://github.com/JosephDoUrden/Book-Store-Project",
    "https://github.com/upstash/jstack/tree/main",
)
DEFAULT_BUDGET_SECONDS: float = 300.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for smoke verification."""
    parser = argparse.ArgumentParser(
        description="Verify ingestion, DAG, Dependency Map, Insights, and grounded Q&A."
    )
    parser.add_argument(
        "--repo",
        action="append",
        dest="repos",
        default=None,
        help=(
            "Public GitHub URL or local Git repo path to verify (repeatable). "
            "Defaults to Book-Store-Project and jstack."
        ),
    )
    parser.add_argument(
        "--allow-oversized",
        action="store_true",
        help="Allow repositories up to hard_max_repo_size_mb (250 MB).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Optional persistent data directory (defaults to a temporary directory).",
    )
    parser.add_argument(
        "--budget-seconds",
        type=float,
        default=DEFAULT_BUDGET_SECONDS,
        help="Maximum total elapsed seconds allowed across targets (default: 300).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print final verification summary as JSON.",
    )
    return parser.parse_args(argv)


async def ingest_target(
    manager: IngestionManager,
    target: str,
    *,
    allow_oversized: bool = False,
    quiet: bool = False,
) -> str:
    """Ingest a local Git path synchronously or a GitHub URL asynchronously."""
    local_candidate = Path(target).expanduser()
    if local_candidate.exists():
        if not quiet:
            print(f"[ingest] Local repository: {local_candidate}")
        return await asyncio.to_thread(manager.ingest_local_bare_sync, local_candidate)

    repo_id = manager.start_ingestion(target, allow_oversized=allow_oversized)
    if not quiet:
        print(f"[ingest] Started {target} -> {repo_id}")

    last_stage: tuple[str, int, str] | None = None
    terminal_stage: str | None = None
    async for event in manager.stream_progress(repo_id):
        stage = str(event.get("stage") or "")
        percent = int(event.get("percent") or 0)
        detail = str(event.get("detail") or "")
        marker = (stage, percent, detail)
        if not quiet and marker != last_stage:
            print(f"  [{stage}] {percent:3d}% - {detail}")
            last_stage = marker
        if stage == "error":
            err_code = event.get("error_code") or "ingestion_error"
            raise RuntimeError(f"Ingestion failed ({err_code}): {detail}")
        if stage == "ready":
            terminal_stage = stage

    if terminal_stage != "ready":
        raise RuntimeError(f"Ingestion ended without ready stage (last={last_stage}).")
    return repo_id


async def verify_repository(
    manager: IngestionManager,
    repo_id: str,
    llm_client: LLMClient,
    profile: ProviderProfile,
) -> dict[str, Any]:
    """Run DAG, Dependency Map, Insights, and scoped/repo-wide Q&A checks for one repo."""
    summary = manager.get_repo(repo_id)
    if summary.get("status") != "ready":
        raise AssertionError(f"Expected ready status for {repo_id}, got {summary.get('status')}")
    if summary.get("commit_count", 0) <= 0:
        raise AssertionError(f"Expected >= 1 commit for {repo_id}")
    if summary.get("branch_count", 0) <= 0:
        raise AssertionError(f"Expected >= 1 branch for {repo_id}")

    db = manager.get_db(repo_id)
    bare_dir = manager.get_bare_dir(repo_id)

    with db.connect() as conn:
        commit_rows = conn.execute(
            "SELECT sha, subject FROM commits ORDER BY row_index ASC"
        ).fetchall()
        merge_rows = conn.execute(
            """
            SELECT commit_sha
            FROM commit_parents
            GROUP BY commit_sha
            HAVING COUNT(*) >= 2
            """
        ).fetchall()
        head_sha = commit_rows[0]["sha"]
        head_parents = [
            r["parent_sha"]
            for r in conn.execute(
                "SELECT parent_sha FROM commit_parents WHERE commit_sha = ? ORDER BY parent_order ASC",
                (head_sha,),
            ).fetchall()
        ]
        branch_names = [
            r["name"]
            for r in conn.execute(
                "SELECT name FROM branches ORDER BY is_default DESC, name ASC"
            ).fetchall()
        ]

        dep_stats: dict[str, dict[str, int]] = {}
        first_submodule_id: str | None = None
        first_file_path: str | None = None
        for gran in ("submodule", "top_level"):
            mod_rows = conn.execute(
                "SELECT id FROM modules WHERE granularity = ? ORDER BY id ASC", (gran,)
            ).fetchall()
            file_rows = conn.execute(
                "SELECT path FROM module_files WHERE granularity = ? ORDER BY path ASC",
                (gran,),
            ).fetchall()
            edge_count = conn.execute(
                "SELECT COUNT(*) FROM module_dependencies WHERE granularity = ?", (gran,)
            ).fetchone()[0]
            if not mod_rows or not file_rows:
                raise AssertionError(
                    f"Dependency map missing modules/files for granularity={gran!r}"
                )
            dep_stats[gran] = {
                "modules": len(mod_rows),
                "files": len(file_rows),
                "edges": int(edge_count),
            }
            if gran == "submodule":
                first_submodule_id = mod_rows[0]["id"]
                first_file_path = file_rows[0]["path"]

    # 1. Explain sample commit (and parent->head range when a parent exists)
    commit_expl = await explain_commit(db, bare_dir, head_sha, llm_client, profile)
    if not commit_expl.what_changed.strip():
        raise AssertionError("explain_commit returned empty what_changed")

    range_mode: str | None = None
    if head_parents:
        range_expl = await explain_range(
            db, bare_dir, head_parents[0], head_sha, llm_client, profile
        )
        if not range_expl.what_changed.strip():
            raise AssertionError("explain_range returned empty what_changed")
        range_mode = range_expl.mode

    # 2. Explain sample module
    assert first_submodule_id is not None
    module_expl = await explain_module(
        db, bare_dir, first_submodule_id, "submodule", llm_client, profile
    )
    if not module_expl.what_changed.strip():
        raise AssertionError("explain_module returned empty what_changed")

    # 3. Code Health, Learning Path, Module Evolution, Branch Compare & File Timeline
    health = await asyncio.to_thread(compute_code_health, db, persist=False)
    for key in ("file_hotspots", "module_hotspots", "co_changes", "single_owner_areas"):
        if key not in health or not isinstance(health[key], list):
            raise AssertionError(f"Code health missing expected list key {key!r}")

    learning_steps = await asyncio.to_thread(
        compute_learning_path,
        db,
        granularity="submodule",
        order="entrypoint_first",
        persist=False,
    )
    if not learning_steps:
        raise AssertionError("compute_learning_path returned no steps")

    module_evo = await asyncio.to_thread(
        get_module_evolution, db, first_submodule_id, "submodule"
    )
    if "timeline" not in module_evo:
        raise AssertionError("get_module_evolution missing 'timeline'")

    branch_compared: str | None = None
    if len(branch_names) >= 2:
        default_branch = summary.get("default_branch") or branch_names[0]
        other_branch = next((b for b in branch_names if b != default_branch), branch_names[1])
        comparison = await asyncio.to_thread(
            compare_branches, bare_dir, db, default_branch, other_branch
        )
        if "ahead_count" not in comparison:
            raise AssertionError("compare_branches missing 'ahead_count'")
        branch_compared = f"{default_branch}..{other_branch}"

    file_timeline_commits = 0
    if first_file_path:
        timeline = await asyncio.to_thread(get_file_timeline, bare_dir, db, first_file_path)
        file_timeline_commits = len(timeline.get("timeline") or [])
        if file_timeline_commits <= 0:
            raise AssertionError(f"get_file_timeline returned empty history for {first_file_path}")

    # 4. Scoped + repo-wide Q&A checks
    commit_qa = await answer_chat(
        db,
        bare_dir,
        "What files changed in this commit?",
        {"type": "commit", "sha": head_sha},
        [],
        llm_client,
        profile,
    )
    module_qa = await answer_chat(
        db,
        bare_dir,
        "What does this module depend on and what depends on it?",
        {"type": "module", "id": first_submodule_id, "granularity": "submodule"},
        [],
        llm_client,
        profile,
    )
    repo_qa = await answer_chat(
        db,
        bare_dir,
        "Which modules and recent commits define this repository?",
        {"type": "repo"},
        [],
        llm_client,
        profile,
    )
    for label, resp in (
        ("scoped_commit_qa", commit_qa),
        ("scoped_module_qa", module_qa),
        ("repo_wide_qa", repo_qa),
    ):
        if not resp.answer.strip():
            raise AssertionError(f"{label} returned empty answer")
        if resp.answer != REFUSAL_MESSAGE and not resp.citations:
            raise AssertionError(f"{label} answered without a verified citation")
    if not any(
        citation.get("type") == "commit" and citation.get("ref") == head_sha
        for citation in commit_qa.citations
    ):
        raise AssertionError("Scoped commit answer did not cite the selected commit")

    return {
        "repo_id": repo_id,
        "url": summary["url"],
        "default_branch": summary["default_branch"],
        "commit_count": summary["commit_count"],
        "merge_commit_count": len(merge_rows),
        "branch_count": summary["branch_count"],
        "limits_applied": summary.get("limits_applied", []),
        "dependency_maps": dep_stats,
        "code_health_hotspots": len(health["file_hotspots"]),
        "learning_path_steps": len(learning_steps),
        "module_evolution_commits": len(module_evo.get("timeline") or []),
        "branch_compared": branch_compared,
        "file_timeline_commits": file_timeline_commits,
        "modes": {
            "explain_commit": commit_expl.mode,
            "explain_range": range_mode,
            "explain_module": module_expl.mode,
            "scoped_commit_qa": commit_qa.mode,
            "scoped_module_qa": module_qa.mode,
            "repo_wide_qa": repo_qa.mode,
        },
    }


async def run_smoke_eval(
    repos: list[str],
    *,
    allow_oversized: bool = False,
    data_dir: Path | None = None,
    budget_seconds: float = DEFAULT_BUDGET_SECONDS,
    quiet: bool = False,
) -> dict[str, Any]:
    """Ingest and verify all target repositories within ``budget_seconds``."""
    temp_ctx: TemporaryDirectory[str] | None = None
    if data_dir is None:
        temp_ctx = TemporaryDirectory(prefix="rasathon-smoke-")
        effective_data_dir = Path(temp_ctx.name)
    else:
        effective_data_dir = Path(data_dir)
        effective_data_dir.mkdir(parents=True, exist_ok=True)

    settings = Settings(
        data_dir=effective_data_dir,
        allow_oversized_repos=allow_oversized,
    )
    profile = settings.active_profile()
    llm_client = LLMClient(settings, profile=profile)
    manager = IngestionManager(settings)

    started = time.monotonic()
    try:
        llm_health = await llm_client.check_health()
        if not quiet:
            status_word = "available" if llm_health["available"] else "offline (fallback/retrieval_only)"
            print(
                f"[llm] provider={llm_health['provider']} model={settings.llm_model} "
                f"status={status_word}"
            )

        results: list[dict[str, Any]] = []
        async with asyncio.timeout_at(started + budget_seconds):
            for target in repos:
                repo_started = time.monotonic()
                repo_id = await ingest_target(
                    manager, target, allow_oversized=allow_oversized, quiet=quiet
                )
                verified = await verify_repository(manager, repo_id, llm_client, profile)
                verified["target"] = target
                verified["elapsed_seconds"] = round(time.monotonic() - repo_started, 2)
                results.append(verified)
                if not quiet:
                    print(
                        f"[ok] {target}: {verified['commit_count']} commits, "
                        f"{verified['branch_count']} branches, "
                        f"submodules={verified['dependency_maps']['submodule']['modules']}, "
                        f"elapsed={verified['elapsed_seconds']}s"
                    )

        total_elapsed = round(time.monotonic() - started, 2)
        within_budget = total_elapsed <= budget_seconds
        return {
            "llm_health": llm_health,
            "llm_model": settings.llm_model,
            "profile": profile.name,
            "total_elapsed_seconds": total_elapsed,
            "budget_seconds": budget_seconds,
            "within_budget": within_budget,
            "repos": results,
        }
    finally:
        await manager.shutdown()
        if temp_ctx is not None:
            temp_ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning 0 on passing checks within budget, else 1."""
    args = parse_args(argv)
    targets = args.repos if args.repos else list(DEFAULT_REPOS)

    summary = asyncio.run(
        run_smoke_eval(
            targets,
            allow_oversized=args.allow_oversized,
            data_dir=args.data_dir,
            budget_seconds=args.budget_seconds,
            quiet=args.json,
        )
    )

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        budget_tag = "PASS" if summary["within_budget"] else "EXCEEDED"
        print(
            f"\nSmoke evaluation {budget_tag}: "
            f"{summary['total_elapsed_seconds']}s / {summary['budget_seconds']}s budget "
            f"({len(summary['repos'])} repo(s) verified)."
        )

    return 0 if summary["within_budget"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
