"""Grounded repository and scoped Q&A endpoints (JSON and SSE streaming)."""

from collections.abc import AsyncIterator
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.ai.grounding import ChatResponse, answer_chat, stream_chat_events
from app.ai.llm_client import LLMClient
from app.config import Settings
from app.routers import get_llm_client, get_repo_db_and_bare, get_settings
from app.storage.db import RepoDatabase

router = APIRouter(prefix="/api/repos/{repo_id}", tags=["chat"])


class ChatRequest(BaseModel):
    """Scoped or repo-wide chat question with optional conversation history."""

    question: str = Field(..., min_length=1)
    scope: dict[str, Any] = Field(default_factory=lambda: {"type": "repo"})
    history: list[dict[str, str]] = Field(default_factory=list)


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    payload: ChatRequest,
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
    settings: Settings = Depends(get_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> ChatResponse:
    """Answer a scoped or repo-wide question with SQLite fast-paths and packet citations."""
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")
    db, bare_dir = db_and_bare
    return await answer_chat(
        db,
        bare_dir,
        question,
        payload.scope,
        payload.history,
        llm_client,
        settings.active_profile(),
    )


@router.post("/chat/stream")
async def chat_stream_endpoint(
    payload: ChatRequest,
    request: Request,
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
    settings: Settings = Depends(get_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> StreamingResponse:
    """Stream grounded chat tokens and final verified citations over SSE."""
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty.")
    db, bare_dir = db_and_bare
    profile = settings.active_profile()

    async def event_stream() -> AsyncIterator[str]:
        async for event in stream_chat_events(
            db,
            bare_dir,
            question,
            payload.scope,
            payload.history,
            llm_client,
            profile,
            is_disconnected=request.is_disconnected,
        ):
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
