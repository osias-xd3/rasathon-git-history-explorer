"""Multi-branch Git DAG, merge diff, mailmap, and SQLite/FTS5 extractor."""

from collections import deque
from datetime import datetime
import heapq
import json
from pathlib import Path
import re
import subprocess

from pydantic import BaseModel

from app.ingestion.clone_runner import IngestionError, _git_env
from app.ingestion.lane_layout import compute_metro_lanes
from app.storage.db import RepoDatabase

_BASELINE_BRANCH_LIMIT = 10
_BASELINE_COMMITS_PER_BRANCH = 100

_MERGE_BRANCH_RE = re.compile(r"^Merge branch(?:es)? '([^']+)'")
_MERGE_REMOTE_BRANCH_RE = re.compile(r"^Merge remote-tracking branch '([^']+)'")
_MERGE_PR_RE = re.compile(r"^Merge pull request #\d+ from (?:[^/\s]+/)?([^\s]+)")
_MERGED_IN_RE = re.compile(r"^Merged in ([^\s(]+)")


class ExtractedRepoData(BaseModel):
    """Extracted multi-branch Git DAG, commit diffs, mailmap authors, and applied limits."""

    default_branch: str
    branches: list[dict]
    commits: list[dict]
    commit_parents: list[dict]
    commit_files: list[dict]
    limits_applied: list[str]


def parse_merged_branch_hint(subject: str) -> str | None:
    """Extract the merged source branch name from standard Git/GitHub merge titles."""
    text = subject.strip()
    if not text:
        return None

    for pattern in (_MERGE_BRANCH_RE, _MERGE_PR_RE, _MERGED_IN_RE):
        match = pattern.match(text)
        if match:
            return match.group(1)

    remote_match = _MERGE_REMOTE_BRANCH_RE.match(text)
    if remote_match:
        branch = remote_match.group(1)
        if branch.startswith("refs/remotes/"):
            parts = branch.split("/", 3)
            return parts[3] if len(parts) == 4 else branch
        return branch.split("/", 1)[1] if "/" in branch else branch

    return None


def _run_git(
    bare_dir: Path,
    args: list[str],
    *,
    stdin_bytes: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    res = subprocess.run(
        ["git", "-C", str(bare_dir), *args],
        input=stdin_bytes,
        stdin=subprocess.DEVNULL if stdin_bytes is None else None,
        capture_output=True,
        check=False,
        env=_git_env(),
    )
    if check and res.returncode != 0:
        err_text = res.stderr.decode("utf-8", errors="replace").strip()
        raise IngestionError(
            "clone_failed",
            err_text or f"git {' '.join(args[:2])} failed with exit code {res.returncode}.",
        )
    return res


def _ref_exists(bare_dir: Path, ref: str) -> bool:
    res = _run_git(bare_dir, ["rev-parse", "--verify", "--quiet", ref], check=False)
    return res.returncode == 0


def _list_branches_and_default(bare_dir: Path) -> tuple[str, list[dict]]:
    res = _run_git(
        bare_dir,
        ["for-each-ref", "--sort=-committerdate", "--format=%(refname:lstrip=2)%09%(objectname)", "refs/heads"],
    )
    raw_branches: list[tuple[str, str]] = []
    for line in res.stdout.decode("utf-8", errors="replace").splitlines():
        if "\t" not in line:
            continue
        name, head_sha = line.split("\t", 1)
        if name and head_sha:
            raw_branches.append((name, head_sha))

    if not raw_branches:
        return "", []

    branch_names = {name for name, _ in raw_branches}
    sym_res = _run_git(bare_dir, ["symbolic-ref", "HEAD"], check=False)
    raw_head = sym_res.stdout.decode("utf-8", errors="replace").strip() if sym_res.returncode == 0 else ""
    head_ref = raw_head.removeprefix("refs/heads/") if raw_head.startswith("refs/heads/") else ""

    if head_ref in branch_names:
        default_branch = head_ref
    elif "main" in branch_names:
        default_branch = "main"
    elif "master" in branch_names:
        default_branch = "master"
    else:
        default_branch = raw_branches[0][0]

    ordered = [
        {"name": name, "head_sha": sha, "is_default": True}
        for name, sha in raw_branches
        if name == default_branch
    ] + [
        {"name": name, "head_sha": sha, "is_default": False}
        for name, sha in raw_branches
        if name != default_branch
    ]
    return default_branch, ordered


def _collect_branch_shas(
    bare_dir: Path,
    kept_branches: list[dict],
    max_commits_per_branch: int,
) -> tuple[dict[str, list[str]], list[str], int]:
    per_branch_shas: dict[str, list[str]] = {}
    truncated_branches: list[str] = []
    max_observed = 0

    if max_commits_per_branch <= 0:
        for branch in kept_branches:
            per_branch_shas[branch["name"]] = []
            truncated_branches.append(branch["name"])
        return per_branch_shas, truncated_branches, 0

    for branch in kept_branches:
        res = _run_git(
            bare_dir,
            ["rev-list", "--topo-order", f"--max-count={max_commits_per_branch + 1}", branch["head_sha"], "--"],
        )
        shas = [line for line in res.stdout.decode("ascii", errors="replace").splitlines() if line]
        max_observed = max(max_observed, len(shas))
        if len(shas) > max_commits_per_branch:
            truncated_branches.append(branch["name"])
            per_branch_shas[branch["name"]] = shas[:max_commits_per_branch]
        else:
            per_branch_shas[branch["name"]] = shas

    return per_branch_shas, truncated_branches, max_observed


def _select_shas_within_total_cap(
    kept_branches: list[dict],
    per_branch_shas: dict[str, list[str]],
    max_total_commits: int,
) -> tuple[list[str], set[str], int]:
    union_ordered: list[str] = []
    union_set: set[str] = set()
    for branch in kept_branches:
        for sha in per_branch_shas[branch["name"]]:
            if sha not in union_set:
                union_set.add(sha)
                union_ordered.append(sha)

    total_reachable = len(union_ordered)
    if max_total_commits <= 0:
        return [], set(), total_reachable
    if total_reachable <= max_total_commits:
        return union_ordered, union_set, total_reachable

    # Round-robin across branches starting with default_branch so every kept branch tip survives capping.
    selected_ordered: list[str] = []
    selected_set: set[str] = set()
    max_depth = max((len(shas) for shas in per_branch_shas.values()), default=0)

    for depth in range(max_depth):
        for branch in kept_branches:
            branch_list = per_branch_shas[branch["name"]]
            if depth >= len(branch_list):
                continue
            sha = branch_list[depth]
            if sha not in selected_set:
                selected_set.add(sha)
                selected_ordered.append(sha)
                if len(selected_ordered) >= max_total_commits:
                    return selected_ordered, selected_set, total_reachable

    return selected_ordered, selected_set, total_reachable


def _enforce_limits_and_select_shas(
    bare_dir: Path,
    all_branches: list[dict],
    max_branches: int,
    max_commits_per_branch: int,
    max_total_commits: int,
) -> tuple[list[dict], list[str], set[str], bool, list[str]]:
    limits_applied: list[str] = []
    if max_branches <= 0:
        limits_applied.append(
            f"Branch limit applied: indexed 0 of {len(all_branches)} branches (max_branches={max_branches})."
        )
        return [], [], set(), True, limits_applied

    kept_branches = all_branches[:max_branches]
    if len(all_branches) > max_branches:
        limits_applied.append(
            f"Branch limit applied: indexed {len(kept_branches)} of {len(all_branches)} branches (max_branches={max_branches})."
        )
    elif len(all_branches) > _BASELINE_BRANCH_LIMIT:
        limits_applied.append(
            f"Repository has {len(all_branches)} branches (exceeds {_BASELINE_BRANCH_LIMIT}-branch baseline); "
            f"all {len(all_branches)} indexed within cap ({max_branches})."
        )

    per_branch_shas, truncated_branches, max_observed = _collect_branch_shas(
        bare_dir, kept_branches, max_commits_per_branch
    )
    if truncated_branches:
        preview = ", ".join(truncated_branches[:5])
        suffix = "..." if len(truncated_branches) > 5 else ""
        limits_applied.append(
            f"Per-branch commit limit applied: truncated {len(truncated_branches)} branch(es) ({preview}{suffix}) "
            f"to {max_commits_per_branch} commits each (max_commits_per_branch={max_commits_per_branch})."
        )
    elif max_observed > _BASELINE_COMMITS_PER_BRANCH:
        limits_applied.append(
            f"Repository has up to {max_observed} commits on a branch (exceeds {_BASELINE_COMMITS_PER_BRANCH} commits/branch baseline); "
            f"all indexed within cap ({max_commits_per_branch})."
        )

    selected_ordered, selected_set, total_reachable = _select_shas_within_total_cap(
        kept_branches, per_branch_shas, max_total_commits
    )
    if max_total_commits <= 0 and total_reachable > 0:
        limits_applied.append(
            f"Total commit limit applied: indexed 0 of {total_reachable} reachable commits (max_total_commits={max_total_commits})."
        )
    elif total_reachable > max_total_commits:
        limits_applied.append(
            f"Total commit limit applied: indexed {len(selected_ordered)} of {total_reachable} reachable commits (max_total_commits={max_total_commits})."
        )

    was_commit_capped = bool(truncated_branches) or total_reachable > max_total_commits
    return kept_branches, selected_ordered, selected_set, was_commit_capped, limits_applied


def _parse_commit_log_records(raw_output: bytes) -> list[dict]:
    text = raw_output.decode("utf-8", errors="replace")
    commits: list[dict] = []
    for record in text.split("\x1e"):
        cleaned = record.lstrip("\r\n")
        if not cleaned:
            continue
        fields = cleaned.split("\x1f")
        if len(fields) < 8:
            continue
        sha = fields[0].strip()
        if not sha:
            continue
        parents = [p for p in fields[1].strip().split(" ") if p]
        author_name = fields[2].strip()
        author_email = fields[3].strip().lower()
        author_date = fields[4].strip()
        committer_date = fields[5].strip()
        subject = fields[6].rstrip("\r\n")
        body = "\x1f".join(fields[7:]).rstrip("\r\n")
        merged_branch_hint = parse_merged_branch_hint(subject) if len(parents) >= 2 else None
        commits.append(
            {
                "sha": sha,
                "parents": parents,
                "author_name": author_name,
                "author_email": author_email,
                "author_date": author_date,
                "committer_date": committer_date,
                "subject": subject,
                "body": body,
                "merged_branch_hint": merged_branch_hint,
            }
        )
    return commits


def _commit_sort_timestamp(iso_date: str) -> float:
    try:
        return datetime.fromisoformat(iso_date).timestamp()
    except ValueError:
        return 0.0


def _topo_sort_commits(commits: list[dict], order_hint: list[str]) -> list[dict]:
    """Order a capped commit subgraph so every commit precedes all in-subgraph parents."""
    by_sha = {c["sha"]: c for c in commits}
    hint_rank = {sha: idx for idx, sha in enumerate(order_hint)}
    in_degree: dict[str, int] = {sha: 0 for sha in by_sha}

    for commit in by_sha.values():
        for parent_sha in commit["parents"]:
            if parent_sha in by_sha:
                in_degree[parent_sha] += 1

    heap: list[tuple[float, int, str]] = []
    for sha, deg in in_degree.items():
        if deg == 0:
            ts = _commit_sort_timestamp(by_sha[sha]["committer_date"])
            heapq.heappush(heap, (-ts, hint_rank.get(sha, 0), sha))

    ordered: list[dict] = []
    while heap:
        _, _, sha = heapq.heappop(heap)
        commit = by_sha[sha]
        ordered.append(commit)
        for parent_sha in commit["parents"]:
            if parent_sha not in by_sha:
                continue
            in_degree[parent_sha] -= 1
            if in_degree[parent_sha] == 0:
                ts = _commit_sort_timestamp(by_sha[parent_sha]["committer_date"])
                heapq.heappush(heap, (-ts, hint_rank.get(parent_sha, 0), parent_sha))

    if len(ordered) < len(commits):
        seen = {c["sha"] for c in ordered}
        for sha in order_hint:
            if sha in by_sha and sha not in seen:
                ordered.append(by_sha[sha])

    return ordered


def _fetch_commit_records(
    bare_dir: Path,
    default_branch: str,
    kept_branches: list[dict],
    selected_ordered: list[str],
    was_commit_capped: bool,
) -> list[dict]:
    mailmap_args: list[str] = []
    if _ref_exists(bare_dir, "HEAD"):
        mailmap_args = ["-c", "mailmap.blob=HEAD:.mailmap"]
    elif default_branch and _ref_exists(bare_dir, f"refs/heads/{default_branch}"):
        mailmap_args = ["-c", f"mailmap.blob=refs/heads/{default_branch}:.mailmap"]

    log_fmt = "--format=%H%x1f%P%x1f%aN%x1f%aE%x1f%aI%x1f%cI%x1f%s%x1f%b%x1e"
    base_args = [
        *mailmap_args,
        "-c",
        "core.quotePath=false",
        "log",
        "--no-walk" if was_commit_capped else "--topo-order",
        "--stdin",
        "--encoding=UTF-8",
        "--use-mailmap",
        log_fmt,
    ]

    if was_commit_capped:
        stdin_shas = ("\n".join(selected_ordered) + "\n").encode("ascii")
        log_res = _run_git(bare_dir, base_args, stdin_bytes=stdin_shas)
        return _topo_sort_commits(_parse_commit_log_records(log_res.stdout), selected_ordered)

    head_shas = ("\n".join(dict.fromkeys(b["head_sha"] for b in kept_branches)) + "\n").encode("ascii")
    log_res = _run_git(bare_dir, base_args, stdin_bytes=head_shas)
    return _parse_commit_log_records(log_res.stdout)


def _decode_path(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _parse_numstat_z(payload: bytes) -> list[tuple[int, int, str | None, str]]:
    parts = payload.split(b"\x00")
    entries: list[tuple[int, int, str | None, str]] = []
    idx = 0
    while idx < len(parts):
        rec = parts[idx]
        if not rec:
            idx += 1
            continue
        first_tab = rec.find(b"\t")
        second_tab = rec.find(b"\t", first_tab + 1)
        if first_tab == -1 or second_tab == -1:
            idx += 1
            continue
        add_b = rec[:first_tab]
        del_b = rec[first_tab + 1 : second_tab]
        rest_b = rec[second_tab + 1 :]
        additions = 0 if add_b == b"-" else int(add_b)
        deletions = 0 if del_b == b"-" else int(del_b)
        if rest_b == b"":
            if idx + 2 >= len(parts):
                break
            old_path = _decode_path(parts[idx + 1])
            new_path = _decode_path(parts[idx + 2])
            entries.append((additions, deletions, old_path, new_path))
            idx += 3
        else:
            entries.append((additions, deletions, None, _decode_path(rest_b)))
            idx += 1
    return entries


def _parse_name_status_z(payload: bytes) -> list[tuple[str, str | None, str]]:
    parts = payload.split(b"\x00")
    entries: list[tuple[str, str | None, str]] = []
    idx = 0
    while idx < len(parts):
        status_b = parts[idx]
        if not status_b:
            idx += 1
            continue
        status_str = status_b.decode("utf-8", errors="replace")
        code = status_str[0]
        if code in ("R", "C"):
            if idx + 2 >= len(parts):
                break
            old_path = _decode_path(parts[idx + 1])
            new_path = _decode_path(parts[idx + 2])
            entries.append((code, old_path, new_path))
            idx += 3
        else:
            if idx + 1 >= len(parts):
                break
            entries.append((code, None, _decode_path(parts[idx + 1])))
            idx += 2
    return entries


def _split_diff_tree_blocks(raw_output: bytes) -> dict[str, bytes]:
    blocks: dict[str, bytes] = {}
    for chunk in raw_output.split(b"\x1e"):
        if not chunk:
            continue
        nul_pos = chunk.find(b"\x00")
        if nul_pos == -1:
            continue
        sha = chunk[:nul_pos].decode("ascii", errors="replace").strip()
        if not sha:
            continue
        blocks[sha] = chunk[nul_pos + 1 :].lstrip(b"\r\n")
    return blocks


def _merge_file_stats(
    sha: str,
    name_status_entries: list[tuple[str, str | None, str]],
    numstat_entries: list[tuple[int, int, str | None, str]],
) -> list[dict]:
    by_path: dict[str, dict] = {}

    for status, old_path, path in name_status_entries:
        existing = by_path.get(path)
        if existing is not None and existing["status"] != "D" and status == "D":
            continue
        by_path[path] = {
            "commit_sha": sha,
            "path": path,
            "old_path": old_path,
            "status": status,
            "additions": 0,
            "deletions": 0,
        }

    for additions, deletions, ns_old_path, path in numstat_entries:
        entry = by_path.get(path)
        if entry is None:
            by_path[path] = {
                "commit_sha": sha,
                "path": path,
                "old_path": ns_old_path,
                "status": "R" if ns_old_path is not None else "M",
                "additions": additions,
                "deletions": deletions,
            }
        else:
            entry["additions"] = additions
            entry["deletions"] = deletions
            if entry["old_path"] is None and ns_old_path is not None:
                entry["old_path"] = ns_old_path

    return list(by_path.values())


def _extract_commit_files(bare_dir: Path, commits: list[dict]) -> tuple[list[dict], dict[str, int]]:
    non_merge_shas = [c["sha"] for c in commits if len(c["parents"]) < 2]
    merge_commits = [c for c in commits if len(c["parents"]) >= 2]

    numstat_by_sha: dict[str, list[tuple[int, int, str | None, str]]] = {}
    name_status_by_sha: dict[str, list[tuple[str, str | None, str]]] = {}

    if non_merge_shas:
        stdin_payload = ("\n".join(non_merge_shas) + "\n").encode("ascii")
        num_res = _run_git(
            bare_dir,
            ["-c", "core.quotePath=false", "diff-tree", "--stdin", "--root", "--numstat", "-M", "-r", "-z", "--format=%x1e%H"],
            stdin_bytes=stdin_payload,
        )
        for sha, payload in _split_diff_tree_blocks(num_res.stdout).items():
            numstat_by_sha[sha] = _parse_numstat_z(payload)

        nst_res = _run_git(
            bare_dir,
            ["-c", "core.quotePath=false", "diff-tree", "--stdin", "--root", "--name-status", "-M", "-r", "-z", "--format=%x1e%H"],
            stdin_bytes=stdin_payload,
        )
        for sha, payload in _split_diff_tree_blocks(nst_res.stdout).items():
            name_status_by_sha[sha] = _parse_name_status_z(payload)

    for mc in merge_commits:
        sha = mc["sha"]
        p1 = mc["parents"][0]
        num_res = _run_git(
            bare_dir,
            ["-c", "core.quotePath=false", "diff", "--numstat", "-M", "-z", p1, sha, "--"],
        )
        numstat_by_sha[sha] = _parse_numstat_z(num_res.stdout)

        nst_res = _run_git(
            bare_dir,
            ["-c", "core.quotePath=false", "diff", "--name-status", "-M", "-z", p1, sha, "--"],
        )
        name_status_by_sha[sha] = _parse_name_status_z(nst_res.stdout)

    all_files: list[dict] = []
    file_counts: dict[str, int] = {}
    for commit in commits:
        sha = commit["sha"]
        merged = _merge_file_stats(
            sha,
            name_status_by_sha.get(sha, []),
            numstat_by_sha.get(sha, []),
        )
        file_counts[sha] = len(merged)
        all_files.extend(merged)

    return all_files, file_counts


def _compute_branch_reachability(
    kept_branches: list[dict],
    commits: list[dict],
    parents_map: dict[str, list[str]],
) -> dict[str, list[str]]:
    kept_shas = {c["sha"] for c in commits}
    commit_branches: dict[str, list[str]] = {sha: [] for sha in kept_shas}

    for branch in kept_branches:
        head_sha = branch["head_sha"]
        if head_sha not in kept_shas:
            continue
        branch_name = branch["name"]
        visited = {head_sha}
        queue = deque([head_sha])
        while queue:
            cur = queue.popleft()
            commit_branches[cur].append(branch_name)
            for parent_sha in parents_map.get(cur, ()):
                if parent_sha in kept_shas and parent_sha not in visited:
                    visited.add(parent_sha)
                    queue.append(parent_sha)

    return commit_branches


def extract_git_history(
    bare_dir: Path,
    max_branches: int,
    max_commits_per_branch: int,
    max_total_commits: int,
) -> ExtractedRepoData:
    """Extract multi-branch Git DAG, diffs, mailmap authors, branch reachability, and lanes."""
    bare_dir = Path(bare_dir)
    default_branch, all_branches = _list_branches_and_default(bare_dir)
    if not all_branches:
        return ExtractedRepoData(
            default_branch="",
            branches=[],
            commits=[],
            commit_parents=[],
            commit_files=[],
            limits_applied=[],
        )

    kept_branches, selected_ordered, selected_set, was_commit_capped, limits_applied = (
        _enforce_limits_and_select_shas(
            bare_dir, all_branches, max_branches, max_commits_per_branch, max_total_commits
        )
    )
    if not selected_set:
        return ExtractedRepoData(
            default_branch=default_branch,
            branches=kept_branches,
            commits=[],
            commit_parents=[],
            commit_files=[],
            limits_applied=limits_applied,
        )

    commits = _fetch_commit_records(
        bare_dir, default_branch, kept_branches, selected_ordered, was_commit_capped
    )
    commit_files, file_counts = _extract_commit_files(bare_dir, commits)
    parents_map = {c["sha"]: c["parents"] for c in commits}
    commit_branches = _compute_branch_reachability(kept_branches, commits, parents_map)
    lanes = compute_metro_lanes(commits, parents_map)

    commit_parents: list[dict] = []
    for commit in commits:
        sha = commit["sha"]
        row_index, lane_index, color_index = lanes[sha]
        commit["row_index"] = row_index
        commit["lane_index"] = lane_index
        commit["color_index"] = color_index
        commit["file_count"] = file_counts.get(sha, 0)
        commit["branches"] = commit_branches.get(sha, [])

        for order_idx, parent_sha in enumerate(commit["parents"]):
            commit_parents.append(
                {
                    "commit_sha": sha,
                    "parent_sha": parent_sha,
                    "parent_order": order_idx,
                }
            )

    return ExtractedRepoData(
        default_branch=default_branch,
        branches=kept_branches,
        commits=commits,
        commit_parents=commit_parents,
        commit_files=commit_files,
        limits_applied=limits_applied,
    )


def persist_git_history(db: RepoDatabase, data: ExtractedRepoData) -> None:
    """Atomically replace branch, commit, parent, file-diff, and FTS5 rows in SQLite."""
    parents_map = {c["sha"]: c.get("parents", []) for c in data.commits}
    needs_lanes = any(
        "row_index" not in c or "lane_index" not in c or "color_index" not in c
        for c in data.commits
    )
    lanes = compute_metro_lanes(data.commits, parents_map) if needs_lanes else {}

    files_by_commit: dict[str, list[str]] = {}
    file_counts: dict[str, int] = {}
    for entry in data.commit_files:
        sha = entry["commit_sha"]
        file_counts[sha] = file_counts.get(sha, 0) + 1
        paths = files_by_commit.setdefault(sha, [])
        if entry["path"] and entry["path"] not in paths:
            paths.append(entry["path"])
        old_path = entry.get("old_path")
        if old_path and old_path not in paths:
            paths.append(old_path)

    branch_rows = [
        (b["name"], b["head_sha"], 1 if b.get("is_default") else 0)
        for b in data.branches
    ]

    commit_rows = []
    fts_rows = []
    for commit in data.commits:
        sha = commit["sha"]
        if needs_lanes:
            row_index, lane_index, color_index = lanes[sha]
        else:
            row_index = commit["row_index"]
            lane_index = commit["lane_index"]
            color_index = commit["color_index"]

        author_name = commit.get("author_name", "")
        author_email = str(commit.get("author_email", "")).strip().lower()
        subject = commit.get("subject", "")
        body = commit.get("body", "")
        file_count = commit.get("file_count", file_counts.get(sha, 0))
        branches_json = json.dumps(commit.get("branches", []))

        commit_rows.append(
            (
                sha,
                author_name,
                author_email,
                commit.get("author_date", ""),
                commit.get("committer_date", ""),
                subject,
                body,
                commit.get("merged_branch_hint"),
                row_index,
                lane_index,
                color_index,
                file_count,
                branches_json,
            )
        )
        fts_author = f"{author_name} {author_email}".strip()
        fts_files = " ".join(files_by_commit.get(sha, ()))
        fts_rows.append((sha, fts_author, subject, body, fts_files))

    parent_rows = [
        (p["commit_sha"], p["parent_sha"], p["parent_order"])
        for p in data.commit_parents
    ]
    file_rows = [
        (
            f["commit_sha"],
            f["path"],
            f.get("old_path"),
            f["status"],
            f["additions"],
            f["deletions"],
        )
        for f in data.commit_files
    ]

    with db.connect() as conn:
        conn.execute("DELETE FROM fts_commits")
        conn.execute("DELETE FROM commit_files")
        conn.execute("DELETE FROM commit_parents")
        conn.execute("DELETE FROM commits")
        conn.execute("DELETE FROM branches")

        conn.executemany(
            "INSERT INTO branches (name, head_sha, is_default) VALUES (?, ?, ?)",
            branch_rows,
        )
        conn.executemany(
            """
            INSERT INTO commits (
                sha, author_name, author_email, author_date, committer_date,
                subject, body, merged_branch_hint, row_index, lane_index,
                color_index, file_count, branches_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            commit_rows,
        )
        conn.executemany(
            "INSERT INTO commit_parents (commit_sha, parent_sha, parent_order) VALUES (?, ?, ?)",
            parent_rows,
        )
        conn.executemany(
            """
            INSERT INTO commit_files (commit_sha, path, old_path, status, additions, deletions)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            file_rows,
        )
        conn.executemany(
            "INSERT INTO fts_commits (sha, author, subject, body, files) VALUES (?, ?, ?, ?, ?)",
            fts_rows,
        )


class InvalidGitRefError(ValueError):
    """Raised when a user-supplied commit ref or SHA is malformed or unsafe."""


class CommitNotFoundError(LookupError):
    """Raised when a commit ref or SHA cannot be resolved in the repository."""


def _resolve_commit_ref(bare_dir: Path, ref: str) -> str:
    cleaned = ref.strip() if isinstance(ref, str) else ""
    if (
        not cleaned
        or cleaned.startswith("-")
        or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
        or ".." in cleaned
    ):
        raise InvalidGitRefError(f"Invalid commit reference: {ref!r}")
    res = _run_git(bare_dir, ["rev-parse", "--verify", "--quiet", f"{cleaned}^{{commit}}"], check=False)
    if res.returncode != 0:
        raise CommitNotFoundError(f"Commit or reference not found: {ref!r}")
    sha = res.stdout.decode("ascii", errors="replace").strip()
    if not sha:
        raise CommitNotFoundError(f"Commit or reference not found: {ref!r}")
    return sha


def _rev_list_shas(bare_dir: Path, spec: str) -> list[str]:
    res = _run_git(bare_dir, ["rev-list", "--topo-order", spec, "--"])
    return [line.strip() for line in res.stdout.decode("ascii", errors="replace").splitlines() if line.strip()]


def row_to_commit_summary(row: object, parents: list[str]) -> dict:
    """Convert a SQLite ``commits`` row and ordered parent list into an API summary dict."""
    return {
        "sha": row["sha"],
        "parents": parents,
        "author_name": row["author_name"],
        "author_email": row["author_email"],
        "author_date": row["author_date"],
        "committer_date": row["committer_date"],
        "subject": row["subject"],
        "body": row["body"],
        "merged_branch_hint": row["merged_branch_hint"],
        "row_index": row["row_index"],
        "lane_index": row["lane_index"],
        "color_index": row["color_index"],
        "file_count": row["file_count"],
        "branches": json.loads(row["branches_json"] or "[]"),
    }


def _hydrate_commits(bare_dir: Path, db: RepoDatabase, shas: list[str]) -> list[dict]:
    """Load commit summaries from SQLite in ``shas`` order, falling back to Git if capped."""
    if not shas:
        return []

    by_sha: dict[str, dict] = {}
    unique_shas = list(dict.fromkeys(shas))
    with db.connect() as conn:
        for start_idx in range(0, len(unique_shas), 500):
            batch = unique_shas[start_idx : start_idx + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT * FROM commits WHERE sha IN ({placeholders})",
                batch,
            ).fetchall()
            parent_rows = conn.execute(
                f"""
                SELECT commit_sha, parent_sha
                FROM commit_parents
                WHERE commit_sha IN ({placeholders})
                ORDER BY commit_sha, parent_order
                """,
                batch,
            ).fetchall()
            parents_by_sha: dict[str, list[str]] = {}
            for pr in parent_rows:
                parents_by_sha.setdefault(pr["commit_sha"], []).append(pr["parent_sha"])

            for row in rows:
                sha = row["sha"]
                by_sha[sha] = row_to_commit_summary(row, parents_by_sha.get(sha, []))

    missing = [sha for sha in unique_shas if sha not in by_sha]
    if missing:
        default_branch, _ = _list_branches_and_default(bare_dir)
        fallback_commits = _fetch_commit_records(bare_dir, default_branch, [], missing, True)
        _, file_counts = _extract_commit_files(bare_dir, fallback_commits)
        for commit in fallback_commits:
            sha = commit["sha"]
            by_sha[sha] = {
                **commit,
                "row_index": None,
                "lane_index": None,
                "color_index": None,
                "file_count": file_counts.get(sha, 0),
                "branches": [],
            }

    return [by_sha[sha] for sha in shas if sha in by_sha]


def _diff_range_files(bare_dir: Path, diff_args: list[str]) -> list[dict]:
    num_res = _run_git(
        bare_dir,
        ["-c", "core.quotePath=false", "diff", "--numstat", "-M", "-z", *diff_args, "--"],
    )
    nst_res = _run_git(
        bare_dir,
        ["-c", "core.quotePath=false", "diff", "--name-status", "-M", "-z", *diff_args, "--"],
    )
    merged = _merge_file_stats(
        "",
        _parse_name_status_z(nst_res.stdout),
        _parse_numstat_z(num_res.stdout),
    )
    return sorted(
        (
            {
                "path": item["path"],
                "old_path": item["old_path"],
                "status": item["status"],
                "additions": item["additions"],
                "deletions": item["deletions"],
            }
            for item in merged
        ),
        key=lambda item: item["path"],
    )


def resolve_commit_range(bare_dir: Path, db: RepoDatabase, start_sha: str, end_sha: str) -> dict:
    """Resolve linear or divergent commit range topology and changed file stats."""
    bare_dir = Path(bare_dir)
    start = _resolve_commit_ref(bare_dir, start_sha)
    end = _resolve_commit_ref(bare_dir, end_sha)

    mb_res = _run_git(bare_dir, ["merge-base", start, end], check=False)
    merge_base: str | None = None
    if mb_res.returncode == 0:
        lines = [line.strip() for line in mb_res.stdout.decode("ascii", errors="replace").splitlines() if line.strip()]
        if lines:
            merge_base = lines[0]

    if merge_base == start or merge_base == end:
        ancestor = start if merge_base == start else end
        descendant = end if merge_base == start else start
        range_shas = _rev_list_shas(bare_dir, f"{ancestor}..{descendant}") if ancestor != descendant else []
        commits = _hydrate_commits(bare_dir, db, range_shas)
        combined_files = _diff_range_files(bare_dir, [ancestor, descendant]) if ancestor != descendant else []
        return {
            "mode": "linear",
            "start_sha": start,
            "end_sha": end,
            "merge_base": merge_base,
            "ancestor": ancestor,
            "descendant": descendant,
            "commits": commits,
            "left_commits": [],
            "right_commits": [],
            "combined_files": combined_files,
        }

    if merge_base is not None:
        left_shas = _rev_list_shas(bare_dir, f"{merge_base}..{start}")
        right_shas = _rev_list_shas(bare_dir, f"{merge_base}..{end}")
        try:
            combined_files = _diff_range_files(bare_dir, [f"{start}...{end}"])
        except IngestionError:
            combined_files = _diff_range_files(bare_dir, [start, end])
    else:
        left_shas = _rev_list_shas(bare_dir, start)
        right_shas = _rev_list_shas(bare_dir, end)
        combined_files = _diff_range_files(bare_dir, [start, end])

    return {
        "mode": "divergent",
        "start_sha": start,
        "end_sha": end,
        "merge_base": merge_base,
        "ancestor": None,
        "descendant": None,
        "commits": [],
        "left_commits": _hydrate_commits(bare_dir, db, left_shas),
        "right_commits": _hydrate_commits(bare_dir, db, right_shas),
        "combined_files": combined_files,
    }
