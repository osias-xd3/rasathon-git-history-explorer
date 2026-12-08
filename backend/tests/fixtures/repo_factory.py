"""Deterministic multi-language Git fixture builders (Python, Java, JS/TS)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess


def _git_env(iso_timestamp: str | None = None, author_name: str | None = None, author_email: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if iso_timestamp:
        env["GIT_AUTHOR_DATE"] = iso_timestamp
        env["GIT_COMMITTER_DATE"] = iso_timestamp
    if author_name:
        env["GIT_AUTHOR_NAME"] = author_name
        env["GIT_COMMITTER_NAME"] = author_name
    if author_email:
        env["GIT_AUTHOR_EMAIL"] = author_email
        env["GIT_COMMITTER_EMAIL"] = author_email
    return env


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
        env=env or _git_env(),
    )
    return res.stdout.strip()


def _init_work_repo(work_dir: Path, author_name: str = "Fixture Author", author_email: str = "fixture@example.com") -> None:
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    _git(work_dir, "init", "-b", "main")
    _git(work_dir, "config", "user.name", author_name)
    _git(work_dir, "config", "user.email", author_email)


def _write_files(work_dir: Path, files: dict[str, str]) -> None:
    for rel_path, content in files.items():
        target = work_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _commit_all(
    work_dir: Path,
    message: str,
    timestamp: str,
    *,
    author_name: str | None = None,
    author_email: str | None = None,
) -> str:
    _git(work_dir, "add", ".")
    _git(
        work_dir,
        "commit",
        "-m",
        message,
        env=_git_env(timestamp, author_name=author_name, author_email=author_email),
    )
    return _git(work_dir, "rev-parse", "HEAD")


def _clone_bare_clean(work_dir: Path, bare_dir: Path) -> Path:
    if bare_dir.exists():
        shutil.rmtree(bare_dir)
    bare_dir.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "--bare", "--", str(work_dir), str(bare_dir)],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
        env=_git_env(),
    )
    return bare_dir


def build_python_fixture(root: Path) -> Path:
    """Build a bare Python repository with src/ layout, relative imports, merge/unmerged branches, .css fallback, and explicit/absent rationale commits."""
    root = Path(root)
    work_dir = root / "_work_python_fixture"
    bare_dir = root / "python_fixture.git"
    _init_work_repo(work_dir, "Alice Py", "alice@example.com")

    # 1. Initial bootstrap on main (no "why" rationale)
    _write_files(
        work_dir,
        {
            "src/utils/__init__.py": "",
            "src/utils/helpers.py": (
                "def format_greeting(name: str) -> str:\n"
                "    return f'Hello, {name}!'\n"
            ),
            "src/core/__init__.py": "",
            "src/core/engine.py": (
                "from ..utils.helpers import format_greeting\n\n"
                "class GreetingEngine:\n"
                "    def run(self, user: str) -> str:\n"
                "        return format_greeting(user)\n"
            ),
            "styles/theme.css": (
                ":root {\n"
                "  --brand-color: #1f6feb;\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "chore: bootstrap core and utils", "2025-01-10T09:00:00+00:00")

    # 2. Feature branch adding src/app with relative `.` and `..` imports + explicit "why" rationale
    _git(work_dir, "checkout", "-b", "feat/app-wiring")
    _write_files(
        work_dir,
        {
            "src/app/__init__.py": "",
            "src/app/routes.py": (
                "from ..core.engine import GreetingEngine\n\n"
                "def handle_request(user: str) -> str:\n"
                "    return GreetingEngine().run(user)\n"
            ),
            "src/app/main.py": (
                "from .routes import handle_request\n\n"
                "def main() -> str:\n"
                "    return handle_request('world')\n"
            ),
        },
    )
    _commit_all(
        work_dir,
        "feat: add app routing layer\n\n"
        "Separating routes from main prevents circular imports during CLI startup.",
        "2025-01-11T10:00:00+00:00",
        author_name="Bob Py",
        author_email="bob@example.com",
    )

    # 3. Advance main so the merge produces a genuine 2-parent merge commit with NO rationale
    _git(work_dir, "checkout", "main")
    _write_files(
        work_dir,
        {
            "styles/theme.css": (
                ":root {\n"
                "  --brand-color: #1f6feb;\n"
                "  --surface-bg: #ffffff;\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "style: update theme variables", "2025-01-12T11:00:00+00:00")

    _git(
        work_dir,
        "merge",
        "--no-ff",
        "feat/app-wiring",
        "-m",
        "Merge branch 'feat/app-wiring'",
        env=_git_env("2025-01-13T12:00:00+00:00"),
    )

    # 4. Unmerged feature branch
    _git(work_dir, "checkout", "-b", "feat/metrics")
    _write_files(
        work_dir,
        {
            "src/core/metrics.py": (
                "def record_latency(ms: float) -> float:\n"
                "    return round(ms, 2)\n"
            ),
        },
    )
    _commit_all(
        work_dir,
        "feat: add latency helper\n\n"
        "Needed p95 latency tracking for slow endpoints.",
        "2025-01-14T13:00:00+00:00",
    )

    _git(work_dir, "checkout", "main")
    return _clone_bare_clean(work_dir, bare_dir)


def build_java_fixture(root: Path) -> Path:
    """Build a bare Java repository with com.acme.{web,service,model}, wildcard + static imports, and multi-branch history."""
    root = Path(root)
    work_dir = root / "_work_java_fixture"
    bare_dir = root / "java_fixture.git"
    _init_work_repo(work_dir, "Clara Java", "clara@example.com")

    # 1. Model package
    _write_files(
        work_dir,
        {
            "src/main/java/com/acme/model/Constants.java": (
                "package com.acme.model;\n\n"
                "public class Constants {\n"
                "    public static final int DEFAULT_LIMIT = 25;\n"
                "}\n"
            ),
            "src/main/java/com/acme/model/User.java": (
                "package com.acme.model;\n\n"
                "public class User {\n"
                "    private final String id;\n"
                "    public User(String id) {\n"
                "        this.id = id;\n"
                "    }\n"
                "    public String getId() {\n"
                "        return id;\n"
                "    }\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "chore: add acme model types", "2025-02-01T09:00:00+00:00")

    # 2. Service package on branch using static import + stdlib import
    _git(work_dir, "checkout", "-b", "feat/service-layer")
    _write_files(
        work_dir,
        {
            "src/main/java/com/acme/service/UserService.java": (
                "package com.acme.service;\n\n"
                "import static com.acme.model.Constants.DEFAULT_LIMIT;\n"
                "import com.acme.model.User;\n"
                "import java.util.List;\n\n"
                "public class UserService {\n"
                "    public int maxLimit() {\n"
                "        return DEFAULT_LIMIT;\n"
                "    }\n"
                "    public List<User> listUsers() {\n"
                "        return List.of(new User(\"u1\"));\n"
                "    }\n"
                "}\n"
            ),
        },
    )
    _commit_all(
        work_dir,
        "feat: add UserService\n\n"
        "Centralizes limit enforcement using model Constants.",
        "2025-02-02T10:00:00+00:00",
        author_name="Dan Java",
        author_email="dan@example.com",
    )

    # 3. Advance main and merge feat/service-layer with --no-ff
    _git(work_dir, "checkout", "main")
    _write_files(work_dir, {"README.md": "# Acme Java Service\n"})
    _commit_all(work_dir, "docs: add README", "2025-02-03T11:00:00+00:00")

    _git(
        work_dir,
        "merge",
        "--no-ff",
        "feat/service-layer",
        "-m",
        "Merge branch 'feat/service-layer'",
        env=_git_env("2025-02-04T12:00:00+00:00"),
    )

    # 4. Web controller using wildcard import of com.acme.service.* + stdlib java.util.Map
    _write_files(
        work_dir,
        {
            "src/main/java/com/acme/web/UserController.java": (
                "package com.acme.web;\n\n"
                "import com.acme.service.*;\n"
                "import java.util.Map;\n\n"
                "public class UserController {\n"
                "    private final UserService service = new UserService();\n"
                "    public Map<String, Integer> status() {\n"
                "        return Map.of(\"limit\", service.maxLimit());\n"
                "    }\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "feat: add UserController", "2025-02-05T13:00:00+00:00")

    # 5. Unmerged feature branch
    _git(work_dir, "checkout", "-b", "feat/audit")
    _write_files(
        work_dir,
        {
            "src/main/java/com/acme/service/AuditService.java": (
                "package com.acme.service;\n\n"
                "public class AuditService {\n"
                "    public String tag() {\n"
                "        return \"audit\";\n"
                "    }\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "feat: draft AuditService", "2025-02-06T14:00:00+00:00")

    _git(work_dir, "checkout", "main")
    return _clone_bare_clean(work_dir, bare_dir)


def build_ts_fixture(root: Path) -> Path:
    """Build a bare TypeScript repository with tsconfig paths, ESM .js->.ts imports, barrel index.ts, maxConnections=42 (no why), and vague retry commit."""
    root = Path(root)
    work_dir = root / "_work_ts_fixture"
    bare_dir = root / "ts_fixture.git"
    _init_work_repo(work_dir, "Elena TS", "elena@example.com")

    # 1. tsconfig + core helper
    tsconfig = {
        "compilerOptions": {
            "target": "ES2022",
            "module": "NodeNext",
            "baseUrl": ".",
            "paths": {
                "@/*": ["src/*"],
            },
        }
    }
    _write_files(
        work_dir,
        {
            "tsconfig.json": json.dumps(tsconfig, indent=2) + "\n",
            "src/core/helper.ts": (
                "export function formatKey(raw: string): string {\n"
                "  return raw.trim().toLowerCase();\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "chore: initialize typescript project", "2025-03-01T09:00:00+00:00")

    # 2. Config commit setting maxConnections = 42 with NO rationale in commit message
    _write_files(
        work_dir,
        {
            "src/core/config.ts": (
                "export const maxConnections = 42;\n"
            ),
        },
    )
    _commit_all(work_dir, "chore: add pool settings", "2025-03-02T10:00:00+00:00")

    # 3. Retry feature added under vague commit message "update files" (no "retry" in message or filename)
    _write_files(
        work_dir,
        {
            "src/utils/backoff.ts": (
                "export async function withRetry<T>(fn: () => Promise<T>, attempts = 3): Promise<T> {\n"
                "  let lastError: unknown;\n"
                "  for (let i = 0; i < attempts; i += 1) {\n"
                "    try {\n"
                "      return await fn();\n"
                "    } catch (err) {\n"
                "      lastError = err;\n"
                "    }\n"
                "  }\n"
                "  throw lastError;\n"
                "}\n"
            ),
            "src/utils/index.ts": (
                'export { withRetry } from "./backoff.js";\n'
            ),
        },
    )
    _commit_all(
        work_dir,
        "update files",
        "2025-03-03T11:00:00+00:00",
        author_name="Frank TS",
        author_email="frank@example.com",
    )

    # 4. App entrypoint importing via ESM .js->.ts and tsconfig @/utils barrel
    _write_files(
        work_dir,
        {
            "src/app/client.ts": (
                'import { formatKey } from "../core/helper.js";\n'
                'import { maxConnections } from "../core/config.js";\n'
                'import { withRetry } from "@/utils";\n\n'
                "export async function runClient(key: string): Promise<string> {\n"
                "  const normalized = formatKey(key);\n"
                "  return withRetry(async () => `${normalized}:${maxConnections}`);\n"
                "}\n"
            ),
        },
    )
    _commit_all(
        work_dir,
        "feat: wire client with retry and config\n\n"
        "Using barrel exports keeps app imports decoupled from internal utility files.",
        "2025-03-04T12:00:00+00:00",
    )

    # 5. Unmerged feature branch
    _git(work_dir, "checkout", "-b", "feat/telemetry")
    _write_files(
        work_dir,
        {
            "src/core/telemetry.ts": (
                "export function recordCount(metric: string, value: number): string {\n"
                "  return `${metric}=${value}`;\n"
                "}\n"
            ),
        },
    )
    _commit_all(work_dir, "feat: add telemetry helper", "2025-03-05T13:00:00+00:00")

    _git(work_dir, "checkout", "main")
    return _clone_bare_clean(work_dir, bare_dir)
