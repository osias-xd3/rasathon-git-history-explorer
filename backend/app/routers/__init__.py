"""Shared FastAPI route dependencies for repository and settings access."""

import asyncio
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

from fastapi import Depends, HTTPException, Request

from app.ai.llm_client import LLMClient
from app.config import ProviderProfile, Settings
from app.ingestion.pipeline import IngestionManager, RepoNotFoundError
from app.storage.db import RepoDatabase


def get_settings(request: Request) -> Settings:
    """Return active runtime Settings from FastAPI application state."""
    return request.app.state.settings


def get_shared_llm_semaphore(app: Any, profile: ProviderProfile) -> asyncio.Semaphore:
    """Return the shared per-loop LLM semaphore matching the active concurrency profile."""
    registry: (
        WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[str, int], asyncio.Semaphore]]
        | None
    ) = getattr(app.state, "llm_semaphores", None)
    if registry is None:
        registry = WeakKeyDictionary()
        app.state.llm_semaphores = registry
    loop = asyncio.get_running_loop()
    per_loop = registry.get(loop)
    if per_loop is None:
        per_loop = {}
        registry[loop] = per_loop
    limit = max(1, profile.max_concurrent)
    key = (profile.name, limit)
    semaphore = per_loop.get(key)
    if semaphore is None:
        semaphore = asyncio.Semaphore(limit)
        per_loop[key] = semaphore
    return semaphore


def reset_llm_semaphores(app: Any) -> None:
    """Clear cached LLM semaphores so subsequent requests pick up updated profile limits."""
    registry = getattr(app.state, "llm_semaphores", None)
    if registry is not None:
        registry.clear()


async def get_llm_client(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> LLMClient:
    """Build an LLMClient bound to runtime Settings, optional test transport, and shared semaphore."""
    transport = getattr(request.app.state, "llm_transport", None)
    profile = settings.active_profile()
    semaphore = get_shared_llm_semaphore(request.app, profile)
    return LLMClient(settings, transport=transport, semaphore=semaphore)


def get_ingestion_manager(request: Request) -> IngestionManager:
    """Return the shared IngestionManager from FastAPI application state."""
    return request.app.state.ingestion_manager


def get_repo_db(
    repo_id: str,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> RepoDatabase:
    """Resolve the SQLite database for ``repo_id`` or raise 404."""
    try:
        return manager.get_db(repo_id)
    except RepoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def get_repo_db_and_bare(
    repo_id: str,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> tuple[RepoDatabase, Path]:
    """Resolve both SQLite database and bare Git directory for ``repo_id``."""
    try:
        db = manager.get_db(repo_id)
        bare_dir = manager.get_bare_dir(repo_id)
    except RepoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not bare_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Bare repository missing for {repo_id!r}.")
    return db, bare_dir
