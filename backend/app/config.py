"""Typed application configuration and provider capability profiles."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROMPT_VERSION: str = "v1"

_LARGE_OLLAMA_MARKERS = (":14b", ":22b", ":27b", ":32b", ":34b", ":70b", ":72b")


class ProviderProfile(BaseModel):
    """Token, diff, and concurrency budgets scaled to the active LLM backend."""

    name: str
    max_diff_chars: int
    num_ctx: int
    max_evidence: int
    max_concurrent: int


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Path("data")
    llm_provider: Literal["ollama", "openai_compatible"] = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    llm_base_url: str | None = None
    llm_model: str = "qwen2.5-coder:3b"
    llm_api_key: str | None = None
    max_repo_size_mb: int = 50
    allow_oversized_repos: bool = False
    hard_max_repo_size_mb: int = 250
    max_branches: int = 25
    max_commits_per_branch: int = 500
    max_total_commits: int = 2000
    frontend_dist_dir: Path | None = None

    @model_validator(mode="after")
    def validate_limits(self) -> "Settings":
        limits = (self.max_repo_size_mb, self.hard_max_repo_size_mb,
                  self.max_branches, self.max_commits_per_branch, self.max_total_commits)
        if any(limit <= 0 for limit in limits):
            raise ValueError("Repository size, branch, and commit limits must be positive.")
        if self.max_repo_size_mb > self.hard_max_repo_size_mb:
            raise ValueError("MAX_REPO_SIZE_MB must not exceed HARD_MAX_REPO_SIZE_MB.")
        return self

    def active_profile(self) -> ProviderProfile:
        """Return the resource budget profile matching the configured provider and model."""
        if self.llm_provider == "openai_compatible":
            return ProviderProfile(
                name="openai_compatible",
                max_diff_chars=24000,
                num_ctx=16384,
                max_evidence=15,
                max_concurrent=3,
            )

        model_lower = self.llm_model.lower()
        if any(marker in model_lower for marker in _LARGE_OLLAMA_MARKERS):
            return ProviderProfile(
                name="local_ollama_large",
                max_diff_chars=24000,
                num_ctx=8192,
                max_evidence=15,
                max_concurrent=3,
            )

        return ProviderProfile(
            name="local_ollama_small",
            max_diff_chars=6000,
            num_ctx=4096,
            max_evidence=6,
            max_concurrent=1,
        )
