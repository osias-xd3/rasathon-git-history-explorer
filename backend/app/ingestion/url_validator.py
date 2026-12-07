"""GitHub repository URL validation and normalization."""

import re
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel

_ALLOWED_HOSTS = frozenset({"github.com", "www.github.com"})
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_FORBIDDEN_BRANCH_CHARS = frozenset({"\\", "~", "^", ":", "?", "*", "["})


class URLValidationError(ValueError):
    """Raised when a user-supplied repository URL is invalid or unsupported."""


class NormalizedRepoURL(BaseModel):
    """Canonical representation of a validated public GitHub repository URL."""

    owner: str
    repo: str
    clone_url: str
    requested_branch: str | None = None
    repo_slug: str


def _validate_segment_no_traversal(raw_segment: str) -> str:
    decoded = unquote(raw_segment)
    if (
        not raw_segment
        or not decoded
        or raw_segment in {".", ".."}
        or decoded in {".", ".."}
        or "\\" in decoded
        or "\x00" in decoded
        or "/" in decoded
    ):
        raise URLValidationError("Repository URL contains an invalid path segment.")
    return decoded


def _validate_branch_name(branch: str) -> str:
    if (
        not branch
        or branch.startswith("/")
        or branch.endswith("/")
        or "//" in branch
        or ".." in branch
        or "@{" in branch
        or branch.endswith(".lock")
        or any(ch.isspace() or ord(ch) < 32 or ch in _FORBIDDEN_BRANCH_CHARS for ch in branch)
    ):
        raise URLValidationError(f"Invalid branch name in URL: {branch!r}")
    return branch


def normalize_github_url(raw_url: str) -> NormalizedRepoURL:
    """Validate and normalize a public GitHub URL into canonical clone metadata."""
    if not isinstance(raw_url, str):
        raise URLValidationError("Repository URL must be a string.")

    cleaned = raw_url.strip()
    if not cleaned:
        raise URLValidationError("Repository URL must not be empty.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise URLValidationError("Repository URL must not contain whitespace or control characters.")
    if "\\" in cleaned:
        raise URLValidationError("Repository URL must not contain backslashes.")

    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise URLValidationError("Only public https://github.com/ URLs are supported.")

    host = parsed.netloc.lower()
    if host not in _ALLOWED_HOSTS:
        raise URLValidationError("Only public github.com repository URLs are supported.")

    raw_path = parsed.path.strip("/")
    if not raw_path:
        raise URLValidationError("Repository URL must include owner and repository name.")

    raw_segments = raw_path.split("/")
    segments = [_validate_segment_no_traversal(seg) for seg in raw_segments]
    if len(segments) < 2:
        raise URLValidationError("Repository URL must include both owner and repository name.")

    owner, repo_part = segments[0], segments[1]
    if not _OWNER_RE.fullmatch(owner):
        raise URLValidationError(f"Invalid GitHub owner name: {owner!r}")

    repo = repo_part[:-4] if repo_part.endswith(".git") else repo_part
    if not repo or repo in {".", ".."} or not _REPO_RE.fullmatch(repo):
        raise URLValidationError(f"Invalid GitHub repository name: {repo_part!r}")

    requested_branch: str | None = None
    extra = segments[2:]
    if extra:
        if extra[0] != "tree":
            raise URLValidationError(
                "Only repository root URLs or '/tree/<branch>' URLs are supported."
            )
        if len(extra) < 2:
            raise URLValidationError("Missing branch name after '/tree/'.")
        requested_branch = _validate_branch_name("/".join(extra[1:]))

    return NormalizedRepoURL(
        owner=owner,
        repo=repo,
        clone_url=f"https://github.com/{owner}/{repo}.git",
        requested_branch=requested_branch,
        repo_slug=f"{owner.lower()}__{repo.lower()}",
    )
