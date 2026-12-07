"""Shared FastAPI route dependencies for repository and settings access."""

from pathlib import Path

from fastapi import Depends, HTTPException, Request

from app.ai.llm_client import LLMClient
from app.config import Settings
from app.ingestion.pipeline import IngestionManager, RepoNotFoundError
from app.storage.db import RepoDatabase


def get_settings(request: Request) -> Settings:
    """Return active runtime Settings from FastAPI application state."""
    return request.app.state.settings


def get_llm_client(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> LLMClient:
    """Build an LLMClient bound to the current runtime Settings (and optional test transport)."""
    transport = getattr(request.app.state, "llm_transport", None)
    return LLMClient(settings, transport=transport)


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
