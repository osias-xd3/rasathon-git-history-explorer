"""Default-branch module dependency graph endpoint."""

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends

from app.routers import get_repo_db
from app.storage.db import RepoDatabase

router = APIRouter(prefix="/api/repos/{repo_id}", tags=["dependencies"])


@router.get("/dependencies")
async def get_dependencies(
    repo_id: str,
    granularity: Literal["submodule", "top_level"] = "submodule",
    db: RepoDatabase = Depends(get_repo_db),
) -> dict[str, Any]:
    """Return modules, file memberships, and import dependency edges at the requested granularity."""
    with db.connect() as conn:
        mod_rows = conn.execute(
            """
            SELECT id, granularity, name, parsing_mode, parser_engine, file_count
            FROM modules
            WHERE granularity = ?
            ORDER BY id ASC
            """,
            (granularity,),
        ).fetchall()
        file_rows = conn.execute(
            """
            SELECT module_id, granularity, path, language, parser_engine, symbols_json
            FROM module_files
            WHERE granularity = ?
            ORDER BY path ASC
            """,
            (granularity,),
        ).fetchall()
        dep_rows = conn.execute(
            """
            SELECT source_module, target_module, granularity, weight, evidence_json
            FROM module_dependencies
            WHERE granularity = ?
            ORDER BY source_module ASC, target_module ASC
            """,
            (granularity,),
        ).fetchall()

    return {
        "repo_id": repo_id,
        "granularity": granularity,
        "modules": [
            {
                "id": row["id"],
                "granularity": row["granularity"],
                "name": row["name"],
                "parsing_mode": row["parsing_mode"],
                "parser_engine": row["parser_engine"],
                "file_count": row["file_count"],
            }
            for row in mod_rows
        ],
        "module_files": [
            {
                "module_id": row["module_id"],
                "granularity": row["granularity"],
                "path": row["path"],
                "language": row["language"],
                "parser_engine": row["parser_engine"],
                "symbols": json.loads(row["symbols_json"] or "[]"),
            }
            for row in file_rows
        ],
        "dependencies": [
            {
                "source_module": row["source_module"],
                "target_module": row["target_module"],
                "weight": row["weight"],
                "evidence": json.loads(row["evidence_json"] or "[]"),
            }
            for row in dep_rows
        ],
    }
