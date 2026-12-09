# GitWorld

GitWorld is a local web application that helps new developers quickly understand an unfamiliar public GitHub repository from its real Git history and source code. Paste a repository link on the landing page, then explore it in the animated workspace:

- **Interactive Commit & Branch Metro DAG:** Multi-branch commit graph with lane layout, merge parent edges, branch/author/date/file/search filtering, and commit inspection.
- **Grounded Change Explanations:** Plain-English commit and commit-range summaries grounded in real commit messages and diffs—explicitly quoting commit rationale only when present and disclosing truncated large diffs.
- **Multi-Language Dependency Map:** Tree-sitter AST import/module graph for Python, JavaScript/TypeScript, and Java (with folder-structure fallback for other languages), inspectable at both **submodule** and **top-level** granularities.
- **Ask-the-Repository Chatbot:** Grounded Q&A scoped to a commit, range, module, file, or the full repository (including FTS5 + `git log -S` pickaxe retrieval for vague commit messages), enforcing packet-verified `[commit:<sha>]` and `[file:<path>]` citations and refusing unanswerable questions rather than inventing facts.
- **Insights Suite:** Code Health (change hotspots, co-change coupling, single-owner risk), Evolution Studio (branch comparison, module evolution, `git log --follow` file timeline), and Guided Learning Path (`entrypoint_first` / `bottom_up`).

---

## Prerequisites

- **Python:** `3.14+` recommended (tested on `3.14.10`; `pyproject.toml` declares `>=3.12`, with `backend/requirements.txt` pinned for `3.14.10`).
- **Git:** CLI `git` installed and available on `PATH` (used for bare cloning, commit/diff extraction, `git log --follow`, and pickaxe search).
- **Node.js & npm (optional):** `Node 20+` is **only required if you want to rebuild `frontend/dist/`** or run Vite dev mode. A prebuilt `frontend/dist/` bundle is already included and served directly by the backend.
- **Ollama (recommended for local AI on 7–8 GB RAM laptops):**
  ```bash
  # Install Ollama from https://ollama.com, then pull the default 3B model:
  ollama pull qwen2.5-coder:3b
  ```
  > If Ollama is offline and no OpenAI-compatible provider is configured, the app still runs cleanly in deterministic retrieval-only / fallback mode without crashing.

---

## Quick Start (Single-Command Local Startup)

Using the prebuilt `frontend/dist/` bundle (no Node.js required):

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.main
```

Or with [`uv`](https://docs.astral.sh/uv/):

```bash
cd backend
uv venv .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m app.main
```

Then open **http://127.0.0.1:8000** in your browser.  
`python -m app.main` automatically detects `frontend/dist/index.html` and serves both the SPA and `/api/*` from a single process.

---

## Two-Process Development Mode

Run the backend and Vite frontend dev server separately with hot reload:

**Terminal 1 (Backend API on `:8000`):**
```bash
cd backend
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 2 (Frontend Vite dev server on `:5173`, proxies `/api` to `127.0.0.1:8000`):**
```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173**.

---

## LLM Configuration (`.env` or Runtime UI Settings)

> **Security notice:** Zero API keys are hardcoded or committed anywhere in this repository, and `.env` / `.env.local` are gitignored.

### Option A: Runtime UI Settings (Recommended for Evaluation)

Click **Settings** in the top bar (backed by `GET/PUT /api/settings/llm`) to switch providers or supply credentials **in memory only** for the active session:
- **Provider:** `ollama` (default) or `openai_compatible`
- **Ollama Base URL:** defaults to `http://localhost:11434` (auto-probes `/api/tags` for installed models)
- **OpenAI-compatible Base URL & API Key:** e.g. `https://api.openai.com/v1` and your runtime key (keys are never written to disk and are masked in API responses)
- **Model:** defaults to `qwen2.5-coder:3b`

### Option B: Local `.env` File (`backend/.env`)

Create `backend/.env` locally (never commit it) to override defaults at startup:

```env
# Local Ollama (default)
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
LLM_MODEL=qwen2.5-coder:3b

# Optional: OpenAI-compatible endpoint (leave LLM_API_KEY unset in git)
# LLM_PROVIDER=openai_compatible
# LLM_BASE_URL=https://api.openai.com/v1
# LLM_MODEL=gpt-4o-mini
# LLM_API_KEY=your-runtime-api-key
```

---

## Disclosed Tool Limits & Resource Budgets

Every repository limit is enforced during ingestion and explicitly surfaced in the UI (`limits_applied` banner in the ingestion bar):

| Limit / Budget | Default | Override / Large Profile | Notes |
| --- | --- | --- | --- |
| Bare `.git` repository size | **50 MB** (`MAX_REPO_SIZE_MB=50`) | **250 MB** (`ALLOW_OVERSIZED_REPOS=true` or UI **250 MB override** toggle, `HARD_MAX_REPO_SIZE_MB=250`) | Checked via `git clone --bare` watchdog; oversized repos are aborted and cleaned up. |
| Branches indexed | **25** branches (`MAX_BRANCHES=25`) | Configurable via env | Exceeds the `10`-branch evaluation baseline; UI discloses whenever >10 branches or capped. |
| Commits per branch | **500** commits (`MAX_COMMITS_PER_BRANCH=500`) | Configurable via env | Exceeds the `100`-commit/branch evaluation baseline; UI discloses whenever >100/branch or capped. |
| Total commits indexed | **2,000** commits (`MAX_TOTAL_COMMITS=2000`) | Configurable via env | Keeps DAG layout, FTS indexing, and insights fast across multi-branch histories. |
| Diff character budget | **6,000** chars (`local_ollama_small`, `num_ctx=4096`, `max_evidence=6`) | **24,000** chars (`openai_compatible` w/ `num_ctx=16384`, or large Ollama `:14b`+ w/ `num_ctx=8192`, `max_evidence=15`) | Large commit diffs are truncated transparently and unanalyzed files are disclosed in explanations. |

---

## Verification, Tests & Smoke Evaluation

### Full Clean-Build Gate

Runs frontend dependency install (`npm ci`), TypeScript check, Vitest suite, Vite production build (`frontend/dist/`), backend venv setup, and `pytest`:

```bash
chmod +x build.sh
./build.sh
```

### Individual Test Suites

```bash
# Backend unit, integration & Golden Evaluation suite
cd backend && .venv/bin/pytest -v

# Frontend typecheck, unit tests & production bundle
cd frontend && npx tsc --noEmit && npm test && npm run build
```

### Live Smoke Verification Script

Run end-to-end ingestion, DAG, Dependency Map (`submodule` + `top_level`), Code Health, Evolution, Learning Path, and scoped/repo-wide Q&A checks against the target test repositories (or local repository paths) within the 5-minute evaluation budget:

```bash
cd backend
.venv/bin/python scripts/smoke_eval.py \
  --repo https://github.com/JosephDoUrden/Book-Store-Project \
  --repo https://github.com/upstash/jstack/tree/main
```

Defaults to both repositories from `Resources.txt` when `--repo` is omitted. Add `--allow-oversized` if testing a repository between 50 MB and 250 MB.

---

## AI Usage Record

See [docs/ai-usage-record/README.md](docs/ai-usage-record/README.md) for the checklist and exact Antigravity / external AI transcript export instructions required for Section 6.4 (Prompt Quality) and Section 7 submission freeze.
