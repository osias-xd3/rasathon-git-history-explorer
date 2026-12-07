"""Public GitHub URL validation, bare-clone watchdog, and direct Git object reader."""

from app.ingestion.clone_runner import (
    IngestionError,
    bare_clone_with_watchdog,
    preflight_ls_remote,
    read_head_tree_and_blobs,
)
from app.ingestion.url_validator import (
    NormalizedRepoURL,
    URLValidationError,
    normalize_github_url,
)

__all__ = [
    "IngestionError",
    "NormalizedRepoURL",
    "URLValidationError",
    "bare_clone_with_watchdog",
    "normalize_github_url",
    "preflight_ls_remote",
    "read_head_tree_and_blobs",
]
