"""FastAPI application factory, CORS, router mounting, optional SPA serving, and CLI entrypoint."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import os
from pathlib import Path
from weakref import WeakKeyDictionary

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from app.config import Settings
from app.ingestion.pipeline import IngestionManager
from app.routers import chat, dependencies, explanations, graph, insights, repos
from app.routers import settings as settings_router


def _mount_frontend_spa(app: FastAPI, dist_dir: Path) -> None:
    resolved_dist = dist_dir.resolve()
    index_file = resolved_dist / "index.html"
    if not resolved_dist.is_dir() or not index_file.is_file():
        return

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")

        rel = full_path.lstrip("/")
        if rel:
            candidate = (resolved_dist / rel).resolve()
            if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                return FileResponse(candidate)

        return FileResponse(index_file)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the Git History Explorer FastAPI application."""
    active_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        fastapi_app.state.ingestion_manager.bind_lifespan_loop(asyncio.get_running_loop())
        try:
            yield
        finally:
            await fastapi_app.state.ingestion_manager.shutdown()

    fastapi_app = FastAPI(
        title="Git History Explorer API",
        version="0.1.0",
        lifespan=lifespan,
    )
    fastapi_app.state.settings = active_settings
    fastapi_app.state.ingestion_manager = IngestionManager(active_settings)
    fastapi_app.state.llm_semaphores = WeakKeyDictionary()

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @fastapi_app.get("/api/health", tags=["health"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    fastapi_app.include_router(repos.router)
    fastapi_app.include_router(graph.router)
    fastapi_app.include_router(dependencies.router)
    fastapi_app.include_router(insights.router)
    fastapi_app.include_router(settings_router.router)
    fastapi_app.include_router(explanations.router)
    fastapi_app.include_router(chat.router)

    if active_settings.frontend_dist_dir is not None:
        _mount_frontend_spa(fastapi_app, active_settings.frontend_dist_dir)

    return fastapi_app


app = create_app()


if __name__ == "__main__":
    runtime_settings = Settings()
    if runtime_settings.frontend_dist_dir is None:
        default_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        if (default_dist / "index.html").is_file():
            runtime_settings.frontend_dist_dir = default_dist

    uvicorn.run(
        create_app(runtime_settings),
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
    )
