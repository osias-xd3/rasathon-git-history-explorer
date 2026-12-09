"""Commit DAG, commit detail, filtering, and linear/divergent range endpoints."""

from datetime import date, datetime, time, timezone
import json
from pathlib import Path
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.ingestion.git_extractor import (
    CommitNotFoundError,
    InvalidGitRefError,
    resolve_commit_range,
    row_to_commit_summary,
)
from app.routers import get_repo_db, get_repo_db_and_bare
from app.storage.db import RepoDatabase

router = APIRouter(prefix="/api/repos/{repo_id}", tags=["graph"])

_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_filter_datetime(raw: str, *, end_of_day: bool) -> datetime:
    cleaned = raw.strip()
    try:
        if _DATE_ONLY_RE.fullmatch(cleaned):
            parsed_date = date.fromisoformat(cleaned)
            bound_time = time.max if end_of_day else time.min
            return datetime.combine(parsed_date, bound_time, tzinfo=timezone.utc)
        parsed_dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date filter: {raw!r}") from exc
    if parsed_dt.tzinfo is None:
        return parsed_dt.replace(tzinfo=timezone.utc)
    return parsed_dt.astimezone(timezone.utc)


def _parse_commit_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_filter_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _load_filter_facets(db: RepoDatabase) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with db.connect() as conn:
        branch_rows = conn.execute(
            "SELECT name, head_sha, is_default FROM branches ORDER BY is_default DESC, name ASC"
        ).fetchall()
        author_rows = conn.execute(
            """
            SELECT MIN(author_name) AS author_name,
                   LOWER(author_email) AS author_email,
                   COUNT(*) AS commit_count
            FROM commits
            GROUP BY LOWER(author_email)
            ORDER BY commit_count DESC, author_email ASC
            """
        ).fetchall()

    branches = [
        {
            "name": row["name"],
            "head_sha": row["head_sha"],
            "is_default": bool(row["is_default"]),
        }
        for row in branch_rows
    ]
    authors = [
        {
            "author_name": row["author_name"],
            "author_email": row["author_email"],
            "commit_count": int(row["commit_count"]),
        }
        for row in author_rows
    ]
    return branches, authors


@router.get("/commits")
async def list_commits(
    branch: str | None = None,
    author_email: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    file_path: str | None = None,
    q: str | None = None,
    limit: int = Query(default=100, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Return filtered, paginated commits in topological row order plus filter facets."""
    lower_bound = _parse_filter_datetime(date_from, end_of_day=False) if date_from else None
    upper_bound = _parse_filter_datetime(date_to, end_of_day=True) if date_to else None
    branches_facet, authors_facet = _load_filter_facets(db)

    matched_shas: set[str] | None = None
    if q is not None and q.strip():
        q_clean = q.strip()
        fts_hits = db.search_commits_fts(q_clean, limit=None)
        matched_shas = {hit["sha"] for hit in fts_hits}
        if _HEX_SHA_RE.fullmatch(q_clean):
            with db.connect() as conn:
                prefix_rows = conn.execute(
                    "SELECT sha FROM commits WHERE LOWER(sha) LIKE ?",
                    (f"{q_clean.lower()}%",),
                ).fetchall()
            matched_shas.update(r["sha"] for r in prefix_rows)
        if not matched_shas:
            return {
                "total": 0,
                "limit": limit,
                "offset": offset,
                "items": [],
                "branches": branches_facet,
                "authors": authors_facet,
            }

    clauses: list[str] = []
    params: list[Any] = []

    if branch and branch.strip():
        clauses.append(
            "EXISTS (SELECT 1 FROM json_each(c.branches_json) WHERE json_each.value = ?)"
        )
        params.append(branch.strip())

    if author_email and author_email.strip():
        clauses.append("LOWER(c.author_email) = LOWER(?)")
        params.append(author_email.strip())

    if file_path and file_path.strip():
        norm_path = _normalize_filter_path(file_path)
        if norm_path.endswith("/"):
            clauses.append(
                "EXISTS (SELECT 1 FROM commit_files cf WHERE cf.commit_sha = c.sha "
                "AND (substr(cf.path, 1, ?) = ? OR substr(cf.old_path, 1, ?) = ?))"
            )
            params.extend([len(norm_path), norm_path, len(norm_path), norm_path])
        else:
            clauses.append(
                "EXISTS (SELECT 1 FROM commit_files cf WHERE cf.commit_sha = c.sha "
                "AND (cf.path = ? OR cf.old_path = ?))"
            )
            params.extend([norm_path, norm_path])

    if matched_shas is not None:
        ordered_shas = sorted(matched_shas)
        placeholders = ",".join("?" for _ in ordered_shas)
        clauses.append(f"c.sha IN ({placeholders})")
        params.extend(ordered_shas)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db.connect() as conn:
        if lower_bound is not None or upper_bound is not None:
            rows = conn.execute(
                f"SELECT c.* FROM commits c {where_sql} ORDER BY c.row_index ASC",
                params,
            ).fetchall()
            filtered_rows = []
            for row in rows:
                commit_dt = _parse_commit_datetime(row["author_date"])
                if commit_dt is None:
                    continue
                if lower_bound is not None and commit_dt < lower_bound:
                    continue
                if upper_bound is not None and commit_dt > upper_bound:
                    continue
                filtered_rows.append(row)
            total = len(filtered_rows)
            page_rows = filtered_rows[offset : offset + limit]
        else:
            total = conn.execute(
                f"SELECT COUNT(*) FROM commits c {where_sql}", params
            ).fetchone()[0]
            page_rows = conn.execute(
                f"SELECT c.* FROM commits c {where_sql} ORDER BY c.row_index ASC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()

        parents_by_sha: dict[str, list[str]] = {}
        if page_rows:
            page_shas = [row["sha"] for row in page_rows]
            placeholders = ",".join("?" for _ in page_shas)
            parent_rows = conn.execute(
                f"""
                SELECT commit_sha, parent_sha
                FROM commit_parents
                WHERE commit_sha IN ({placeholders})
                ORDER BY commit_sha, parent_order
                """,
                page_shas,
            ).fetchall()
            for pr in parent_rows:
                parents_by_sha.setdefault(pr["commit_sha"], []).append(pr["parent_sha"])

    items = [
        row_to_commit_summary(row, parents_by_sha.get(row["sha"], []))
        for row in page_rows
    ]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
        "branches": branches_facet,
        "authors": authors_facet,
    }


@router.get("/commits/{sha}")
async def get_commit_detail(
    sha: str,
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Return full commit details, parents, branches, and changed file stats."""
    cleaned = sha.strip()
    if not _HEX_SHA_RE.fullmatch(cleaned):
        raise HTTPException(status_code=404, detail=f"Commit {sha!r} not found.")

    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM commits WHERE LOWER(sha) = LOWER(?)",
            (cleaned,),
        ).fetchone()
        if row is None and len(cleaned) < 40:
            matches = conn.execute(
                "SELECT * FROM commits WHERE LOWER(sha) LIKE ? LIMIT 2",
                (f"{cleaned.lower()}%",),
            ).fetchall()
            if len(matches) > 1:
                raise HTTPException(
                    status_code=409,
                    detail=f"Ambiguous commit SHA prefix: {sha!r}",
                )
            if len(matches) == 1:
                row = matches[0]

        if row is None:
            raise HTTPException(status_code=404, detail=f"Commit {sha!r} not found.")

        full_sha = row["sha"]
        parent_rows = conn.execute(
            """
            SELECT parent_sha
            FROM commit_parents
            WHERE commit_sha = ?
            ORDER BY parent_order
            """,
            (full_sha,),
        ).fetchall()
        file_rows = conn.execute(
            """
            SELECT path, old_path, status, additions, deletions
            FROM commit_files
            WHERE commit_sha = ?
            ORDER BY path ASC
            """,
            (full_sha,),
        ).fetchall()

    result = row_to_commit_summary(row, [pr["parent_sha"] for pr in parent_rows])
    result["changed_files"] = [
        {
            "path": fr["path"],
            "old_path": fr["old_path"],
            "status": fr["status"],
            "additions": fr["additions"],
            "deletions": fr["deletions"],
        }
        for fr in file_rows
    ]
    return result


@router.get("/ranges/resolve")
async def resolve_range_endpoint(
    start: str = Query(..., min_length=1),
    end: str = Query(..., min_length=1),
    db_and_bare: tuple[RepoDatabase, Path] = Depends(get_repo_db_and_bare),
) -> dict[str, Any]:
    """Resolve linear or two-sided divergent range between ``start`` and ``end`` commits."""
    db, bare_dir = db_and_bare
    try:
        return resolve_commit_range(bare_dir, db, start, end)
    except InvalidGitRefError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CommitNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
