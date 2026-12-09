"""Grounded commit/range/module explanations, SQLite fast-paths, pickaxe retriever, and fallbacks."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import posixpath
import re
import subprocess
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from app.ai.citation_validator import (
    _extract_json_dict,
    parse_structured_explanation,
    validate_packet_citations,
    verify_range_why_quotes,
    verify_stated_why_quote,
)
from app.ai.llm_client import LLMClient, LLMUnavailableError
from app.config import PROMPT_VERSION, ProviderProfile
from app.ingestion.clone_runner import _git_env
from app.ingestion.git_extractor import (
    CommitNotFoundError,
    InvalidGitRefError,
    _extract_commit_files,
    _hydrate_commits,
    _resolve_commit_ref,
    resolve_commit_range,
)
from app.storage.db import RepoDatabase

REFUSAL_MESSAGE = "The repository does not contain enough information to answer this question."

_SOURCE_EXTENSIONS = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".java",
        ".mjs",
        ".cjs",
        ".mts",
        ".cts",
        ".go",
        ".rs",
        ".c",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".kt",
        ".swift",
        ".scala",
    }
)

_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "uv.lock",
        "gemfile.lock",
        "composer.lock",
        "pipfile.lock",
        "go.sum",
    }
)

_ASSET_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".ico",
        ".webp",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".jar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".pyc",
        ".class",
        ".map",
    }
)

_STOPWORDS = frozenset(
    {
        "a",
        "about",
        "add",
        "added",
        "all",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "being",
        "between",
        "by",
        "can",
        "change",
        "changed",
        "changes",
        "code",
        "commit",
        "commits",
        "could",
        "create",
        "created",
        "delete",
        "deleted",
        "did",
        "disable",
        "disabled",
        "do",
        "does",
        "enable",
        "enabled",
        "explain",
        "feature",
        "file",
        "files",
        "first",
        "for",
        "from",
        "function",
        "get",
        "had",
        "has",
        "have",
        "how",
        "implement",
        "implemented",
        "in",
        "into",
        "introduce",
        "introduced",
        "is",
        "it",
        "its",
        "last",
        "list",
        "made",
        "make",
        "may",
        "method",
        "might",
        "modified",
        "modify",
        "module",
        "not",
        "of",
        "on",
        "or",
        "originally",
        "repo",
        "repository",
        "remove",
        "removed",
        "should",
        "started",
        "that",
        "the",
        "these",
        "this",
        "those",
        "to",
        "update",
        "updated",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "work",
        "would",
        "written",
    }
)

_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"auth", "authentication", "login", "jwt", "token", "session", "oauth"}),
    frozenset({"retry", "retries", "backoff", "attempts", "resilience"}),
    frozenset({"db", "database", "sql", "sqlite", "postgres", "mysql", "mongo"}),
    frozenset({"cache", "caching", "redis", "memo", "memoize"}),
    frozenset({"config", "configuration", "env", "settings", "options"}),
    frozenset({"test", "tests", "testing", "pytest", "jest", "spec"}),
)

_SYNONYM_LOOKUP: dict[str, frozenset[str]] = {
    word: group for group in _SYNONYM_GROUPS for word in group
}

_WHY_OR_REASONING_RE = re.compile(
    r"\b(why|explain|reason|rationale|purpose|because|summarize|summary|how\s+did|how\s+does|architecture)\b",
    re.IGNORECASE,
)
_WHEN_ADDED_RE = re.compile(
    r"\b(when\b.*\b(add(?:ed)?|introduc(?:ed|e)|creat(?:ed|e)|implement(?:ed|e)|written|started|origin)|"
    r"(first|originally)\b.*\b(add(?:ed)?|introduc(?:ed|e)|creat(?:ed|e))|"
    r"which\s+commit\b.*\b(add(?:ed)?|introduc(?:ed|e)|creat(?:ed|e)))\b",
    re.IGNORECASE,
)
_WHO_RE = re.compile(r"\bwho\b", re.IGNORECASE)
_WHEN_RE = re.compile(r"\bwhen\b", re.IGNORECASE)
_WHICH_FILES_RE = re.compile(
    r"\b(which\s+files|what\s+files|list\s+files|changed\s+files|files\s+(changed|touched|modified|in))\b",
    re.IGNORECASE,
)
_DEPS_RE = re.compile(
    r"\b(depend(?:ed\s+on\s+by|enc(?:y|ies)|ents?|s?\s+on)|imports?|imported\s+by|used\s+by)\b",
    re.IGNORECASE,
)
_INCOMING_DEPS_RE = re.compile(
    r"\b(?:dependents?|(?:imported|used|depended\s+on)\s+by|"
    r"(?:(?:what|which|who)(?:\s+(?:other|external|internal|all))?"
    r"(?:\s+(?:modules?|files?|packages?|components?|services?|classes?))?"
    r"|do\s+(?:any|other)\s+(?:modules?|files?|packages?|components?|services?|classes?)"
    r"|anything|anyone)\s+depends?\s+on)\b",
    re.IGNORECASE,
)
_OUTGOING_DEPS_RE = re.compile(
    r"\b(?:dependenc(?:y|ies)|depends?\s+on|imports?)\b",
    re.IGNORECASE,
)
_HEX_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_RE = re.compile(r"([a-z0-9])([A-Z])")
_PICKAXE_SAFE_RE = re.compile(r"^[A-Za-z0-9_.\-/]{2,64}$")


class ExplanationResult(BaseModel):
    """Grounded explanation output for a commit, range, or module."""

    mode: Literal["llm", "template_fallback"]
    what_changed: str
    stated_why: str | None = None
    stated_why_items: list[dict] = Field(default_factory=list)
    unanalyzed_parts: list[dict] = Field(default_factory=list)
    cited_files: list[str] = Field(default_factory=list)
    cited_commits: list[str] = Field(default_factory=list)
    cached: bool = False


class ChatResponse(BaseModel):
    """Grounded repository/scoped Q&A response."""

    mode: Literal["fast_path", "llm", "retrieval_only"]
    answer: str
    citations: list[dict] = Field(default_factory=list)
    evidence: list[dict] = Field(default_factory=list)
    stripped_unverified: list[str] = Field(default_factory=list)


@dataclass
class _PreparedChat:
    """Intermediate retrieval/fast-path state shared by JSON chat and SSE streaming."""

    immediate_response: ChatResponse | None = None
    evidence: list[dict] = None  # type: ignore[assignment]
    allowed_shas: set[str] = None  # type: ignore[assignment]
    allowed_paths: set[str] = None  # type: ignore[assignment]
    system_prompt: str = ""
    user_prompt: str = ""
    trailing_rule: str = ""


def _normalize_repo_path(raw_path: str) -> str:
    cleaned = str(raw_path or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _cache_identity(llm_client: Any, profile: ProviderProfile) -> tuple[str, str]:
    settings = getattr(llm_client, "settings", None)
    provider = getattr(settings, "llm_provider", None) or "unknown"
    model = getattr(settings, "llm_model", None) or profile.name
    endpoint = (getattr(settings, "llm_base_url", None) if provider == "openai_compatible"
                else getattr(settings, "ollama_base_url", None)) or ""
    parsed = urlsplit(endpoint.strip())
    endpoint_identity = f"{parsed.scheme.lower()}://{(parsed.hostname or '').lower()}"
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port:
        endpoint_identity += f":{port}"
    endpoint_identity += parsed.path.rstrip("/")
    return f"{provider}:{endpoint_identity}", str(model)


def _file_priority(path: str) -> int:
    lower = path.lower()
    base = posixpath.basename(lower)
    if base in _LOCKFILE_NAMES or lower.endswith(".lock"):
        return 2
    if lower.endswith(".min.js") or lower.endswith(".min.css"):
        return 2
    _, ext = posixpath.splitext(lower)
    if ext in _ASSET_EXTENSIONS:
        return 2
    if ext in _SOURCE_EXTENSIONS:
        return 0
    return 1


def _run_git_diff(
    bare_dir: Path,
    args: list[str],
    *,
    timeout: float = 10.0,
) -> tuple[int, str, bool]:
    try:
        res = subprocess.run(
            ["git", "-C", str(bare_dir), "-c", "core.quotePath=false", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired:
        return -1, "", True
    return res.returncode, res.stdout.decode("utf-8", errors="replace"), False


def _extract_patch_path(block: str, known_paths: set[str]) -> str | None:
    lines = block.splitlines()
    b_path: str | None = None
    a_path: str | None = None
    rename_to: str | None = None
    binary_path: str | None = None

    for line in lines[:12]:
        if line.startswith("+++ b/"):
            b_path = line[6:].rstrip("\t")
        elif line.startswith("--- a/"):
            a_path = line[6:].rstrip("\t")
        elif line.startswith("rename to "):
            rename_to = line[10:].strip()
        elif line.startswith("Binary files ") and " differ" in line:
            # Format: Binary files a/<old> and b/<new> differ (or /dev/null)
            body = line[len("Binary files ") : -len(" differ")]
            if " and b/" in body:
                left, right = body.split(" and b/", 1)
                binary_path = right if right != "/dev/null" else left[2:]
            elif " and /dev/null" in body:
                left = body.split(" and ", 1)[0]
                if left.startswith("a/"):
                    binary_path = left[2:]

    for candidate in (rename_to, b_path, a_path, binary_path):
        if candidate and candidate != "/dev/null":
            return candidate

    first = lines[0] if lines else ""
    if first.startswith("diff --git "):
        rest = first[len("diff --git ") :]
        for kp in sorted(known_paths, key=len, reverse=True):
            if rest.endswith(f" b/{kp}"):
                return kp
        if " b/" in rest:
            return rest.split(" b/", 1)[1].strip()
    return None


def _split_diff_blocks(raw_diff: str, known_paths: list[str]) -> dict[str, str]:
    if not raw_diff.strip():
        return {}

    known_set = set(known_paths)
    chunks: list[str] = []
    current: list[str] = []
    for line in raw_diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current:
                chunks.append("".join(current))
                current = []
        if current or line.startswith("diff --git "):
            current.append(line)
    if current:
        chunks.append("".join(current))

    patches: dict[str, str] = {}
    for idx, block in enumerate(chunks):
        path = _extract_patch_path(block, known_set) or f"unknown_file_{idx}"
        if path in patches:
            patches[path] += "\n" + block
        else:
            patches[path] = block
    return patches


def _is_binary_patch(patch: str) -> bool:
    header = "\n".join(patch.splitlines()[:10])
    return "GIT binary patch" in header or (
        "Binary files " in header and " differ" in header
    )


def _prioritize_and_budget_diff(
    raw_diff: str,
    file_entries: list[dict[str, Any]],
    max_diff_chars: int,
    *,
    timed_out: bool = False,
) -> tuple[str, list[dict[str, str]]]:
    known_paths = [entry["path"] for entry in file_entries if entry.get("path")]
    if timed_out:
        seen_timeout: set[str] = set()
        timeout_parts: list[dict[str, str]] = []
        for p in known_paths:
            if p not in seen_timeout:
                seen_timeout.add(p)
                timeout_parts.append({"path": p, "reason": "diff_timeout"})
        if not timeout_parts:
            timeout_parts.append({"path": "(diff)", "reason": "diff_timeout"})
        return "", timeout_parts

    patches = _split_diff_blocks(raw_diff, known_paths)

    ordered_paths = list(patches.keys())
    for p in known_paths:
        if p not in patches:
            ordered_paths.append(p)

    # Sort source files (tier 0) -> configs/docs (tier 1) -> lockfiles/assets (tier 2)
    index_map = {p: idx for idx, p in enumerate(ordered_paths)}
    sorted_paths = sorted(ordered_paths, key=lambda p: (_file_priority(p), index_map[p]))

    remaining = max(0, max_diff_chars)
    included_blocks: list[str] = []
    unanalyzed: list[dict[str, str]] = []
    seen_unanalyzed: set[str] = set()

    def record_unanalyzed(path: str, reason: str) -> None:
        if path not in seen_unanalyzed:
            seen_unanalyzed.add(path)
            unanalyzed.append({"path": path, "reason": reason})

    for path in sorted_paths:
        patch = patches.get(path, "")
        if not patch:
            continue
        if _is_binary_patch(patch):
            record_unanalyzed(path, "binary_or_asset")
            continue

        tier = _file_priority(path)
        if remaining <= 0:
            reason = "skipped_lockfile_or_asset" if tier == 2 else "skipped_diff_budget"
            record_unanalyzed(path, reason)
            continue

        sep_cost = 1 if included_blocks else 0
        avail = remaining - sep_cost
        if avail <= 0:
            record_unanalyzed(path, "skipped_diff_budget")
            remaining = 0
            continue

        if len(patch) <= avail:
            included_blocks.append(patch)
            remaining = avail - len(patch)
        elif avail >= 40:
            marker = "\n...[truncated]"
            slice_len = max(1, avail - len(marker))
            included_blocks.append(patch[:slice_len] + marker)
            remaining = 0
            record_unanalyzed(path, "truncated_diff_budget")
        else:
            remaining = 0
            reason = "skipped_lockfile_or_asset" if tier == 2 else "skipped_diff_budget"
            record_unanalyzed(path, reason)

    return "\n".join(included_blocks), unanalyzed


def _load_commit_context(
    db: RepoDatabase, bare_dir: Path, sha_or_ref: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    cleaned = sha_or_ref.strip() if isinstance(sha_or_ref, str) else ""
    if not cleaned:
        raise InvalidGitRefError(f"Invalid commit reference: {sha_or_ref!r}")

    row = None
    if _HEX_RE.fullmatch(cleaned):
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
                    raise InvalidGitRefError(f"Ambiguous commit SHA prefix: {sha_or_ref!r}")
                if len(matches) == 1:
                    row = matches[0]

    if row is not None:
        full_sha = row["sha"]
        with db.connect() as conn:
            parent_rows = conn.execute(
                "SELECT parent_sha FROM commit_parents WHERE commit_sha = ? ORDER BY parent_order",
                (full_sha,),
            ).fetchall()
            file_rows = conn.execute(
                "SELECT path, old_path, status, additions, deletions FROM commit_files WHERE commit_sha = ? ORDER BY path ASC",
                (full_sha,),
            ).fetchall()
        commit_dict = {
            "sha": full_sha,
            "parents": [r["parent_sha"] for r in parent_rows],
            "author_name": row["author_name"],
            "author_email": row["author_email"],
            "author_date": row["author_date"],
            "committer_date": row["committer_date"],
            "subject": row["subject"],
            "body": row["body"],
            "branches": json.loads(row["branches_json"] or "[]"),
        }
        files = [dict(r) for r in file_rows]
        return commit_dict, files

    full_sha = _resolve_commit_ref(bare_dir, cleaned)
    hydrated = _hydrate_commits(bare_dir, db, [full_sha])
    if not hydrated:
        raise CommitNotFoundError(f"Commit not found: {sha_or_ref!r}")
    commit_dict = hydrated[0]
    files, _ = _extract_commit_files(bare_dir, [commit_dict])
    return commit_dict, files


def _commit_diff_text(bare_dir: Path, commit: dict[str, Any]) -> tuple[str, bool]:
    sha = commit["sha"]
    parents = commit.get("parents") or []
    if len(parents) >= 2:
        _, raw, timed_out = _run_git_diff(bare_dir, ["diff", "-M", parents[0], sha, "--"])
        return raw, timed_out
    _, raw, timed_out = _run_git_diff(
        bare_dir, ["diff-tree", "-p", "--root", "-M", "-r", "--no-commit-id", sha, "--"]
    )
    return raw, timed_out


def _range_diff_text(bare_dir: Path, resolved: dict[str, Any]) -> tuple[str, bool]:
    mode = resolved["mode"]
    if mode == "linear":
        anc = resolved["ancestor"]
        desc = resolved["descendant"]
        if not anc or not desc or anc == desc:
            return "", False
        _, raw, timed_out = _run_git_diff(bare_dir, ["diff", "-M", anc, desc, "--"])
        return raw, timed_out

    start = resolved["start_sha"]
    end = resolved["end_sha"]
    if resolved.get("merge_base"):
        rc, raw, timed_out = _run_git_diff(bare_dir, ["diff", "-M", f"{start}...{end}", "--"])
        if timed_out:
            return "", True
        if rc == 0:
            return raw, False
    _, raw, timed_out = _run_git_diff(bare_dir, ["diff", "-M", start, end, "--"])
    return raw, timed_out


def _full_commit_message(commit: dict[str, Any]) -> str:
    subject = (commit.get("subject") or "").strip()
    body = (commit.get("body") or "").strip()
    return f"{subject}\n\n{body}".strip() if body else subject


def _allowed_paths_from_files(files: list[dict[str, Any]]) -> set[str]:
    paths: set[str] = set()
    for f in files:
        if f.get("path"):
            paths.add(f["path"])
        if f.get("old_path"):
            paths.add(f["old_path"])
    return paths


def _filter_cited_files(
    raw_files: list[str],
    verified_citations: list[dict[str, Any]],
    allowed_paths: set[str],
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for path in raw_files:
        cleaned = _normalize_repo_path(path)
        if cleaned in allowed_paths and cleaned not in seen:
            seen.add(cleaned)
            merged.append(cleaned)
    for cit in verified_citations:
        if cit.get("type") == "file" and cit.get("ref") in allowed_paths:
            ref = cit["ref"]
            if ref not in seen:
                seen.add(ref)
                merged.append(ref)
    return merged


def _format_file_stats_lines(files: list[dict[str, Any]], limit: int = 40) -> str:
    lines: list[str] = []
    for f in files[:limit]:
        lines.append(
            f"- {f['path']} ({f.get('status', 'M')}, +{f.get('additions', 0)}/-{f.get('deletions', 0)})"
        )
    if len(files) > limit:
        lines.append(f"... and {len(files) - limit} more file(s)")
    return "\n".join(lines) if lines else "(no file changes)"


def _prepare_commit_explain(
    db: RepoDatabase,
    bare_dir: Path,
    sha: str,
    provider: str,
    model: str,
    profile: ProviderProfile,
    force: bool,
) -> tuple[ExplanationResult | None, dict[str, Any]]:
    commit, files = _load_commit_context(db, bare_dir, sha)
    full_sha = commit["sha"]
    if not force:
        cached_payload = db.get_ai_cache("commit", full_sha, provider, model, PROMPT_VERSION)
        if cached_payload and cached_payload.get("mode") == "llm":
            return ExplanationResult(**{**cached_payload, "cached": True}), {}

    raw_diff, timed_out = _commit_diff_text(bare_dir, commit)
    diff_snippet, unanalyzed_parts = _prioritize_and_budget_diff(
        raw_diff, files, profile.max_diff_chars, timed_out=timed_out
    )
    return None, {
        "commit": commit,
        "files": files,
        "full_sha": full_sha,
        "diff_snippet": diff_snippet,
        "unanalyzed_parts": unanalyzed_parts,
    }


async def explain_commit(
    db: RepoDatabase,
    bare_dir: Path,
    sha: str,
    llm_client: LLMClient,
    profile: ProviderProfile,
    force: bool = False,
) -> ExplanationResult:
    """Produce a grounded explanation for a single commit with quote-verified stated_why."""
    bare_dir = Path(bare_dir)
    provider, model = _cache_identity(llm_client, profile)
    cached_res, ctx = await asyncio.to_thread(
        _prepare_commit_explain, db, bare_dir, sha, provider, model, profile, force
    )
    if cached_res is not None:
        return cached_res

    commit = ctx["commit"]
    files = ctx["files"]
    full_sha = ctx["full_sha"]
    diff_snippet = ctx["diff_snippet"]
    unanalyzed_parts = ctx["unanalyzed_parts"]

    full_msg = _full_commit_message(commit)
    allowed_shas = {full_sha}
    allowed_paths = _allowed_paths_from_files(files)

    system_prompt = (
        "You are a precise code-change analyst. Return ONLY a JSON object with keys: "
        '"what_changed" (concise summary citing [file:path] and [commit:sha] from the packet), '
        '"stated_why_quote" (an EXACT verbatim substring from the commit message explaining why '
        "the change was made, or null if the commit message states no rationale), and "
        '"cited_files" (list of changed file paths from the packet).'
    )
    user_prompt = (
        f"COMMIT EVIDENCE PACKET\n"
        f"Commit: {full_sha}\n"
        f"Author: {commit.get('author_name', '')} <{commit.get('author_email', '')}>\n"
        f"Date: {commit.get('author_date', '')}\n"
        f"Parents: {', '.join(commit.get('parents') or ['(root)'])}\n"
        f"Commit Message:\n{full_msg}\n\n"
        f"Changed Files:\n{_format_file_stats_lines(files)}\n\n"
        f"Prioritized Diff:\n{diff_snippet or '(diff omitted or empty)'}"
    )
    trailing_rule = (
        "RULE: Output strict JSON only. Cite only [file:path] and [commit:sha] present in the "
        "COMMIT EVIDENCE PACKET. Set stated_why_quote to null unless an exact substring in "
        "Commit Message explicitly states the rationale."
    )

    try:
        resp = await llm_client.generate_complete(
            system_prompt, user_prompt, trailing_rule, json_mode=True
        )
        if getattr(resp, "cancelled", False) or not (resp.text or "").strip():
            raise LLMUnavailableError("Empty or cancelled LLM response.")
    except LLMUnavailableError:
        file_list = ", ".join(f"[file:{f['path']}]" for f in files[:6])
        more = f" (+{len(files) - 6} more)" if len(files) > 6 else ""
        what_changed = (
            f"Commit [commit:{full_sha[:7]}] by {commit.get('author_name', 'unknown')} "
            f"({commit.get('subject', '').strip()}) touched {len(files)} file(s)"
            + (f": {file_list}{more}." if file_list else ".")
        )
        return ExplanationResult(
            mode="template_fallback",
            what_changed=what_changed,
            stated_why=None,
            stated_why_items=[],
            unanalyzed_parts=unanalyzed_parts,
            cited_files=[f["path"] for f in files],
            cited_commits=[full_sha],
            cached=False,
        )

    parsed = parse_structured_explanation(resp.text, full_msg)
    cleaned_what, verified_citations, _ = validate_packet_citations(
        parsed["what_changed"], allowed_shas, allowed_paths
    )
    stated_why = parsed["stated_why"]
    stated_why_items = (
        [{"sha": full_sha, "quote": stated_why}] if stated_why is not None else []
    )
    cited_files = _filter_cited_files(parsed["cited_files"], verified_citations, allowed_paths)
    cited_commits = [
        cit["ref"] for cit in verified_citations if cit.get("type") == "commit"
    ] or [full_sha]

    result = ExplanationResult(
        mode="llm",
        what_changed=cleaned_what or REFUSAL_MESSAGE,
        stated_why=stated_why,
        stated_why_items=stated_why_items,
        unanalyzed_parts=unanalyzed_parts,
        cited_files=cited_files,
        cited_commits=cited_commits,
        cached=False,
    )
    await asyncio.to_thread(
        db.set_ai_cache,
        "commit",
        full_sha,
        provider,
        model,
        PROMPT_VERSION,
        result.model_dump(),
    )
    return result


def _prepare_range_explain(
    db: RepoDatabase,
    bare_dir: Path,
    start_sha: str,
    end_sha: str,
    provider: str,
    model: str,
    profile: ProviderProfile,
    force: bool,
) -> tuple[ExplanationResult | None, dict[str, Any]]:
    resolved = resolve_commit_range(bare_dir, db, start_sha, end_sha)
    start = resolved["start_sha"]
    end = resolved["end_sha"]
    cache_key = f"{start}..{end}"

    if not force:
        cached_payload = db.get_ai_cache("range", cache_key, provider, model, PROMPT_VERSION)
        if cached_payload and cached_payload.get("mode") == "llm":
            return ExplanationResult(**{**cached_payload, "cached": True}), {}

    if resolved["mode"] == "linear":
        range_commits = resolved["commits"]
    else:
        range_commits = resolved["left_commits"] + resolved["right_commits"]

    combined_files = resolved["combined_files"]
    raw_diff, timed_out = _range_diff_text(bare_dir, resolved)
    diff_snippet, unanalyzed_parts = _prioritize_and_budget_diff(
        raw_diff, combined_files, profile.max_diff_chars, timed_out=timed_out
    )
    return None, {
        "resolved": resolved,
        "start": start,
        "end": end,
        "cache_key": cache_key,
        "range_commits": range_commits,
        "combined_files": combined_files,
        "diff_snippet": diff_snippet,
        "unanalyzed_parts": unanalyzed_parts,
    }


async def explain_range(
    db: RepoDatabase,
    bare_dir: Path,
    start_sha: str,
    end_sha: str,
    llm_client: LLMClient,
    profile: ProviderProfile,
    force: bool = False,
) -> ExplanationResult:
    """Produce a grounded explanation for a linear or divergent commit range."""
    bare_dir = Path(bare_dir)
    provider, model = _cache_identity(llm_client, profile)
    cached_res, ctx = await asyncio.to_thread(
        _prepare_range_explain,
        db,
        bare_dir,
        start_sha,
        end_sha,
        provider,
        model,
        profile,
        force,
    )
    if cached_res is not None:
        return cached_res

    resolved = ctx["resolved"]
    start = ctx["start"]
    end = ctx["end"]
    cache_key = ctx["cache_key"]
    range_commits = ctx["range_commits"]
    combined_files = ctx["combined_files"]
    diff_snippet = ctx["diff_snippet"]
    unanalyzed_parts = ctx["unanalyzed_parts"]

    commits_by_sha = {c["sha"]: _full_commit_message(c) for c in range_commits}
    allowed_shas = set(commits_by_sha.keys()) | {start, end}
    allowed_paths = _allowed_paths_from_files(combined_files)

    commit_lines: list[str] = []
    for c in range_commits[:25]:
        msg_preview = _full_commit_message(c).replace("\n", " | ")[:240]
        commit_lines.append(
            f"- {c['sha']} ({c.get('author_name', '')}, {c.get('author_date', '')}): {msg_preview}"
        )
    if len(range_commits) > 25:
        commit_lines.append(f"... and {len(range_commits) - 25} more commit(s)")

    system_prompt = (
        "You are a precise code-change analyst. Return ONLY a JSON object with keys: "
        '"what_changed" (concise summary citing [commit:sha] and [file:path] from the packet), '
        '"stated_why_quotes" (list of {"sha": "<commit_sha>", "quote": "<exact substring from that commit message>"}), '
        'and "cited_files" (list of changed file paths from the packet).'
    )
    user_prompt = (
        f"RANGE EVIDENCE PACKET\n"
        f"Topology: {resolved['mode']} | Start: {start} | End: {end} | Merge-Base: {resolved.get('merge_base')}\n"
        f"Commits in Range ({len(range_commits)}):\n"
        + ("\n".join(commit_lines) if commit_lines else "(none)")
        + f"\n\nCombined Changed Files ({len(combined_files)}):\n{_format_file_stats_lines(combined_files)}\n\n"
        f"Prioritized Diff:\n{diff_snippet or '(diff omitted or empty)'}"
    )
    trailing_rule = (
        "RULE: Output strict JSON only. Cite only [commit:sha] and [file:path] in the packet. "
        "Every quote in stated_why_quotes MUST be an exact verbatim substring from that sha's message."
    )

    try:
        resp = await llm_client.generate_complete(
            system_prompt, user_prompt, trailing_rule, json_mode=True
        )
        if getattr(resp, "cancelled", False) or not (resp.text or "").strip():
            raise LLMUnavailableError("Empty or cancelled LLM response.")
    except LLMUnavailableError:
        commit_refs = [c["sha"] for c in range_commits] or [start, end]
        subjects = "; ".join(
            f"[commit:{c['sha'][:7]}] {c.get('subject', '').strip()}"
            for c in range_commits[:5]
        )
        what_changed = (
            f"{resolved['mode'].capitalize()} range between [commit:{start[:7]}] and "
            f"[commit:{end[:7]}] spans {len(range_commits)} commit(s) and "
            f"{len(combined_files)} changed file(s)"
            + (f": {subjects}." if subjects else ".")
        )
        return ExplanationResult(
            mode="template_fallback",
            what_changed=what_changed,
            stated_why=None,
            stated_why_items=[],
            unanalyzed_parts=unanalyzed_parts,
            cited_files=[f["path"] for f in combined_files],
            cited_commits=commit_refs,
            cached=False,
        )

    parsed = parse_structured_explanation(resp.text, "")
    raw_dict = _extract_json_dict(resp.text or "") or {}
    raw_quotes = raw_dict.get("stated_why_quotes")
    if not isinstance(raw_quotes, list):
        raw_quotes = raw_dict.get("stated_why_items")
    verified_why_items = verify_range_why_quotes(
        raw_quotes if isinstance(raw_quotes, list) else [],
        commits_by_sha,
    )
    stated_why = (
        "\n".join(item["quote"] for item in verified_why_items)
        if verified_why_items
        else None
    )

    cleaned_what, verified_citations, _ = validate_packet_citations(
        parsed["what_changed"], allowed_shas, allowed_paths
    )
    cited_files = _filter_cited_files(parsed["cited_files"], verified_citations, allowed_paths)
    cited_commits = [
        cit["ref"] for cit in verified_citations if cit.get("type") == "commit"
    ]

    result = ExplanationResult(
        mode="llm",
        what_changed=cleaned_what or REFUSAL_MESSAGE,
        stated_why=stated_why,
        stated_why_items=verified_why_items,
        unanalyzed_parts=unanalyzed_parts,
        cited_files=cited_files,
        cited_commits=cited_commits,
        cached=False,
    )
    await asyncio.to_thread(
        db.set_ai_cache,
        "range",
        cache_key,
        provider,
        model,
        PROMPT_VERSION,
        result.model_dump(),
    )
    return result


def _prepare_module_explain(
    db: RepoDatabase,
    module_id: str,
    granularity: Literal["submodule", "top_level"],
    provider: str,
    model: str,
    profile: ProviderProfile,
    force: bool,
) -> tuple[ExplanationResult | None, dict[str, Any]]:
    with db.connect() as conn:
        mod_row = conn.execute(
            "SELECT * FROM modules WHERE id = ? AND granularity = ?",
            (module_id, granularity),
        ).fetchone()
        if mod_row is None:
            raise LookupError(f"Module {module_id!r} not found at granularity {granularity!r}.")

        file_rows = conn.execute(
            """
            SELECT path, language, parser_engine, symbols_json
            FROM module_files
            WHERE module_id = ? AND granularity = ?
            ORDER BY path ASC
            """,
            (module_id, granularity),
        ).fetchall()
        outgoing_rows = conn.execute(
            """
            SELECT target_module, weight, evidence_json
            FROM module_dependencies
            WHERE source_module = ? AND granularity = ?
            ORDER BY weight DESC, target_module ASC
            """,
            (module_id, granularity),
        ).fetchall()
        incoming_rows = conn.execute(
            """
            SELECT source_module, weight, evidence_json
            FROM module_dependencies
            WHERE target_module = ? AND granularity = ?
            ORDER BY weight DESC, source_module ASC
            """,
            (module_id, granularity),
        ).fetchall()

        module_paths = [r["path"] for r in file_rows]
        recent_commits: list[dict[str, Any]] = []
        if module_paths:
            placeholders = ",".join("?" for _ in module_paths)
            commit_rows = conn.execute(
                f"""
                SELECT DISTINCT c.sha, c.author_name, c.author_date, c.subject, c.body, c.row_index
                FROM commits c
                JOIN commit_files cf ON cf.commit_sha = c.sha
                WHERE cf.path IN ({placeholders})
                ORDER BY c.row_index ASC
                LIMIT 15
                """,
                module_paths,
            ).fetchall()
            recent_commits = [dict(r) for r in commit_rows]

    cache_key = f"{granularity}:{module_id}"
    if not force:
        cached_payload = db.get_ai_cache("module", cache_key, provider, model, PROMPT_VERSION)
        if cached_payload and cached_payload.get("mode") == "llm":
            return ExplanationResult(**{**cached_payload, "cached": True}), {}

    return None, {
        "mod_row": dict(mod_row),
        "file_rows": [dict(r) for r in file_rows],
        "outgoing_rows": [dict(r) for r in outgoing_rows],
        "incoming_rows": [dict(r) for r in incoming_rows],
        "module_paths": module_paths,
        "recent_commits": recent_commits,
        "cache_key": cache_key,
    }


async def explain_module(
    db: RepoDatabase,
    bare_dir: Path,
    module_id: str,
    granularity: Literal["submodule", "top_level"],
    llm_client: LLMClient,
    profile: ProviderProfile,
    force: bool = False,
) -> ExplanationResult:
    """Produce a grounded explanation for an analyzed repository module."""
    _ = bare_dir
    if granularity not in ("submodule", "top_level"):
        raise ValueError(f"Invalid granularity: {granularity!r}")

    provider, model = _cache_identity(llm_client, profile)
    cached_res, ctx = await asyncio.to_thread(
        _prepare_module_explain,
        db,
        module_id,
        granularity,
        provider,
        model,
        profile,
        force,
    )
    if cached_res is not None:
        return cached_res

    mod_row = ctx["mod_row"]
    file_rows = ctx["file_rows"]
    outgoing_rows = ctx["outgoing_rows"]
    incoming_rows = ctx["incoming_rows"]
    module_paths = ctx["module_paths"]
    recent_commits = ctx["recent_commits"]
    cache_key = ctx["cache_key"]

    sorted_files = sorted(
        file_rows,
        key=lambda f: (_file_priority(f["path"]), f["path"]),
    )
    unanalyzed_parts: list[dict[str, str]] = []
    file_lines: list[str] = []
    char_budget = max(400, profile.max_diff_chars)
    used_chars = 0
    for f in sorted_files:
        symbols = json.loads(f.get("symbols_json") or "[]")
        sym_text = ", ".join(symbols[:10]) if symbols else "(no symbols)"
        line = f"- {f['path']} [{f['language']}]: {sym_text}"
        if used_chars + len(line) > char_budget and file_lines:
            unanalyzed_parts.append({"path": f["path"], "reason": "skipped_context_budget"})
            continue
        file_lines.append(line)
        used_chars += len(line) + 1

    outgoing_lines = [
        f"- depends on {r['target_module']} (weight={r['weight']})" for r in outgoing_rows
    ]
    incoming_lines = [
        f"- depended on by {r['source_module']} (weight={r['weight']})" for r in incoming_rows
    ]
    commit_lines = [
        f"- {c['sha']} ({c['author_name']}, {c['author_date']}): {_full_commit_message(c)[:200]}"
        for c in recent_commits
    ]

    allowed_shas = {c["sha"] for c in recent_commits}
    allowed_paths = set(module_paths)
    commits_by_sha = {c["sha"]: _full_commit_message(c) for c in recent_commits}

    system_prompt = (
        "You are a precise software architecture analyst. Return ONLY a JSON object with keys: "
        '"what_changed" (concise description of the module\'s responsibility, files, dependencies, '
        'and recent commits citing [file:path] and [commit:sha]), '
        '"stated_why_quote" (an EXACT verbatim substring from a recent commit message if rationale '
        'is stated, or null), and "cited_files" (list of file paths in the module).'
    )
    user_prompt = (
        f"MODULE EVIDENCE PACKET\n"
        f"Module: {mod_row['id']} (granularity={granularity}, parsing_mode={mod_row['parsing_mode']}, "
        f"parser={mod_row['parser_engine']}, files={mod_row['file_count']})\n\n"
        f"Files & Symbols:\n" + ("\n".join(file_lines) or "(none)") + "\n\n"
        f"Outgoing Dependencies:\n" + ("\n".join(outgoing_lines) or "(none)") + "\n\n"
        f"Incoming Dependents:\n" + ("\n".join(incoming_lines) or "(none)") + "\n\n"
        f"Recent Commits:\n" + ("\n".join(commit_lines) or "(none)")
    )
    trailing_rule = (
        "RULE: Output strict JSON only. Cite only [file:path] and [commit:sha] present in the "
        "MODULE EVIDENCE PACKET. Set stated_why_quote to null if no recent commit states rationale."
    )

    try:
        resp = await llm_client.generate_complete(
            system_prompt, user_prompt, trailing_rule, json_mode=True
        )
        if getattr(resp, "cancelled", False) or not (resp.text or "").strip():
            raise LLMUnavailableError("Empty or cancelled LLM response.")
    except LLMUnavailableError:
        file_refs = ", ".join(f"[file:{p}]" for p in module_paths[:6])
        what_changed = (
            f"Module '{mod_row['id']}' ({granularity}, {mod_row['parsing_mode']}) contains "
            f"{mod_row['file_count']} file(s)"
            + (f" ({file_refs})" if file_refs else "")
            + f", {len(outgoing_rows)} outgoing dependenc(ies), and {len(incoming_rows)} dependent(s)."
        )
        return ExplanationResult(
            mode="template_fallback",
            what_changed=what_changed,
            stated_why=None,
            stated_why_items=[],
            unanalyzed_parts=unanalyzed_parts,
            cited_files=module_paths,
            cited_commits=[c["sha"] for c in recent_commits],
            cached=False,
        )

    parsed = parse_structured_explanation(resp.text, "")
    raw_dict = _extract_json_dict(resp.text or "") or {}
    verified_why_items = verify_range_why_quotes(
        raw_dict.get("stated_why_quotes")
        if isinstance(raw_dict.get("stated_why_quotes"), list)
        else [],
        commits_by_sha,
    )

    # Validate single stated_why_quote per-commit so quotes cannot span commit boundaries.
    raw_quote = raw_dict.get("stated_why_quote")
    if raw_quote is None:
        raw_quote = raw_dict.get("stated_why")
    if isinstance(raw_quote, str):
        seen_why = {(it["sha"], it["quote"]) for it in verified_why_items}
        for c_sha, msg in commits_by_sha.items():
            matched = verify_stated_why_quote(raw_quote, msg)
            if matched is not None and (c_sha, matched) not in seen_why:
                seen_why.add((c_sha, matched))
                verified_why_items.append({"sha": c_sha, "quote": matched})
                break

    stated_why = (
        verified_why_items[0]["quote"]
        if len(verified_why_items) == 1
        else ("\n".join(it["quote"] for it in verified_why_items) if verified_why_items else None)
    )

    cleaned_what, verified_citations, _ = validate_packet_citations(
        parsed["what_changed"], allowed_shas, allowed_paths
    )
    cited_files = _filter_cited_files(parsed["cited_files"], verified_citations, allowed_paths)
    cited_commits = [
        cit["ref"] for cit in verified_citations if cit.get("type") == "commit"
    ]

    result = ExplanationResult(
        mode="llm",
        what_changed=cleaned_what or REFUSAL_MESSAGE,
        stated_why=stated_why,
        stated_why_items=verified_why_items,
        unanalyzed_parts=unanalyzed_parts,
        cited_files=cited_files,
        cited_commits=cited_commits,
        cached=False,
    )
    await asyncio.to_thread(
        db.set_ai_cache,
        "module",
        cache_key,
        provider,
        model,
        PROMPT_VERSION,
        result.model_dump(),
    )
    return result


# ---------------------------------------------------------------------------
# Scoped SQLite fast-paths & Repo-wide / Scoped Evidence Retriever
# ---------------------------------------------------------------------------


def _normalize_scope(scope: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(scope, dict) or not scope.get("type"):
        return {"type": "repo"}
    return scope


def _try_fast_path(
    db: RepoDatabase,
    bare_dir: Path,
    question: str,
    scope: dict[str, Any],
) -> ChatResponse | None:
    scope_type = str(scope.get("type") or "repo").lower()
    if scope_type not in {"commit", "range", "module", "file"}:
        return None
    if _WHY_OR_REASONING_RE.search(question):
        return None

    is_who = bool(_WHO_RE.search(question))
    is_when = bool(_WHEN_RE.search(question))
    is_which_files = bool(_WHICH_FILES_RE.search(question))
    is_deps = bool(_DEPS_RE.search(question))

    if not (is_who or is_when or is_which_files or (scope_type == "module" and is_deps)):
        return None

    if scope_type == "commit":
        target = str(scope.get("id") or scope.get("sha") or "").strip()
        if not target:
            return None
        try:
            commit, files = _load_commit_context(db, bare_dir, target)
        except (InvalidGitRefError, CommitNotFoundError):
            return None

        full_sha = commit["sha"]
        evidence = [
            {
                "commit_sha": full_sha,
                "path": files[0]["path"] if files else None,
                "files": [f["path"] for f in files],
                "subject": commit.get("subject", ""),
                "author": commit.get("author_name", ""),
                "date": commit.get("author_date", ""),
                "source": "sqlite_fast_path",
            }
        ]
        if is_which_files:
            if not files:
                raw_ans = f"Commit [commit:{full_sha}] touched 0 recorded files."
            else:
                items = ", ".join(
                    f"[file:{f['path']}] ({f.get('status', 'M')}, +{f.get('additions', 0)}/-{f.get('deletions', 0)})"
                    for f in files[:20]
                )
                extra = f" and {len(files) - 20} more" if len(files) > 20 else ""
                raw_ans = f"Commit [commit:{full_sha}] touched {len(files)} file(s): {items}{extra}."
        elif is_who:
            raw_ans = (
                f"Commit [commit:{full_sha}] was authored by {commit.get('author_name', 'unknown')} "
                f"<{commit.get('author_email', '')}> on {commit.get('author_date', 'unknown')}."
            )
        else:
            raw_ans = (
                f"Commit [commit:{full_sha}] has author date {commit.get('author_date', 'unknown')} "
                f"and committer date {commit.get('committer_date', 'unknown')}."
            )

        cleaned, citations, _ = validate_packet_citations(
            raw_ans, {full_sha}, {f["path"] for f in files if f.get("path")}
        )
        return ChatResponse(
            mode="fast_path",
            answer=cleaned,
            citations=citations,
            evidence=evidence,
            stripped_unverified=[],
        )

    if scope_type == "range":
        start = str(scope.get("start") or scope.get("start_sha") or "").strip()
        end = str(scope.get("end") or scope.get("end_sha") or "").strip()
        if (not start or not end) and isinstance(scope.get("id"), str) and ".." in scope["id"]:
            parts = scope["id"].split("..", 1)
            start, end = parts[0].strip(), parts[1].strip()
        if not start or not end:
            return None
        try:
            resolved = resolve_commit_range(bare_dir, db, start, end)
        except (InvalidGitRefError, CommitNotFoundError):
            return None

        commits = (
            resolved["commits"]
            if resolved["mode"] == "linear"
            else resolved["left_commits"] + resolved["right_commits"]
        )
        combined_files = resolved["combined_files"]
        allowed_shas = {c["sha"] for c in commits} | {resolved["start_sha"], resolved["end_sha"]}
        allowed_paths = _allowed_paths_from_files(combined_files)
        evidence = [
            {
                "commit_sha": c["sha"],
                "subject": c.get("subject", ""),
                "author": c.get("author_name", ""),
                "date": c.get("author_date", ""),
                "source": "sqlite_fast_path",
            }
            for c in commits[:15]
        ]

        if is_which_files:
            file_list = ", ".join(f"[file:{f['path']}]" for f in combined_files[:20])
            raw_ans = (
                f"Range [commit:{resolved['start_sha']}]..[commit:{resolved['end_sha']}] "
                f"changed {len(combined_files)} file(s)"
                + (f": {file_list}." if file_list else ".")
            )
        elif is_who:
            counts: dict[str, int] = defaultdict(int)
            for c in commits:
                counts[c.get("author_name") or c.get("author_email") or "unknown"] += 1
            summary = ", ".join(
                f"{name} ({cnt})" for name, cnt in sorted(counts.items(), key=lambda x: -x[1])
            )
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:5])
            raw_ans = (
                f"Contributors across {len(commits)} commit(s) ({refs}): {summary or 'none'}."
            )
        else:
            dates = sorted(c["author_date"] for c in commits if c.get("author_date"))
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:5])
            if dates:
                raw_ans = (
                    f"Commits in range ({refs}) span from {dates[0]} to {dates[-1]}."
                )
            else:
                raw_ans = f"No dated commits found in range [commit:{resolved['start_sha']}]..[commit:{resolved['end_sha']}]."

        cleaned, citations, _ = validate_packet_citations(raw_ans, allowed_shas, allowed_paths)
        return ChatResponse(
            mode="fast_path",
            answer=cleaned,
            citations=citations,
            evidence=evidence,
            stripped_unverified=[],
        )

    if scope_type == "module":
        mod_id = str(scope.get("id") or "").strip()
        granularity = str(scope.get("granularity") or "submodule")
        if not mod_id:
            return None

        with db.connect() as conn:
            mod_row = conn.execute(
                "SELECT id FROM modules WHERE id = ? AND granularity = ?",
                (mod_id, granularity),
            ).fetchone()
            if mod_row is None:
                return None
            file_rows = conn.execute(
                "SELECT path FROM module_files WHERE module_id = ? AND granularity = ? ORDER BY path ASC",
                (mod_id, granularity),
            ).fetchall()
            mod_paths = [r["path"] for r in file_rows]
            outgoing = conn.execute(
                "SELECT target_module, weight, evidence_json FROM module_dependencies WHERE source_module = ? AND granularity = ? ORDER BY weight DESC, target_module ASC",
                (mod_id, granularity),
            ).fetchall()
            incoming = conn.execute(
                "SELECT source_module, weight, evidence_json FROM module_dependencies WHERE target_module = ? AND granularity = ? ORDER BY weight DESC, source_module ASC",
                (mod_id, granularity),
            ).fetchall()
            commits: list[dict[str, Any]] = []
            if mod_paths:
                placeholders = ",".join("?" for _ in mod_paths)
                commits = [
                    dict(r)
                    for r in conn.execute(
                        f"""
                        SELECT DISTINCT c.sha, c.author_name, c.author_email, c.author_date, c.subject, c.row_index
                        FROM commits c
                        JOIN commit_files cf ON cf.commit_sha = c.sha
                        WHERE cf.path IN ({placeholders})
                        ORDER BY c.row_index ASC
                        """,
                        mod_paths,
                    ).fetchall()
                ]

        allowed_shas = {c["sha"] for c in commits}
        allowed_paths = set(mod_paths)
        dependency_paths: list[str] = []
        for dependency in [*outgoing, *incoming]:
            for item in json.loads(dependency["evidence_json"] or "[]"):
                source_path = item.get("source_file")
                if source_path:
                    allowed_paths.add(source_path)
                    dependency_paths.append(source_path)
        evidence = [
            {
                "commit_sha": c["sha"],
                "subject": c["subject"],
                "author": c["author_name"],
                "date": c["author_date"],
                "source": "sqlite_fast_path",
            }
            for c in commits[:10]
        ] or [{"commit_sha": None, "path": p, "source": "sqlite_fast_path"} for p in mod_paths[:10]]

        if is_deps:
            q_lower = question.lower()
            wants_incoming = bool(_INCOMING_DEPS_RE.search(q_lower))
            q_without_incoming = _INCOMING_DEPS_RE.sub(" ", q_lower)
            wants_outgoing = bool(_OUTGOING_DEPS_RE.search(q_without_incoming))
            if not wants_incoming and not wants_outgoing:
                wants_incoming = True
                wants_outgoing = True
            parts: list[str] = []
            if wants_outgoing:
                out_str = ", ".join(f"{r['target_module']} (weight={r['weight']})" for r in outgoing)
                parts.append(f"Module '{mod_id}' depends on: {out_str or 'none'}.")
            if wants_incoming:
                in_str = ", ".join(f"{r['source_module']} (weight={r['weight']})" for r in incoming)
                parts.append(f"Modules depending on '{mod_id}': {in_str or 'none'}.")
            refs = dependency_paths[:5] or mod_paths[:1]
            raw_ans = " ".join(parts) + " " + ", ".join(f"[file:{path}]" for path in refs)
        elif is_which_files:
            items = ", ".join(f"[file:{p}]" for p in mod_paths[:25])
            raw_ans = f"Module '{mod_id}' contains {len(mod_paths)} file(s): {items or 'none'}."
        elif is_who:
            counts: dict[str, int] = defaultdict(int)
            for c in commits:
                counts[c["author_name"] or c["author_email"] or "unknown"] += 1
            summary = ", ".join(
                f"{name} ({cnt})" for name, cnt in sorted(counts.items(), key=lambda x: -x[1])
            )
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:5])
            raw_ans = f"Contributors to module '{mod_id}' ({refs}): {summary or 'none'}."
        else:
            dates = sorted(c["author_date"] for c in commits if c.get("author_date"))
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:5])
            raw_ans = (
                f"Module '{mod_id}' commits ({refs}) span {dates[0]} to {dates[-1]}."
                if dates
                else f"No commit dates recorded for module '{mod_id}'."
            )

        cleaned, citations, _ = validate_packet_citations(raw_ans, allowed_shas, allowed_paths)
        return ChatResponse(
            mode="fast_path",
            answer=cleaned,
            citations=citations,
            evidence=evidence,
            stripped_unverified=[],
        )

    if scope_type == "file":
        target_path = _normalize_repo_path(str(scope.get("id") or scope.get("path") or ""))
        if not target_path:
            return None
        with db.connect() as conn:
            commit_rows = conn.execute(
                """
                SELECT c.sha, c.author_name, c.author_email, c.author_date, c.subject, cf.status
                FROM commits c
                JOIN commit_files cf ON cf.commit_sha = c.sha
                WHERE cf.path = ? OR cf.old_path = ?
                ORDER BY c.author_date ASC, c.row_index DESC
                """,
                (target_path, target_path),
            ).fetchall()
        if not commit_rows:
            return None

        commits = [dict(r) for r in commit_rows]
        allowed_shas = {c["sha"] for c in commits}
        allowed_paths = {target_path}
        evidence = [
            {
                "commit_sha": c["sha"],
                "path": target_path,
                "subject": c["subject"],
                "author": c["author_name"],
                "date": c["author_date"],
                "source": "sqlite_fast_path",
            }
            for c in commits[:10]
        ]
        if is_who:
            counts: dict[str, int] = defaultdict(int)
            for c in commits:
                counts[c["author_name"] or c["author_email"] or "unknown"] += 1
            summary = ", ".join(
                f"{name} ({cnt})" for name, cnt in sorted(counts.items(), key=lambda x: -x[1])
            )
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:5])
            raw_ans = f"[file:{target_path}] was changed by {summary} (commits: {refs})."
        elif is_when:
            first_c, last_c = commits[0], commits[-1]
            raw_ans = (
                f"[file:{target_path}] was first touched on {first_c['author_date']} in "
                f"[commit:{first_c['sha']}] and most recently on {last_c['author_date']} in "
                f"[commit:{last_c['sha']}]."
            )
        else:
            refs = ", ".join(f"[commit:{c['sha']}]" for c in commits[:10])
            raw_ans = f"[file:{target_path}] was touched in {len(commits)} commit(s): {refs}."

        cleaned, citations, _ = validate_packet_citations(raw_ans, allowed_shas, allowed_paths)
        return ChatResponse(
            mode="fast_path",
            answer=cleaned,
            citations=citations,
            evidence=evidence,
            stripped_unverified=[],
        )

    return None


def _tokenize_question(question: str) -> tuple[list[str], list[str], list[str]]:
    """Return (core_tokens, fts_expanded_tokens, pickaxe_tokens)."""
    raw_words = _WORD_RE.findall(question)
    core_tokens: list[str] = []
    seen_core: set[str] = set()
    pickaxe_candidates: list[str] = []
    seen_pickaxe_lower: set[str] = set()

    for raw in raw_words:
        low_raw = raw.lower()
        if low_raw in _STOPWORDS or len(low_raw) < 2:
            continue

        camel_split = _CAMEL_RE.sub(r"\1 \2", raw)
        parts: list[str] = []
        for chunk in camel_split.split():
            parts.extend(p for p in chunk.split("_") if p)

        # Preserve original case for composite/caseful identifiers in pickaxe search
        if _PICKAXE_SAFE_RE.fullmatch(raw) and low_raw not in seen_pickaxe_lower:
            seen_pickaxe_lower.add(low_raw)
            pickaxe_candidates.append(raw)

        for part in parts:
            p_low = part.lower()
            if p_low in _STOPWORDS or len(p_low) < 2:
                continue
            if p_low not in seen_core:
                seen_core.add(p_low)
                core_tokens.append(p_low)
            if p_low not in seen_pickaxe_lower and _PICKAXE_SAFE_RE.fullmatch(part):
                seen_pickaxe_lower.add(p_low)
                pickaxe_candidates.append(part)

        if low_raw not in seen_core:
            seen_core.add(low_raw)
            core_tokens.append(low_raw)

    # Add all core tokens first so earlier synonym groups never evict later core tokens
    fts_tokens: list[str] = []
    seen_fts: set[str] = set()
    for tok in core_tokens:
        if tok not in seen_fts:
            seen_fts.add(tok)
            fts_tokens.append(tok)
    for tok in core_tokens:
        group = _SYNONYM_LOOKUP.get(tok)
        if group:
            for syn in sorted(group):
                if syn not in seen_fts:
                    seen_fts.add(syn)
                    fts_tokens.append(syn)

    # Prefer specific code tokens (longer / non-synonym-generic) up to 3 for pickaxe
    pickaxe_tokens = sorted(
        pickaxe_candidates, key=lambda t: (-len(t), t.lower())
    )[:3]
    return core_tokens, fts_tokens[:16], pickaxe_tokens


def _run_pickaxe_search(bare_dir: Path, token: str, limit: int = 5) -> list[str]:
    if not _PICKAXE_SAFE_RE.fullmatch(token):
        return []
    for extra_flags in ([], ["-i"]):
        try:
            res = subprocess.run(
                [
                    "git",
                    "-C",
                    str(bare_dir),
                    "log",
                    *extra_flags,
                    "-S",
                    token,
                    "--all",
                    "--reverse",
                    "--format=%H",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                timeout=3.0,
                env=_git_env(),
            )
        except subprocess.TimeoutExpired:
            return []
        if res.returncode != 0:
            continue
        shas = [
            line.strip()
            for line in res.stdout.decode("ascii", errors="replace").splitlines()
            if line.strip()
        ]
        if shas:
            return shas[:limit]
    return []


def _retrieve_repo_evidence(
    db: RepoDatabase,
    bare_dir: Path,
    question: str,
    max_evidence: int,
) -> list[dict[str, Any]]:
    core_tokens, fts_tokens, pickaxe_tokens = _tokenize_question(question)
    if not fts_tokens and not pickaxe_tokens:
        return []

    is_when_added = bool(_WHEN_ADDED_RE.search(question))
    commit_scores: dict[str, float] = defaultdict(float)
    commit_sources: dict[str, set[str]] = defaultdict(set)
    file_scores: dict[str, float] = defaultdict(float)
    file_hits: dict[str, dict[str, Any]] = {}

    # 1. Pickaxe search (-S) for feature-origin / when_added questions
    if is_when_added:
        for tok in pickaxe_tokens:
            pickaxe_shas = _run_pickaxe_search(bare_dir, tok, limit=5)
            for idx, sha in enumerate(pickaxe_shas):
                commit_scores[sha] += 100.0 - idx * 10.0
                commit_sources[sha].add("pickaxe")

    # 2. commit_files filename matching for core tokens
    with db.connect() as conn:
        for tok in core_tokens[:6]:
            rows = conn.execute(
                """
                SELECT cf.commit_sha, cf.path
                FROM commit_files cf
                JOIN commits c ON c.sha = cf.commit_sha
                WHERE LOWER(cf.path) LIKE ?
                ORDER BY c.author_date ASC
                LIMIT 15
                """,
                (f"%{tok}%",),
            ).fetchall()
            for idx, r in enumerate(rows):
                sha = r["commit_sha"]
                commit_scores[sha] += (35.0 if is_when_added else 20.0) - idx * 0.5
                commit_sources[sha].add("commit_files")

    # 3. FTS5 search over commits and files (queried per token so synonym expansion acts as OR)
    for tok in fts_tokens:
        is_core = tok in core_tokens
        weight = 15.0 if is_core else 8.0
        for hit in db.search_commits_fts(tok, limit=10):
            sha = hit["sha"]
            commit_scores[sha] += weight
            commit_sources[sha].add("fts_commits")
        for hit in db.search_files_fts(tok, limit=10):
            path = hit["path"]
            file_scores[path] += weight
            file_hits.setdefault(path, hit)

    # Link matched HEAD files back to commits touching them
    if file_hits:
        with db.connect() as conn:
            for path, fscore in sorted(file_scores.items(), key=lambda x: -x[1])[:8]:
                rows = conn.execute(
                    """
                    SELECT c.sha
                    FROM commits c
                    JOIN commit_files cf ON cf.commit_sha = c.sha
                    WHERE cf.path = ?
                    ORDER BY c.row_index ASC
                    LIMIT 3
                    """,
                    (path,),
                ).fetchall()
                for idx, r in enumerate(rows):
                    sha = r["sha"]
                    commit_scores[sha] += fscore * 0.6 - idx * 1.0
                    commit_sources[sha].add("fts_files")

    if not commit_scores and not file_hits:
        return []

    ranked_shas = [
        sha for sha, _ in sorted(commit_scores.items(), key=lambda x: (-x[1], x[0]))
    ][:max_evidence]

    evidence: list[dict[str, Any]] = []
    if ranked_shas:
        with db.connect() as conn:
            placeholders = ",".join("?" for _ in ranked_shas)
            c_rows = conn.execute(
                f"SELECT sha, author_name, author_date, subject, body FROM commits WHERE sha IN ({placeholders})",
                ranked_shas,
            ).fetchall()
            f_rows = conn.execute(
                f"SELECT commit_sha, path, status, additions, deletions FROM commit_files WHERE commit_sha IN ({placeholders})",
                ranked_shas,
            ).fetchall()
        by_sha = {r["sha"]: dict(r) for r in c_rows}
        files_by_sha: dict[str, list[str]] = defaultdict(list)
        for fr in f_rows:
            files_by_sha[fr["commit_sha"]].append(fr["path"])

        for sha in ranked_shas:
            c = by_sha.get(sha)
            if c is None:
                continue
            touched = files_by_sha.get(sha, [])
            msg = _full_commit_message(c)[:400]
            evidence.append(
                {
                    "commit_sha": sha,
                    "path": touched[0] if touched else None,
                    "files": touched,
                    "author": c["author_name"],
                    "date": c["author_date"],
                    "subject": c["subject"],
                    "snippet": msg,
                    "source": ",".join(sorted(commit_sources[sha])),
                }
            )

    remaining_slots = max(0, max_evidence - len(evidence))
    if remaining_slots > 0 and file_hits:
        already_paths = {p for ev in evidence for p in ev.get("files", [])}
        for path, _ in sorted(file_scores.items(), key=lambda x: -x[1]):
            if remaining_slots <= 0:
                break
            if path in already_paths:
                continue
            fhit = file_hits[path]
            evidence.append(
                {
                    "commit_sha": None,
                    "path": path,
                    "files": [path],
                    "module_id": fhit.get("module_id"),
                    "symbols": fhit.get("symbols", ""),
                    "snippet": (fhit.get("content_preview") or "")[:400],
                    "source": "fts_files",
                }
            )
            remaining_slots -= 1

    return evidence[:max_evidence]


def _retrieve_scoped_evidence(
    db: RepoDatabase,
    bare_dir: Path,
    scope: dict[str, Any],
    profile: ProviderProfile,
) -> list[dict[str, Any]]:
    scope_type = str(scope.get("type") or "repo").lower()
    if scope_type == "commit":
        target = str(scope.get("id") or scope.get("sha") or "").strip()
        if not target:
            return []
        try:
            commit, files = _load_commit_context(db, bare_dir, target)
        except (InvalidGitRefError, CommitNotFoundError):
            return []
        raw_diff, timed_out = _commit_diff_text(bare_dir, commit)
        diff_snippet, _ = _prioritize_and_budget_diff(
            raw_diff, files, profile.max_diff_chars, timed_out=timed_out
        )
        return [
            {
                "commit_sha": commit["sha"],
                "path": files[0]["path"] if files else None,
                "files": [f["path"] for f in files],
                "author": commit.get("author_name", ""),
                "date": commit.get("author_date", ""),
                "subject": commit.get("subject", ""),
                "snippet": f"{_full_commit_message(commit)}\n\n{diff_snippet}".strip(),
                "source": "scope_commit",
            }
        ]

    if scope_type == "range":
        start = str(scope.get("start") or scope.get("start_sha") or "").strip()
        end = str(scope.get("end") or scope.get("end_sha") or "").strip()
        if (not start or not end) and isinstance(scope.get("id"), str) and ".." in scope["id"]:
            start, end = [p.strip() for p in scope["id"].split("..", 1)]
        if not start or not end:
            return []
        try:
            resolved = resolve_commit_range(bare_dir, db, start, end)
        except (InvalidGitRefError, CommitNotFoundError):
            return []
        commits = (
            resolved["commits"]
            if resolved["mode"] == "linear"
            else resolved["left_commits"] + resolved["right_commits"]
        )
        combined = [f["path"] for f in resolved["combined_files"]]
        return [
            {
                "commit_sha": c["sha"],
                "path": combined[0] if combined else None,
                "files": combined,
                "author": c.get("author_name", ""),
                "date": c.get("author_date", ""),
                "subject": c.get("subject", ""),
                "snippet": _full_commit_message(c)[:400],
                "source": "scope_range",
            }
            for c in commits[: profile.max_evidence]
        ]

    if scope_type == "module":
        mod_id = str(scope.get("id") or "").strip()
        granularity = str(scope.get("granularity") or "submodule")
        if not mod_id:
            return []
        with db.connect() as conn:
            mod_row = conn.execute(
                "SELECT id, parsing_mode, parser_engine, file_count FROM modules WHERE id = ? AND granularity = ?",
                (mod_id, granularity),
            ).fetchone()
            file_rows = conn.execute(
                "SELECT path, language, symbols_json FROM module_files WHERE module_id = ? AND granularity = ? ORDER BY path ASC",
                (mod_id, granularity),
            ).fetchall()
            mod_paths = [r["path"] for r in file_rows]
            if not mod_paths:
                return []
            outgoing_rows = conn.execute(
                "SELECT target_module, weight FROM module_dependencies WHERE source_module = ? AND granularity = ? ORDER BY weight DESC, target_module ASC",
                (mod_id, granularity),
            ).fetchall()
            incoming_rows = conn.execute(
                "SELECT source_module, weight FROM module_dependencies WHERE target_module = ? AND granularity = ? ORDER BY weight DESC, source_module ASC",
                (mod_id, granularity),
            ).fetchall()
            placeholders = ",".join("?" for _ in mod_paths)
            commit_limit = max(0, profile.max_evidence - 1) if profile.max_evidence > 1 else 0
            commit_rows = (
                conn.execute(
                    f"""
                    SELECT DISTINCT c.sha, c.author_name, c.author_date, c.subject, c.body, c.row_index
                    FROM commits c
                    JOIN commit_files cf ON cf.commit_sha = c.sha
                    WHERE cf.path IN ({placeholders})
                    ORDER BY c.row_index ASC
                    LIMIT ?
                    """,
                    (*mod_paths, commit_limit),
                ).fetchall()
                if commit_limit > 0
                else []
            )
            commit_files_by_sha: dict[str, list[str]] = defaultdict(list)
            if commit_rows:
                commit_shas = [r["sha"] for r in commit_rows]
                sha_placeholders = ",".join("?" for _ in commit_shas)
                cf_rows = conn.execute(
                    f"""
                    SELECT commit_sha, path
                    FROM commit_files
                    WHERE commit_sha IN ({sha_placeholders}) AND path IN ({placeholders})
                    ORDER BY path ASC
                    """,
                    (*commit_shas, *mod_paths),
                ).fetchall()
                for cf in cf_rows:
                    commit_files_by_sha[cf["commit_sha"]].append(cf["path"])

        sorted_files = sorted(
            file_rows,
            key=lambda r: (_file_priority(r["path"]), r["path"]),
        )
        summary_budget = max(400, profile.max_diff_chars // 2)
        file_lines: list[str] = []
        budgeted_paths: list[str] = []
        used_chars = 0
        for row in sorted_files:
            try:
                raw_symbols = json.loads(row["symbols_json"] or "[]")
            except (TypeError, ValueError):
                raw_symbols = []
            symbols = [str(s) for s in raw_symbols if isinstance(s, str) and s.strip()]
            sym_text = ", ".join(symbols[:10]) if symbols else "(no symbols)"
            line = f"- {row['path']} [{row['language']}]: {sym_text}"
            if used_chars + len(line) > summary_budget and file_lines:
                break
            file_lines.append(line)
            budgeted_paths.append(row["path"])
            used_chars += len(line) + 1

        parsing_mode = mod_row["parsing_mode"] if mod_row else "unknown"
        outgoing_lines = [
            f"- depends on {r['target_module']} (weight={r['weight']})"
            for r in outgoing_rows[:12]
        ]
        incoming_lines = [
            f"- depended on by {r['source_module']} (weight={r['weight']})"
            for r in incoming_rows[:12]
        ]
        summary_snippet = (
            f"Module {mod_id} (granularity={granularity}, parsing_mode={parsing_mode}, "
            f"files={len(file_rows)}, outgoing={len(outgoing_rows)}, incoming={len(incoming_rows)})\n"
            f"Files & Symbols (showing {len(budgeted_paths)} of {len(file_rows)}):\n"
            + ("\n".join(file_lines) or "(none)")
            + "\nOutgoing Dependencies:\n"
            + ("\n".join(outgoing_lines) or "(none)")
            + "\nIncoming Dependents:\n"
            + ("\n".join(incoming_lines) or "(none)")
        )
        summary_item: dict[str, Any] = {
            "commit_sha": None,
            "path": budgeted_paths[0] if budgeted_paths else None,
            "files": budgeted_paths,
            "serialized_paths": budgeted_paths,
            "subject": f"Module {mod_id} summary ({len(file_rows)} files)",
            "outgoing_dependencies": [
                {"target_module": r["target_module"], "weight": r["weight"]}
                for r in outgoing_rows
            ],
            "incoming_dependents": [
                {"source_module": r["source_module"], "weight": r["weight"]}
                for r in incoming_rows
            ],
            "snippet": summary_snippet,
            "source": "scope_module_summary",
        }
        evidence: list[dict[str, Any]] = [summary_item]
        for r in commit_rows:
            touched_in_mod = sorted(
                commit_files_by_sha.get(r["sha"], []),
                key=lambda p: (_file_priority(p), p),
            )
            evidence.append(
                {
                    "commit_sha": r["sha"],
                    "path": touched_in_mod[0] if touched_in_mod else None,
                    "files": touched_in_mod,
                    "author": r["author_name"],
                    "date": r["author_date"],
                    "subject": r["subject"],
                    "snippet": f"{r['subject']}\n{r['body']}".strip()[:400],
                    "source": "scope_module",
                }
            )
        return evidence[: profile.max_evidence]

    if scope_type == "file":
        target_path = _normalize_repo_path(str(scope.get("id") or scope.get("path") or ""))
        if not target_path:
            return []
        with db.connect() as conn:
            commit_rows = conn.execute(
                """
                SELECT c.sha, c.author_name, c.author_date, c.subject, c.body
                FROM commits c
                JOIN commit_files cf ON cf.commit_sha = c.sha
                WHERE cf.path = ? OR cf.old_path = ?
                ORDER BY c.row_index ASC
                LIMIT ?
                """,
                (target_path, target_path, profile.max_evidence),
            ).fetchall()
        return [
            {
                "commit_sha": r["sha"],
                "path": target_path,
                "files": [target_path],
                "author": r["author_name"],
                "date": r["author_date"],
                "subject": r["subject"],
                "snippet": f"{r['subject']}\n{r['body']}".strip()[:400],
                "source": "scope_file",
            }
            for r in commit_rows
        ]

    return []


_MAX_PACKET_HEADER_FILES = 8


def _build_evidence_packet(evidence: list[dict[str, Any]]) -> tuple[str, set[str]]:
    blocks: list[str] = []
    serialized_paths: set[str] = set()
    for idx, ev in enumerate(evidence, start=1):
        sha = ev.get("commit_sha")
        raw_files = [
            p
            for p in (ev.get("files") or ([ev["path"]] if ev.get("path") else []))
            if isinstance(p, str) and p
        ]
        shown_files = raw_files[:_MAX_PACKET_HEADER_FILES]
        header_parts = [f"[{idx}]"]
        if sha:
            header_parts.append(f"commit:{sha}")
        if shown_files:
            header_parts.append("files:" + ", ".join(shown_files))
            serialized_paths.update(shown_files)
        if ev.get("author"):
            header_parts.append(f"author:{ev['author']}")
        if ev.get("date"):
            header_parts.append(f"date:{ev['date']}")
        snippet = (ev.get("snippet") or ev.get("subject") or "").strip()
        for sp in ev.get("serialized_paths") or ():
            if isinstance(sp, str) and sp and sp in snippet:
                serialized_paths.add(sp)
        blocks.append(f"{' | '.join(header_parts)}\n{snippet}")
    return "\n\n".join(blocks), serialized_paths


def _format_evidence_packet(evidence: list[dict[str, Any]]) -> str:
    packet_block, _ = _build_evidence_packet(evidence)
    return packet_block


def _format_history(history: list[dict[str, str]]) -> str:
    if not history:
        return ""
    lines: list[str] = []
    for msg in history[-6:]:
        role = str(msg.get("role") or "user").strip()
        content = str(msg.get("content") or "").strip()[:300]
        if content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _build_retrieval_only_answer(
    evidence: list[dict[str, Any]],
    allowed_shas: set[str],
    allowed_paths: set[str],
) -> tuple[str, list[dict], list[str]]:
    lines = ["LLM unavailable; showing retrieved repository evidence:"]
    for ev in evidence:
        parts: list[str] = []
        if ev.get("commit_sha"):
            parts.append(f"[commit:{ev['commit_sha']}]")
        if ev.get("path"):
            parts.append(f"[file:{ev['path']}]")
        detail = (ev.get("subject") or ev.get("snippet") or "").strip().splitlines()[0:1]
        summary = detail[0][:160] if detail else ""
        lines.append(f"- {' '.join(parts)}: {summary}".strip())
    return validate_packet_citations("\n".join(lines), allowed_shas, allowed_paths)


def _prepare_chat(
    db: RepoDatabase,
    bare_dir: Path,
    question: str,
    scope: dict[str, Any] | None,
    history: list[dict[str, str]],
    profile: ProviderProfile,
) -> _PreparedChat:
    bare_dir = Path(bare_dir)
    norm_scope = _normalize_scope(scope)

    fast = _try_fast_path(db, bare_dir, question, norm_scope)
    if fast is not None:
        return _PreparedChat(immediate_response=fast)

    scope_type = str(norm_scope.get("type") or "repo").lower()
    if scope_type == "repo":
        evidence = _retrieve_repo_evidence(db, bare_dir, question, profile.max_evidence)
    else:
        evidence = _retrieve_scoped_evidence(db, bare_dir, norm_scope, profile)

    if not evidence:
        return _PreparedChat(
            immediate_response=ChatResponse(
                mode="llm",
                answer=REFUSAL_MESSAGE,
                citations=[],
                evidence=[],
                stripped_unverified=[],
            )
        )

    allowed_shas = {ev["commit_sha"] for ev in evidence if ev.get("commit_sha")}
    history_block = _format_history(history)
    packet_block, allowed_paths = _build_evidence_packet(evidence)
    user_parts: list[str] = []
    if history_block:
        user_parts.append(f"CONVERSATION HISTORY:\n{history_block}")
    user_parts.append(f"EVIDENCE PACKET:\n{packet_block}")
    user_parts.append(f"QUESTION:\n{question.strip()}")

    system_prompt = (
        "You are a repository history assistant. Answer using ONLY facts from the Evidence Packet. "
        "Cite commits as [commit:<sha>] and files as [file:<path>]."
    )
    trailing_rule = (
        f"RULE: Cite ONLY [commit:<sha>] and [file:<path>] values present in the EVIDENCE PACKET. "
        f"If the EVIDENCE PACKET lacks enough information to answer, reply exactly: {REFUSAL_MESSAGE!r}"
    )

    return _PreparedChat(
        immediate_response=None,
        evidence=evidence,
        allowed_shas=allowed_shas,
        allowed_paths=allowed_paths,
        system_prompt=system_prompt,
        user_prompt="\n\n".join(user_parts),
        trailing_rule=trailing_rule,
    )


async def answer_chat(
    db: RepoDatabase,
    bare_dir: Path,
    question: str,
    scope: dict[str, Any] | None,
    history: list[dict[str, str]],
    llm_client: LLMClient,
    profile: ProviderProfile,
) -> ChatResponse:
    """Answer a scoped or repo-wide question using SQLite fast-paths, pickaxe/FTS, and packet citations."""
    prep = await asyncio.to_thread(
        _prepare_chat, db, bare_dir, question, scope, history, profile
    )
    if prep.immediate_response is not None:
        return prep.immediate_response

    try:
        resp = await llm_client.generate_complete(
            prep.system_prompt,
            prep.user_prompt,
            prep.trailing_rule,
            json_mode=False,
        )
        if getattr(resp, "cancelled", False) or not (resp.text or "").strip():
            raise LLMUnavailableError("Empty or cancelled LLM response.")
    except LLMUnavailableError:
        cleaned, citations, stripped = _build_retrieval_only_answer(
            prep.evidence, prep.allowed_shas, prep.allowed_paths
        )
        return ChatResponse(
            mode="retrieval_only",
            answer=cleaned,
            citations=citations,
            evidence=prep.evidence,
            stripped_unverified=stripped,
        )

    cleaned, citations, stripped = validate_packet_citations(
        resp.text, prep.allowed_shas, prep.allowed_paths
    )
    if not cleaned:
        cleaned = REFUSAL_MESSAGE
        citations = []
    return ChatResponse(
        mode="llm",
        answer=cleaned,
        citations=citations,
        evidence=prep.evidence,
        stripped_unverified=stripped,
    )


async def stream_chat_events(
    db: RepoDatabase,
    bare_dir: Path,
    question: str,
    scope: dict[str, Any] | None,
    history: list[dict[str, str]],
    llm_client: LLMClient,
    profile: ProviderProfile,
    *,
    is_disconnected: Any = None,
):
    """Yield SSE event dicts for fast-path, grounded LLM streaming, or retrieval-only fallback."""
    prep = await asyncio.to_thread(
        _prepare_chat, db, bare_dir, question, scope, history, profile
    )
    if prep.immediate_response is not None:
        resp = prep.immediate_response
        yield {"type": "meta", "mode": resp.mode, "evidence": resp.evidence}
        if resp.answer:
            yield {"type": "token", "delta": resp.answer}
        yield {"type": "done", **resp.model_dump()}
        return

    yield {"type": "meta", "mode": "llm", "evidence": prep.evidence}
    chunks: list[str] = []
    try:
        async for delta in llm_client.generate_stream(
            prep.system_prompt,
            prep.user_prompt,
            prep.trailing_rule,
            json_mode=False,
            is_disconnected=is_disconnected,
        ):
            if is_disconnected is not None and await is_disconnected():
                return
            chunks.append(delta)
            yield {"type": "token", "delta": delta}
    except LLMUnavailableError:
        cleaned, citations, stripped = _build_retrieval_only_answer(
            prep.evidence, prep.allowed_shas, prep.allowed_paths
        )
        if not chunks and cleaned:
            yield {"type": "token", "delta": cleaned}
        yield {
            "type": "done",
            "mode": "retrieval_only",
            "answer": cleaned,
            "citations": citations,
            "evidence": prep.evidence,
            "stripped_unverified": stripped,
        }
        return

    if is_disconnected is not None and await is_disconnected():
        return

    raw_text = "".join(chunks)
    if not raw_text.strip():
        cleaned, citations, stripped = _build_retrieval_only_answer(
            prep.evidence, prep.allowed_shas, prep.allowed_paths
        )
        yield {"type": "token", "delta": cleaned}
        yield {
            "type": "done",
            "mode": "retrieval_only",
            "answer": cleaned,
            "citations": citations,
            "evidence": prep.evidence,
            "stripped_unverified": stripped,
        }
        return

    cleaned, citations, stripped = validate_packet_citations(
        raw_text, prep.allowed_shas, prep.allowed_paths
    )
    if not cleaned:
        cleaned = REFUSAL_MESSAGE
        citations = []
    yield {
        "type": "done",
        "mode": "llm",
        "answer": cleaned,
        "citations": citations,
        "evidence": prep.evidence,
        "stripped_unverified": stripped,
    }
