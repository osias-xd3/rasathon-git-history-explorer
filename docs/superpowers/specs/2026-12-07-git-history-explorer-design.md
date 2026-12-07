# Design Document: RASathon – Git History Explorer

**Date:** 2026-12-07 (Updated 2026-12-08)
**Project:** RASathon 1.0 – Git History Explorer
**Reference Spec:** `RASathon 1.0 – Problem Statement.pdf`, `Resources.txt`
**Architecture Selected:** Approach A — Python (FastAPI) + React/TypeScript + SQLite/FTS5 Deterministic Indexer + On-Demand Local Ollama (with Deterministic Fallbacks)

---

## 1. Intent & Why

Developers joining an unfamiliar codebase spend days manually stitching together directory structure, module coupling, multi-branch Git history, and commit rationale before they can make safe changes.

**Git History Explorer** turns any public GitHub repository URL into a locally runnable interactive onboarding workspace. It prioritizes **factual accuracy over AI guesswork**: every structural view (commit/branch DAG, default-branch module dependency map, hotspots, co-change coupling, single-owner areas, branch comparisons, and file timelines) is computed deterministically from Git history and source-code ASTs, while a local **Ollama** model (or deterministic fallback) provides plain-English explanations and citation-verified Q&A strictly grounded in retrieved repository evidence.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Live URL Ingestion:** Accept any public GitHub URL (including `.git` and `/tree/<branch>` forms), bare-clone without checkout overhead, stream step-by-step progress, validate against limits, and make repositories up to the evaluation ceiling explorable well under 5 minutes (target < 20s deterministic indexing).
- **Deterministic Commit & Branch DAG:** Render all branches and real merge topology (showing every parent on merge commits, merge-message branch hints, canonical mailmap authors, and author vs committer dates) with filtering and pagination.
- **Grounded Change Explanations:** Explain single commits, commit ranges (including two-sided divergent ranges), and modules in plain English; enforce **exact substring-verified quotes** for stated `"why"` rationale; explicitly list any unanalyzed files/hunks; and provide deterministic template explanations when no LLM is available.
- **Deterministic Dependency Map:** Extract major modules and import dependencies on the default branch for JavaScript/TypeScript, Python, and Java (`tree-sitter` + Python stdlib `ast` + regex fallback), falling back cleanly to folder organization for unsupported languages, with a **Top-Level vs. Submodule** granularity toggle.
- **Citation-Verified Chatbot & Fast-Paths:** Answer scoped or repo-wide (extra credit) questions using SQLite fast-paths (`who`, `when`, `which-files`), `fts_commits`/`fts_files`, and Git pickaxe (`-S`) search; verify every cited SHA and file path strictly against the **Evidence Packet** sent to the LLM; and offer a zero-LLM **Retrieval-Only** fallback mode.
- **Three Cohesive Additional Feature Pillars** (covering user-approved features #1, #2, #3, #4, and #6 while respecting the rubric's 3-feature assessment limit and strict core-first cut line):
  1. **Code Health: Hotspots, Co-Change Coupling & Single-Owner Areas (#2 + #4)**
  2. **Evolution Studio: Branch Comparison & File Timeline Scrubber (#3 + #6)**
  3. **Guided Onboarding Learning Path (#1, Entrypoint-First default + Bottom-Up toggle)**

### Non-Goals
- Authentication, private repository OAuth flows, or multi-tenant cloud hosting.
- Function-level / line-level call graphs (module/folder level satisfies Section 3.4).
- Executing arbitrary code or tests inside cloned repositories.
- Hardcoding any logic or fixtures specific to `Book-Store-Project` or `jstack`.

### Anti-Goals (Rubric Failure Conditions)
- **Hallucinated references or reasons:** Inventing commit SHAs, file paths, import edges, or `"why"` explanations absent from commit messages (heavily penalized under Section 6.1–6.2).
- **AI-generated graphs:** Using an LLM to construct the commit DAG or dependency map.
- **Hardcoded API keys or fragile internet assumptions:** Embedding credentials or failing to load deterministic views if Ollama is stopped or venue internet drops after cloning.
- **Silent truncation or missing merge diffs:** Silently dropping large diffs without disclosure, or misusing `git diff-tree` on merge commits such that merge diffs appear empty.

---

## 3. Constraints, Hardware Reality & Guardrails

- **Evaluation Baseline (Section 5):** Repositories up to 100 commits reachable per branch, up to 10 branches, up to 50 MB total size (measured on full repository including history), unlimited source files, primary languages JavaScript/TypeScript, Python, or Java, containing real merge commits and unmerged branches.
- **Observed Target Machine Constraints:** Verified local demo laptop specs — AMD Ryzen 5 7430U (12 threads, integrated Radeon Barcelo graphics, no discrete NVIDIA GPU), **7.2 GiB total RAM (~3.7 GiB free alongside IDE/browser)**, Python `3.14.10` (`sqlite3 3.54.1` with `FTS5` verified), Node `v26.14.0`, npm `12.2.3`, Git `2.56.1`, `gcc`/`rustc` available (`ollama` binary not yet installed; installation & model pull belong in `README.md`).
- **Disclosed Tool Guardrails (Section 3.1):**
  - **Repository size cap:** Default **strict hard limit of 50 MB** (`MAX_REPO_SIZE_MB=50`) measured on the **bare repository (`.git` object store + history)** mid-clone via a 250 ms disk/progress watchdog, immediately aborting and returning a clear oversized-repository error per Section 3.1. An explicit opt-in override (`ALLOW_OVERSIZED_REPOS=false` default; UI Settings toggle allowing up to `HARD_MAX_REPO_SIZE_MB=250` with a prominent warning banner) lets users inspect larger test repos intentionally without breaking default compliance.
  - **History volume handling:** Supports full evaluation limits (10 branches, 100 commits/branch) without truncation. If a larger repository exceeds 100 commits/branch or 10 branches, index up to configurable safety caps (`MAX_BRANCHES=25`, `MAX_COMMITS_PER_BRANCH=500`, `MAX_TOTAL_COMMITS=2000`) and display an explicit warning banner in the UI disclosing the applied limit.
- **Provider-Scaled LLM Runtime & Fallbacks:**
  - Zero hardcoded API keys. Runs locally from `README.md` instructions.
  - **Unified LLM Adapter:** Supports local Ollama (`LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL=http://localhost:11434`, auto-discovered via `/api/tags`) and runtime OpenAI-compatible endpoints (`LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL`, `LLM_MODEL`, runtime-only `LLM_API_KEY` via `.env` or Settings popover) in case the opening ceremony provides a hosted endpoint.
  - **Capability Profiles (Provider-Scaled Budgets):**
    - `local_ollama_small` (default for 7.2 GiB RAM laptop, e.g., `qwen2.5-coder:3b` / `qwen2.5-coder:1.5b` / `llama3.2:3b`): `MAX_DIFF_CHARS=6000`, `num_ctx=4096`, `max_evidence=6`, `max_concurrent=1` (`Semaphore(1)`).
    - `openai_compatible` / `local_ollama_large`: `MAX_DIFF_CHARS=24000`, `max_evidence=15`, `max_concurrent=3`.
  - **Token Budgeting, Trailing Rules & Cancellation:** Prompt assembler tracks conservative token estimates (`chars / 3.5`) + logs `prompt_eval_count` from Ollama responses, places critical grounding/citation/refusal rules both in system prompt **and as a trailing recency reminder** right before generation, and monitors `request.is_disconnected()` to immediately abort upstream `httpx` streams while releasing `Semaphore(1)` in `finally`.
  - **Non-LLM Offline Mode:** If no LLM is reachable or user selects deterministic mode, explanations use structured template summaries and chat switches cleanly to **Retrieval-Only Mode** (no errors or blank panes).

---

## 4. Approaches Considered & Selected

| Approach | Summary | Why Kept / Dropped |
|---|---|---|
| **A. SQLite + FTS5 Deterministic Indexer + On-Demand LLM (Selected)** | Bare clone + zero-LLM Git/`git cat-file`/AST extraction into per-repo SQLite + FTS5; on-demand cached LLM calls with packet-scoped citation & quote verification + deterministic fallbacks. | Best fit for <5 min live load, multi-branch/repo-wide search, persistent versioned AI caching on modest CPU hardware, and strict anti-hallucination verification. |
| **B. Stateless In-Memory Graphs + Live `git` CLI** | Keep only DAG/dependency graph in memory; shell out to `git` per query without DB or FTS5. | Dropped: repeated Git scans slow down co-change/timeline/repo-wide search, loses AI cache on restart, weak ranking on unscoped chatbot queries. |
| **C. Vector-RAG-First (Chroma/FAISS + Embeddings)** | Chunk and embed all files and diffs via an Ollama embedding model at ingestion time. | Dropped: embedding hundreds of files/diffs on local CPU risks exceeding the 5-minute budget and competes for 7.2 GiB RAM with the main Ollama model. |

---

## 5. System Architecture

```mermaid
flowchart LR
    UI["React + TypeScript UI (Vite / Built Static)"] -->|HTTP / SSE Progress & Stream| API["FastAPI Backend"]
    API --> ING["Bare-Clone Ingestion & Git Extractor (git CLI + cat-file)"]
    API --> AST["Dependency Mapper (stdlib ast / tree-sitter / regex fallback)"]
    API --> ANA["Git Analytics Engine (Health, Evolution, Learning Path)"]
    ING --> DB[("Per-Repo SQLite + FTS5")]
    AST --> DB
    ANA --> DB
    API --> AI["Grounded AI Orchestrator, Pickaxe Retriever & Packet Validator"]
    DB <--> AI
    AI <--> OLLAMA["LLM Adapter: Local Ollama / OpenAI-Compatible / Deterministic Fallback"]
```

### 5.1 Repository Layout (Planned)
- `backend/` — FastAPI app, services, SQLite schema, parsers, AI grounding, and `pytest` suite (pinned `requirements.txt`).
  - `backend/app/main.py` — FastAPI entrypoint, CORS, static SPA serving (`FRONTEND_DIST`), `/api/health`, `/api/settings/llm`.
  - `backend/app/config.py` — Typed settings, provider capability profiles, prompt version constant (`PROMPT_VERSION`).
  - `backend/app/storage/db.py` — Per-repo SQLite connection manager, schema, `ai_cache`, and FTS5 queries.
  - `backend/app/ingestion/url_validator.py` — Public GitHub URL normalization & preflight validation.
  - `backend/app/ingestion/git_extractor.py` — Streaming `git clone --bare` with 250 ms size watchdog, `git ls-tree` + `git cat-file --batch` blob reader, `--use-mailmap` commit/parent/merge-diff extraction, merge-message branch labeling, lane/color assignment.
  - `backend/app/analysis/dependency_mapper.py` — Dual-granularity (`top_level` + `submodule`) discovery, Python stdlib `ast` / `tree-sitter` / regex fallback parsers, import resolution against in-memory repo path set, folder fallback, evidence collection.
  - `backend/app/analysis/git_analytics.py` — Code Health (hotspots, co-change coupling `support >= 2`, Single-Owner Areas `commits >= 5`), Evolution Studio (branch comparison, module evolution, `git log --follow` file timeline), and Learning Path (Entrypoint-First default + Bottom-Up toggle).
  - `backend/app/ai/llm_client.py` — Async unified LLM adapter (Ollama streaming `/api/chat` + `/api/tags`, OpenAI-compatible `/v1/chat/completions`), disconnect cancellation, `Semaphore(1)` locking, token telemetry.
  - `backend/app/ai/grounding.py` — Diff prioritization, token budgeting, SQLite fast-path router (`who`/`when`/`which-files`), bounded `git log -S` pickaxe + static synonym expansion, Evidence Packet builder, non-LLM template/retrieval fallbacks.
  - `backend/app/ai/citation_validator.py` — Packet-scoped citation validator (`[commit:<sha>]`, `[file:<path>]`) and whitespace-normalized substring verifier for `stated_why`.
  - `backend/app/routers/` — `repos.py`, `graph.py`, `dependencies.py`, `insights.py`, `chat.py`, `settings.py`.
- `frontend/` — Vite + React + TypeScript + Tailwind CSS + `@xyflow/react` + `lucide-react` (pinned `package-lock.json` + reproducible pre-built `frontend/dist/` verified at freeze).
- `docs/` & submission artifacts — `README.md`, `docs/ai-usage-record/` (saved build-time AI transcripts for Prompt Quality marks).

---

## 6. Core Component Design

### 6.1 Repository Input & Bare-Clone Pipeline (`POST /api/repos`)
1. **URL Normalization & Validation:** Accept `https://github.com/<owner>/<repo>`, optional `.git`, or `/tree/<branch>` (extracting `requested_branch` cleanly). Reject non-GitHub, malformed, or SSH URLs with actionable errors.
2. **Preflight & Streaming Bare Clone:** Run `git ls-remote` with `GIT_TERMINAL_PROMPT=0` to detect invalid/inaccessible/empty repos immediately. Clone with `git clone --bare --progress` into `data/repos/<repo_id>/repo.git` (avoiding working-tree duplication and mapping branches cleanly under `refs/heads/*`). A 250 ms watchdog monitors bare repo disk usage + transfer progress; if size exceeds `MAX_REPO_SIZE_MB` (default `50 MB`, or `250 MB` when `ALLOW_OVERSIZED_REPOS` override is explicitly enabled), terminate clone, clean up temp directory, and surface a clear oversized error.
3. **Direct Git File Access:** Default branch (`HEAD`) files are enumerated via `git ls-tree -r -z HEAD` into an in-memory path index (`set[str]`) and read via `git cat-file --batch` (single fast subprocess pipeline, zero checkout disk overhead).
4. **Progress Streaming (`GET /api/repos/{id}/progress` via SSE):** `validating` → `cloning` → `extracting_git_history` → `mapping_dependencies` → `computing_insights` → `indexing_search` → `ready` (or `error`).

### 6.2 Interactive Commit & Branch Graph
- **Git Extraction & Correctness Rules:**
  - **Default Branch & Refs:** Read `HEAD` symbolic ref directly from bare repo (`git symbolic-ref --short HEAD`); enumerate all `refs/heads/*` and `refs/tags/*`.
  - **Canonical Authors (`.mailmap`):** Run `git log --use-mailmap` extracting `%H` (SHA), `%P` (ordered parents `p1 p2 ...`), `%aN`, `%aE` (canonical lowercase email for grouping), `%aI` (author date), `%cI` (committer date), `%s` (subject), and `%b` (body). Store both dates; use `--topo-order` strictly for DAG row layout, `author_date` for activity insights, and display `committer_date` alongside `author_date` whenever they differ.
  - **Merge Commit Diffs (Critical Git Flag Handling):** Since `git diff-tree <merge_sha>` prints empty without parent flags, explicitly extract merge commit changes via `git diff --numstat -M <p1> <merge_sha>` and `git diff --name-status -M <p1> <merge_sha>` (recording changes merged into mainline `p1` while storing *all* parent SHAs in `commit_parents`), and use `git diff-tree --root --no-commit-id --numstat -M -r` (plus `--name-status`) for single-parent and root commits.
  - **Branch Reachability, Lane Colors & Merge-Message Labels:** Compute live branch membership via fast in-memory BFS over `commit_parents`. Assign mainline `p1` edges to Lane 0 / primary color, propagate distinct lane colors backward along `p2+` merged side-branch lineages back to their merge-base, and parse standard Git/GitHub merge commit titles (`Merge branch 'X'`, `Merge pull request #N from owner/X`) into explicitly tagged **`merged: X`** hint badges (visually distinct from active branch refs).
- **Navigation, Filtering & Two-Sided Ranges (`GET /api/repos/{id}/commits`):** Filter by branch, canonical author (email), date range, file path, or search (`q`), with pagination. Selecting any two commits `A` and `B` checks ancestry: linear ancestor/descendant resolves to `ancestor..descendant`; divergent commits compute `base = git merge-base A B` and display **both sides** (`base..A` and `base..B`) plus net symmetric diff `A...B`. Merge commits also provide a one-click **"Explain Merged Branch (`p1..p2`)"** shortcut.

### 6.3 Grounded Change Explanations & Fallbacks
- **Commit & Range Explanation (`POST /api/repos/{id}/commits/{sha}/explain`, `.../ranges/explain`):**
  - **Diff Prioritization & Unanalyzed Disclosure:** Prioritize source files over lockfiles/assets/minified files within the provider's `MAX_DIFF_CHARS` budget; every omitted or truncated file/hunk (or commit in large ranges) is tracked deterministically in `unanalyzed_parts: [{path, reason}]` and rendered in a **"Not Analyzed in Full"** banner.
  - **Substring-Verified `stated_why`:** For single commits, LLM JSON/structured output returns `what_changed` and `stated_why_quote`. Backend normalizes whitespace and verifies `norm(stated_why_quote) in norm(commit_message)`; if it fails substring match or is empty, `stated_why` is forced to `null` (UI displays *"No rationale ('why') stated in the commit message."*). For ranges, require `stated_why_quotes: [{sha, quote}]`, verifying each `quote` against that exact commit's message.
  - **Non-LLM Template Fallback:** If Ollama/LLM is unreachable or disabled, generate a clean deterministic summary from commit metadata, file status counts (`+A/-D`), impacted modules, and verified commit message body without failing.
  - **Versioned Cache:** Stored in SQLite `ai_cache` keyed by `(repo_id, target_type, target_key, provider, model, prompt_version)`.

### 6.4 Default-Branch Dependency Map
- **Scope:** Operates strictly on the bare repo's `HEAD` tree (via `git cat-file --batch` + in-memory `set[str]` file index).
- **Dual-Granularity Module View (`granularity=submodule | top_level`):**
  - Compute both **Top-Level** modules (top-level code folders / workspace roots) and **Submodules** (expanding single dominant `src/`/`app/`/`lib/` roots into immediate subdirectories, or monorepo `packages/*`, `apps/*`, `services/*`). Users can toggle granularity seamlessly in the Dependency Map UI.
- **Parser Stack & Resilience (`tree-sitter` + `ast` + Regex Fallback):**
  - **Python (`.py`):** Primary Python stdlib `ast.parse` (zero C-extension risk on Python `3.14.10`, 100% accurate), resolving `import`, `from ... import`, relative `.`/`..` imports, `src/` roots, and `__init__.py` re-exports.
  - **JS/TS (`.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`):** `tree-sitter` primary with comment-stripped regex extractor fallback (`import`/`export ... from`, `require`, dynamic `import()`), resolving barrel `index.*`, extensionless imports, ESM `.js`->`.ts`/`.tsx` mappings, `tsconfig.json` `baseUrl`/`paths`, and workspace `package.json` names.
  - **Java (`.java`):** `tree-sitter` primary with comment-stripped regex fallback, indexing `package` declarations, `import`, wildcard `pkg.*`, and static imports mapped to owning modules.
  - **Unsupported Languages Fallback:** Files in other languages map into their owning folder module (`parsing_mode: "folder_fallback"`) with no guessed import edges.
- **Output & Module Inspector:** Directed edges `source_module -> target_module` expose `weight` and exact import-statement evidence; selecting a module lists files, dependencies, dependents, parser mode, and an on-demand (or template fallback) Module Responsibility summary.

### 6.5 Ask-the-Repository Chatbot (Fast-Paths, Pickaxe, Packet Validation & Retrieval-Only Fallback)
- **Unified Endpoint (`POST /api/repos/{id}/chat`):** Supports scoped context (`commit`, `range`, `module`, `file`) and unscoped **Repo-Wide Mode** (extra credit).
- **Deterministic SQLite Fast-Paths:** Clear factual queries in scoped mode (and direct author/file/date queries like *"Who changed X?"*, *"When was commit Y made?"*, *"Which files changed in Z?"*) resolve deterministically from SQLite in milliseconds with exact citations—zero LLM latency or hallucination risk.
- **Repo-Wide Retriever (`Evidence Packet E1..Ek`):**
  1. Tokenize query, split camelCase/snake_case identifiers, and expand via a tiny bounded code-synonym table (`auth<->login/jwt/token/session`, `retry<->backoff/attempts`, `db<->database/sql/mongo`, `cache<->redis`, `config<->env/settings`).
  2. Query `fts_commits`, `fts_files` (paths, symbols, code snippets), and dependency/ownership tables.
  3. **Git Pickaxe for `"when added"` / feature-origin queries:** Extract 1–3 high-signal code tokens and run bounded `git log -S <token> --all --reverse` (capped by timeout, combined with `--diff-filter=A` path matches) so vague commit messages like `"update files"` don't hide when a feature was actually added.
- **Packet-Scoped Validator & Anti-Hallucination:**
  - LLM prompt places grounding rules both in system prompt and as a trailing instruction after the Evidence Packet, budgeting tokens strictly within provider limits.
  - Post-validator checks every `[commit:<sha>]` and `[file:<path>]` against the **exact Evidence Packet `E1..Ek`** (not merely the whole DB!), stripping any unverified reference and enforcing explicit refusal when evidence is insufficient or `"why"` is unstated in commit messages.
  - **Retrieval-Only Fallback:** When no LLM is available, returns the ranked Evidence Packet items directly with clickable commit/file links and excerpts.

---

## 7. Additional Features (Strict Cut Line: Core First, Then 3 Pillars)

**Implementation Cut Line (Section 6.3 Alignment):** Milestone 1 completes, tests, and verifies all 5 Core Components + Non-LLM Fallbacks before starting Milestone 2, which builds the 3 Additional Feature Pillars in lowest-cost/highest-ROI order:

1. **Pillar 1 — Code Health: Hotspots, Co-Change Coupling & Single-Owner Areas (#2 + #4):**
   - **Hotspots:** Ranks files and modules by commit frequency, total churn, and recent activity.
   - **Co-Change Coupling:** Pairs modified together with **`support >= 2`** (excluding bulk commits touching > 30 files; disclosed in UI) and Jaccard/confidence score.
   - **Single-Owner Areas (renamed from "Bus Factor"):** Aggregates canonical mailmap author share per module/file and flags areas only when **`commits >= 5` and top author share `>= 80%`**, avoiding noisy alerts on small repos.
2. **Pillar 2 — Evolution Studio: Branch Comparison & File Timeline Scrubber (#3 + #6):**
   - **Branch & Module Evolution:** Compare any branch (including unmerged branches) against default branch via `git merge-base`, showing ahead/behind commits, two-sided diffs, touched modules, and grounded summaries; plus chronological module evolution milestones.
   - **File Provenance & Timeline Scrubber:** Follow file renames (`git log --follow`), showing **First Introduced** commit, commit-by-commit churn timeline, canonical contributors, and one-click jump to DAG commit or scoped chat.
3. **Pillar 3 — Guided Onboarding Learning Path (#1):**
   - Defaults to **Entrypoint-First (Top-Down)** reading order starting from detected entrypoints (`package.json` `main`/`bin`, `main.*`, `app.*`, `server.*`, `App.java`, high out-degree orchestrators) and walking dependencies inward—with a one-click **Foundations-First (Bottom-Up)** toggle for leaf-to-core exploration. Each step shows module summary, key files, primary owner, and milestone commits.

---

## 8. UI / UX Sketch

```text
+------------------------------------------------------------------------------------+
| [Repo Switcher v]  https://github.com/... [Analyze]   LLM: qwen2.5-coder:3b (Ready)|
| Status: 68 commits | 4 branches | 12.4 MB (bare .git) | Default: main              |
+------------------------------------------------------------------------------------+
| [Graph] [Dependency Map (Top|Sub)] [Code Health] [Evolution] [Learning Path] | Chat|
+-------------------------------------------+----------------------------------------+
|                                           | Inspector / Ask-the-Repository Chat    |
|  Main Workspace Canvas                    | -------------------------------------- |
|  Filters: [Branch v] [Author v] [Search]  | Scope: [Repo-wide x] or [Commit a1b2c] |
|  *--*--o  main                            |                                        |
|      \--*--* merged: feat/auth (2 parents)| Q: When was retry logic added?         |
|                                           | A: Added in [commit:4f9a12c] on ...    |
|  [Divergent range: base..A | base..B]     |    Modified [file:src/http/retry.ts]   |
|  [Single-Owner Area >=5 commits: api/]    | > Verified Evidence (2 commits, 1 file)|
+-------------------------------------------+----------------------------------------+
```

---

## 9. Engineering Calls & Verification Plan

### Key Settled Decisions
1. **Strict 50 MB Default + Override Toggle:** Reject `> 50 MB` bare clones mid-transfer by default per Section 3.1; allow optional UI/env override (`ALLOW_OVERSIZED_REPOS=true`, up to `250 MB`) with warning banner.
2. **Bare Clone (`--bare`) + `git cat-file --batch`:** Eliminates checkout duplication, resolves default branch cleanly, and reads HEAD files safely without disk working-tree clutter.
3. **Packet-Scoped Validator + Exact Quote `stated_why`:** Prevents fabricated citations and `"why"` paraphrases even on compact 1.5B–3B local models.
4. **Commit-Ready Reproducible Submission:** Pin Python (`requirements.txt`) & Node (`package-lock.json`), test a clean install from `README.md`, keep `frontend/dist/` rebuilt via a final pre-freeze verification gate, and save build-time AI coding chat logs in `docs/ai-usage-record/` for Section 6.4 Prompt Quality marks.

### Automated Verification & Golden Question Harness
- **Multi-Language Test Fixtures (`pytest`):** Generate temporary bare/source Git repos covering **JS/TS** (barrel `index.ts`, ESM `.js`->`.ts`, `tsconfig` `paths`, workspaces), **Python** (`src/` layout, relative imports, `__init__.py`), **Java** (nested packages, wildcards, static imports), unsupported assets (`css`/`md`), `.mailmap` aliases, multi-parent merge commits, divergent commit ranges, file renames, and both commits with and without `"why"` rationale.
- **Golden Evaluation Question Set (`pytest` + mocked/live LLM):** Automates the 5 rubric archetypes from Section 6.1: (1) scoped commit inspection, (2) scoped module inspection, (3) repo-wide `"when added"` via pickaxe, (4) multi-commit/cross-module synthesis, and (5) an unanswerable `"why"` question asserting explicit refusal and zero hallucinated SHAs/files.
- **Frontend Checks & Clean-Install Verification:** `tsc --noEmit`, `vitest`, production `npm run build`, fresh `venv` + `README.md` run test, and live smoke tests against `https://github.com/JosephDoUrden/Book-Store-Project` and `https://github.com/upstash/jstack/tree/main` (from `Resources.txt`).
