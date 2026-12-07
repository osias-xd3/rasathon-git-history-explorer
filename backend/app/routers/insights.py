"""Repository insights endpoints (Code Health hotspots, co-change coupling, and ownership)."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.analysis.code_health import compute_code_health
from app.routers import get_repo_db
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
