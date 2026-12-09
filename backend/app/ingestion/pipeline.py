"""Asynchronous repository ingestion orchestrator, progress streaming, and lifecycle manager."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import threading
from typing import Any, Literal, TypeVar
from uuid import uuid4

from app.analysis.code_health import compute_code_health
from app.analysis.evolution_and_path import compute_learning_path
from app.analysis.dependency_mapper import (
    DependencyMapResult,
    build_dependency_maps,
    persist_dependencies_and_fts,
)
from app.config import Settings
from app.ingestion.clone_runner import (
    IngestionError,
    _dir_size_bytes,
    _git_env,
    bare_clone_with_watchdog,
    preflight_ls_remote,
    read_head_tree_and_blobs,
)
from app.ingestion.git_extractor import (
    ExtractedRepoData,
    extract_git_history,
    persist_git_history,
)
from app.ingestion.url_validator import normalize_github_url
from app.storage.db import RepoDatabase

_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_TERMINAL_STAGES = frozenset({"ready", "error"})
_T = TypeVar("_T")


class RepoNotFoundError(LookupError):
    """Raised when a repository ID is unknown or invalid."""


class _JobState:
    def __init__(self, initial_event: dict[str, Any]) -> None:
        self.lock = threading.Lock()
        self.events: list[dict[str, Any]] = [initial_event]
        self.subscribers: list[
            tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any] | None]]
        ] = []
        self.done = False
        self.cancel_requested = False
        self.task: asyncio.Task[None] | None = None
        self.thread: threading.Thread | None = None
        self.thread_loop: asyncio.AbstractEventLoop | None = None
        self.active_thread_done: threading.Event | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_repo_id(repo_id: str) -> str:
    if not isinstance(repo_id, str) or ".." in repo_id or not _REPO_ID_RE.fullmatch(repo_id):
        raise RepoNotFoundError(f"Unknown repository ID: {repo_id!r}")
    return repo_id


def _slugify_local_name(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-").lower()
    return slug or "local-repo"


def _ensure_head_resolvable(bare_dir: Path, default_branch: str) -> bool:
    head_check = subprocess.run(
        ["git", "-C", str(bare_dir), "rev-parse", "--verify", "--quiet", "HEAD"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=_git_env(),
    )
    if head_check.returncode == 0:
        return True
    if not default_branch:
        return False
    subprocess.run(
        ["git", "-C", str(bare_dir), "symbolic-ref", "HEAD", f"refs/heads/{default_branch}"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=_git_env(),
    )
    recheck = subprocess.run(
        ["git", "-C", str(bare_dir), "rev-parse", "--verify", "--quiet", "HEAD"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=_git_env(),
    )
    return recheck.returncode == 0


def _extract_and_persist_git(
    db: RepoDatabase,
    bare_dir: Path,
    settings: Settings,
    is_cancelled: Callable[[], bool] | None = None,
) -> ExtractedRepoData:
    extracted = extract_git_history(
        bare_dir,
        max_branches=settings.max_branches,
        max_commits_per_branch=settings.max_commits_per_branch,
        max_total_commits=settings.max_total_commits,
    )
    if is_cancelled is not None and is_cancelled():
        return extracted
    persist_git_history(db, extracted)
    return extracted


def _map_repo_dependencies(
    bare_dir: Path,
    default_branch: str,
    requested_branch: str | None = None,
) -> tuple[dict[str, DependencyMapResult], dict[str, bytes], int]:
    if not _ensure_head_resolvable(bare_dir, default_branch):
        return build_dependency_maps(set(), {}), {}, 0
    tree_ref = f"refs/heads/{requested_branch}" if requested_branch else "HEAD"
    file_paths, blobs = read_head_tree_and_blobs(bare_dir, tree_ref=tree_ref)
    maps = build_dependency_maps(file_paths, blobs)
    return maps, blobs, len(file_paths - blobs.keys())


def _compute_insights(
    db: RepoDatabase,
    bare_dir: Path,
    maps: dict[str, DependencyMapResult] | None = None,
    blobs: dict[str, bytes] | None = None,
) -> None:
    """Compute and persist code health and evolution analytics during ingestion."""
    _ = bare_dir
    module_files_override: dict[str, str] | None = None
    module_names_override: dict[str, str] | None = None
    if maps is not None and "submodule" in maps:
        sub_map = maps["submodule"]
        module_files_override = {
            mf["path"]: mf["module_id"] for mf in sub_map.module_files
        }
        module_names_override = {
            mod["id"]: (mod["name"] or mod["id"]) for mod in sub_map.modules
        }
    compute_code_health(
        db,
        module_files_override=module_files_override,
        module_names_override=module_names_override,
    )

    granularities: list[Literal["submodule", "top_level"]] = (
        list(maps.keys()) if maps else ["submodule", "top_level"]  # type: ignore[arg-type]
    )
    for gran in granularities:
        dep_map = maps.get(gran) if maps is not None else None
        for order_mode in ("entrypoint_first", "bottom_up"):
            compute_learning_path(
                db,
                granularity=gran,
                order=order_mode,
                modules_override=dep_map.modules if dep_map is not None else None,
                module_files_override=dep_map.module_files if dep_map is not None else None,
                dependencies_override=dep_map.dependencies if dep_map is not None else None,
                blobs_override=blobs,
                persist=True,
            )


def _insert_initial_repo_row(
    db: RepoDatabase,
    *,
    repo_id: str,
    url: str,
    owner: str,
    name: str,
    requested_branch: str | None,
    bare_size_bytes: int,
    status: str,
) -> None:
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO repos (
                id, url, owner, name, default_branch, requested_branch,
                bare_size_bytes, status, limits_applied, created_at
            ) VALUES (?, ?, ?, ?, '', ?, ?, ?, '[]', ?)
            """,
            (
                repo_id,
                url,
                owner,
                name,
                requested_branch,
                bare_size_bytes,
                status,
                _now_iso(),
            ),
        )


def _upsert_job_status(
    db: RepoDatabase,
    repo_id: str,
    stage: str,
    percent: int,
    detail: str,
    error_code: str | None = None,
    repo_status: str | None = None,
) -> None:
    now = _now_iso()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO ingestion_jobs (repo_id, stage, percent, detail, error_code, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(repo_id) DO UPDATE SET
                stage = excluded.stage,
                percent = excluded.percent,
                detail = excluded.detail,
                error_code = excluded.error_code,
                updated_at = excluded.updated_at
            """,
            (repo_id, stage, percent, detail, error_code, now),
        )
        if repo_status is not None:
            conn.execute(
                "UPDATE repos SET status = ? WHERE id = ?",
                (repo_status, repo_id),
            )


def _finalize_repo_ready(
    db: RepoDatabase,
    repo_id: str,
    default_branch: str,
    bare_size_bytes: int,
    limits_applied: list[str],
) -> None:
    now = _now_iso()
    with db.connect() as conn:
        conn.execute(
            """
            UPDATE repos
            SET default_branch = ?,
                bare_size_bytes = ?,
                status = 'ready',
                limits_applied = ?
            WHERE id = ?
            """,
            (default_branch, bare_size_bytes, json.dumps(limits_applied), repo_id),
        )
        conn.execute(
            """
            INSERT INTO ingestion_jobs (repo_id, stage, percent, detail, error_code, updated_at)
            VALUES (?, 'ready', 100, 'Repository analysis complete.', NULL, ?)
            ON CONFLICT(repo_id) DO UPDATE SET
                stage = 'ready',
                percent = 100,
                detail = excluded.detail,
                error_code = NULL,
                updated_at = excluded.updated_at
            """,
            (repo_id, now),
        )


def _read_repo_summary(db: RepoDatabase) -> dict[str, Any] | None:
    with db.connect() as conn:
        repo_row = conn.execute("SELECT * FROM repos LIMIT 1").fetchone()
        if repo_row is None:
            return None
        job_row = conn.execute(
            "SELECT * FROM ingestion_jobs WHERE repo_id = ?",
            (repo_row["id"],),
        ).fetchone()
        commit_count = conn.execute("SELECT COUNT(*) FROM commits").fetchone()[0]
        branch_count = conn.execute("SELECT COUNT(*) FROM branches").fetchone()[0]
        branch_rows = conn.execute(
            "SELECT name, head_sha, is_default FROM branches ORDER BY is_default DESC, name ASC"
        ).fetchall()

    try:
        limits_applied = json.loads(repo_row["limits_applied"] or "[]")
    except json.JSONDecodeError:
        limits_applied = []

    return {
        "id": repo_row["id"],
        "url": repo_row["url"],
        "owner": repo_row["owner"],
        "name": repo_row["name"],
        "default_branch": repo_row["default_branch"],
        "requested_branch": repo_row["requested_branch"],
        "bare_size_bytes": repo_row["bare_size_bytes"] or 0,
        "status": repo_row["status"],
        "limits_applied": limits_applied,
        "created_at": repo_row["created_at"],
        "stage": job_row["stage"] if job_row else repo_row["status"],
        "percent": job_row["percent"] if job_row else (100 if repo_row["status"] == "ready" else 0),
        "detail": job_row["detail"] if job_row else "",
        "error_code": job_row["error_code"] if job_row else None,
        "updated_at": job_row["updated_at"] if job_row else repo_row["created_at"],
        "commit_count": int(commit_count),
        "branch_count": int(branch_count),
        "branches": [
            {
                "name": row["name"],
                "head_sha": row["head_sha"],
                "is_default": bool(row["is_default"]),
            }
            for row in branch_rows
        ],
    }


def _notify_job_done(job: _JobState) -> None:
    with job.lock:
        job.done = True
        subs = list(job.subscribers)
    for sub_loop, queue in subs:
        with suppress(RuntimeError):
            sub_loop.call_soon_threadsafe(_queue_latest, queue, None)


def _queue_latest(queue: asyncio.Queue[dict[str, Any] | None], event: dict[str, Any] | None) -> None:
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(event)


def _ensure_not_cancelled(job: _JobState) -> None:
    if job.cancel_requested:
        raise asyncio.CancelledError()


async def _run_in_tracked_thread(
    job: _JobState,
    fn: Callable[..., _T],
    *args: Any,
) -> _T:
    """Run ``fn(*args)`` in a tracked daemon thread and wait for completion on cancel."""
    loop = asyncio.get_running_loop()
    result_fut: asyncio.Future[_T] = loop.create_future()
    done_event = threading.Event()

    def _runner() -> None:
        try:
            if job.cancel_requested:
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(
                        lambda: result_fut.done() or result_fut.cancel()
                    )
                return
            val = fn(*args)
        except BaseException as exc:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(
                    lambda e=exc: result_fut.done() or result_fut.set_exception(e)
                )
        else:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(
                    lambda v=val: result_fut.done() or result_fut.set_result(v)
                )
        finally:
            done_event.set()
            with job.lock:
                if job.active_thread_done is done_event:
                    job.active_thread_done = None

    with job.lock:
        if job.cancel_requested:
            raise asyncio.CancelledError()
        job.active_thread_done = done_event
        thread = threading.Thread(target=_runner, name="ingest-step", daemon=True)
        thread.start()

    try:
        return await result_fut
    except asyncio.CancelledError:
        if not done_event.is_set():
            await asyncio.to_thread(done_event.wait)
        raise


class IngestionManager:
    """Manages bare-clone ingestion jobs, progress streams, and per-repo SQLite stores."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._jobs: dict[str, _JobState] = {}
        self._ingestion_slots = threading.BoundedSemaphore(2)
        self._lifespan_loop: asyncio.AbstractEventLoop | None = None

    def bind_lifespan_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        """Bind or clear the persistent ASGI lifespan event loop."""
        self._lifespan_loop = loop
        if self.index_root.is_dir():
            for db_file in self.index_root.glob("*.db"):
                db = RepoDatabase(db_file)
                with db.connect() as conn:
                    rows = conn.execute(
                        "SELECT id FROM repos WHERE status NOT IN ('ready', 'error')"
                    ).fetchall()
                for row in rows:
                    if row["id"] not in self._jobs:
                        _upsert_job_status(
                            db, row["id"], "error", 0,
                            "Ingestion was interrupted. Delete this entry and import the repository again.",
                            error_code="clone_failed", repo_status="error",
                        )

    @property
    def repos_root(self) -> Path:
        return self.settings.data_dir / "repos"

    @property
    def index_root(self) -> Path:
        return self.settings.data_dir / "index"

    def db_path(self, repo_id: str) -> Path:
        safe_id = _validate_repo_id(repo_id)
        return self.index_root / f"{safe_id}.db"

    def repo_dir(self, repo_id: str) -> Path:
        safe_id = _validate_repo_id(repo_id)
        return self.repos_root / safe_id

    def get_bare_dir(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "repo.git"

    def get_db(self, repo_id: str) -> RepoDatabase:
        path = self.db_path(repo_id)
        if not path.is_file():
            raise RepoNotFoundError(f"Repository {repo_id!r} not found.")
        return RepoDatabase(path)

    def ensure_repo_exists(self, repo_id: str) -> None:
        safe_id = _validate_repo_id(repo_id)
        if safe_id in self._jobs:
            return
        self.get_db(safe_id)

    def start_ingestion(self, raw_url: str, allow_oversized: bool = False) -> str:
        """Validate a public GitHub URL and launch asynchronous ingestion."""
        normalized = normalize_github_url(raw_url)
        repo_id = f"repo-{uuid4().hex}"
        effective_oversized = bool(allow_oversized or self.settings.allow_oversized_repos)
        max_size_mb = (
            self.settings.hard_max_repo_size_mb
            if effective_oversized
            else self.settings.max_repo_size_mb
        )

        db = RepoDatabase(self.db_path(repo_id))
        db.init_schema()
        _insert_initial_repo_row(
            db,
            repo_id=repo_id,
            url=normalized.clone_url,
            owner=normalized.owner,
            name=normalized.repo,
            requested_branch=normalized.requested_branch,
            bare_size_bytes=0,
            status="validating",
        )

        initial_event = {
            "repo_id": repo_id,
            "stage": "validating",
            "percent": 5,
            "detail": "Validating GitHub repository accessibility...",
            "error_code": None,
        }
        _upsert_job_status(
            db,
            repo_id,
            stage="validating",
            percent=5,
            detail=initial_event["detail"],
            repo_status="validating",
        )

        job = _JobState(initial_event)
        self._jobs[repo_id] = job

        running_loop: asyncio.AbstractEventLoop | None = None
        with suppress(RuntimeError):
            running_loop = asyncio.get_running_loop()

        if (
            self._lifespan_loop is not None
            and not self._lifespan_loop.is_closed()
            and running_loop is self._lifespan_loop
        ):
            with job.lock:
                if not job.cancel_requested:
                    job.task = self._lifespan_loop.create_task(
                        self._run_ingestion(
                            repo_id=repo_id,
                            clone_url=normalized.clone_url,
                            max_size_mb=max_size_mb,
                            job=job,
                            db=db,
                        )
                    )
        else:
            # Bare TestClient requests without lifespan close their portal loop per request,
            # so run background ingestion on a dedicated worker loop when no lifespan loop is bound.
            def _worker() -> None:
                worker_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(worker_loop)
                with job.lock:
                    if job.cancel_requested:
                        worker_loop.close()
                        return
                    task = worker_loop.create_task(
                        self._run_ingestion(
                            repo_id=repo_id,
                            clone_url=normalized.clone_url,
                            max_size_mb=max_size_mb,
                            job=job,
                            db=db,
                        )
                    )
                    job.thread_loop = worker_loop
                    job.task = task
                try:
                    worker_loop.run_until_complete(task)
                except asyncio.CancelledError:
                    pass
                finally:
                    with job.lock:
                        job.thread_loop = None
                    worker_loop.close()

            thread = threading.Thread(target=_worker, name=f"ingest-{repo_id}", daemon=True)
            with job.lock:
                job.thread = thread
                thread.start()

        return repo_id

    def _publish_stage(
        self,
        job: _JobState,
        db: RepoDatabase,
        repo_id: str,
        stage: str,
        percent: int,
        detail: str,
        *,
        error_code: str | None = None,
        repo_status: str | None = None,
        persist_db: bool = True,
    ) -> None:
        with job.lock:
            if job.cancel_requested:
                return
        if persist_db:
            _upsert_job_status(
                db,
                repo_id,
                stage=stage,
                percent=percent,
                detail=detail,
                error_code=error_code,
                repo_status=repo_status,
            )
        event = {
            "repo_id": repo_id,
            "stage": stage,
            "percent": percent,
            "detail": detail,
            "error_code": error_code,
        }
        with job.lock:
            if job.cancel_requested:
                return
            job.events[:] = [event]
            if stage in _TERMINAL_STAGES:
                job.done = True
            subs = list(job.subscribers)
        for sub_loop, queue in subs:
            with suppress(RuntimeError):
                sub_loop.call_soon_threadsafe(_queue_latest, queue, event)
        if stage in _TERMINAL_STAGES and self._jobs.get(repo_id) is job:
            self._jobs.pop(repo_id, None)

    async def _run_ingestion(
        self,
        repo_id: str,
        clone_url: str,
        max_size_mb: int,
        job: _JobState,
        db: RepoDatabase,
    ) -> None:
        bare_dir = self.get_bare_dir(repo_id)
        slot_acquired = False
        try:
            while not self._ingestion_slots.acquire(blocking=False):
                _ensure_not_cancelled(job)
                await asyncio.sleep(0.1)
            slot_acquired = True
            _ensure_not_cancelled(job)
            refs = await preflight_ls_remote(clone_url, allow_local_file_scheme=False)
            requested_branch = _read_repo_summary(db)["requested_branch"]
            if requested_branch and f"refs/heads/{requested_branch}" not in refs:
                raise IngestionError("invalid_url", f"Branch {requested_branch!r} does not exist.")
            _ensure_not_cancelled(job)

            self._publish_stage(
                job,
                db,
                repo_id,
                stage="cloning",
                percent=15,
                detail="Cloning bare repository...",
                repo_status="cloning",
            )

            last_bytes = -1

            async def on_clone_progress(_stage: str, current_bytes: int) -> None:
                nonlocal last_bytes
                if current_bytes == last_bytes or job.cancel_requested:
                    return
                last_bytes = current_bytes
                mb = current_bytes / (1024 * 1024)
                self._publish_stage(
                    job,
                    db,
                    repo_id,
                    stage="cloning",
                    percent=25,
                    detail=f"Cloning bare repository ({mb:.2f} MB)...",
                    persist_db=False,
                )

            bare_size_bytes = await bare_clone_with_watchdog(
                clone_url,
                bare_dir,
                max_size_mb=max_size_mb,
                progress_cb=on_clone_progress,
                allow_local_file_scheme=False,
            )
            _ensure_not_cancelled(job)

            self._publish_stage(
                job,
                db,
                repo_id,
                stage="extracting_git_history",
                percent=45,
                detail="Extracting multi-branch commit DAG, merge diffs, and lanes...",
                repo_status="extracting_git_history",
            )
            extracted = await _run_in_tracked_thread(
                job,
                _extract_and_persist_git,
                db,
                bare_dir,
                self.settings,
                lambda: job.cancel_requested,
            )
            _ensure_not_cancelled(job)

            self._publish_stage(
                job,
                db,
                repo_id,
                stage="mapping_dependencies",
                percent=65,
                detail="Analyzing source imports and module dependencies...",
                repo_status="mapping_dependencies",
            )
            maps, blobs, skipped_blob_count = await _run_in_tracked_thread(
                job, _map_repo_dependencies, bare_dir, extracted.default_branch, requested_branch
            )
            _ensure_not_cancelled(job)

            self._publish_stage(
                job,
                db,
                repo_id,
                stage="computing_insights",
                percent=80,
                detail="Computing code health and evolution metrics...",
                repo_status="computing_insights",
            )
            await _run_in_tracked_thread(job, _compute_insights, db, bare_dir, maps, blobs)
            _ensure_not_cancelled(job)

            self._publish_stage(
                job,
                db,
                repo_id,
                stage="indexing_search",
                percent=90,
                detail="Indexing dependency graph and search tables...",
                repo_status="indexing_search",
            )
            await _run_in_tracked_thread(
                job, persist_dependencies_and_fts, db, maps, blobs
            )
            _ensure_not_cancelled(job)

            limits_applied = list(extracted.limits_applied)
            if skipped_blob_count:
                limits_applied.append(
                    f"{skipped_blob_count} source-tree files exceeded the 250 KB analysis limit; "
                    "their imports and content were not analyzed."
                )
            default_limit_bytes = self.settings.max_repo_size_mb * 1024 * 1024
            if bare_size_bytes > default_limit_bytes:
                limits_applied.append(
                    f"Oversized repository allowed ({bare_size_bytes / (1024 * 1024):.1f} MB > "
                    f"{self.settings.max_repo_size_mb} MB default cap)."
                )

            await _run_in_tracked_thread(
                job,
                _finalize_repo_ready,
                db,
                repo_id,
                extracted.default_branch,
                bare_size_bytes,
                limits_applied,
            )
            _ensure_not_cancelled(job)
            self._publish_stage(
                job,
                db,
                repo_id,
                stage="ready",
                percent=100,
                detail="Repository analysis complete.",
                persist_db=False,
            )
        except asyncio.CancelledError:
            shutil.rmtree(self.repo_dir(repo_id), ignore_errors=True)
            _notify_job_done(job)
            raise
        except IngestionError as exc:
            shutil.rmtree(self.repo_dir(repo_id), ignore_errors=True)
            if not job.cancel_requested:
                self._publish_stage(
                    job,
                    db,
                    repo_id,
                    stage="error",
                    percent=0,
                    detail=exc.message,
                    error_code=exc.code,
                    repo_status="error",
                )
        except Exception as exc:
            shutil.rmtree(self.repo_dir(repo_id), ignore_errors=True)
            if not job.cancel_requested:
                self._publish_stage(
                    job,
                    db,
                    repo_id,
                    stage="error",
                    percent=0,
                    detail=str(exc) or "Unexpected repository ingestion failure.",
                    error_code="clone_failed",
                    repo_status="error",
                )
        finally:
            if slot_acquired:
                self._ingestion_slots.release()

    async def stream_progress(self, repo_id: str) -> AsyncIterator[dict[str, Any]]:
        """Yield SSE progress dicts for ``repo_id`` until a terminal stage."""
        safe_id = _validate_repo_id(repo_id)
        job = self._jobs.get(safe_id)
        if job is None:
            db = self.get_db(safe_id)
            summary = _read_repo_summary(db)
            if summary is None:
                raise RepoNotFoundError(f"Repository {repo_id!r} not found.")
            yield {
                "repo_id": safe_id,
                "stage": summary["stage"],
                "percent": summary["percent"],
                "detail": summary["detail"],
                "error_code": summary["error_code"],
            }
            return

        sub_loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=1)
        with job.lock:
            snapshot = list(job.events)
            already_done = job.done
            if not already_done:
                job.subscribers.append((sub_loop, queue))

        try:
            for event in snapshot:
                yield event
                if event["stage"] in _TERMINAL_STAGES:
                    return
            if already_done:
                return
            while True:
                event = await queue.get()
                if event is None:
                    return
                yield event
                if event["stage"] in _TERMINAL_STAGES:
                    return
        finally:
            with job.lock:
                job.subscribers = [(lp, q) for lp, q in job.subscribers if q is not queue]

    def ingest_local_bare_sync(self, local_repo_path: Path) -> str:
        """Synchronously clone a local Git repository as bare and index it for offline tests."""
        source = Path(local_repo_path)
        if not source.exists():
            raise FileNotFoundError(f"Local repository path does not exist: {source}")

        slug = _slugify_local_name(source.name)
        repo_id = f"local__{slug}-{uuid4().hex[:8]}"
        bare_dir = self.get_bare_dir(repo_id)
        bare_dir.parent.mkdir(parents=True, exist_ok=True)

        clone_res = subprocess.run(
            ["git", "clone", "--bare", "--", str(source), str(bare_dir)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            env=_git_env(),
        )
        if clone_res.returncode != 0:
            shutil.rmtree(self.repo_dir(repo_id), ignore_errors=True)
            err = clone_res.stderr.decode("utf-8", errors="replace").strip()
            raise IngestionError("clone_failed", err or "Failed to clone local repository.")

        bare_size_bytes = _dir_size_bytes(bare_dir)
        db = RepoDatabase(self.db_path(repo_id))
        db.init_schema()
        _insert_initial_repo_row(
            db,
            repo_id=repo_id,
            url=f"local://{source.name}",
            owner="local",
            name=source.name,
            requested_branch=None,
            bare_size_bytes=bare_size_bytes,
            status="extracting_git_history",
        )

        extracted = _extract_and_persist_git(db, bare_dir, self.settings)
        maps, blobs, skipped_blob_count = _map_repo_dependencies(bare_dir, extracted.default_branch)
        _compute_insights(db, bare_dir, maps, blobs)
        persist_dependencies_and_fts(db, maps, blobs)
        _finalize_repo_ready(
            db,
            repo_id,
            extracted.default_branch,
            bare_size_bytes,
            list(extracted.limits_applied) + (
                [f"{skipped_blob_count} source-tree files exceeded the 250 KB analysis limit."]
                if skipped_blob_count else []
            ),
        )
        return repo_id

    def list_repos(self) -> list[dict[str, Any]]:
        """Discover all indexed and in-flight repositories under ``data_dir/index``."""
        if not self.index_root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for db_file in sorted(self.index_root.glob("*.db")):
            if not db_file.is_file():
                continue
            summary = _read_repo_summary(RepoDatabase(db_file))
            if summary is not None:
                items.append(summary)
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return items

    def get_repo(self, repo_id: str) -> dict[str, Any]:
        """Return repository summary and branches for ``repo_id``."""
        db = self.get_db(repo_id)
        summary = _read_repo_summary(db)
        if summary is None:
            raise RepoNotFoundError(f"Repository {repo_id!r} not found.")
        return summary

    async def _cancel_job(self, job: _JobState) -> None:
        with job.lock:
            job.cancel_requested = True
            thread = job.thread
            thread_loop = job.thread_loop
            task = job.task
            active_done = job.active_thread_done

        if thread is not None:
            if thread_loop is not None and not thread_loop.is_closed() and task is not None:
                with suppress(RuntimeError):
                    thread_loop.call_soon_threadsafe(task.cancel)
            await asyncio.to_thread(thread.join)
        elif task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        with job.lock:
            remaining_done = job.active_thread_done or active_done
        if remaining_done is not None and not remaining_done.is_set():
            await asyncio.to_thread(remaining_done.wait)

        _notify_job_done(job)

    async def delete_repo(self, repo_id: str) -> None:
        """Cancel any active ingestion job and remove bare clone and SQLite files."""
        safe_id = _validate_repo_id(repo_id)
        db_file = self.db_path(safe_id)
        repo_path = self.repo_dir(safe_id)
        job = self._jobs.pop(safe_id, None)

        if job is None and not db_file.exists() and not repo_path.exists():
            raise RepoNotFoundError(f"Repository {repo_id!r} not found.")

        if job is not None:
            await self._cancel_job(job)

        shutil.rmtree(repo_path, ignore_errors=True)
        for suffix in ("", "-wal", "-shm"):
            Path(f"{db_file}{suffix}").unlink(missing_ok=True)

    async def shutdown(self) -> None:
        """Cancel any active background ingestion tasks cleanly on app shutdown."""
        jobs = list(self._jobs.values())
        self._jobs.clear()
        self._lifespan_loop = None
        for job in jobs:
            await self._cancel_job(job)
