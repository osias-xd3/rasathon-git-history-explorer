"""Repository insights endpoints (Code Health, Evolution Studio, and Guided Learning Path)."""

import asyncio
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.analysis.code_health import compute_code_health
from app.analysis.evolution_and_path import (
    compare_branches,
    compute_learning_path,
    get_file_timeline,
    get_module_evolution,
)
from app.ingestion.git_extractor import CommitNotFoundError, InvalidGitRefError
from app.routers import get_repo_db, get_repo_db_and_bare
from app.storage.db import RepoDatabase

router = APIRouter(prefix="/api/repos/{repo_id}/insights", tags=["insights"])


@router.get("/health")
async def get_code_health(
    repo_id: str,
    bulk_commit_file_limit: int = Query(default=30, ge=2, le=500),
    min_co_change_support: int = Query(default=2, ge=1, le=100),
    min_owner_commits: int = Query(default=5, ge=1, le=500),
    single_owner_threshold: float = Query(default=0.80, gt=0.0, le=1.0),
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Compute and return code health hotspots, co-change coupling, and single-owner areas."""
    health = await asyncio.to_thread(
        compute_code_health,
        db,
        bulk_commit_file_limit,
        min_co_change_support,
        min_owner_commits,
        single_owner_threshold,
        persist=False,
    )
    return {"repo_id": repo_id, **health}


@router.get("/branches/compare")
async def compare_branches_endpoint(
    repo_id: str,
    base: str = Query(..., min_length=1),
    target: str = Query(..., min_length=1),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
) -> dict[str, Any]:
    """Compare two branches using merge-base, ahead/behind commits, diff files, and touched modules."""
    db, bare_dir = db_and_bare
    try:
        comparison = await asyncio.to_thread(compare_branches, bare_dir, db, base, target)
    except InvalidGitRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (CommitNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"repo_id": repo_id, **comparison}


@router.get("/modules/{module_id:path}/evolution")
async def get_module_evolution_endpoint(
    repo_id: str,
    module_id: str,
    granularity: Literal["submodule", "top_level"] = Query(default="submodule"),
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Return chronological evolution timeline and contributor breakdown for a module."""
    try:
        evolution = await asyncio.to_thread(get_module_evolution, db, module_id, granularity)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"repo_id": repo_id, **evolution}


@router.get("/files/timeline")
async def get_file_timeline_endpoint(
    repo_id: str,
    path: str = Query(..., min_length=1),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
) -> dict[str, Any]:
    """Trace file provenance, renames, and per-commit churn using ``git log --follow``."""
    db, bare_dir = db_and_bare
    try:
        timeline = await asyncio.to_thread(get_file_timeline, bare_dir, db, path)
    except InvalidGitRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (CommitNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"repo_id": repo_id, **timeline}


@router.get("/learning-path")
async def get_learning_path_endpoint(
    repo_id: str,
    order: Literal["entrypoint_first", "bottom_up"] = Query(default="entrypoint_first"),
    granularity: Literal["submodule", "top_level"] = Query(default="submodule"),
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Compute a cycle-safe guided learning path without mutating SQLite."""
    steps = await asyncio.to_thread(
        compute_learning_path,
        db,
        granularity,
        order,
        persist=False,
    )
    return {
        "repo_id": repo_id,
        "granularity": granularity,
        "order": order,
        "steps": steps,
    }
