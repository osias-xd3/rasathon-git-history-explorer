"""Code health analytics: file/module hotspots, co-change coupling, and single-owner areas."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from typing import Any

from app.storage.db import RepoDatabase

_WORKSPACE_ROOTS = frozenset({"packages", "apps", "services"})
_SINGLE_OWNER_LABEL = "Single-Owner Area"


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _pick_latest_iso(current: str, candidate: str) -> str:
    if not current:
        return candidate
    if not candidate:
        return current
    cur_dt = _parse_iso_dt(current)
    cand_dt = _parse_iso_dt(candidate)
    if cur_dt is not None and cand_dt is not None:
        return candidate if cand_dt >= cur_dt else current
    return max(current, candidate)


def _resolve_module_id(
    path: str,
    path_to_module: dict[str, str],
    sorted_prefixes: list[str],
    known_modules: set[str],
) -> str:
    exact = path_to_module.get(path)
    if exact:
        return exact

    for prefix in sorted_prefixes:
        if path == prefix or path.startswith(f"{prefix}/"):
            return prefix

    if "/" not in path:
        return "(root)"

    parts = path.split("/")
    top = parts[0]
    if len(parts) >= 3 and (
        top in _WORKSPACE_ROOTS or any(mod.startswith(f"{top}/") for mod in known_modules)
    ):
        return f"{top}/{parts[1]}"
    return top


def compute_code_health(
    db: RepoDatabase,
    bulk_commit_file_limit: int = 30,
    min_co_change_support: int = 2,
    min_owner_commits: int = 5,
    single_owner_threshold: float = 0.80,
    module_files_override: dict[str, str] | None = None,
    module_names_override: dict[str, str] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Compute hotspots, co-change pairs, and ownership stats, optionally persisting co_changes & ownership_stats."""
    with db.connect() as conn:
        repo_row = conn.execute("SELECT default_branch FROM repos LIMIT 1").fetchone()
        branch_rows = conn.execute(
            "SELECT name, head_sha, is_default FROM branches"
        ).fetchall()
        commit_rows = conn.execute(
            """
            SELECT sha, author_name, author_email, author_date, committer_date, file_count, branches_json
            FROM commits
            """
        ).fetchall()
        commit_file_rows = conn.execute(
            """
            SELECT commit_sha, path, additions, deletions
            FROM commit_files
            """
        ).fetchall()
        mod_rows = conn.execute(
            "SELECT id, name, file_count FROM modules WHERE granularity = 'submodule'"
        ).fetchall()
        mod_file_rows = conn.execute(
            "SELECT module_id, path FROM module_files WHERE granularity = 'submodule'"
        ).fetchall()

    default_branch_name = ""
    default_head_sha = ""
    for b in branch_rows:
        if b["is_default"]:
            default_branch_name = b["name"] or ""
            default_head_sha = b["head_sha"] or ""
            break
    if not default_branch_name and repo_row is not None:
        default_branch_name = repo_row["default_branch"] or ""

    path_to_module: dict[str, str] = (
        dict(module_files_override)
        if module_files_override is not None
        else {row["path"]: row["module_id"] for row in mod_file_rows}
    )
    module_names: dict[str, str] = (
        dict(module_names_override)
        if module_names_override is not None
        else {row["id"]: (row["name"] or row["id"]) for row in mod_rows}
    )
    module_head_file_counts: dict[str, int] = {
        row["id"]: int(row["file_count"] or 0) for row in mod_rows
    }
    if not module_head_file_counts and path_to_module:
        counts_tmp: dict[str, int] = defaultdict(int)
        for mod_id in path_to_module.values():
            counts_tmp[mod_id] += 1
        module_head_file_counts = dict(counts_tmp)

    known_modules = set(module_names.keys()) | set(path_to_module.values())
    sorted_prefixes = sorted(
        (m for m in known_modules if m and m != "(root)"),
        key=len,
        reverse=True,
    )
    head_files = set(path_to_module.keys())

    commits_by_sha: dict[str, dict[str, Any]] = {}
    commit_dts: dict[str, datetime] = {}
    for row in commit_rows:
        sha = row["sha"]
        raw_date = row["author_date"] or row["committer_date"] or ""
        dt = _parse_iso_dt(raw_date) or _parse_iso_dt(row["committer_date"])
        if dt is not None:
            commit_dts[sha] = dt
        try:
            branches = json.loads(row["branches_json"] or "[]")
            if not isinstance(branches, list):
                branches = []
        except json.JSONDecodeError:
            branches = []
        author_email = str(row["author_email"] or "").strip().lower() or "unknown"
        author_name = str(row["author_name"] or "").strip() or author_email
        commits_by_sha[sha] = {
            "sha": sha,
            "author_email": author_email,
            "author_name": author_name,
            "date_iso": raw_date,
            "dt": dt,
            "file_count": int(row["file_count"] or 0),
            "branches": set(str(b) for b in branches),
        }

    head_dt: datetime | None = None
    if default_head_sha and default_head_sha in commit_dts:
        head_dt = commit_dts[default_head_sha]
    elif commit_dts:
        head_dt = max(commit_dts.values())

    cutoff_30d = (head_dt - timedelta(days=30)) if head_dt is not None else None
    cutoff_90d = (head_dt - timedelta(days=90)) if head_dt is not None else None

    files_per_commit: dict[str, list[str]] = defaultdict(list)

    # File accumulators
    file_commits: dict[str, set[str]] = defaultdict(set)
    file_additions: dict[str, int] = defaultdict(int)
    file_deletions: dict[str, int] = defaultdict(int)
    file_30d: dict[str, set[str]] = defaultdict(set)
    file_90d: dict[str, set[str]] = defaultdict(set)
    file_last_at: dict[str, str] = {}
    file_on_default: dict[str, bool] = {}

    # Module accumulators
    mod_commits: dict[str, set[str]] = defaultdict(set)
    mod_touched_files: dict[str, set[str]] = defaultdict(set)
    mod_additions: dict[str, int] = defaultdict(int)
    mod_deletions: dict[str, int] = defaultdict(int)
    mod_30d: dict[str, set[str]] = defaultdict(set)
    mod_90d: dict[str, set[str]] = defaultdict(set)
    mod_last_at: dict[str, str] = {}

    # Ownership accumulators: (scope_id, author_email) -> stats
    file_owner_commits: dict[tuple[str, str], set[str]] = defaultdict(set)
    file_owner_lines: dict[tuple[str, str], int] = defaultdict(int)
    file_owner_last: dict[tuple[str, str], str] = {}

    mod_owner_commits: dict[tuple[str, str], set[str]] = defaultdict(set)
    mod_owner_lines: dict[tuple[str, str], int] = defaultdict(int)
    mod_owner_last: dict[tuple[str, str], str] = {}

    author_display_name: dict[str, tuple[str, str]] = {}
    file_to_resolved_module: dict[str, str] = {}

    for cf in commit_file_rows:
        sha = cf["commit_sha"]
        path = cf["path"]
        commit = commits_by_sha.get(sha)
        if commit is None or not path:
            continue

        add = int(cf["additions"] or 0)
        dele = int(cf["deletions"] or 0)
        lines = add + dele

        mod_id = file_to_resolved_module.get(path)
        if mod_id is None:
            mod_id = _resolve_module_id(path, path_to_module, sorted_prefixes, known_modules)
            file_to_resolved_module[path] = mod_id

        files_per_commit[sha].append(path)

        dt = commit["dt"]
        date_iso = commit["date_iso"]
        email = commit["author_email"]
        name = commit["author_name"]

        prev_name_entry = author_display_name.get(email)
        if prev_name_entry is None or _pick_latest_iso(prev_name_entry[0], date_iso) == date_iso:
            if name:
                author_display_name[email] = (date_iso, name)

        # File hotspot stats
        file_commits[path].add(sha)
        file_additions[path] += add
        file_deletions[path] += dele
        file_last_at[path] = _pick_latest_iso(file_last_at.get(path, ""), date_iso)
        if dt is not None and cutoff_30d is not None and dt >= cutoff_30d:
            file_30d[path].add(sha)
        if dt is not None and cutoff_90d is not None and dt >= cutoff_90d:
            file_90d[path].add(sha)
        if path in head_files or (
            bool(default_branch_name) and default_branch_name in commit["branches"]
        ):
            file_on_default[path] = True
        elif path not in file_on_default:
            file_on_default[path] = False

        # Module hotspot stats
        mod_commits[mod_id].add(sha)
        mod_touched_files[mod_id].add(path)
        mod_additions[mod_id] += add
        mod_deletions[mod_id] += dele
        mod_last_at[mod_id] = _pick_latest_iso(mod_last_at.get(mod_id, ""), date_iso)
        if dt is not None and cutoff_30d is not None and dt >= cutoff_30d:
            mod_30d[mod_id].add(sha)
        if dt is not None and cutoff_90d is not None and dt >= cutoff_90d:
            mod_90d[mod_id].add(sha)

        # Ownership stats
        f_key = (path, email)
        file_owner_commits[f_key].add(sha)
        file_owner_lines[f_key] += lines
        file_owner_last[f_key] = _pick_latest_iso(file_owner_last.get(f_key, ""), date_iso)

        m_key = (mod_id, email)
        mod_owner_commits[m_key].add(sha)
        mod_owner_lines[m_key] += lines
        mod_owner_last[m_key] = _pick_latest_iso(mod_owner_last.get(m_key, ""), date_iso)

    file_commit_counts = {path: len(shas) for path, shas in file_commits.items()}

    file_hotspots = [
        {
            "path": path,
            "module_id": file_to_resolved_module[path],
            "commit_count": file_commit_counts[path],
            "additions": file_additions[path],
            "deletions": file_deletions[path],
            "total_churn": file_additions[path] + file_deletions[path],
            "recent_30d_commits": len(file_30d.get(path, ())),
            "recent_90d_commits": len(file_90d.get(path, ())),
            "last_commit_at": file_last_at.get(path, ""),
            "on_default_branch": file_on_default.get(path, False),
        }
        for path in file_commits
    ]
    file_hotspots.sort(
        key=lambda item: (-item["commit_count"], -item["total_churn"], item["path"])
    )

    module_hotspots = [
        {
            "module_id": mod_id,
            "module_name": module_names.get(mod_id, mod_id),
            "commit_count": len(shas),
            "file_count": max(
                module_head_file_counts.get(mod_id, 0),
                len(mod_touched_files[mod_id]),
            ),
            "additions": mod_additions[mod_id],
            "deletions": mod_deletions[mod_id],
            "total_churn": mod_additions[mod_id] + mod_deletions[mod_id],
            "recent_30d_commits": len(mod_30d.get(mod_id, ())),
            "recent_90d_commits": len(mod_90d.get(mod_id, ())),
            "last_commit_at": mod_last_at.get(mod_id, ""),
        }
        for mod_id, shas in mod_commits.items()
    ]
    module_hotspots.sort(
        key=lambda item: (-item["commit_count"], -item["total_churn"], item["module_id"])
    )

    # Co-change coupling
    excluded_bulk_commits = 0
    pair_support: dict[tuple[str, str], int] = defaultdict(int)
    for sha, commit in commits_by_sha.items():
        distinct_files = sorted(set(files_per_commit.get(sha, ())))
        effective_count = max(len(distinct_files), commit["file_count"])
        if effective_count > bulk_commit_file_limit:
            excluded_bulk_commits += 1
            continue
        if len(distinct_files) < 2:
            continue
        for idx in range(len(distinct_files)):
            file_a = distinct_files[idx]
            for jdx in range(idx + 1, len(distinct_files)):
                file_b = distinct_files[jdx]
                pair_support[(file_a, file_b)] += 1

    co_changes: list[dict[str, Any]] = []
    for (file_a, file_b), support in pair_support.items():
        if support < min_co_change_support:
            continue
        commits_a = file_commit_counts.get(file_a, 0)
        commits_b = file_commit_counts.get(file_b, 0)
        min_commits = min(commits_a, commits_b)
        union_commits = commits_a + commits_b - support
        confidence = round(support / min_commits, 4) if min_commits > 0 else 0.0
        jaccard = round(support / union_commits, 4) if union_commits > 0 else 0.0
        co_changes.append(
            {
                "file_a": file_a,
                "file_b": file_b,
                "module_a": file_to_resolved_module.get(file_a, "(root)"),
                "module_b": file_to_resolved_module.get(file_b, "(root)"),
                "support": support,
                "confidence": confidence,
                "jaccard": jaccard,
                "commits_a": commits_a,
                "commits_b": commits_b,
            }
        )
    co_changes.sort(
        key=lambda item: (
            -item["support"],
            -item["confidence"],
            -item["jaccard"],
            item["file_a"],
            item["file_b"],
        )
    )

    # Module & File Ownership + Single-Owner Areas
    mod_authors_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ownership_rows: list[tuple[str, str, str, str, int, int, str]] = []

    for (mod_id, email), shas in mod_owner_commits.items():
        commit_count = len(shas)
        total_mod_commits = len(mod_commits[mod_id])
        display_name = author_display_name.get(email, ("", email))[1]
        lines = mod_owner_lines[(mod_id, email)]
        last_at = mod_owner_last[(mod_id, email)]
        share = round(commit_count / total_mod_commits, 4) if total_mod_commits > 0 else 0.0
        mod_authors_map[mod_id].append(
            {
                "author_email": email,
                "author_name": display_name,
                "commits": commit_count,
                "commit_share": share,
                "lines_touched": lines,
                "last_commit_at": last_at,
            }
        )
        ownership_rows.append(
            ("module", mod_id, email, display_name, commit_count, lines, last_at)
        )

    for (path, email), shas in file_owner_commits.items():
        commit_count = len(shas)
        display_name = author_display_name.get(email, ("", email))[1]
        lines = file_owner_lines[(path, email)]
        last_at = file_owner_last[(path, email)]
        ownership_rows.append(
            ("file", path, email, display_name, commit_count, lines, last_at)
        )

    module_ownership: list[dict[str, Any]] = []
    for mod_id, authors_list in mod_authors_map.items():
        authors_list.sort(
            key=lambda a: (-a["commits"], -a["lines_touched"], a["author_email"])
        )
        total_commits = len(mod_commits[mod_id])
        total_lines = sum(a["lines_touched"] for a in authors_list)
        top = authors_list[0]
        exact_share = (top["commits"] / total_commits) if total_commits > 0 else 0.0
        is_single_owner = (
            total_commits >= min_owner_commits
            and exact_share >= single_owner_threshold - 1e-9
        )
        module_ownership.append(
            {
                "module_id": mod_id,
                "module_name": module_names.get(mod_id, mod_id),
                "total_commits": total_commits,
                "total_lines_touched": total_lines,
                "top_author_name": top["author_name"],
                "top_author_email": top["author_email"],
                "top_author_commits": top["commits"],
                "top_author_share": top["commit_share"],
                "is_single_owner": is_single_owner,
                "label": _SINGLE_OWNER_LABEL if is_single_owner else None,
                "last_commit_at": mod_last_at.get(mod_id, ""),
                "authors": authors_list,
            }
        )

    module_ownership.sort(
        key=lambda item: (
            -int(item["is_single_owner"]),
            -item["top_author_share"],
            -item["total_commits"],
            item["module_id"],
        )
    )

    single_owner_areas = [
        item for item in module_ownership if item["is_single_owner"]
    ]
    single_owner_areas.sort(
        key=lambda item: (
            -item["top_author_share"],
            -item["total_commits"],
            item["module_id"],
        )
    )

    if persist:
        co_change_rows = [
            (item["file_a"], item["file_b"], item["support"], item["confidence"])
            for item in co_changes
        ]

        with db.connect() as conn:
            conn.execute("DELETE FROM co_changes")
            conn.execute("DELETE FROM ownership_stats")
            conn.executemany(
                "INSERT INTO co_changes (file_a, file_b, support, confidence) VALUES (?, ?, ?, ?)",
                co_change_rows,
            )
            conn.executemany(
                """
                INSERT INTO ownership_stats (
                    scope_type, scope_id, author_email, author_name, commits, lines_touched, last_commit_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ownership_rows,
            )

    return {
        "file_hotspots": file_hotspots,
        "module_hotspots": module_hotspots,
        "co_changes": co_changes,
        "module_ownership": module_ownership,
        "single_owner_areas": single_owner_areas,
        "metadata": {
            "bulk_commit_file_limit": bulk_commit_file_limit,
            "excluded_bulk_commits": excluded_bulk_commits,
            "min_co_change_support": min_co_change_support,
            "min_owner_commits": min_owner_commits,
            "single_owner_threshold": single_owner_threshold,
            "head_commit_date": head_dt.isoformat() if head_dt is not None else None,
            "total_commits_analyzed": len(commits_by_sha),
        },
    }
