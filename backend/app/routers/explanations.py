"""Grounded AI explanation endpoints for commits, ranges, and modules."""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ai.grounding import (
    ExplanationResult,
    explain_commit,
    explain_module,
    explain_range,
)
from app.ai.llm_client import LLMClient
from app.config import Settings
from app.ingestion.git_extractor import CommitNotFoundError, InvalidGitRefError
from app.routers import get_llm_client, get_repo_db_and_bare, get_settings
from app.storage.db import RepoDatabase

router = APIRouter(prefix="/api/repos/{repo_id}", tags=["explanations"])


class CommitExplainRequest(BaseModel):
    """Optional parameters for commit explanation requests."""

    force: bool = False


class RangeExplainRequest(BaseModel):
    """Payload specifying the start and end commits/refs for range explanation."""

    start: str | None = None
    end: str | None = None
    start_sha: str | None = None
    end_sha: str | None = None
    force: bool = False


class ModuleExplainRequest(BaseModel):
    """Optional parameters for module explanation requests."""

    granularity: Literal["submodule", "top_level"] | None = None
    force: bool = False


@router.post("/commits/{sha}/explain", response_model=ExplanationResult)
async def explain_commit_endpoint(
    sha: str,
    force: bool = Query(default=False),
    payload: CommitExplainRequest | None = Body(default=None),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
    settings: Settings = Depends(get_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> ExplanationResult:
    """Return a grounded explanation for a single commit."""
    db, bare_dir = db_and_bare
    effective_force = force or (payload.force if payload is not None else False)
    try:
        return await explain_commit(
            db,
            bare_dir,
            sha,
            llm_client,
            settings.active_profile(),
            force=effective_force,
        )
    except InvalidGitRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (CommitNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/ranges/explain", response_model=ExplanationResult)
async def explain_range_endpoint(
    payload: RangeExplainRequest,
    force: bool = Query(default=False),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
    settings: Settings = Depends(get_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> ExplanationResult:
    """Return a grounded explanation for a linear or divergent commit range."""
    db, bare_dir = db_and_bare
    start_ref = (payload.start or payload.start_sha or "").strip()
    end_ref = (payload.end or payload.end_sha or "").strip()
    if not start_ref or not end_ref:
        raise HTTPException(status_code=400, detail="Both start and end commit refs are required.")

    effective_force = force or payload.force
    try:
        return await explain_range(
            db,
            bare_dir,
            start_ref,
            end_ref,
            llm_client,
            settings.active_profile(),
            force=effective_force,
        )
    except InvalidGitRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (CommitNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/modules/{module_id:path}/explain", response_model=ExplanationResult)
async def explain_module_endpoint(
    module_id: str,
    granularity: Literal["submodule", "top_level"] = Query(default="submodule"),
    force: bool = Query(default=False),
    payload: ModuleExplainRequest | None = Body(default=None),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
    settings: Settings = Depends(get_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> ExplanationResult:
    """Return a grounded explanation for an analyzed repository module."""
    db, bare_dir = db_and_bare
    effective_granularity = (
        payload.granularity if payload is not None and payload.granularity is not None else granularity
    )
    effective_force = force or (payload.force if payload is not None else False)
    try:
        return await explain_module(
            db,
            bare_dir,
            module_id,
            effective_granularity,
            llm_client,
            settings.active_profile(),
            force=effective_force,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
