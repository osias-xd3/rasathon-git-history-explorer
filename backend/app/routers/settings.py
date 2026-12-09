"""Runtime LLM settings and local Ollama model discovery endpoints."""

from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.routers import get_settings, reset_llm_semaphores

router = APIRouter(prefix="/api/settings", tags=["settings"])

_OLLAMA_PROBE_TIMEOUT_S = 1.5


class UpdateLLMSettingsRequest(BaseModel):
    """Runtime-only LLM and repository-size override update payload."""

    llm_provider: Literal["ollama", "openai_compatible"] | None = None
    ollama_base_url: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None
    clear_api_key: bool = False
    allow_oversized_repos: bool | None = None


def _validate_http_url(url: str, field_name: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be a valid http:// or https:// URL.",
        )
    return cleaned


async def _probe_ollama_tags(ollama_base_url: str) -> tuple[bool, list[str]]:
    base = (ollama_base_url or "").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False, []
    try:
        async with httpx.AsyncClient(timeout=_OLLAMA_PROBE_TIMEOUT_S) as client:
            response = await client.get(f"{base}/api/tags")
            response.raise_for_status()
            payload = response.json()
    except Exception:
        return False, []

    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        return True, []

    models: list[str] = []
    for item in raw_models:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]:
            models.append(item["name"])
    return True, models


def _serialize_llm_settings(
    settings: Settings,
    *,
    ollama_reachable: bool,
    models: list[str],
) -> dict[str, Any]:
    return {
        "llm_provider": settings.llm_provider,
        "ollama_base_url": settings.ollama_base_url,
        "llm_base_url": settings.llm_base_url,
        "llm_model": settings.llm_model,
        "has_api_key": bool(settings.llm_api_key),
        "allow_oversized_repos": settings.allow_oversized_repos,
        "max_repo_size_mb": settings.max_repo_size_mb,
        "hard_max_repo_size_mb": settings.hard_max_repo_size_mb,
        "active_profile": settings.active_profile().model_dump(),
        "ollama_reachable": ollama_reachable,
        "models": models,
    }


@router.get("/llm")
async def get_llm_settings(
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return masked runtime LLM configuration and live Ollama model discovery."""
    reachable, models = await _probe_ollama_tags(settings.ollama_base_url)
    return _serialize_llm_settings(settings, ollama_reachable=reachable, models=models)


@router.put("/llm")
async def update_llm_settings(
    payload: UpdateLLMSettingsRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Update runtime LLM settings in memory (never persisting secrets) and probe Ollama."""
    old_profile = settings.active_profile()
    updates: dict[str, Any] = {}
    fields_set = payload.model_fields_set

    if payload.llm_provider is not None:
        updates["llm_provider"] = payload.llm_provider

    if payload.ollama_base_url is not None:
        updates["ollama_base_url"] = _validate_http_url(
            payload.ollama_base_url, "ollama_base_url"
        )

    if "llm_base_url" in fields_set:
        if payload.llm_base_url is None or not payload.llm_base_url.strip():
            updates["llm_base_url"] = None
        else:
            updates["llm_base_url"] = _validate_http_url(
                payload.llm_base_url, "llm_base_url"
            )

    if payload.llm_model is not None:
        cleaned_model = payload.llm_model.strip()
        if not cleaned_model:
            raise HTTPException(status_code=400, detail="llm_model must not be empty.")
        updates["llm_model"] = cleaned_model

    old_origin = urlsplit(settings.llm_base_url or "").netloc.lower()
    new_origin = urlsplit(updates.get("llm_base_url") or settings.llm_base_url or "").netloc.lower()
    if old_origin != new_origin and "llm_api_key" not in fields_set:
        updates["llm_api_key"] = None

    if payload.clear_api_key:
        updates["llm_api_key"] = None
    elif "llm_api_key" in fields_set:
        if payload.llm_api_key is None or not payload.llm_api_key.strip():
            updates["llm_api_key"] = None
        else:
            updates["llm_api_key"] = payload.llm_api_key.strip()

    if payload.allow_oversized_repos is not None:
        updates["allow_oversized_repos"] = payload.allow_oversized_repos

    try:
        candidate = settings.model_copy(update=updates)
        Settings.model_validate(candidate.model_dump())
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    for key, val in updates.items():
        setattr(settings, key, val)

    if settings.active_profile() != old_profile:
        reset_llm_semaphores(request.app)

    reachable, models = await _probe_ollama_tags(settings.ollama_base_url)
    return _serialize_llm_settings(settings, ollama_reachable=reachable, models=models)
