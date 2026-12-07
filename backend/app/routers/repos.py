"""Repository ingestion, SSE progress, discovery, and deletion endpoints."""

from collections.abc import AsyncIterator
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.ingestion.pipeline import IngestionManager, RepoNotFoundError
from app.ingestion.url_validator import URLValidationError
from app.routers import get_ingestion_manager

router = APIRouter(prefix="/api/repos", tags=["repos"])


class CreateRepoRequest(BaseModel):
    """Payload to start asynchronous ingestion of a public GitHub repository."""

    url: str
    allow_oversized: bool = False


@router.post("", status_code=202)
async def create_repo(
    payload: CreateRepoRequest,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> dict[str, str]:
    """Validate a public GitHub URL and enqueue bare-clone indexing."""
    try:
        repo_id = manager.start_ingestion(
            payload.url,
            allow_oversized=payload.allow_oversized,
        )
    except URLValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"repo_id": repo_id}


@router.get("/{repo_id}/progress")
async def stream_repo_progress(
    repo_id: str,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> StreamingResponse:
    """Stream Server-Sent Events across ingestion stages until ready or error."""
    try:
        manager.ensure_repo_exists(repo_id)
    except RepoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    async def event_stream() -> AsyncIterator[str]:
        async for event in manager.stream_progress(repo_id):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("")
async def list_repos(
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> dict[str, list[dict]]:
    """List indexed and active repositories from disk."""
    return {"items": manager.list_repos()}


@router.get("/{repo_id}")
async def get_repo(
    repo_id: str,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> dict:
    """Return metadata, limits disclosure, and branches for one repository."""
    try:
        return manager.get_repo(repo_id)
    except RepoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{repo_id}")
async def delete_repo(
    repo_id: str,
    manager: IngestionManager = Depends(get_ingestion_manager),
) -> dict[str, str | bool]:
    """Cancel any active job and remove bare repository and SQLite index files."""
    try:
        await manager.delete_repo(repo_id)
    except RepoNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": True, "repo_id": repo_id}
