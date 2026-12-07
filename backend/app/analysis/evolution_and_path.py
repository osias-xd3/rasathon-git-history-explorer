"""Branch comparison, module evolution, file provenance timelines, and cycle-safe learning paths."""

from collections import defaultdict
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import Any, Literal

from app.analysis.code_health import _parse_iso_dt, _pick_latest_iso, _resolve_module_id
from app.ingestion.git_extractor import (
    CommitNotFoundError,
    InvalidGitRefError,
    _diff_range_files,
    _hydrate_commits,
    _parse_numstat_z,
    _ref_exists,
    _rev_list_shas,
    _run_git,
)
from app.storage.db import RepoDatabase

LearningOrder = Literal["entrypoint_first", "bottom_up"]
Granularity = Literal["submodule", "top_level"]

_ENTRYPOINT_EXACT_NAMES = frozenset({"__main__.py", "App.java", "Main.java"})
_ENTRYPOINT_STEMS = frozenset({"main", "app", "server", "index", "cli"})
_TEST_FILE_RE = re.compile(r"(?:^test_|\.(?:test|spec)\.[^.]+$|_test\.[^.]+$)", re.IGNORECASE)


def _validate_branch_name(branch: str) -> str:
    cleaned = branch.strip() if isinstance(branch, str) else ""
    if (
        not cleaned
        or cleaned.startswith("-")
        or cleaned.endswith("/")
        or ".." in cleaned
        or "@{" in cleaned
        or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
    ):
        raise InvalidGitRefError(f"Invalid branch reference: {branch!r}")
    return cleaned


def _normalize_repo_file_path(file_path: str) -> str:
    if not isinstance(file_path, str):
        raise InvalidGitRefError(f"Invalid file path: {file_path!r}")
    cleaned = file_path.strip().replace("\\", "/")
    if any(ord(ch) < 32 for ch in cleaned):
        raise InvalidGitRefError(f"Invalid file path: {file_path!r}")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    if not cleaned or cleaned.startswith("-"):
        raise InvalidGitRefError(f"Invalid file path: {file_path!r}")
    parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InvalidGitRefError(f"Invalid file path: {file_path!r}")
    return cleaned


def _load_module_lookup(
    db: RepoDatabase,
    granularity: Granularity = "submodule",
) -> tuple[dict[str, str], dict[str, str], list[str], set[str]]:
    with db.connect() as conn:
        mod_rows = conn.execute(
            "SELECT id, name FROM modules WHERE granularity = ?",
            (granularity,),
        ).fetchall()
        mod_file_rows = conn.execute(
            "SELECT module_id, path FROM module_files WHERE granularity = ?",
            (granularity,),
        ).fetchall()

    path_to_module = {row["path"]: row["module_id"] for row in mod_file_rows}
    module_names = {row["id"]: (row["name"] or row["id"]) for row in mod_rows}
    known_modules = set(module_names.keys()) | set(path_to_module.values())
    sorted_prefixes = sorted(
        (m for m in known_modules if m and m != "(root)"),
        key=len,
        reverse=True,
    )
    return path_to_module, module_names, sorted_prefixes, known_modules


def _resolve_branch_commit(bare_dir: Path, branch: str) -> str:
    for candidate in (f"refs/heads/{branch}^{{commit}}", f"{branch}^{{commit}}"):
        res = _run_git(bare_dir, ["rev-parse", "--verify", "--quiet", candidate], check=False)
        if res.returncode == 0:
            sha = res.stdout.decode("ascii", errors="replace").strip()
            if sha:
                return sha
    raise CommitNotFoundError(f"Branch not found: {branch!r}")


def compare_branches(
    bare_dir: Path,
    db: RepoDatabase,
    base_branch: str,
    target_branch: str,
) -> dict[str, Any]:
    """Compare ``base_branch`` and ``target_branch`` using merge-base, ahead/behind, and diff stats."""
    bare_dir = Path(bare_dir)
    base_clean = _validate_branch_name(base_branch)
    target_clean = _validate_branch_name(target_branch)

    with db.connect() as conn:
        branch_rows = conn.execute("SELECT name, head_sha FROM branches").fetchall()
    known_branches = {row["name"]: row["head_sha"] for row in branch_rows}
    if known_branches:
        if base_clean not in known_branches:
            raise CommitNotFoundError(f"Branch not found: {base_clean!r}")
        if target_clean not in known_branches:
            raise CommitNotFoundError(f"Branch not found: {target_clean!r}")

    base_sha = _resolve_branch_commit(bare_dir, base_clean)
    target_sha = _resolve_branch_commit(bare_dir, target_clean)

    merge_base: str | None = None
    mb_res = _run_git(bare_dir, ["merge-base", base_sha, target_sha], check=False)
    if mb_res.returncode == 0:
        lines = [
            line.strip()
            for line in mb_res.stdout.decode("ascii", errors="replace").splitlines()
            if line.strip()
        ]
        if lines:
            merge_base = lines[0]

    if base_sha == target_sha:
        ahead_shas: list[str] = []
        behind_shas: list[str] = []
        raw_diff_files: list[dict[str, Any]] = []
    else:
        ahead_shas = _rev_list_shas(bare_dir, f"{base_sha}..{target_sha}")
        behind_shas = _rev_list_shas(bare_dir, f"{target_sha}..{base_sha}")
        diff_anchor = merge_base if merge_base is not None else base_sha
        raw_diff_files = _diff_range_files(bare_dir, [diff_anchor, target_sha])

    ahead_commits = _hydrate_commits(bare_dir, db, ahead_shas)
    behind_commits = _hydrate_commits(bare_dir, db, behind_shas)

    path_to_module, module_names, sorted_prefixes, known_modules = _load_module_lookup(
        db, "submodule"
    )
    module_stats: dict[str, dict[str, Any]] = {}
    diff_files: list[dict[str, Any]] = []
    total_additions = 0
    total_deletions = 0

    for item in raw_diff_files:
        path = item["path"]
        additions = int(item.get("additions") or 0)
        deletions = int(item.get("deletions") or 0)
        total_additions += additions
        total_deletions += deletions

        mod_id = _resolve_module_id(path, path_to_module, sorted_prefixes, known_modules)
        diff_files.append({**item, "module_id": mod_id})

        bucket = module_stats.setdefault(
            mod_id,
            {
                "module_id": mod_id,
                "module_name": module_names.get(mod_id, mod_id),
                "file_count": 0,
                "additions": 0,
                "deletions": 0,
            },
        )
        bucket["file_count"] += 1
        bucket["additions"] += additions
        bucket["deletions"] += deletions

    touched_modules = sorted(
        module_stats.values(),
        key=lambda m: (-m["file_count"], -(m["additions"] + m["deletions"]), m["module_id"]),
    )

    return {
        "base_branch": base_clean,
        "target_branch": target_clean,
        "base_sha": base_sha,
        "target_sha": target_sha,
        "merge_base": merge_base,
        "ahead_count": len(ahead_commits),
        "behind_count": len(behind_commits),
        "ahead_commits": ahead_commits,
        "behind_commits": behind_commits,
        "diff_files": diff_files,
        "diff_stats": {
            "files_changed": len(diff_files),
            "additions": total_additions,
            "deletions": total_deletions,
        },
        "touched_modules": touched_modules,
    }


def get_module_evolution(
    db: RepoDatabase,
    module_id: str,
    granularity: Granularity = "submodule",
) -> dict[str, Any]:
    """Return chronological commits, per-commit churn, and contributors for ``module_id``."""
    if granularity not in ("submodule", "top_level"):
        raise ValueError(f"Unsupported granularity: {granularity!r}")

    with db.connect() as conn:
        mod_row = conn.execute(
            "SELECT id, name, file_count FROM modules WHERE id = ? AND granularity = ?",
            (module_id, granularity),
        ).fetchone()
        if mod_row is None:
            raise LookupError(f"Module not found: {module_id!r} ({granularity})")

        file_rows = conn.execute(
            "SELECT path FROM module_files WHERE module_id = ? AND granularity = ? ORDER BY path ASC",
            (module_id, granularity),
        ).fetchall()
        commit_rows = conn.execute(
            """
            SELECT sha, author_name, author_email, author_date, committer_date, subject, row_index, branches_json
            FROM commits
            """
        ).fetchall()
        commit_file_rows = conn.execute(
            "SELECT commit_sha, path, old_path, status, additions, deletions FROM commit_files"
        ).fetchall()

    current_files = [row["path"] for row in file_rows]
    exact_paths = set(current_files)
    path_to_module, _, sorted_prefixes, known_modules = _load_module_lookup(
        db, granularity
    )
    commits_by_sha = {row["sha"]: row for row in commit_rows}

    def _belongs_to_module(path: str | None) -> bool:
        if not path:
            return False
        if path in exact_paths:
            return True
        return (
            _resolve_module_id(path, path_to_module, sorted_prefixes, known_modules)
            == module_id
        )

    per_commit_files: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cf in commit_file_rows:
        if _belongs_to_module(cf["path"]) or _belongs_to_module(cf["old_path"]):
            per_commit_files[cf["commit_sha"]].append(
                {
                    "path": cf["path"],
                    "old_path": cf["old_path"],
                    "status": cf["status"],
                    "additions": int(cf["additions"] or 0),
                    "deletions": int(cf["deletions"] or 0),
                }
            )

    timeline: list[dict[str, Any]] = []
    contributor_map: dict[str, dict[str, Any]] = {}
    total_additions = 0
    total_deletions = 0

    for sha, files in per_commit_files.items():
        commit = commits_by_sha.get(sha)
        if commit is None:
            continue
        add = sum(f["additions"] for f in files)
        dele = sum(f["deletions"] for f in files)
        total_additions += add
        total_deletions += dele

        email = str(commit["author_email"] or "").strip().lower() or "unknown"
        name = str(commit["author_name"] or "").strip() or email
        author_date = commit["author_date"] or commit["committer_date"] or ""
        try:
            branches = json.loads(commit["branches_json"] or "[]")
            if not isinstance(branches, list):
                branches = []
        except json.JSONDecodeError:
            branches = []

        timeline.append(
            {
                "sha": sha,
                "subject": commit["subject"],
                "author_name": name,
                "author_email": email,
                "author_date": author_date,
                "committer_date": commit["committer_date"] or "",
                "branches": branches,
                "additions": add,
                "deletions": dele,
                "total_churn": add + dele,
                "files": sorted(files, key=lambda f: f["path"]),
                "_row_index": int(commit["row_index"] or 0),
            }
        )

        contrib = contributor_map.setdefault(
            email,
            {
                "author_name": name,
                "author_email": email,
                "commits": 0,
                "lines_touched": 0,
            },
        )
        contrib["commits"] += 1
        contrib["lines_touched"] += add + dele

    def _chrono_key(entry: dict[str, Any]) -> tuple[float, int, str]:
        dt = _parse_iso_dt(entry["author_date"]) or _parse_iso_dt(entry["committer_date"])
        ts = dt.timestamp() if dt is not None else 0.0
        return (ts, -entry["_row_index"], entry["sha"])

    timeline.sort(key=_chrono_key)
    for entry in timeline:
        entry.pop("_row_index", None)

    contributors = sorted(
        contributor_map.values(),
        key=lambda c: (-c["commits"], -c["lines_touched"], c["author_email"]),
    )

    return {
        "module_id": mod_row["id"],
        "module_name": mod_row["name"] or mod_row["id"],
        "granularity": granularity,
        "file_count": int(mod_row["file_count"] or len(current_files)),
        "current_files": current_files,
        "summary": {
            "total_commits": len(timeline),
            "total_additions": total_additions,
            "total_deletions": total_deletions,
            "total_churn": total_additions + total_deletions,
            "first_commit_at": timeline[0]["author_date"] if timeline else None,
            "last_commit_at": timeline[-1]["author_date"] if timeline else None,
        },
        "contributors": contributors,
        "timeline": timeline,
    }


def _parse_follow_log(raw_output: bytes) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for chunk in raw_output.split(b"\x1e"):
        if not chunk:
            continue
        nul_pos = chunk.find(b"\x00")
        if nul_pos == -1:
            header_b = chunk.rstrip(b"\r\n")
            numstat_b = b""
        else:
            header_b = chunk[:nul_pos]
            numstat_b = chunk[nul_pos + 1 :].lstrip(b"\r\n")

        fields = header_b.decode("utf-8", errors="replace").split("\x1f")
        if len(fields) < 7:
            continue
        sha = fields[0].strip()
        if not sha:
            continue
        parents = [p for p in fields[1].strip().split(" ") if p]
        author_name = fields[2].strip()
        author_email = fields[3].strip().lower()
        author_date = fields[4].strip()
        committer_date = fields[5].strip()
        subject = "\x1f".join(fields[6:]).rstrip("\r\n")

        numstat_entries = _parse_numstat_z(numstat_b)
        additions = sum(e[0] for e in numstat_entries)
        deletions = sum(e[1] for e in numstat_entries)

        old_path: str | None = None
        entry_path: str | None = None
        for _, _, cand_old, cand_new in numstat_entries:
            if entry_path is None:
                entry_path = cand_new
            if cand_old is not None:
                old_path = cand_old
                entry_path = cand_new
                break

        records.append(
            {
                "sha": sha,
                "parents": parents,
                "author_name": author_name,
                "author_email": author_email,
                "author_date": author_date,
                "committer_date": committer_date,
                "subject": subject,
                "path": entry_path,
                "old_path": old_path,
                "additions": additions,
                "deletions": deletions,
                "total_churn": additions + deletions,
            }
        )
    return records


def get_file_timeline(
    bare_dir: Path,
    db: RepoDatabase,
    file_path: str,
) -> dict[str, Any]:
    """Trace file provenance, renames, and per-commit churn via ``git log --follow``."""
    bare_dir = Path(bare_dir)
    norm_path = _normalize_repo_file_path(file_path)

    mailmap_args: list[str] = []
    if _ref_exists(bare_dir, "HEAD"):
        mailmap_args = ["-c", "mailmap.blob=HEAD:.mailmap"]

    log_fmt = "--format=%x1e%H%x1f%P%x1f%aN%x1f%aE%x1f%aI%x1f%cI%x1f%s"

    def _run_follow(rev: str | None) -> list[dict[str, Any]]:
        args = [
            *mailmap_args,
            "-c",
            "core.quotePath=false",
            "log",
            "--follow",
            "--use-mailmap",
            "-M",
            "-z",
            "--numstat",
            log_fmt,
        ]
        if rev:
            args.append(rev)
        args.extend(["--", norm_path])
        res = _run_git(bare_dir, args, check=False)
        if res.returncode != 0:
            return []
        return _parse_follow_log(res.stdout)

    records = _run_follow("HEAD" if _ref_exists(bare_dir, "HEAD") else None)
    if not records:
        with db.connect() as conn:
            branch_rows = conn.execute(
                "SELECT name, head_sha FROM branches ORDER BY is_default DESC, name ASC"
            ).fetchall()
        for b in branch_rows:
            head_sha = b["head_sha"] or f"refs/heads/{b['name']}"
            records = _run_follow(head_sha)
            if records:
                break

    if not records:
        raise CommitNotFoundError(f"No history found for file: {norm_path!r}")

    # git log outputs newest-to-oldest; reverse to chronological oldest-to-newest
    timeline = list(reversed(records))

    rename_history: list[dict[str, Any]] = []
    contributor_map: dict[str, dict[str, Any]] = {}
    total_additions = 0
    total_deletions = 0

    for idx, entry in enumerate(timeline):
        if not entry["path"]:
            entry["path"] = norm_path
        if entry["old_path"] is not None and entry["old_path"] != entry["path"]:
            entry["status"] = "R"
            rename_history.append(
                {
                    "sha": entry["sha"],
                    "author_date": entry["author_date"],
                    "subject": entry["subject"],
                    "old_path": entry["old_path"],
                    "new_path": entry["path"],
                }
            )
        elif idx == 0:
            entry["status"] = "A"
        else:
            entry["status"] = "M"

        total_additions += entry["additions"]
        total_deletions += entry["deletions"]
        email = entry["author_email"] or "unknown"
        name = entry["author_name"] or email
        contrib = contributor_map.setdefault(
            email,
            {
                "author_name": name,
                "author_email": email,
                "commits": 0,
                "additions": 0,
                "deletions": 0,
                "lines_touched": 0,
            },
        )
        contrib["commits"] += 1
        contrib["additions"] += entry["additions"]
        contrib["deletions"] += entry["deletions"]
        contrib["lines_touched"] += entry["total_churn"]

    earliest = timeline[0]
    initial_path = earliest["path"]
    first_introduced = {
        "sha": earliest["sha"],
        "subject": earliest["subject"],
        "author_name": earliest["author_name"],
        "author_email": earliest["author_email"],
        "author_date": earliest["author_date"],
        "path": initial_path,
        "old_path": initial_path if initial_path != norm_path else None,
        "current_path": norm_path,
    }

    path_to_module, _, sorted_prefixes, known_modules = _load_module_lookup(db, "submodule")
    module_id = _resolve_module_id(norm_path, path_to_module, sorted_prefixes, known_modules)
    contributors = sorted(
        contributor_map.values(),
        key=lambda c: (-c["commits"], -c["lines_touched"], c["author_email"]),
    )

    return {
        "file_path": norm_path,
        "module_id": module_id,
        "first_introduced": first_introduced,
        "rename_history": rename_history,
        "contributors": contributors,
        "summary": {
            "total_commits": len(timeline),
            "total_additions": total_additions,
            "total_deletions": total_deletions,
            "total_churn": total_additions + total_deletions,
            "rename_count": len(rename_history),
        },
        "timeline": timeline,
    }


def _detect_package_json_entrypoints(
    module_files: list[dict[str, Any]],
    text_by_path: dict[str, str],
) -> set[str]:
    """Detect package.json files with ``main`` or ``bin`` fields and their target paths."""
    detected: set[str] = set()
    known_paths = {mf["path"] for mf in module_files}
    for mf in module_files:
        path = mf["path"]
        if PurePosixPath(path).name != "package.json":
            continue
        raw = text_by_path.get(path)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue

        targets: list[str] = []
        main_val = data.get("main")
        if isinstance(main_val, str) and main_val.strip():
            targets.append(main_val.strip())
        bin_val = data.get("bin")
        if isinstance(bin_val, str) and bin_val.strip():
            targets.append(bin_val.strip())
        elif isinstance(bin_val, dict):
            for val in bin_val.values():
                if isinstance(val, str) and val.strip():
                    targets.append(val.strip())

        if not targets:
            continue

        detected.add(path)
        pkg_dir = posixpath.dirname(path)
        for rel_target in targets:
            joined = posixpath.normpath(
                posixpath.join(pkg_dir, rel_target) if pkg_dir else rel_target
            ).lstrip("./")
            if joined in known_paths:
                detected.add(joined)
    return detected


def _is_entrypoint_filename(path: str) -> bool:
    name = PurePosixPath(path).name
    if _TEST_FILE_RE.search(name):
        return False
    if name in _ENTRYPOINT_EXACT_NAMES:
        return True
    stem = PurePosixPath(name).stem.lower()
    return stem in _ENTRYPOINT_STEMS


def compute_learning_path(
    db: RepoDatabase,
    granularity: Granularity = "submodule",
    order: LearningOrder = "entrypoint_first",
    *,
    modules_override: list[dict[str, Any]] | None = None,
    module_files_override: list[dict[str, Any]] | None = None,
    dependencies_override: list[dict[str, Any]] | None = None,
    blobs_override: dict[str, bytes] | None = None,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """Compute a deterministic, cycle-safe learning order over repository modules."""
    if granularity not in ("submodule", "top_level"):
        raise ValueError(f"Unsupported granularity: {granularity!r}")
    if order not in ("entrypoint_first", "bottom_up"):
        raise ValueError(f"Unsupported learning path order: {order!r}")

    with db.connect() as conn:
        mod_rows = (
            list(modules_override)
            if modules_override is not None
            else [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, file_count FROM modules WHERE granularity = ?",
                    (granularity,),
                ).fetchall()
            ]
        )
        mf_rows = (
            list(module_files_override)
            if module_files_override is not None
            else [
                dict(r)
                for r in conn.execute(
                    "SELECT module_id, path FROM module_files WHERE granularity = ?",
                    (granularity,),
                ).fetchall()
            ]
        )
        dep_rows = (
            list(dependencies_override)
            if dependencies_override is not None
            else [
                dict(r)
                for r in conn.execute(
                    "SELECT source_module, target_module, weight FROM module_dependencies WHERE granularity = ?",
                    (granularity,),
                ).fetchall()
            ]
        )
        own_rows = conn.execute(
            """
            SELECT scope_id, author_email, author_name, commits, lines_touched
            FROM ownership_stats
            WHERE scope_type = 'module'
            """
        ).fetchall()
        commit_rows = conn.execute(
            """
            SELECT sha, author_name, author_email, author_date, committer_date, subject, row_index
            FROM commits
            """
        ).fetchall()
        commit_file_rows = conn.execute(
            "SELECT commit_sha, path, additions, deletions FROM commit_files"
        ).fetchall()

        pkg_paths = [
            mf["path"] for mf in mf_rows if PurePosixPath(mf["path"]).name == "package.json"
        ]
        text_by_path: dict[str, str] = {}
        if pkg_paths:
            if blobs_override is not None:
                for p in pkg_paths:
                    blob = blobs_override.get(p)
                    if blob is not None:
                        text_by_path[p] = blob.decode("utf-8", errors="replace")
            else:
                placeholders = ",".join("?" for _ in pkg_paths)
                fts_rows = conn.execute(
                    f"SELECT path, content_preview FROM fts_files WHERE path IN ({placeholders})",
                    pkg_paths,
                ).fetchall()
                text_by_path = {r["path"]: (r["content_preview"] or "") for r in fts_rows}

    if not mod_rows:
        if persist:
            with db.connect() as conn:
                conn.execute(
                    "DELETE FROM learning_path WHERE granularity = ? AND order_mode = ?",
                    (granularity, order),
                )
        return []

    module_ids = sorted({m["id"] for m in mod_rows})
    module_set = set(module_ids)
    module_names = {m["id"]: (m.get("name") or m["id"]) for m in mod_rows}
    module_file_counts = {m["id"]: int(m.get("file_count") or 0) for m in mod_rows}

    files_by_module: dict[str, list[str]] = defaultdict(list)
    path_to_module: dict[str, str] = {}
    for mf in mf_rows:
        mod_id = mf["module_id"]
        path = mf["path"]
        if mod_id in module_set:
            files_by_module[mod_id].append(path)
            path_to_module[path] = mod_id

    pkg_entrypoints = _detect_package_json_entrypoints(mf_rows, text_by_path)

    entrypoint_files_by_mod: dict[str, list[str]] = {}
    for mod_id in module_ids:
        matched = sorted(
            p
            for p in files_by_module.get(mod_id, [])
            if _is_entrypoint_filename(p) or p in pkg_entrypoints
        )
        entrypoint_files_by_mod[mod_id] = matched

    outgoing: dict[str, set[str]] = {m: set() for m in module_ids}
    incoming: dict[str, set[str]] = {m: set() for m in module_ids}
    for dep in dep_rows:
        src = dep["source_module"]
        dst = dep["target_module"]
        if src in module_set and dst in module_set and src != dst:
            outgoing[src].add(dst)
            incoming[dst].add(src)

    # Higher score = stronger entrypoint signal (explicit files beat unreferenced orchestrators).
    entrypoint_score: dict[str, int] = {}
    for mod_id in module_ids:
        explicit_count = len(entrypoint_files_by_mod[mod_id])
        orchestrator_bonus = 1 if (len(incoming[mod_id]) == 0 and len(outgoing[mod_id]) > 0) else 0
        entrypoint_score[mod_id] = explicit_count * 10 + orchestrator_bonus

    remaining = set(module_ids)
    ordered_ids: list[str] = []

    if order == "entrypoint_first":
        rem_in_deg = {m: len(incoming[m]) for m in module_ids}
        while remaining:
            zero_in = [m for m in remaining if rem_in_deg[m] == 0]
            zero_in_with_ep = [m for m in zero_in if entrypoint_score[m] > 0]
            remaining_explicit_eps = [
                m for m in remaining if entrypoint_files_by_mod[m]
            ]
            if zero_in_with_ep:
                chosen = min(
                    zero_in_with_ep,
                    key=lambda m: (-entrypoint_score[m], -len(outgoing[m]), m),
                )
            elif remaining_explicit_eps:
                chosen = min(
                    remaining_explicit_eps,
                    key=lambda m: (
                        rem_in_deg[m],
                        -entrypoint_score[m],
                        -len(outgoing[m]),
                        m,
                    ),
                )
            elif zero_in:
                chosen = min(
                    zero_in,
                    key=lambda m: (
                        -int(bool(incoming[m] or outgoing[m])),
                        -entrypoint_score[m],
                        -len(outgoing[m]),
                        m,
                    ),
                )
            else:
                chosen = min(
                    remaining,
                    key=lambda m: (
                        -entrypoint_score[m],
                        rem_in_deg[m],
                        -len(outgoing[m]),
                        m,
                    ),
                )
            ordered_ids.append(chosen)
            remaining.remove(chosen)
            for dst in outgoing[chosen]:
                if dst in remaining:
                    rem_in_deg[dst] -= 1
    else:
        rem_out_deg = {m: len(outgoing[m]) for m in module_ids}
        while remaining:
            zero_out = [m for m in remaining if rem_out_deg[m] == 0]
            if zero_out:
                chosen = min(
                    zero_out,
                    key=lambda m: (entrypoint_score[m], -len(incoming[m]), m),
                )
            else:
                chosen = min(
                    remaining,
                    key=lambda m: (rem_out_deg[m], -len(incoming[m]), entrypoint_score[m], m),
                )
            ordered_ids.append(chosen)
            remaining.remove(chosen)
            for src in incoming[chosen]:
                if src in remaining:
                    rem_out_deg[src] -= 1

    # Primary owner lookup (prefer ownership_stats for submodule, fallback to commit_files)
    owner_by_mod: dict[str, dict[str, Any]] = {}
    if granularity == "submodule" and own_rows:
        by_mod_own: dict[str, list[Any]] = defaultdict(list)
        for row in own_rows:
            by_mod_own[row["scope_id"]].append(row)
        for mod_id, rows in by_mod_own.items():
            total_c = sum(int(r["commits"] or 0) for r in rows)
            top = max(rows, key=lambda r: (int(r["commits"] or 0), int(r["lines_touched"] or 0)))
            c_count = int(top["commits"] or 0)
            owner_by_mod[mod_id] = {
                "author_name": top["author_name"] or top["author_email"],
                "author_email": top["author_email"],
                "commits": c_count,
                "commit_share": round(c_count / total_c, 4) if total_c > 0 else 0.0,
            }

    # Milestone commits & fallback owner stats per module
    sorted_prefixes = sorted((m for m in module_set if m != "(root)"), key=len, reverse=True)
    commits_by_sha = {row["sha"]: row for row in commit_rows}
    mod_commit_churn: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    mod_author_commits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    author_latest_name: dict[str, tuple[str, str]] = {}

    for cf in commit_file_rows:
        sha = cf["commit_sha"]
        path = cf["path"]
        commit = commits_by_sha.get(sha)
        if commit is None or not path:
            continue
        mod_id = _resolve_module_id(path, path_to_module, sorted_prefixes, module_set)
        if mod_id not in module_set:
            continue
        churn = int(cf["additions"] or 0) + int(cf["deletions"] or 0)
        mod_commit_churn[mod_id][sha] += churn

        email = str(commit["author_email"] or "").strip().lower() or "unknown"
        name = str(commit["author_name"] or "").strip() or email
        date_iso = commit["author_date"] or commit["committer_date"] or ""
        prev = author_latest_name.get(email)
        if prev is None or _pick_latest_iso(prev[0], date_iso) == date_iso:
            author_latest_name[email] = (date_iso, name)
        mod_author_commits[mod_id][email].add(sha)

    steps: list[dict[str, Any]] = []
    persist_rows: list[tuple[str, str, int, str, str]] = []

    for idx, mod_id in enumerate(ordered_ids, start=1):
        ep_files = entrypoint_files_by_mod[mod_id]
        deps = sorted(outgoing[mod_id])
        dependents = sorted(incoming[mod_id])
        file_count = module_file_counts.get(mod_id) or len(files_by_module.get(mod_id, []))

        primary_owner = owner_by_mod.get(mod_id)
        if primary_owner is None and mod_author_commits.get(mod_id):
            author_counts = {
                em: len(shas) for em, shas in mod_author_commits[mod_id].items()
            }
            total_c = sum(author_counts.values())
            top_email, top_count = max(
                author_counts.items(), key=lambda kv: (kv[1], kv[0])
            )
            primary_owner = {
                "author_name": author_latest_name.get(top_email, ("", top_email))[1],
                "author_email": top_email,
                "commits": top_count,
                "commit_share": round(top_count / total_c, 4) if total_c > 0 else 0.0,
            }

        # Select up to 3 milestone commits: earliest, highest-churn, and latest
        touched_shas = list(mod_commit_churn.get(mod_id, {}).keys())
        milestone_commits: list[dict[str, Any]] = []
        if touched_shas:
            def _dt_key(s: str) -> tuple[float, int, str]:
                c = commits_by_sha[s]
                dt = _parse_iso_dt(c["author_date"]) or _parse_iso_dt(c["committer_date"])
                return (dt.timestamp() if dt is not None else 0.0, -int(c["row_index"] or 0), s)

            chrono_shas = sorted(touched_shas, key=_dt_key)
            first_sha = chrono_shas[0]
            peak_sha = max(
                touched_shas,
                key=lambda s: (mod_commit_churn[mod_id][s], _dt_key(s)[0]),
            )
            latest_sha = chrono_shas[-1]
            chosen_shas: list[str] = []
            for candidate in (first_sha, peak_sha, latest_sha):
                if candidate not in chosen_shas:
                    chosen_shas.append(candidate)
            for s in chosen_shas:
                c = commits_by_sha[s]
                milestone_commits.append(
                    {
                        "sha": s,
                        "subject": c["subject"],
                        "author_name": c["author_name"],
                        "author_date": c["author_date"] or c["committer_date"] or "",
                    }
                )

        rationale_parts: list[str] = []
        if ep_files:
            rationale_parts.append(f"Detected entrypoint ({', '.join(ep_files[:2])}).")
        elif order == "bottom_up" and not deps:
            rationale_parts.append("Foundational leaf module with zero internal dependencies.")
        elif order == "entrypoint_first" and not dependents:
            rationale_parts.append("Top-level orchestrator with no internal dependents.")
        else:
            rationale_parts.append(
                f"Connects {len(dependents)} dependent(s) to {len(deps)} dependency(ies)."
            )
        if deps:
            rationale_parts.append(f"Imports {', '.join(deps[:3])}.")
        if dependents:
            rationale_parts.append(f"Used by {', '.join(dependents[:3])}.")
        rationale = " ".join(rationale_parts)

        steps.append(
            {
                "step_index": idx,
                "module_id": mod_id,
                "module_name": module_names.get(mod_id, mod_id),
                "granularity": granularity,
                "order_mode": order,
                "rationale": rationale,
                "is_entrypoint": bool(ep_files),
                "entrypoint_files": ep_files,
                "file_count": file_count,
                "primary_owner": primary_owner,
                "milestone_commits": milestone_commits,
                "depends_on": deps,
                "depended_by": dependents,
            }
        )
        persist_rows.append((granularity, order, idx, mod_id, rationale))

    if persist:
        with db.connect() as conn:
            conn.execute(
                "DELETE FROM learning_path WHERE granularity = ? AND order_mode = ?",
                (granularity, order),
            )
            conn.executemany(
                """
                INSERT INTO learning_path (granularity, order_mode, step_index, module_id, rationale)
                VALUES (?, ?, ?, ?, ?)
                """,
                persist_rows,
            )

    return steps
