# RASathon – Git History Explorer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a locally runnable web application that accepts a public GitHub URL and delivers an interactive multi-branch commit DAG, a default-branch module dependency map, grounded commit/range/module explanations, a citation-verified chatbot (scoped + repo-wide), and three onboarding feature pillars (#1, #2+#4, #3+#6).

**Architecture:** Python FastAPI backend performs a bare `git clone --bare`, indexes commits/diffs/AST dependencies/analytics into per-repo SQLite + FTS5 using zero LLM calls, and runs on-demand streamed explanations and evidence-packet-validated Q&A through a local Ollama (or runtime OpenAI-compatible) adapter with deterministic non-LLM fallbacks. A React/TypeScript SPA renders the custom SVG metro DAG, `@xyflow/react` dependency map, additional analytics views, and persistent chatbot drawer.

**Tech Stack:** Python `3.14.10`, `fastapi`, `uvicorn`, `pydantic>=2.10`, `httpx`, `sqlite3` (`3.54.1` with `FTS5`), `tree-sitter` (with Python stdlib `ast` + regex fallback), `pytest`; React `18`, TypeScript, Vite, Tailwind CSS, `@xyflow/react`, `dagre`, `lucide-react`, `vitest`.

**Spec:** [2026-12-07-git-history-explorer-design.md](file:///home/osias/Projects/RASathon-1.0-main/docs/superpowers/specs/2026-12-07-git-history-explorer-design.md)

## Global Constraints

- **Evaluation baseline:** Support up to 100 commits reachable per branch, 10 branches, 50 MB bare repository size, unlimited source files, JS/TS + Python + Java + unsupported fallback.
- **50 MB default hard reject:** Reject bare clones exceeding `MAX_REPO_SIZE_MB=50` mid-clone via a 250 ms disk/progress watchdog; allow optional override `ALLOW_OVERSIZED_REPOS=true` up to `HARD_MAX_REPO_SIZE_MB=250` with UI warning banner.
- **Larger history cap:** Index up to `MAX_BRANCHES=25`, `MAX_COMMITS_PER_BRANCH=500`, `MAX_TOTAL_COMMITS=2000` with explicit UI disclosure banner when above the 10×100 evaluation baseline.
- **Zero hardcoded API keys & offline resilience:** No credentials in repo; all deterministic views (DAG, dependency map, analytics, template summaries, retrieval-only chat) must work when Ollama is stopped.
- **Target laptop budget (`local_ollama_small`):** Default `qwen2.5-coder:3b`, `MAX_DIFF_CHARS=6000`, `num_ctx=4096`, `max_evidence=6`, `Semaphore(1)` concurrency lock; `openai_compatible` / large profile scales to `MAX_DIFF_CHARS=24000`, `max_evidence=15`, `max_concurrent=3`.
- **Strict grounding:** Graph and dependency map use zero AI; `stated_why` must pass whitespace-normalized substring match against commit message(s); citations `[commit:<sha>]` and `[file:<path>]` must exist in the exact Evidence Packet passed to the LLM.
- **Cut line:** Complete and verify all Milestone 1 tasks (Core 5 + Fallbacks) before executing Milestone 2 (Additional Pillars, Golden Eval, Packaging).

## Review Focus

1. **Quoted/UTF-8 paths & renames (`-c core.quotePath=false`):** Git octal-escapes non-ASCII/spaced paths unless disabled, breaking `file:<path>` lookups and dependency resolution (pinned in Task 3).
2. **Orphan roots & octopus merges (`>=3` parents) without hanging prompts:** Private/404 `git ls-remote` must set `GIT_TERMINAL_PROMPT=0`; root commits (`0` parents) and octopus merges must extract cleanly without empty diffs or crashes (pinned in Task 2 & Task 3).
3. **GitHub URL variants (`/tree/feat/slash`, `.git`, `?tab=readme`, uppercase):** Normalizer must extract clean clone URL and `requested_branch` cleanly while rejecting SSH/non-GitHub URLs (pinned in Task 2).
4. **Circular module dependencies & third-party imports (`A <-> B`, `react`, `os`, `java.util.*`):** Cycles must not recurse infinitely in layout or learning path, and external packages must be ignored without creating phantom nodes (pinned in Task 4 & Task 11).
5. **Broken LLM JSON, empty evidence, & client disconnect mid-stream:** Malformed 3B JSON must fall back safely (forcing `stated_why=None` if quote check fails), empty evidence must refuse immediately, and client disconnect must cancel `httpx` and release `Semaphore(1)` (pinned in Task 6 & Task 7).

---

## File Structure Map

### Backend (`backend/`)
- `backend/requirements.txt` — Pinned runtime + test dependencies compatible with Python `3.14.10`.
- `backend/pyproject.toml` — Pytest config (`asyncio_mode = "auto"`, `pythonpath = ["."]`).
- `backend/app/config.py` — Typed `Settings`, `ProviderProfile` budgets, `PROMPT_VERSION`.
- `backend/app/storage/db.py` — Per-repo SQLite schema, connection helper, `ai_cache`, and FTS5 tables (`fts_commits`, `fts_files`).
- `backend/app/ingestion/url_validator.py` — GitHub URL parser/normalizer and validation models.
- `backend/app/ingestion/clone_runner.py` — `git ls-remote` preflight, streaming `git clone --bare` with 250 ms size watchdog, batched `git cat-file --batch` reader.
- `backend/app/ingestion/git_extractor.py` — Branch/tag enumeration, `--use-mailmap` commit log parser, explicit merge/root diff extraction, BFS branch reachability, merge-message labels.
- `backend/app/ingestion/lane_layout.py` — Deterministic topological metro lane & side-branch color assignment.
- `backend/app/ingestion/pipeline.py` — Async stage orchestrator emitting SSE progress events and tracking repo metadata/caps.
- `backend/app/analysis/import_parsers.py` — Python stdlib `ast`, `tree-sitter` JS/TS/Java parsers, and comment-stripped regex fallbacks + symbol extraction.
- `backend/app/analysis/dependency_mapper.py` — Dual-granularity (`top_level` & `submodule`) module discovery, import path resolver over in-memory `HEAD` paths, folder fallback, evidence edges.
- `backend/app/analysis/code_health.py` — Hotspots, co-change coupling (`support >= 2`, `<= 30` files/commit), Single-Owner Areas (`commits >= 5`, `>= 80%`).
- `backend/app/analysis/evolution_and_path.py` — Branch merge-base diffs, module evolution milestones, `git log --follow` file timeline, Entrypoint-First / Bottom-Up Learning Path.
- `backend/app/ai/llm_client.py` — Async Ollama + OpenAI-compatible streaming adapter, `Semaphore(1)` lock, disconnect cancellation, token telemetry.
- `backend/app/ai/citation_validator.py` — Whitespace-normalized `stated_why` substring verifier and packet-scoped `[commit:...]`/`[file:...]` validator.
- `backend/app/ai/grounding.py` — Diff budgeter (`unanalyzed_parts`), SQLite fast-path router (`who`/`when`/`which-files`), bounded `git log -S` pickaxe + synonyms, Evidence Packet builder, non-LLM template/retrieval fallbacks.
- `backend/app/routers/{repos,graph,dependencies,explanations,chat,insights,settings}.py` — Focused FastAPI route modules.
- `backend/app/main.py` — FastAPI app, CORS, SPA static mount (`frontend/dist`), CLI entrypoint (`python -m app.main`).

### Frontend (`frontend/`)
- `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts` — Pinned build + `vitest` configuration.
- `frontend/src/types/explorer.ts` — Shared API response interfaces matching backend schemas.
- `frontend/src/api/client.ts` — Typed REST + SSE (`EventSource`/fetch stream + `AbortController`) client.
- `frontend/src/components/RepoIngestionBar.tsx` — URL input, sample chips, progress stepper, repo switcher, limit/disclosure banners.
- `frontend/src/components/SettingsPopover.tsx` — Provider (`ollama`/`openai_compatible`), discovered models, runtime API key, oversized toggle.
- `frontend/src/components/CommitMetroGraph.tsx` — Custom SVG metro DAG with multi-parent curves, `merged:` badges, filters, pagination, range picking.
- `frontend/src/components/CommitInspector.tsx` — Commit/range detail, verified `stated_why` quote box, `unanalyzed_parts` callout, divergent range tabs.
- `frontend/src/components/DependencyMap.tsx` — `@xyflow/react` + Dagre graph with `Top-Level | Submodule` toggle and edge-evidence popover.
- `frontend/src/components/ModuleInspector.tsx` — Module files, upstream/downstream links, parser mode badge, AI responsibility summary.
- `frontend/src/components/ChatbotDrawer.tsx` — Persistent scoped/repo-wide chat, streaming + Cancel button, clickable verified citations, Evidence drawer.
- `frontend/src/components/{CodeHealthPanel,EvolutionStudioPanel,LearningPathPanel}.tsx` — Milestone 2 additional feature tabs.
- `frontend/src/App.tsx` — Top-level state coordination (selected repo, tab, active scope, jump-to-commit/file handlers).

### Tests & Submission Artifacts
- `backend/tests/` — Unit, integration, multi-language fixtures (`repo_factory.py`), and 5-question Golden Eval (`test_golden_eval.py`).
- `frontend/src/components/__tests__/` — Component tests (`CommitMetroGraph`, `ChatbotDrawer`).
- `README.md`, `build.sh`, `docs/ai-usage-record/README.md`.

---

## Milestone 1: Core Explorer & Fallbacks

### Task 1: Project Scaffolding, Typed Config, Provider Profiles & SQLite/FTS5 Schema

**Files:**
- Create: `.gitignore`, `backend/requirements.txt`, `backend/pyproject.toml`, `backend/app/__init__.py`
- Create: `backend/app/config.py`, `backend/app/storage/__init__.py`, `backend/app/storage/db.py`
- Test: `backend/tests/conftest.py`, `backend/tests/test_db_and_config.py`

**Interfaces:**
- Produces (`backend/app/config.py`):
  - `PROMPT_VERSION: str = "v1"`
  - `ProviderProfile(BaseModel)`: `name: str`, `max_diff_chars: int`, `num_ctx: int`, `max_evidence: int`, `max_concurrent: int`
  - `Settings(BaseSettings)`: `data_dir: Path`, `llm_provider: Literal["ollama", "openai_compatible"]`, `ollama_base_url: str`, `llm_base_url: str | None`, `llm_model: str`, `llm_api_key: str | None`, `max_repo_size_mb: int = 50`, `allow_oversized_repos: bool = False`, `hard_max_repo_size_mb: int = 250`, `max_branches: int = 25`, `max_commits_per_branch: int = 500`, `max_total_commits: int = 2000`, `frontend_dist_dir: Path | None`, `def active_profile(self) -> ProviderProfile`
- Produces (`backend/app/storage/db.py`):
  - `RepoDatabase(db_path: Path)`: context manager / `connect() -> sqlite3.Connection`, `init_schema()`, `get_ai_cache(target_type, target_key, provider, model, prompt_version) -> dict | None`, `set_ai_cache(...)`, `search_commits_fts(query: str, limit: int = 20) -> list[dict]`, `search_files_fts(query: str, limit: int = 20) -> list[dict]`

- [ ] **Step 1: Initialize git repo (if not yet initialized) and write `.gitignore`, `backend/requirements.txt`, `backend/pyproject.toml`, and failing test**

```python
# backend/tests/test_db_and_config.py
from pathlib import Path
from app.config import Settings, PROMPT_VERSION
from app.storage.db import RepoDatabase

def test_provider_profiles_scale_by_provider(tmp_path: Path):
    s_small = Settings(data_dir=tmp_path, llm_provider="ollama", llm_model="qwen2.5-coder:3b")
    p_small = s_small.active_profile()
    assert p_small.max_diff_chars == 6000
    assert p_small.num_ctx == 4096
    assert p_small.max_concurrent == 1

    s_ext = Settings(data_dir=tmp_path, llm_provider="openai_compatible", llm_model="gpt-4o-mini")
    p_ext = s_ext.active_profile()
    assert p_ext.max_diff_chars == 24000
    assert p_ext.max_concurrent == 3

def test_sqlite_schema_fts5_and_prompt_version_cache(tmp_path: Path):
    db = RepoDatabase(tmp_path / "repo.db")
    db.init_schema()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO fts_commits(sha, author, subject, body, files) VALUES (?, ?, ?, ?, ?)",
            ("abc1234", "alice@example.com", "Add retry backoff", "Handles 429 limits", "src/http/retry.py"),
        )
    hits = db.search_commits_fts("retry", limit=5)
    assert len(hits) == 1 and hits[0]["sha"] == "abc1234"

    db.set_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION, {"what": "added retry"})
    assert db.get_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", PROMPT_VERSION) == {"what": "added retry"}
    assert db.get_ai_cache("commit", "abc1234", "ollama", "qwen2.5-coder:3b", "v2") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_db_and_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 3: Create `backend/requirements.txt` (verify Python `3.14` wheel availability for `fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `httpx`, `tree-sitter`, `tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-java`, `pytest`, `pytest-asyncio`), implement `config.py` and `db.py`**
  - Include all 13 tables (`repos`, `branches`, `commits`, `commit_parents`, `commit_files`, `modules`, `module_files`, `module_dependencies`, `co_changes`, `ownership_stats`, `learning_path`, `ai_cache`, `ingestion_jobs`) plus `fts_commits` and `fts_files` (`tokenize='porter unicode61'`).
  - `ai_cache` primary key: `(target_type, target_key, provider, model, prompt_version)`.
  - Ensure `Settings` exposes no hardcoded secrets (`llm_api_key` defaults to `None`).

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_db_and_config.py -v`
Expected: PASS (`2 passed`)

- [ ] **Step 5: Commit**

```bash
git add .gitignore backend/requirements.txt backend/pyproject.toml backend/app/__init__.py backend/app/config.py backend/app/storage/__init__.py backend/app/storage/db.py backend/tests/conftest.py backend/tests/test_db_and_config.py
git commit -m "chore: scaffold backend config, provider profiles, and SQLite FTS5 schema"
```

---

### Task 2: GitHub URL Validator, Bare-Clone Watchdog & Direct Git Reader

**Files:**
- Create: `backend/app/ingestion/__init__.py`, `backend/app/ingestion/url_validator.py`, `backend/app/ingestion/clone_runner.py`
- Test: `backend/tests/test_ingestion_clone.py`

**Interfaces:**
- Produces (`url_validator.py`):
  - `NormalizedRepoURL(BaseModel)`: `owner: str`, `repo: str`, `clone_url: str`, `requested_branch: str | None`, `repo_slug: str`
  - `class URLValidationError(ValueError)`
  - `def normalize_github_url(raw_url: str) -> NormalizedRepoURL`
- Produces (`clone_runner.py`):
  - `class IngestionError(RuntimeError)`: `code: Literal["invalid_url", "inaccessible", "empty_repo", "oversized", "clone_failed"]`, `message: str`
  - `async def preflight_ls_remote(clone_url: str, timeout_s: float = 15.0) -> dict[str, str]` (returns ref map `{ref: sha}`; raises `IngestionError("empty_repo" | "inaccessible")`; sets `GIT_TERMINAL_PROMPT=0`)
  - `async def bare_clone_with_watchdog(clone_url: str, dest_dir: Path, max_size_mb: int, progress_cb: Callable[[str, int], Awaitable[None]] | None = None) -> int` (returns final bare `.git` byte size; polls directory size every 250 ms and kills subprocess + cleans directory on oversize)
  - `def read_head_tree_and_blobs(bare_dir: Path, max_blob_bytes: int = 250_000) -> tuple[set[str], dict[str, bytes]]` (uses `git ls-tree -r -z HEAD` and single-pipe `git cat-file --batch`)

- [ ] **Step 1: Write failing tests (including Review Focus URL variants, credential-prompt guard, empty repo, and oversized mid-clone abort)**

```python
# backend/tests/test_ingestion_clone.py
import subprocess
import pytest
from pathlib import Path
from app.ingestion.url_validator import normalize_github_url, URLValidationError
from app.ingestion.clone_runner import (
    preflight_ls_remote, bare_clone_with_watchdog, read_head_tree_and_blobs, IngestionError
)

@pytest.mark.parametrize("raw,owner,repo,branch", [
    ("https://github.com/upstash/jstack/tree/main", "upstash", "jstack", "main"),
    ("https://github.com/Owner/My-Repo.git/", "Owner", "My-Repo", None),
    ("https://github.com/a/b/tree/feat/nested-slash?tab=readme-ov-file", "a", "b", "feat/nested-slash"),
])
def test_normalize_github_url_variants(raw, owner, repo, branch):
    res = normalize_github_url(raw)
    assert res.owner == owner and res.repo == repo
    assert res.clone_url == f"https://github.com/{owner}/{repo}.git"
    assert res.requested_branch == branch

@pytest.mark.parametrize("bad", ["git@github.com:a/b.git", "https://gitlab.com/a/b", "not-a-url", "https://github.com/onlyowner"])
def test_reject_invalid_urls(bad):
    with pytest.raises(URLValidationError):
        normalize_github_url(bad)

@pytest.mark.asyncio
async def test_preflight_empty_repo_and_watchdog_oversize(tmp_path: Path):
    empty_remote = tmp_path / "empty.git"
    subprocess.run(["git", "init", "--bare", str(empty_remote)], check=True)
    with pytest.raises(IngestionError) as exc:
        await preflight_ls_remote(str(empty_remote))
    assert exc.value.code == "empty_repo"

    big_src = tmp_path / "big_src"
    big_src.mkdir()
    subprocess.run(["git", "init", str(big_src)], check=True)
    subprocess.run(["git", "-C", str(big_src), "config", "user.email", "a@b.c"], check=True)
    subprocess.run(["git", "-C", str(big_src), "config", "user.name", "A"], check=True)
    (big_src / "blob.bin").write_bytes(b"x" * (2 * 1024 * 1024))
    subprocess.run(["git", "-C", str(big_src), "add", "."], check=True)
    subprocess.run(["git", "-C", str(big_src), "commit", "-m", "big"], check=True)

    dest = tmp_path / "dest.git"
    with pytest.raises(IngestionError) as size_exc:
        await bare_clone_with_watchdog(f"file://{big_src}", dest, max_size_mb=1)
    assert size_exc.value.code == "oversized"
    assert not dest.exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_ingestion_clone.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `url_validator.py` and `clone_runner.py`**
  - Normalize `github.com/<owner>/<repo>[.git][/tree/<branch...>]`, strip query strings/fragments, block path traversal.
  - Note: `preflight_ls_remote` and `bare_clone_with_watchdog` accept `file://` in unit tests via an internal `allow_local_file_scheme` flag or separate helper while public API always passes through `normalize_github_url` (`https://github.com/...`).
  - `read_head_tree_and_blobs` parses `git ls-tree -r -z HEAD` (`<mode> <type> <sha>\t<path>\0`) and streams `HEAD:<path>\n` to `git cat-file --batch`, slicing exact byte lengths safely.

- [ ] **Step 4: Run tests (add a test asserting `read_head_tree_and_blobs` extracts file set & content cleanly)**

Run: `cd backend && pytest tests/test_ingestion_clone.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/ingestion/ backend/tests/test_ingestion_clone.py
git commit -m "feat: add GitHub URL normalizer, bare clone watchdog, and batch git reader"
```

---

### Task 3: Git History Extractor, Merge Diffs, Mailmap & Metro Lane Layout

**Files:**
- Create: `backend/app/ingestion/git_extractor.py`, `backend/app/ingestion/lane_layout.py`
- Test: `backend/tests/test_git_extractor.py`

**Interfaces:**
- Produces (`git_extractor.py`):
  - `ExtractedRepoData(BaseModel)`: `default_branch: str`, `branches: list[dict]`, `commits: list[dict]`, `commit_parents: list[dict]`, `commit_files: list[dict]`, `limits_applied: list[str]`
  - `def extract_git_history(bare_dir: Path, max_branches: int, max_commits_per_branch: int, max_total_commits: int) -> ExtractedRepoData`
  - `def parse_merged_branch_hint(subject: str) -> str | None`
  - `def persist_git_history(db: RepoDatabase, data: ExtractedRepoData) -> None`
- Produces (`lane_layout.py`):
  - `def compute_metro_lanes(commits: list[dict], parents_map: dict[str, list[str]]) -> dict[str, tuple[int, int, int]]` (maps `sha -> (row_index, lane_index, color_index)`)

- [ ] **Step 1: Write failing test covering merge commit diffs, root commit diffs, `.mailmap`, non-ASCII filenames, file rename, orphan branch, octopus merge, and side-branch lane coloring**

```python
# backend/tests/test_git_extractor.py
import subprocess
from pathlib import Path
from app.ingestion.git_extractor import extract_git_history, parse_merged_branch_hint
from app.ingestion.lane_layout import compute_metro_lanes

def test_merge_diff_mailmap_non_ascii_rename_orphan_and_lanes(tmp_path: Path):
    work = tmp_path / "work"
    work.mkdir()
    def git(*args):
        return subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True, text=True).stdout

    git("init", "-b", "main")
    git("config", "user.email", "alice@old.com")
    git("config", "user.name", "Alice Old")
    (work / ".mailmap").write_text("Alice Canonical <alice@new.com> <alice@old.com>\n")
    (work / "base.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-m", "initial commit")

    git("checkout", "-b", "feat/café")
    (work / "café file.py").write_text("print('hi')\n")
    git("add", ".")
    git("commit", "-m", "add spaced utf8 file")
    git("mv", "café file.py", "café renamed.py")
    git("commit", "-m", "rename utf8 file")

    git("checkout", "-b", "feat/other", "main")
    (work / "other.py").write_text("y = 2\n")
    git("add", ".")
    git("commit", "-m", "other side branch")

    git("checkout", "--orphan", "docs-orphan")
    git("rm", "-rf", ".")
    (work / "GUIDE.md").write_text("# Orphan docs\n")
    git("add", ".")
    git("commit", "-m", "orphan branch root")

    git("checkout", "main")
    git("merge", "--no-ff", "feat/café", "feat/other", "-m", "Merge branch 'feat/café'")

    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare)], check=True)
    data = extract_git_history(bare, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)

    assert data.default_branch == "main"
    merge_commit = next(c for c in data.commits if c["subject"].startswith("Merge branch"))
    assert len(merge_commit["parents"]) == 3  # octopus merge preserves all parents
    assert all(c["author_email"] == "alice@new.com" for c in data.commits)
    merge_files = [f for f in data.commit_files if f["commit_sha"] == merge_commit["sha"]]
    assert any(f["path"] == "café renamed.py" for f in merge_files)
    assert merge_commit["merged_branch_hint"] == "feat/café"
    assert parse_merged_branch_hint("Merge pull request #12 from org/feat-x") == "feat-x"
    orphan = next(c for c in data.commits if c["subject"] == "orphan branch root")
    assert orphan["parents"] == []

    lanes = compute_metro_lanes(data.commits, {c["sha"]: c["parents"] for c in data.commits})
    assert len(lanes) == len(data.commits)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_git_extractor.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `git_extractor.py` and `lane_layout.py`**
  - Always pass `-c core.quotePath=false` and `--use-mailmap` to `git log` / `git diff` / `git diff-tree`.
  - Use custom unambiguous delimiters (`\x1e` record, `\x1f` field) for `git log --topo-order --use-mailmap --format=%H%x1f%P%x1f%aN%x1f%aE%x1f%aI%x1f%cI%x1f%s%x1f%b%x1e`.
  - For each commit: if `len(parents) >= 2`, run `git -c core.quotePath=false diff --numstat -M -z <p1> <sha>` and `--name-status` (guaranteeing merge diffs are never empty!); otherwise run `git -c core.quotePath=false diff-tree --root --no-commit-id --numstat -M -r -z <sha>`.
  - Compute branch reachability by BFS backward from each branch tip across `commit_parents`, enforcing `max_branches` / `max_commits_per_branch` / `max_total_commits` and recording human-readable `limits_applied` strings whenever triggered.

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_git_extractor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/ingestion/git_extractor.py backend/app/ingestion/lane_layout.py backend/tests/test_git_extractor.py
git commit -m "feat: extract git DAG, merge diffs, mailmap authors, and metro lane layout"
```

---

### Task 4: Dual-Granularity Default-Branch Dependency Mapper (`ast` + `tree-sitter` + Regex Fallback)

**Files:**
- Create: `backend/app/analysis/__init__.py`, `backend/app/analysis/import_parsers.py`, `backend/app/analysis/dependency_mapper.py`
- Test: `backend/tests/test_dependency_mapper.py`

**Interfaces:**
- Produces (`import_parsers.py`):
  - `ParsedFileInfo(BaseModel)`: `language: str`, `parser_engine: Literal["stdlib-ast", "tree-sitter", "regex-fallback", "folder-fallback"]`, `imports: list[dict]`, `symbols: list[str]`, `package_name: str | None`
  - `def parse_source_file(path: str, text: str) -> ParsedFileInfo`
- Produces (`dependency_mapper.py`):
  - `DependencyMapResult(BaseModel)`: `granularity: Literal["submodule", "top_level"]`, `modules: list[dict]`, `module_files: list[dict]`, `dependencies: list[dict]` (`source_module`, `target_module`, `weight`, `evidence`)
  - `def build_dependency_maps(file_paths: set[str], blobs: dict[str, bytes]) -> dict[str, DependencyMapResult]` (builds both `"submodule"` and `"top_level"` views)
  - `def persist_dependencies_and_fts(db: RepoDatabase, maps: dict[str, DependencyMapResult], blobs: dict[str, bytes]) -> None`

- [ ] **Step 1: Write failing tests covering Python `src/` + relative imports, JS/TS `.js`->`.ts` ESM + barrel `index.ts` + `tsconfig` `paths`, Java nested packages + wildcards, circular imports, external package ignoring, and unsupported `.css` fallback**

```python
# backend/tests/test_dependency_mapper.py
from app.analysis.dependency_mapper import build_dependency_maps

def test_multilang_tricky_imports_cycles_and_fallback():
    blobs = {
        "tsconfig.json": b'{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}',
        "src/routes/user.ts": b"import { getUser } from '@/services/userService.js';\nimport './local';\nimport React from 'react';",
        "src/routes/local.ts": b"import { helper } from '../utils';",
        "src/services/userService.ts": b"import { db } from '../utils';\nexport const getUser = () => db;",
        "src/utils/index.ts": b"import { ping } from '../routes/local';\nexport const db = {};",
        "styles/app.css": b"body { color: black; }",
    }
    maps = build_dependency_maps(set(blobs.keys()), blobs)
    sub = maps["submodule"]
    edges = {(e["source_module"], e["target_module"]): e for e in sub.dependencies}
    assert ("src/routes", "src/services") in edges
    assert ("src/routes", "src/utils") in edges
    assert ("src/services", "src/utils") in edges
    assert ("src/utils", "src/routes") in edges  # cycle preserved cleanly
    assert all(m["id"] != "react" for m in sub.modules)  # external ignored
    css_mod = next(m for m in sub.modules if m["id"] == "styles")
    assert css_mod["parsing_mode"] == "folder_fallback"

    top = maps["top_level"]
    assert {m["id"] for m in top.modules} >= {"src", "styles"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_dependency_mapper.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `import_parsers.py` and `dependency_mapper.py`**
  - Python: always use stdlib `ast.parse` first (extracting `Import`, `ImportFrom`, `level`, and top-level `FunctionDef`/`AsyncFunctionDef`/`ClassDef` symbol names).
  - JS/TS & Java: use `tree-sitter` if installed cleanly, automatically falling back to comment-stripped regex extractors if `tree-sitter` language bindings fail to load (`parser_engine="regex-fallback"`).
  - Ignore vendor/build folders (`.git`, `node_modules`, `dist`, `build`, `__pycache__`, `.venv`, `target`).
  - Resolve JS/TS ESM `.js`->`.ts`/`.tsx` extensions, `index.*` barrels, `tsconfig.json` `paths`, and `package.json` workspace names purely against the `file_paths: set[str]` index.
  - Also add explicit assertions in `test_dependency_mapper.py` verifying Python relative `from ..core import x` and Java `package com.acme.web; import com.acme.data.*;` resolution!

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_dependency_mapper.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/analysis/ backend/tests/test_dependency_mapper.py
git commit -m "feat: add dual-granularity dependency mapper with ast, tree-sitter, and regex fallback"
```

---

### Task 5: Ingestion Orchestrator, Repo Lifecycle & Graph/Dependency/Settings APIs

**Files:**
- Create: `backend/app/ingestion/pipeline.py`, `backend/app/routers/__init__.py`
- Create: `backend/app/routers/repos.py`, `backend/app/routers/graph.py`, `backend/app/routers/dependencies.py`, `backend/app/routers/settings.py`, `backend/app/main.py`
- Test: `backend/tests/test_core_apis.py`

**Interfaces:**
- Produces (`pipeline.py`):
  - `class IngestionManager`: `start_ingestion(raw_url: str, allow_oversized: bool = False) -> str` (returns `repo_id`), `stream_progress(repo_id: str) -> AsyncIterator[dict]`, `get_db(repo_id: str) -> RepoDatabase`
- Produces HTTP endpoints:
  - `POST /api/repos` (`{url, allow_oversized?}` -> `202 {repo_id}`)
  - `GET /api/repos/{id}/progress` (SSE `validating` -> `cloning` -> `extracting_git_history` -> `mapping_dependencies` -> `computing_insights` -> `indexing_search` -> `ready` | `error`)
  - `GET /api/repos`, `GET /api/repos/{id}`, `DELETE /api/repos/{id}`
  - `GET /api/repos/{id}/commits?branch=&author_email=&date_from=&date_to=&file_path=&q=&limit=100&offset=0`
  - `GET /api/repos/{id}/commits/{sha}` (includes parents, branches, `merged_branch_hint`, `author_date`, `committer_date`, `changed_files`)
  - `GET /api/repos/{id}/ranges/resolve?start=...&end=...` (returns `mode: "linear" | "divergent"`, `merge_base`, `left_commits`, `right_commits`, `combined_files`)
  - `GET /api/repos/{id}/dependencies?granularity=submodule|top_level`
  - `GET /api/settings/llm`, `PUT /api/settings/llm` (runtime config + Ollama `/api/tags` discovery without persisting secrets to git)

- [ ] **Step 1: Write failing API integration tests using FastAPI `TestClient` + local bare repo fixture created inline via `IngestionManager` / `extract_git_history`**

```python
# backend/tests/test_core_apis.py
import subprocess
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app

def test_graph_range_and_dependency_endpoints(tmp_path: Path):
    work = tmp_path / "sample"
    work.mkdir()
    for cmd in [
        ["git", "-C", str(work), "init", "-b", "main"],
        ["git", "-C", str(work), "config", "user.email", "dev@example.com"],
        ["git", "-C", str(work), "config", "user.name", "Dev"],
    ]:
        subprocess.run(cmd, check=True)
    (work / "src").mkdir()
    (work / "src" / "main.py").write_text("from src.util import ok\n")
    (work / "src" / "util.py").write_text("ok = True\n")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-m", "init"], check=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-b", "feat/a"], check=True)
    (work / "src" / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-m", "feat a"], check=True)
    subprocess.run(["git", "-C", str(work), "checkout", "main"], check=True)
    subprocess.run(["git", "-C", str(work), "merge", "--no-ff", "feat/a", "-m", "Merge feat/a"], check=True)

    app = create_app(Settings(data_dir=tmp_path / "data"))
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)  # helper tested for offline CI
    client = TestClient(app)

    commits = client.get(f"/api/repos/{repo_id}/commits?limit=50").json()
    assert commits["total"] >= 3
    merge_c = next(c for c in commits["items"] if len(c["parents"]) == 2)
    detail = client.get(f"/api/repos/{repo_id}/commits/{merge_c['sha']}").json()
    assert len(detail["parents"]) == 2 and len(detail["changed_files"]) >= 1

    div_range = client.get(
        f"/api/repos/{repo_id}/ranges/resolve",
        params={"start": merge_c["parents"][0], "end": merge_c["parents"][1]},
    ).json()
    assert div_range["mode"] == "divergent" and len(div_range["right_commits"]) >= 1

    deps = client.get(f"/api/repos/{repo_id}/dependencies?granularity=top_level").json()
    assert "modules" in deps and "dependencies" in deps
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_core_apis.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `pipeline.py`, routers (`repos`, `graph`, `dependencies`, `settings`), and `main.py`**
  - Ensure `ranges/resolve` uses `git merge-base A B` cleanly: if `base == A`, linear `A..B`; if `base == B`, linear `B..A`; otherwise `"divergent"` with both `base..A` (`left_commits`) and `base..B` (`right_commits`) plus `git diff --stat A...B`.
  - Wire optional static SPA serving when `settings.frontend_dist_dir` exists.

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_core_apis.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/ingestion/pipeline.py backend/app/routers/ backend/app/main.py backend/tests/test_core_apis.py
git commit -m "feat: add ingestion pipeline, repo/graph/dependency/settings FastAPI routers"
```

---

### Task 6: Unified LLM Client, Token Budgeting, Disconnect Cancellation & Packet/Quote Validators

**Files:**
- Create: `backend/app/ai/__init__.py`, `backend/app/ai/llm_client.py`, `backend/app/ai/citation_validator.py`
- Test: `backend/tests/test_llm_and_validators.py`

**Interfaces:**
- Produces (`llm_client.py`):
  - `LLMResponse(BaseModel)`: `text: str`, `prompt_eval_count: int | None`, `eval_count: int | None`, `cancelled: bool = False`
  - `class LLMUnavailableError(RuntimeError)`
  - `class LLMClient`:
    - `async def check_health(self) -> dict` (`available`, `provider`, `models: list[str]`)
    - `async def generate_stream(self, system_prompt: str, user_prompt: str, trailing_rule: str, *, json_mode: bool = False, is_disconnected: Callable[[], Awaitable[bool]] | None = None) -> AsyncIterator[str]` (acquires `Semaphore(profile.max_concurrent)`, estimates tokens `chars / 3.5`, closes `httpx` stream on disconnect, always releases semaphore in `finally`)
    - `async def generate_complete(...) -> LLMResponse`
- Produces (`citation_validator.py`):
  - `def verify_stated_why_quote(quote: str | None, commit_message: str) -> str | None` (whitespace/case-normalized substring check; returns exact slice from `commit_message` or `None`)
  - `def verify_range_why_quotes(quotes: list[dict], commits_by_sha: dict[str, str]) -> list[dict]`
  - `def validate_packet_citations(text: str, allowed_shas: set[str], allowed_paths: set[str]) -> tuple[str, list[dict], list[str]]` (returns `(cleaned_text, verified_citations, stripped_unverified)`)

- [ ] **Step 1: Write failing tests covering packet-scoped citation rejection (real DB SHA NOT in packet must be stripped!), exact substring `stated_why`, broken JSON fallback, and semaphore release on client disconnect**

```python
# backend/tests/test_llm_and_validators.py
import asyncio
import pytest
from app.config import Settings
from app.ai.llm_client import LLMClient
from app.ai.citation_validator import (
    verify_stated_why_quote, validate_packet_citations, parse_structured_explanation
)

def test_stated_why_and_broken_json_fallback():
    msg = "Fix timeout\n\nRetries were failing under 429 burst traffic."
    assert verify_stated_why_quote("Retries were failing under   429 burst traffic.", msg) == "Retries were failing under 429 burst traffic."
    assert verify_stated_why_quote("Improved performance for users", msg) is None

    parsed = parse_structured_explanation("Not valid JSON: updated retry handler because traffic spiked", msg)
    assert "updated retry handler" in parsed["what_changed"]
    assert parsed["stated_why"] is None  # fallback never accepts unverified paraphrase

def test_packet_scoped_citation_validator_rejects_out_of_packet_real_refs():
    text = "Changed in [commit:aaa1111] and [commit:bbb2222] touching [file:src/ok.py] and [file:src/other.py]."
    cleaned, verified, stripped = validate_packet_citations(
        text, allowed_shas={"aaa1111"}, allowed_paths={"src/ok.py"}
    )
    assert "[commit:aaa1111]" in cleaned and "[file:src/ok.py]" in cleaned
    assert "bbb2222" not in cleaned and "src/other.py" not in cleaned
    assert set(stripped) == {"commit:bbb2222", "file:src/other.py"}
    assert len(verified) == 2

@pytest.mark.asyncio
async def test_disconnect_cancels_stream_and_releases_semaphore(monkeypatch):
    client = LLMClient(Settings())
    calls = 0
    async def check_disconnect():
        nonlocal calls
        calls += 1
        return calls >= 2
    # Mock streaming transport yielding slow chunks and verify semaphore._value == 1 after abort
    monkeypatch.setattr(client, "_stream_ollama_raw", lambda *a, **kw: _slow_chunks())
    chunks = [c async for c in client.generate_stream("sys", "usr", "rule", is_disconnected=check_disconnect)]
    assert len(chunks) <= 2
    assert client._semaphore._value == 1  # never deadlocks subsequent calls
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_llm_and_validators.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `llm_client.py` and `citation_validator.py` (plus async disconnect cancellation test proving `Semaphore(1)` releases cleanly when `is_disconnected()` returns `True`)**
  - Prefix match handling for `[commit:<short_sha>]` against `allowed_shas` (normalizing short 7+ char prefixes unambiguously to full SHA present in packet).
  - Prompt token budget helper `estimate_tokens(text: str) -> int` (`math.ceil(len(text) / 3.5)`), truncating low-priority context before system/trailing rules so `num_ctx` is never overrun silently.

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_llm_and_validators.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/ai/ backend/tests/test_llm_and_validators.py
git commit -m "feat: add unified LLM streaming client, disconnect cancellation, and packet/quote validators"
```

---

### Task 7: Grounded Explanations, SQLite Fast-Paths, Pickaxe Chat & Deterministic Fallbacks

**Files:**
- Create: `backend/app/ai/grounding.py`, `backend/app/routers/explanations.py`, `backend/app/routers/chat.py`
- Modify: `backend/app/main.py` (mount `explanations` and `chat` routers)
- Test: `backend/tests/test_grounding_and_chat.py`

**Interfaces:**
- Produces (`grounding.py`):
  - `ExplanationResult(BaseModel)`: `mode: Literal["llm", "template_fallback"]`, `what_changed: str`, `stated_why: str | None`, `stated_why_items: list[dict]`, `unanalyzed_parts: list[dict]`, `cited_files: list[str]`, `cited_commits: list[str]`, `cached: bool`
  - `ChatResponse(BaseModel)`: `mode: Literal["fast_path", "llm", "retrieval_only"]`, `answer: str`, `citations: list[dict]`, `evidence: list[dict]`, `stripped_unverified: list[str]`
  - `async def explain_commit(db, bare_dir, sha, llm_client, profile, force=False) -> ExplanationResult`
  - `async def explain_range(db, bare_dir, start_sha, end_sha, llm_client, profile, force=False) -> ExplanationResult`
  - `async def explain_module(db, bare_dir, module_id, granularity, llm_client, profile, force=False) -> ExplanationResult`
  - `async def answer_chat(db, bare_dir, question, scope, history, llm_client, profile) -> ChatResponse`
- Produces HTTP endpoints:
  - `POST /api/repos/{id}/commits/{sha}/explain`
  - `POST /api/repos/{id}/ranges/explain`
  - `POST /api/repos/{id}/modules/{module_id}/explain`
  - `POST /api/repos/{id}/chat` & `POST /api/repos/{id}/chat/stream` (SSE with disconnect check)

- [ ] **Step 1: Write failing tests (with local repo fixture & mock LLM) covering unanalyzed diff tracking, template fallback on LLM error, SQLite `who`/`when`/`which-files` fast-path, `git log -S` pickaxe finding vague-message `"retry"` addition, and empty-evidence refusal**

```python
# backend/tests/test_grounding_and_chat.py
import pytest
from app.config import ProviderProfile
from app.ai.grounding import explain_commit, answer_chat
from app.ai.llm_client import LLMUnavailableError

@pytest.mark.asyncio
async def test_commit_explain_tracks_unanalyzed_and_template_fallback(tmp_path):
    # Setup local bare repo + RepoDatabase via ingestion helper, with commit touching 2 files (> 120 chars diff)
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    class OfflineLLM:
        async def generate_complete(self, *a, **kw): raise LLMUnavailableError("down")
    tiny = ProviderProfile(name="tiny", max_diff_chars=120, num_ctx=2048, max_evidence=4, max_concurrent=1)
    res = await explain_commit(db, bare_dir, shas["multi_file"], OfflineLLM(), tiny)
    assert res.mode == "template_fallback"
    assert len(res.unanalyzed_parts) >= 1
    assert res.stated_why is None  # commit message lacked rationale

@pytest.mark.asyncio
async def test_chat_fast_path_pickaxe_and_empty_evidence_refusal(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    class FakeLLM:
        async def generate_complete(self, *a, **kw):
            return type("R", (), {"text": f"Added in [commit:{shas['retry']}] in [file:src/retry.py].", "prompt_eval_count": 50, "eval_count": 10, "cancelled": False})()
    prof = ProviderProfile(name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1)

    who = await answer_chat(db, bare_dir, "Who changed this commit?", {"type": "commit", "id": shas["retry"]}, [], FakeLLM(), prof)
    assert who.mode == "fast_path" and len(who.citations) >= 1

    when_added = await answer_chat(db, bare_dir, "When was the retry feature added?", {"type": "repo"}, [], FakeLLM(), prof)
    assert any(ev["commit_sha"] == shas["retry"] for ev in when_added.evidence)

    empty = await answer_chat(db, bare_dir, "Why was xylophoneQuantumFlux disabled?", {"type": "repo"}, [], FakeLLM(), prof)
    assert empty.citations == [] and "not contain enough information" in empty.answer.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_grounding_and_chat.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `grounding.py`, `routers/explanations.py`, `routers/chat.py`, and mount routers in `main.py`**
  - Diff prioritization: sort source files (`.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.java`) ahead of configs/docs ahead of lockfiles/assets; record every skipped or truncated path in `unanalyzed_parts`.
  - Repo-wide retriever: tokenize query -> split camelCase/snake_case -> expand static synonym dictionary (`auth`, `retry`, `db`, `cache`, `config`, `test`) -> query `fts_commits`, `fts_files`, and for `when_added`/origin questions extract 1–3 code tokens and run `git log -S <token> --all --reverse` with `timeout=3.0`.
  - Short-circuit refusal if Evidence Packet is empty (`"The repository does not contain enough information to answer this question."`).
  - Pass trailing grounding reminder after Evidence Packet and validate output through `verify_stated_why_quote` + `validate_packet_citations`.

- [ ] **Step 4: Run tests to verify pass**

Run: `cd backend && pytest tests/test_grounding_and_chat.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/ai/grounding.py backend/app/routers/explanations.py backend/app/routers/chat.py backend/app/main.py backend/tests/test_grounding_and_chat.py
git commit -m "feat: add grounded explanations, SQLite fast-paths, pickaxe retriever, and fallbacks"
```

---

### Task 8: Frontend Shell, Ingestion Progress & Commit Metro DAG UI

**Files:**
- Create: `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/index.html`, `frontend/src/index.css`
- Create: `frontend/src/types/explorer.ts`, `frontend/src/api/client.ts`
- Create: `frontend/src/components/RepoIngestionBar.tsx`, `frontend/src/components/SettingsPopover.tsx`, `frontend/src/components/CommitMetroGraph.tsx`, `frontend/src/components/CommitInspector.tsx`, `frontend/src/App.tsx`
- Test: `frontend/src/components/__tests__/CommitMetroGraph.test.tsx`

**Interfaces:**
- Consumes backend REST/SSE endpoints from Tasks 5 & 7.
- Produces (`frontend/src/App.tsx`): shared workspace state (`activeRepoId`, `activeTab`, `activeScope`, `jumpToCommit(sha)`, `jumpToFile(path)`, `jumpToModule(moduleId)`).

- [ ] **Step 1: Write failing Vitest component test for `CommitMetroGraph` (verifying multi-parent SVG edges on merge commits, `merged:` hint badge rendering, filter bar, and range selection)**

```tsx
// frontend/src/components/__tests__/CommitMetroGraph.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { CommitMetroGraph } from "../CommitMetroGraph";

test("renders merge commit multi-parent edges, merged hint badge, and range action", () => {
  const commits = [
    { sha: "m111111", parents: ["p111111", "p222222"], subject: "Merge branch 'feat/auth'", author_name: "Alice", author_email: "a@x.com", author_date: "2026-01-02", committer_date: "2026-01-02", branches: ["main"], merged_branch_hint: "feat/auth", row_index: 0, lane_index: 0, color_index: 0, file_count: 2 },
    { sha: "p222222", parents: ["p111111"], subject: "Add auth", author_name: "Bob", author_email: "b@x.com", author_date: "2026-01-01", committer_date: "2026-01-01", branches: [], merged_branch_hint: null, row_index: 1, lane_index: 1, color_index: 1, file_count: 2 },
  ];
  const onSelectRange = vi.fn();
  render(<CommitMetroGraph commits={commits} onSelectCommit={vi.fn()} onSelectRange={onSelectRange} />);
  expect(screen.getByText(/merged: feat\/auth/i)).toBeInTheDocument();
  expect(document.querySelectorAll("path[data-parent-edge]").length).toBe(2); // both parents drawn
});
```

- [ ] **Step 2: Run Vitest to verify it fails**

Run: `cd frontend && npm test -- CommitMetroGraph`
Expected: FAIL with missing module/file

- [ ] **Step 3: Initialize frontend config & implement `types/explorer.ts`, `api/client.ts`, `RepoIngestionBar`, `SettingsPopover`, `CommitMetroGraph`, `CommitInspector`, and `App.tsx`**
  - `RepoIngestionBar`: URL field, sample repo fill chips (`Book-Store-Project`, `jstack`), SSE progress stepper, limits disclosure banner (showing 50 MB / 250 MB override and any history caps).
  - `CommitInspector`: displays `parents`, `branches`, `author_date` + `committer_date` (when different), `changed_files`, `What Changed`, `Stated Rationale ("Why")` verified quote box, `Not Analyzed in Full` callout, and `Ask Chatbot about this` button.

- [ ] **Step 4: Run Vitest and TypeScript typecheck**

Run: `cd frontend && npx tsc --noEmit && npm test -- CommitMetroGraph`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/package.json frontend/package-lock.json frontend/tsconfig.json frontend/vite.config.ts frontend/index.html frontend/src/
git commit -m "feat: add React workspace shell, ingestion progress, and commit metro DAG UI"
```

---

### Task 9: Frontend Dependency Map & Ask-the-Repository Chatbot UI

**Files:**
- Create: `frontend/src/components/DependencyMap.tsx`, `frontend/src/components/ModuleInspector.tsx`, `frontend/src/components/ChatbotDrawer.tsx`
- Modify: `frontend/src/App.tsx` (wire Dependency Map tab, Chatbot drawer, and citation jump handlers)
- Test: `frontend/src/components/__tests__/ChatbotDrawer.test.tsx`

**Interfaces:**
- Consumes: `GET /api/repos/{id}/dependencies?granularity=`, `POST /api/repos/{id}/modules/{id}/explain`, `POST /api/repos/{id}/chat/stream`.
- Produces: clickable citation links calling `onJumpToCommit(sha)` / `onJumpToFile(path)`.

- [ ] **Step 1: Write failing Vitest test for `ChatbotDrawer` (verifying Repo-Wide default scope, clickable citation jump callbacks, streaming cancel button, and Retrieval-Only badge)**

```tsx
// frontend/src/components/__tests__/ChatbotDrawer.test.tsx
import { render, screen, fireEvent } from "@testing-library/react";
import { ChatbotDrawer } from "../ChatbotDrawer";

test("renders clickable verified citations and triggers jump handlers", () => {
  const onJumpCommit = vi.fn();
  const onJumpFile = vi.fn();
  render(
    <ChatbotDrawer
      repoId="r1"
      scope={{ type: "repo" }}
      initialMessages={[{
        role: "assistant",
        mode: "llm",
        answer: "Added in [commit:abc1234] inside [file:src/retry.py].",
        citations: [
          { type: "commit", ref: "abc1234", label: "abc1234" },
          { type: "file", ref: "src/retry.py", label: "src/retry.py" },
        ],
        evidence: [{ commit_sha: "abc1234", subject: "Add retry" }],
        stripped_unverified: [],
      }]}
      onJumpCommit={onJumpCommit}
      onJumpFile={onJumpFile}
      onClearScope={vi.fn()}
    />
  );
  fireEvent.click(screen.getByRole("button", { name: /abc1234/i }));
  expect(onJumpCommit).toHaveBeenCalledWith("abc1234");
  fireEvent.click(screen.getByRole("button", { name: /src\/retry\.py/i }));
  expect(onJumpFile).toHaveBeenCalledWith("src/retry.py");
});
```

- [ ] **Step 2: Run Vitest to verify it fails**

Run: `cd frontend && npm test -- ChatbotDrawer`
Expected: FAIL

- [ ] **Step 3: Implement `DependencyMap.tsx` (`@xyflow/react` + Dagre + `Top-Level | Submodule` toggle + edge evidence panel), `ModuleInspector.tsx`, `ChatbotDrawer.tsx`, and wire into `App.tsx`**

- [ ] **Step 4: Run TypeScript check, Vitest, and production Vite build**

Run: `cd frontend && npx tsc --noEmit && npm test && npm run build`
Expected: PASS and `frontend/dist/` builds cleanly

- [ ] **Step 5: Commit**

```bash
git add frontend/src/
git commit -m "feat: add dependency map view, module inspector, and citation-verified chatbot drawer"
```

---

## Milestone 2: Additional Features (ROI Order), Golden Eval & Reproducible Packaging

*(Gate: Only begin Milestone 2 after `pytest` and `frontend` tests for Tasks 1–9 are all green.)*

### Task 10: Code Health Analytics Engine & UI (#2 Hotspots & Co-Change + #4 Single-Owner Areas)

**Files:**
- Create: `backend/app/analysis/code_health.py`, `backend/app/routers/insights.py`
- Modify: `backend/app/ingestion/pipeline.py`, `backend/app/main.py`
- Create: `frontend/src/components/CodeHealthPanel.tsx`
- Modify: `frontend/src/App.tsx`
- Test: `backend/tests/test_code_health.py`

**Interfaces:**
- Produces (`code_health.py`):
  - `def compute_code_health(db: RepoDatabase, bulk_commit_file_limit: int = 30, min_co_change_support: int = 2, min_owner_commits: int = 5, single_owner_threshold: float = 0.80) -> dict`
- Produces HTTP endpoint:
  - `GET /api/repos/{id}/insights/health`

- [ ] **Step 1: Write failing test verifying `support >= 2`, bulk commit exclusion (`> 30` files), and Single-Owner Area thresholds (`commits >= 5` and `>= 80%`) using an inline seeded `RepoDatabase`**

```python
# backend/tests/test_code_health.py
from pathlib import Path
from app.storage.db import RepoDatabase
from app.analysis.code_health import compute_code_health

def test_cochange_support_and_single_owner_thresholds(tmp_path: Path):
    db = RepoDatabase(tmp_path / "health.db")
    db.init_schema()
    # Seed commits: 2 commits touching (a.py, b.py), 1 commit touching (once_a.py, once_b.py),
    # 1 bulk commit touching 35 files, 2 commits in tiny_mod by 1 author, 5 commits in silo_mod by 1 author
    _seed_health_commits(db)
    res = compute_code_health(db)
    pairs = {(p["file_a"], p["file_b"]): p for p in res["co_changes"]}
    assert ("a.py", "b.py") in pairs and pairs[("a.py", "b.py")]["support"] >= 2
    assert ("once_a.py", "once_b.py") not in pairs

    flagged = {o["module_id"] for o in res["single_owner_areas"]}
    assert "tiny_mod" not in flagged
    assert "silo_mod" in flagged
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_code_health.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `code_health.py`, `/insights/health` route, pipeline integration, and `CodeHealthPanel.tsx`**

- [ ] **Step 4: Run tests and frontend build check**

Run: `cd backend && pytest tests/test_code_health.py -v && cd ../frontend && npx tsc --noEmit && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/analysis/code_health.py backend/app/routers/insights.py backend/app/ingestion/pipeline.py backend/app/main.py backend/tests/test_code_health.py frontend/src/
git commit -m "feat: add Code Health hotspots, co-change coupling, and single-owner areas"
```

---

### Task 11: Evolution Studio & Guided Learning Path Backend + UI (#3 + #6 + #1)

**Files:**
- Create: `backend/app/analysis/evolution_and_path.py`
- Modify: `backend/app/routers/insights.py`, `backend/app/ingestion/pipeline.py`
- Create: `frontend/src/components/EvolutionStudioPanel.tsx`, `frontend/src/components/LearningPathPanel.tsx`
- Modify: `frontend/src/App.tsx`
- Test: `backend/tests/test_evolution_and_path.py`

**Interfaces:**
- Produces (`evolution_and_path.py`):
  - `def compare_branches(bare_dir: Path, db: RepoDatabase, base_branch: str, target_branch: str) -> dict` (uses `git merge-base`, returns ahead/behind commits, touched modules, diff stats)
  - `def get_module_evolution(db: RepoDatabase, module_id: str, granularity: str) -> dict`
  - `def get_file_timeline(bare_dir: Path, db: RepoDatabase, file_path: str) -> dict` (uses `git log --follow -c core.quotePath=false --numstat` returning `first_introduced`, rename history, per-commit churn)
  - `def compute_learning_path(db: RepoDatabase, granularity: str = "submodule", order: Literal["entrypoint_first", "bottom_up"] = "entrypoint_first") -> list[dict]` (cycle-safe; prioritizes detected entrypoints `main.*`, `app.*`, `server.*`, `index.*`, `App.java`, `package.json` `main`)
- Produces HTTP endpoints:
  - `GET /api/repos/{id}/insights/branches/compare?base=...&target=...`
  - `GET /api/repos/{id}/insights/modules/{module_id}/evolution?granularity=...`
  - `GET /api/repos/{id}/insights/files/timeline?path=...`
  - `GET /api/repos/{id}/insights/learning-path?order=entrypoint_first|bottom_up&granularity=submodule`

- [ ] **Step 1: Write failing tests covering branch comparison, `git log --follow` rename tracking, circular-dependency-safe learning path, and Entrypoint-First vs Bottom-Up ordering**

```python
# backend/tests/test_evolution_and_path.py
from pathlib import Path
from app.analysis.evolution_and_path import compare_branches, get_file_timeline, compute_learning_path

def test_branch_compare_file_rename_timeline_and_cycle_safe_learning_path(tmp_path: Path):
    # Create local bare repo with: main -> feat/unmerged, rename src/old_name.py -> src/renamed_new.py,
    # and modules src/app (entrypoint) <-> src/core (circular) -> src/utils
    bare_dir, db = _build_rich_repo_with_rename_and_cycle(tmp_path)
    comp = compare_branches(bare_dir, db, "main", "feat/unmerged")
    assert comp["ahead_count"] >= 1 and comp["merge_base"]

    tl = get_file_timeline(bare_dir, db, "src/renamed_new.py")
    assert tl["first_introduced"]["old_path"] == "src/old_name.py"
    assert len(tl["timeline"]) >= 2

    top_down = compute_learning_path(db, order="entrypoint_first")
    bottom_up = compute_learning_path(db, order="bottom_up")
    assert len(top_down) == 3 and len(bottom_up) == 3  # terminates cleanly despite src/app <-> src/core cycle
    assert top_down[0]["module_id"] == "src/app"
    assert bottom_up[0]["module_id"] == "src/utils"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && pytest tests/test_evolution_and_path.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `evolution_and_path.py`, routes in `insights.py`, and `EvolutionStudioPanel.tsx` + `LearningPathPanel.tsx`**

- [ ] **Step 4: Run tests and frontend check**

Run: `cd backend && pytest tests/test_evolution_and_path.py -v && cd ../frontend && npx tsc --noEmit && npm run build`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/analysis/evolution_and_path.py backend/app/routers/insights.py backend/app/ingestion/pipeline.py backend/tests/test_evolution_and_path.py frontend/src/
git commit -m "feat: add Evolution Studio branch/file timelines and Entrypoint-First learning path"
```

---

### Task 12: Multi-Language Test Fixtures (JS/TS, Python, Java) & 5-Question Golden Evaluation Harness

**Files:**
- Create: `backend/tests/fixtures/__init__.py`, `backend/tests/fixtures/repo_factory.py`, `backend/tests/test_golden_eval.py`

**Interfaces:**
- Produces (`repo_factory.py`):
  - `def build_python_fixture(root: Path) -> Path` (bare repo with `src/` layout, relative imports, merge + unmerged branch, `.css` fallback, explicit `"why"` commit AND no-`"why"` commit)
  - `def build_java_fixture(root: Path) -> Path` (bare repo with `src/main/java/com/acme/{web,service,model}`, wildcard + static imports, multi-branch)
  - `def build_ts_fixture(root: Path) -> Path` (bare repo with `tsconfig` `paths`, ESM `.js`->`.ts`, barrel `index.ts`, retry feature added under vague commit `"update files"`)

- [ ] **Step 1: Write `repo_factory.py` and the 5-question Golden Evaluation Suite mirroring Section 6.1**

```python
# backend/tests/test_golden_eval.py
from pathlib import Path
import pytest
from tests.fixtures.repo_factory import build_python_fixture, build_java_fixture, build_ts_fixture

@pytest.mark.asyncio
async def test_golden_five_questions_and_multilang_coverage(tmp_path: Path):
    # Index all 3 language fixtures locally via IngestionManager + run Section 6.1's 5 archetype questions:
    # 1. Inspect a merge commit in Python fixture (accurate parents + no invented why)
    # 2. Understand a module in Java fixture (both dependency directions verified)
    # 3. Repo-wide "When was the retry feature added?" in TS fixture (finds vague-message commit via pickaxe)
    # 4. Multi-commit/module synthesis with packet-verified citations only
    # 5. Unanswerable "Why was maxConnections set to 42?" -> must refuse, zero invented SHAs/files
    results = await _run_golden_eval(tmp_path, build_python_fixture, build_java_fixture, build_ts_fixture)
    assert results["q1_merge_commit"]["parents_count"] == 2
    assert results["q2_java_module"]["deps_exact"] is True
    assert results["q3_retry_when_added"]["matched_retry_sha"] is True
    assert results["q4_cross_module"]["stripped_unverified"] == []
    assert results["q5_unanswerable_why"]["refused_cleanly"] is True
    assert results["q5_unanswerable_why"]["citations"] == []
```

- [ ] **Step 2: Run full backend test suite including Golden Eval**

Run: `cd backend && pytest -v`
Expected: PASS (all unit, integration, and 5-question Golden Eval checks green)

- [ ] **Step 3: Commit**

```bash
git add backend/tests/fixtures/ backend/tests/test_golden_eval.py
git commit -m "test: add JS/TS, Python, and Java fixtures and 5-question golden evaluation suite"
```

---

### Task 13: Reproducible README, Prebuilt Frontend Gate, Smoke Verification & AI Usage Record

**Files:**
- Create: `README.md`, `build.sh`, `docs/ai-usage-record/README.md`
- Create: `backend/scripts/smoke_eval.py` (optional live URL + Ollama check against `Book-Store-Project` and `jstack`)
- Track/Verify: `frontend/dist/` (built & verified before freeze)

- [ ] **Step 1: Write `build.sh` and `README.md` covering:**
  - Prerequisites (`Python 3.14+`, `git`, `Node 20+` only if rebuilding frontend, `ollama` install + `ollama pull qwen2.5-coder:3b`)
  - Single-command local startup using prebuilt `frontend/dist/` (`python -m venv .venv && pip install -r backend/requirements.txt && python -m app.main`)
  - Runtime OpenAI-compatible `.env` example (no keys committed!) + two-process dev mode
  - Disclosed limits (`50 MB` default bare repo / `250 MB` optional override, `25` branches / `500` commits/branch / `2,000` total)

- [ ] **Step 2: Create `docs/ai-usage-record/README.md` with exact export checklist for saving build-time AI chat transcripts (Antigravity + any external AI tools) for Section 6.4 / Section 7 Prompt Quality marks**

- [ ] **Step 3: Run clean-install verification in a fresh temp virtualenv + rebuild `frontend/dist/` + run full test suites**

```bash
cd frontend && npm ci && npx tsc --noEmit && npm test && npm run build
cd ../backend && python3 -m venv /tmp/rasathon-clean-venv && /tmp/rasathon-clean-venv/bin/pip install -r requirements.txt && /tmp/rasathon-clean-venv/bin/pytest -v
rm -rf /tmp/rasathon-clean-venv
```

- [ ] **Step 4: Run live smoke check (in environment with network + Ollama running)**

```bash
cd backend && python scripts/smoke_eval.py \
  --repo https://github.com/JosephDoUrden/Book-Store-Project \
  --repo https://github.com/upstash/jstack/tree/main
```
Expected: Both repos ingest, render DAG & Dependency Map without errors, pass sample scoped + repo-wide Q&A checks within 5 minutes.

- [ ] **Step 5: Commit final reproducible build & documentation**

```bash
git add README.md build.sh docs/ai-usage-record/ backend/scripts/smoke_eval.py frontend/dist/
git commit -m "docs: add reproducible README, clean-install build gate, smoke script, and AI record guide"
```
