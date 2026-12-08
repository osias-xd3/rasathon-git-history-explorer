"""Tests for grounded commit/range/module explanations, SQLite fast-paths, pickaxe chat, and HTTP/SSE endpoints."""

import asyncio
import json
import os
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
import httpx
import pytest

from app.ai.grounding import (
    _prepare_chat,
    answer_chat,
    explain_commit,
    explain_module,
    explain_range,
)
from app.ai.llm_client import LLMUnavailableError
from app.analysis.dependency_mapper import build_dependency_maps, persist_dependencies_and_fts
from app.config import ProviderProfile, Settings
from app.ingestion.clone_runner import read_head_tree_and_blobs
from app.ingestion.git_extractor import extract_git_history, persist_git_history
from app.main import create_app
from app.storage.db import RepoDatabase


def _git(repo_dir: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def _init_sample_work_repo(work: Path) -> dict[str, str]:
    work.mkdir(parents=True, exist_ok=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.name", "Alice Dev")
    _git(work, "config", "user.email", "alice@example.com")

    (work / "src").mkdir()
    (work / "src" / "util.py").write_text("def ok():\n    return True\n")
    (work / "src" / "app.py").write_text("from src.util import ok\n\ndef main():\n    return ok()\n")
    _git(work, "add", ".")
    env_1 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-02-01T10:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-02-01T10:00:00+00:00",
    }
    _git(work, "commit", "-m", "Initial project setup", env=env_1)
    init_sha = _git(work, "rev-parse", "HEAD")

    # Vague commit message adding retry logic (tests git log -S pickaxe)
    (work / "src" / "retry.py").write_text(
        "def retry_with_backoff(fn, attempts=3):\n"
        "    for attempt in range(attempts):\n"
        "        try:\n"
        "            return fn()\n"
        "        except RuntimeError:\n"
        "            if attempt == attempts - 1:\n"
        "                raise\n"
    )
    _git(work, "add", ".")
    env_2 = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Bob Engineer",
        "GIT_AUTHOR_EMAIL": "bob@example.com",
        "GIT_COMMITTER_NAME": "Bob Engineer",
        "GIT_COMMITTER_EMAIL": "bob@example.com",
        "GIT_AUTHOR_DATE": "2025-02-02T11:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-02-02T11:00:00+00:00",
    }
    _git(work, "commit", "-m", "chore: update helper module", env=env_2)
    retry_sha = _git(work, "rev-parse", "HEAD")

    # Multi-file commit (>120 chars diff) without rationale in commit message, plus lockfile
    (work / "src" / "app.py").write_text(
        "from src.util import ok\n"
        "from src.retry import retry_with_backoff\n\n"
        "def main():\n"
        "    return retry_with_backoff(ok)\n"
    )
    (work / "package-lock.json").write_text(
        '{\n  "name": "sample",\n  "lockfileVersion": 3,\n  "packages": {"": {"version": "1.0.0"}}\n}\n'
    )
    (work / "src" / "helpers.py").write_text(
        "def format_status(flag: bool) -> str:\n"
        "    return 'enabled' if flag else 'disabled'\n"
    )
    _git(work, "add", ".")
    env_3 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-02-03T12:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-02-03T12:00:00+00:00",
    }
    _git(work, "commit", "-m", "Update app wiring and lockfile", env=env_3)
    multi_sha = _git(work, "rev-parse", "HEAD")

    # Feature branch with explicit rationale in commit message
    _git(work, "checkout", "-b", "feat/auth")
    (work / "src" / "auth.py").write_text(
        "def verifyJwtToken(token: str) -> bool:\n"
        "    return bool(token and token.startswith('Bearer '))\n"
    )
    _git(work, "add", ".")
    env_4 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-02-04T13:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-02-04T13:00:00+00:00",
    }
    _git(
        work,
        "commit",
        "-m",
        "Add token verification\n\nTokens failed validation during clock skew.",
        env=env_4,
    )
    auth_sha = _git(work, "rev-parse", "HEAD")

    # Dotfile workflow + large single-file commit for budget & dotfile tests
    _git(work, "checkout", "main")
    (work / ".github").mkdir()
    (work / ".github" / "workflows").mkdir()
    (work / ".github" / "workflows" / "ci.yml").write_text("name: CI\non: [push]\n")
    (work / "src" / "sub").mkdir()
    (work / "src" / "sub" / "__init__.py").write_text("")
    large_body = "\n".join(f"def step_{i}(): return {i}" for i in range(90))
    (work / "src" / "sub" / "worker.py").write_text(
        f"from src.util import ok\n\ndef run_worker():\n    return ok()\n\n{large_body}\n"
    )
    (work / "src" / "config.py").write_text(
        "from src.util import ok\n\nDEFAULT_TIMEOUT = 5\n\ndef check_ready():\n    return ok()\n"
    )
    _git(work, "add", ".")
    env_5 = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2025-02-05T14:00:00+00:00",
        "GIT_COMMITTER_DATE": "2025-02-05T14:00:00+00:00",
    }
    _git(
        work,
        "commit",
        "-m",
        "Add runtime config\n\nTimeout defaults prevented hang under load.",
        env=env_5,
    )
    main_tip_sha = _git(work, "rev-parse", "HEAD")

    return {
        "init": init_sha,
        "retry": retry_sha,
        "multi_file": multi_sha,
        "auth": auth_sha,
        "main_tip": main_tip_sha,
        "work_dir": str(work),
    }


def _make_indexed_test_repo(tmp_path: Path) -> tuple[RepoDatabase, Path, dict[str, str]]:
    work = tmp_path / "work"
    shas = _init_sample_work_repo(work)
    bare_dir = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare_dir)],
        check=True,
        capture_output=True,
        text=True,
    )

    db = RepoDatabase(tmp_path / "repo.sqlite")
    db.init_schema()

    extracted = extract_git_history(
        bare_dir,
        max_branches=25,
        max_commits_per_branch=500,
        max_total_commits=2000,
    )
    persist_git_history(db, extracted)
    file_paths, blobs = read_head_tree_and_blobs(bare_dir)
    maps = build_dependency_maps(file_paths, blobs)
    persist_dependencies_and_fts(db, maps, blobs)

    return db, bare_dir, shas


def _parse_sse_events(raw_text: str) -> list[dict]:
    events: list[dict] = []
    for block in raw_text.strip().split("\n\n"):
        data_lines = [
            line[len("data:") :].strip()
            for line in block.splitlines()
            if line.startswith("data:")
        ]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


@pytest.mark.asyncio
async def test_commit_explain_tracks_unanalyzed_and_template_fallback(tmp_path):
    # Setup local bare repo + RepoDatabase via ingestion helper, with commit touching 2 files (> 120 chars diff)
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)

    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("down")

    tiny = ProviderProfile(
        name="tiny", max_diff_chars=120, num_ctx=2048, max_evidence=4, max_concurrent=1
    )
    res = await explain_commit(db, bare_dir, shas["multi_file"], OfflineLLM(), tiny)
    assert res.mode == "template_fallback"
    assert len(res.unanalyzed_parts) >= 1
    assert res.stated_why is None  # commit message lacked rationale


@pytest.mark.asyncio
async def test_chat_fast_path_pickaxe_and_empty_evidence_refusal(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)

    class FakeLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": f"Added in [commit:{shas['retry']}] in [file:src/retry.py].",
                    "prompt_eval_count": 50,
                    "eval_count": 10,
                    "cancelled": False,
                },
            )()

    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    who = await answer_chat(
        db, bare_dir, "Who changed this commit?", {"type": "commit", "id": shas["retry"]}, [], FakeLLM(), prof
    )
    assert who.mode == "fast_path" and len(who.citations) >= 1

    when_added = await answer_chat(
        db, bare_dir, "When was the retry feature added?", {"type": "repo"}, [], FakeLLM(), prof
    )
    assert any(ev["commit_sha"] == shas["retry"] for ev in when_added.evidence)

    empty = await answer_chat(
        db,
        bare_dir,
        "Why was xylophoneQuantumFlux disabled?",
        {"type": "repo"},
        [],
        FakeLLM(),
        prof,
    )
    assert empty.citations == [] and "not contain enough information" in empty.answer.lower()


@pytest.mark.asyncio
async def test_commit_explain_cache_not_poisoned_by_fallback_and_diff_priority(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    # Template fallback must NOT be written into ai_cache
    fallback_res = await explain_commit(db, bare_dir, shas["auth"], OfflineLLM(), prof)
    assert fallback_res.mode == "template_fallback"
    assert fallback_res.cached is False

    seen_prompts: list[str] = []

    class RecordingLLM:
        async def generate_complete(self, system_prompt, user_prompt, trailing_rule, **kw):
            seen_prompts.append(user_prompt)
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": f"Added JWT verification in [file:src/auth.py] ([commit:{shas['auth'][:7]}]).",
                            "stated_why_quote": "tokens failed   validation during clock skew.",
                            "cited_files": ["src/auth.py", "src/nonexistent.py"],
                        }
                    ),
                    "prompt_eval_count": 40,
                    "eval_count": 20,
                    "cancelled": False,
                },
            )()

    # Must invoke LLM since fallback did not poison cache
    llm_res = await explain_commit(db, bare_dir, shas["auth"], RecordingLLM(), prof)
    assert llm_res.mode == "llm"
    assert llm_res.cached is False
    assert llm_res.stated_why == "Tokens failed validation during clock skew."
    assert llm_res.cited_files == ["src/auth.py"]
    assert shas["auth"] in llm_res.cited_commits
    assert len(seen_prompts) == 1

    # Second call hits ai_cache without calling LLM
    class ExplodingLLM:
        async def generate_complete(self, *a, **kw):
            raise AssertionError("Should have returned cached result")

    cached_res = await explain_commit(db, bare_dir, shas["auth"], ExplodingLLM(), prof)
    assert cached_res.cached is True
    assert cached_res.mode == "llm"
    assert cached_res.stated_why == "Tokens failed validation during clock skew."

    # Verify diff prioritization places .py files ahead of package-lock.json
    captured_multi_prompt: list[str] = []

    class CaptureMultiLLM:
        async def generate_complete(self, system_prompt, user_prompt, trailing_rule, **kw):
            captured_multi_prompt.append(user_prompt)
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": "Updated [file:src/app.py].",
                            "stated_why_quote": None,
                            "cited_files": ["src/app.py"],
                        }
                    ),
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                    "cancelled": False,
                },
            )()

    tiny_python_first = ProviderProfile(
        name="tiny", max_diff_chars=360, num_ctx=4096, max_evidence=4, max_concurrent=1
    )
    prio_res = await explain_commit(
        db, bare_dir, shas["multi_file"], CaptureMultiLLM(), tiny_python_first
    )
    assert prio_res.mode == "llm"
    assert "src/app.py" in captured_multi_prompt[0] or "src/helpers.py" in captured_multi_prompt[0]
    assert any(part["path"] == "package-lock.json" for part in prio_res.unanalyzed_parts)


@pytest.mark.asyncio
async def test_range_and_module_explanations(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    class RangeLLM:
        async def generate_complete(self, system_prompt, user_prompt, trailing_rule, **kw):
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": (
                                f"Divergent changes across [commit:{shas['auth'][:7]}] and "
                                f"[commit:{shas['main_tip'][:7]}] touching [file:src/auth.py] and [file:src/config.py]."
                            ),
                            "stated_why_quotes": [
                                {"sha": shas["auth"][:7], "quote": "Tokens failed validation during clock skew."},
                                {"sha": shas["main_tip"], "quote": "Hallucinated rationale not in message"},
                            ],
                            "cited_files": ["src/auth.py", "src/config.py", "src/fake.py"],
                        }
                    ),
                    "prompt_eval_count": 60,
                    "eval_count": 30,
                    "cancelled": False,
                },
            )()

    div_res = await explain_range(db, bare_dir, shas["auth"], shas["main_tip"], RangeLLM(), prof)
    assert div_res.mode == "llm"
    assert div_res.stated_why_items == [
        {"sha": shas["auth"], "quote": "Tokens failed validation during clock skew."}
    ]
    assert "src/fake.py" not in div_res.cited_files
    assert set(div_res.cited_commits) >= {shas["auth"], shas["main_tip"]}

    # Linear range template fallback
    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    lin_res = await explain_range(db, bare_dir, shas["init"], shas["multi_file"], OfflineLLM(), prof)
    assert lin_res.mode == "template_fallback"
    assert lin_res.stated_why is None
    assert "src/retry.py" in lin_res.cited_files

    # Module explanation (LLM + fallback)
    class ModuleLLM:
        async def generate_complete(self, system_prompt, user_prompt, trailing_rule, **kw):
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": "Module src contains [file:src/app.py] and [file:src/util.py].",
                            "stated_why_quote": "Timeout defaults prevented hang under load.",
                            "cited_files": ["src/app.py", "src/util.py"],
                        }
                    ),
                    "prompt_eval_count": 40,
                    "eval_count": 15,
                    "cancelled": False,
                },
            )()

    mod_res = await explain_module(db, bare_dir, "src", "submodule", ModuleLLM(), prof)
    assert mod_res.mode == "llm"
    assert "src/app.py" in mod_res.cited_files
    assert mod_res.stated_why == "Timeout defaults prevented hang under load."


@pytest.mark.asyncio
async def test_fast_paths_never_intercept_why_and_retrieval_only_fallback(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    # Fast-paths in commit/file/module scopes
    when_commit = await answer_chat(
        db, bare_dir, "When was this commit made?", {"type": "commit", "id": shas["retry"]}, [], OfflineLLM(), prof
    )
    assert when_commit.mode == "fast_path"
    assert "2025-02-02" in when_commit.answer

    which_files = await answer_chat(
        db, bare_dir, "Which files were changed in this commit?", {"type": "commit", "id": shas["multi_file"]}, [], OfflineLLM(), prof
    )
    assert which_files.mode == "fast_path"
    assert "src/app.py" in which_files.answer
    assert any(c["type"] == "file" and c["ref"] == "src/app.py" for c in which_files.citations)

    who_file = await answer_chat(
        db, bare_dir, "Who changed this file?", {"type": "file", "id": "src/retry.py"}, [], OfflineLLM(), prof
    )
    assert who_file.mode == "fast_path"
    assert "Bob Engineer" in who_file.answer

    # "why" question must NEVER be fast-pathed even in commit scope
    why_commit = await answer_chat(
        db, bare_dir, "Why was this commit made and who changed it?", {"type": "commit", "id": shas["main_tip"]}, [], OfflineLLM(), prof
    )
    assert why_commit.mode == "retrieval_only"
    assert any(c["ref"] == shas["main_tip"] for c in why_commit.citations)

    # Synonym expansion (login/jwt -> auth) + retrieval_only fallback
    syn_res = await answer_chat(
        db, bare_dir, "How does login jwt session work?", {"type": "repo"}, [], OfflineLLM(), prof
    )
    assert syn_res.mode == "retrieval_only"
    assert len(syn_res.evidence) >= 1

    # Citation validator strips hallucinated out-of-packet refs
    class HallucinatingLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": (
                        f"Updated in [commit:{shas['retry']}] and fake [commit:deadbeef1234] "
                        "touching [file:src/retry.py] and [file:src/secret.py]."
                    ),
                    "prompt_eval_count": 30,
                    "eval_count": 15,
                    "cancelled": False,
                },
            )()

    stripped_res = await answer_chat(
        db, bare_dir, "When was retry added?", {"type": "repo"}, [], HallucinatingLLM(), prof
    )
    assert stripped_res.mode == "llm"
    assert "deadbeef1234" not in stripped_res.answer
    assert "src/secret.py" not in stripped_res.answer
    assert set(stripped_res.stripped_unverified) == {"commit:deadbeef1234", "file:src/secret.py"}


def test_http_explain_chat_stream_and_dynamic_settings(tmp_path: Path):
    work = tmp_path / "sample_http"
    shas = _init_sample_work_repo(work)

    recorded_models: list[str] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:3b"}]})
        if request.url.path == "/api/chat":
            payload = json.loads(request.content.decode("utf-8"))
            recorded_models.append(payload["model"])
            fmt = payload.get("format")
            if fmt == "json":
                content = json.dumps(
                    {
                        "what_changed": f"Modified [file:src/retry.py] in [commit:{shas['retry'][:7]}].",
                        "stated_why_quote": None,
                        "cited_files": ["src/retry.py"],
                    }
                )
            else:
                content = f"The retry helper was added in [commit:{shas['retry']}] at [file:src/retry.py]."
            ndjson = (
                json.dumps({"message": {"content": content[:25]}, "done": False}) + "\n"
                + json.dumps(
                    {
                        "message": {"content": content[25:]},
                        "done": True,
                        "prompt_eval_count": 42,
                        "eval_count": 12,
                    }
                )
                + "\n"
            )
            return httpx.Response(200, text=ndjson)
        return httpx.Response(404, json={"error": "not found"})

    app = create_app(Settings(data_dir=tmp_path / "data", llm_model="qwen2.5-coder:3b"))
    app.state.llm_transport = httpx.MockTransport(mock_handler)
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)
    client = TestClient(app)

    # 1. Explain commit endpoint
    c_res = client.post(f"/api/repos/{repo_id}/commits/{shas['retry']}/explain")
    assert c_res.status_code == 200
    c_body = c_res.json()
    assert c_body["mode"] == "llm"
    assert "src/retry.py" in c_body["cited_files"]
    assert recorded_models[-1] == "qwen2.5-coder:3b"

    # 2. Update settings dynamically via PUT /api/settings/llm and verify immediate pickup
    put_res = client.put("/api/settings/llm", json={"llm_model": "qwen2.5-coder:14b"})
    assert put_res.status_code == 200

    # 3. Explain range endpoint (should use new model)
    r_res = client.post(
        f"/api/repos/{repo_id}/ranges/explain",
        json={"start": shas["init"], "end": shas["multi_file"]},
    )
    assert r_res.status_code == 200
    assert r_res.json()["mode"] == "llm"
    assert recorded_models[-1] == "qwen2.5-coder:14b"

    # 4. Explain module endpoint (including slash in module_id)
    m_res = client.post(f"/api/repos/{repo_id}/modules/src/sub/explain?granularity=submodule")
    assert m_res.status_code == 200
    assert m_res.json()["mode"] == "llm"

    # 5. Chat JSON endpoint
    chat_res = client.post(
        f"/api/repos/{repo_id}/chat",
        json={"question": "When was retry added?", "scope": {"type": "repo"}, "history": []},
    )
    assert chat_res.status_code == 200
    chat_body = chat_res.json()
    assert chat_body["mode"] == "llm"
    assert any(c["ref"] == shas["retry"] for c in chat_body["citations"])

    # 6. Chat SSE stream endpoint
    stream_res = client.post(
        f"/api/repos/{repo_id}/chat/stream",
        json={"question": "When was retry added?", "scope": {"type": "repo"}, "history": []},
    )
    assert stream_res.status_code == 200
    events = _parse_sse_events(stream_res.text)
    event_types = [ev["type"] for ev in events]
    assert "meta" in event_types
    assert "token" in event_types
    assert event_types[-1] == "done"
    done_ev = events[-1]
    assert done_ev["mode"] == "llm"
    assert any(c["ref"] == shas["retry"] for c in done_ev["citations"])

    # 7. Chat SSE stream retrieval_only fallback when Ollama is unreachable
    app.state.llm_transport = httpx.MockTransport(
        lambda req: (_ for _ in ()).throw(httpx.ConnectError("unreachable"))
    )
    offline_stream = client.post(
        f"/api/repos/{repo_id}/chat/stream",
        json={"question": "When was retry added?", "scope": {"type": "repo"}, "history": []},
    )
    assert offline_stream.status_code == 200
    offline_events = _parse_sse_events(offline_stream.text)
    assert offline_events[-1]["mode"] == "retrieval_only"
    assert any(c["ref"] == shas["retry"] for c in offline_events[-1]["citations"])


@pytest.mark.asyncio
async def test_module_dependency_fast_paths_and_range_fast_paths(tmp_path):
    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    deps = await answer_chat(
        db,
        bare_dir,
        "What does this module depend on?",
        {"type": "module", "id": "src/sub", "granularity": "submodule"},
        [],
        OfflineLLM(),
        prof,
    )
    assert deps.mode == "fast_path"
    assert "src" in deps.answer

    dependents = await answer_chat(
        db,
        bare_dir,
        "What depends on this module?",
        {"type": "module", "id": "src", "granularity": "submodule"},
        [],
        OfflineLLM(),
        prof,
    )
    assert dependents.mode == "fast_path"
    assert "src/sub" in dependents.answer

    range_who = await answer_chat(
        db,
        bare_dir,
        "Who contributed to this range?",
        {"type": "range", "start": shas["init"], "end": shas["multi_file"]},
        [],
        OfflineLLM(),
        prof,
    )
    assert range_who.mode == "fast_path"
    assert "Bob Engineer" in range_who.answer

    range_files = await answer_chat(
        db,
        bare_dir,
        "Which files changed in this range?",
        {"type": "range", "start": shas["init"], "end": shas["multi_file"]},
        [],
        OfflineLLM(),
        prof,
    )
    assert range_files.mode == "fast_path"
    assert "src/retry.py" in range_files.answer


@pytest.mark.asyncio
async def test_review_fixes_regression_suite(tmp_path, monkeypatch):
    import subprocess as sp
    import app.ai.grounding as grounding_mod

    db, bare_dir, shas = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    # (a) LLM what_changed containing ONLY unverified citations must NEVER leak raw hallucinated text
    class OnlyFakeCitationsLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": "[commit:deadbeef1234] [file:secret/leak.py]",
                            "stated_why_quote": None,
                            "cited_files": ["secret/leak.py"],
                        }
                    ),
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                    "cancelled": False,
                },
            )()

    res_commit = await explain_commit(db, bare_dir, shas["retry"], OnlyFakeCitationsLLM(), prof)
    assert "deadbeef1234" not in res_commit.what_changed
    assert "secret/leak.py" not in res_commit.what_changed
    assert res_commit.what_changed

    res_range = await explain_range(
        db, bare_dir, shas["init"], shas["multi_file"], OnlyFakeCitationsLLM(), prof
    )
    assert "deadbeef1234" not in res_range.what_changed
    assert "secret/leak.py" not in res_range.what_changed
    assert res_range.what_changed

    res_mod_fake = await explain_module(db, bare_dir, "src", "submodule", OnlyFakeCitationsLLM(), prof)
    assert "deadbeef1234" not in res_mod_fake.what_changed
    assert "secret/leak.py" not in res_mod_fake.what_changed
    assert res_mod_fake.what_changed

    # (b) explain_module rejects cross-commit span quotes
    class CrossCommitQuoteLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": json.dumps(
                        {
                            "what_changed": "Updated [file:src/app.py].",
                            # Spans across end of one commit message and start of another
                            "stated_why_quote": "Update app wiring and lockfile\n\nAdd runtime config",
                            "cited_files": ["src/app.py"],
                        }
                    ),
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                    "cancelled": False,
                },
            )()

    res_mod_span = await explain_module(
        db, bare_dir, "src", "submodule", CrossCommitQuoteLLM(), prof, force=True
    )
    assert res_mod_span.stated_why is None
    assert res_mod_span.stated_why_items == []

    # (c) camelCase pickaxe finds verifyJwtToken without case-mismatch failure
    class EchoLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": f"Added in [commit:{shas['auth']}] at [file:src/auth.py].",
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                    "cancelled": False,
                },
            )()

    camel_pickaxe = await answer_chat(
        db,
        bare_dir,
        "When was verifyJwtToken added?",
        {"type": "repo"},
        [],
        EchoLLM(),
        prof,
    )
    assert any(
        ev["commit_sha"] == shas["auth"] and "pickaxe" in ev.get("source", "")
        for ev in camel_pickaxe.evidence
    )

    # (d) dotfile .github/workflows/ci.yml in file-scoped chat must not strip leading dot
    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    dotfile_who = await answer_chat(
        db,
        bare_dir,
        "Who changed this file?",
        {"type": "file", "id": ".github/workflows/ci.yml"},
        [],
        OfflineLLM(),
        prof,
    )
    assert dotfile_who.mode == "fast_path"
    assert ".github/workflows/ci.yml" in dotfile_who.answer
    assert any(c["ref"] == ".github/workflows/ci.yml" for c in dotfile_who.citations)

    dotfile_why = await answer_chat(
        db,
        bare_dir,
        "Why was this file changed?",
        {"type": "file", "id": ".github/workflows/ci.yml"},
        [],
        OfflineLLM(),
        prof,
    )
    assert dotfile_why.mode == "retrieval_only"
    assert any(ev.get("path") == ".github/workflows/ci.yml" for ev in dotfile_why.evidence)

    # (e) _run_git_diff TimeoutExpired degrades cleanly into unanalyzed_parts
    def raise_timeout(*args, **kwargs):
        raise sp.TimeoutExpired(cmd="git diff", timeout=10.0)

    monkeypatch.setattr(grounding_mod.subprocess, "run", raise_timeout)
    timeout_res = await explain_commit(
        db, bare_dir, shas["multi_file"], OfflineLLM(), prof, force=True
    )
    assert timeout_res.mode == "template_fallback"
    assert any(part["reason"] == "diff_timeout" for part in timeout_res.unanalyzed_parts)
    monkeypatch.undo()

    # (f) commit-scoped chat preserves >1200 chars within profile.max_diff_chars
    captured_prompts: list[str] = []

    class CaptureCommitChatLLM:
        async def generate_complete(self, system_prompt, user_prompt, trailing_rule, **kw):
            captured_prompts.append(user_prompt)
            return type(
                "R",
                (),
                {
                    "text": f"Updated [file:src/sub/worker.py] in [commit:{shas['main_tip']}].",
                    "prompt_eval_count": 30,
                    "eval_count": 10,
                    "cancelled": False,
                },
            )()

    commit_why = await answer_chat(
        db,
        bare_dir,
        "Why was this commit changed?",
        {"type": "commit", "id": shas["main_tip"]},
        [],
        CaptureCommitChatLLM(),
        prof,
    )
    assert commit_why.mode == "llm"
    assert "step_85" in captured_prompts[0]
    assert len(commit_why.evidence[0]["snippet"]) > 1500


@pytest.mark.asyncio
async def test_shared_llm_semaphore_serializes_concurrent_http_requests(tmp_path: Path):
    work = tmp_path / "sample_concurrent"
    shas = _init_sample_work_repo(work)

    in_flight = 0
    max_in_flight = 0

    class SlowOllamaStream(httpx.AsyncByteStream):
        def __init__(self, body_text: str) -> None:
            self._body_text = body_text
            self._closed = False
            self._gen = self._iterate()

        async def _iterate(self):
            await asyncio.sleep(0.04)
            yield (
                json.dumps(
                    {
                        "message": {"content": self._body_text},
                        "done": True,
                        "prompt_eval_count": 10,
                        "eval_count": 5,
                    }
                )
                + "\n"
            ).encode("utf-8")

        async def __aiter__(self):
            async for chunk in self._gen:
                yield chunk

        async def aclose(self) -> None:
            nonlocal in_flight
            if not self._closed:
                self._closed = True
                in_flight -= 1
                await self._gen.aclose()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:3b"}]})
        if request.url.path == "/api/chat":
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("format") == "json":
                body = json.dumps(
                    {
                        "what_changed": f"Updated [file:src/retry.py] in [commit:{shas['retry'][:7]}].",
                        "stated_why_quote": None,
                        "cited_files": ["src/retry.py"],
                    }
                )
            else:
                body = f"Retry was added in [commit:{shas['retry']}] at [file:src/retry.py]."
            return httpx.Response(200, stream=SlowOllamaStream(body))
        return httpx.Response(404)

    app = create_app(Settings(data_dir=tmp_path / "data", llm_model="qwen2.5-coder:3b"))
    app.state.llm_transport = httpx.MockTransport(handler)
    repo_id = app.state.ingestion_manager.ingest_local_bare_sync(work)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        r1, r2 = await asyncio.gather(
            client.post(
                f"/api/repos/{repo_id}/chat",
                json={"question": "When was retry added?", "scope": {"type": "repo"}, "history": []},
            ),
            client.post(
                f"/api/repos/{repo_id}/commits/{shas['retry']}/explain",
                json={"force": True},
            ),
        )
        assert r1.status_code == 200 and r2.status_code == 200
        assert max_in_flight == 1

        # Switching to :14b resets shared semaphore to max_concurrent=3
        put_res = await client.put("/api/settings/llm", json={"llm_model": "qwen2.5-coder:14b"})
        assert put_res.status_code == 200
        in_flight = 0
        max_in_flight = 0

        r3, r4 = await asyncio.gather(
            client.post(
                f"/api/repos/{repo_id}/chat",
                json={"question": "When was retry added?", "scope": {"type": "repo"}, "history": []},
            ),
            client.post(
                f"/api/repos/{repo_id}/commits/{shas['multi_file']}/explain",
                json={"force": True},
            ),
        )
        assert r3.status_code == 200 and r4.status_code == 200
        assert max_in_flight == 2


@pytest.mark.asyncio
async def test_module_chat_10plus_files_includes_summary_and_aligns_serialized_packet_paths(
    tmp_path: Path,
):
    work = tmp_path / "bigmod_repo"
    work.mkdir(parents=True)
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.name", "Alice Dev")
    _git(work, "config", "user.email", "alice@example.com")

    (work / "src" / "helper").mkdir(parents=True)
    (work / "src" / "helper" / "__init__.py").write_text("")
    (work / "src" / "helper" / "util.py").write_text("def help_fn():\n    return 1\n")

    (work / "src" / "bigmod").mkdir(parents=True)
    (work / "src" / "bigmod" / "__init__.py").write_text("")
    for idx in range(11):
        prefix = "from src.helper.util import help_fn\n\n" if idx == 0 else ""
        (work / "src" / "bigmod" / f"f{idx:02d}.py").write_text(
            f"{prefix}def sym_{idx:02d}():\n    return {idx}\n"
        )

    (work / "src" / "caller").mkdir(parents=True)
    (work / "src" / "caller" / "__init__.py").write_text("")
    (work / "src" / "caller" / "entry.py").write_text(
        "from src.bigmod.f00 import sym_00\n\ndef run():\n    return sym_00()\n"
    )

    _git(work, "add", ".")
    _git(work, "commit", "-m", "Initial 12-file module")
    init_sha = _git(work, "rev-parse", "HEAD")

    (work / "src" / "bigmod" / "f00.py").write_text(
        "from src.helper.util import help_fn\n\ndef sym_00():\n    return help_fn() + 1\n"
    )
    _git(work, "add", "src/bigmod/f00.py")
    _git(work, "commit", "-m", "Refine f00 in bigmod")
    second_sha = _git(work, "rev-parse", "HEAD")

    bare_dir = tmp_path / "bigmod_bare.git"
    subprocess.run(["git", "clone", "--bare", str(work), str(bare_dir)], check=True, capture_output=True)

    db = RepoDatabase(tmp_path / "bigmod.db")
    db.init_schema()
    extracted = extract_git_history(bare_dir, max_branches=25, max_commits_per_branch=500, max_total_commits=2000)
    persist_git_history(db, extracted)
    file_paths, blobs = read_head_tree_and_blobs(bare_dir)
    maps = build_dependency_maps(file_paths, blobs)
    persist_dependencies_and_fts(db, maps, blobs)

    # Tight budget forces summary truncation below 12 files, while init_sha touched all 12 files (>8 cap)
    tight_prof = ProviderProfile(
        name="tight", max_diff_chars=400, num_ctx=4096, max_evidence=6, max_concurrent=1
    )
    prep = _prepare_chat(
        db,
        bare_dir,
        "How does this module work?",
        {"type": "module", "id": "src/bigmod", "granularity": "submodule"},
        [],
        tight_prof,
    )
    assert prep.immediate_response is None
    assert prep.evidence[0]["source"] == "scope_module_summary"
    assert any(d["target_module"] == "src/helper" for d in prep.evidence[0]["outgoing_dependencies"])
    assert any(d["source_module"] == "src/caller" for d in prep.evidence[0]["incoming_dependents"])
    assert "src/helper" in prep.user_prompt
    assert "src/caller" in prep.user_prompt
    assert "sym_00" in prep.user_prompt

    commit_items = {ev["commit_sha"]: ev for ev in prep.evidence if ev.get("commit_sha")}
    assert second_sha in commit_items and init_sha in commit_items
    assert commit_items[second_sha]["files"] == ["src/bigmod/f00.py"]

    # Every allowed path MUST be serialized in the Evidence Packet; unserialized f10.py must be excluded
    assert len(prep.allowed_paths) < 12
    assert "src/bigmod/f10.py" not in prep.user_prompt
    assert "src/bigmod/f10.py" not in prep.allowed_paths
    for allowed_path in prep.allowed_paths:
        assert allowed_path in prep.user_prompt

    class CitingUnserializedLLM:
        async def generate_complete(self, *a, **kw):
            return type(
                "R",
                (),
                {
                    "text": (
                        f"Uses [file:src/bigmod/f00.py] in [commit:{second_sha}] "
                        "and unserialized [file:src/bigmod/f10.py]."
                    ),
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                    "cancelled": False,
                },
            )()

    res = await answer_chat(
        db,
        bare_dir,
        "How does this module work?",
        {"type": "module", "id": "src/bigmod", "granularity": "submodule"},
        [],
        CitingUnserializedLLM(),
        tight_prof,
    )
    assert "src/bigmod/f00.py" in res.answer
    assert "src/bigmod/f10.py" not in res.answer
    assert "file:src/bigmod/f10.py" in res.stripped_unverified


@pytest.mark.asyncio
async def test_module_dependency_fast_path_singular_and_compound_queries(tmp_path: Path):
    db, bare_dir, _ = _make_indexed_test_repo(tmp_path)
    prof = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )

    class OfflineLLM:
        async def generate_complete(self, *a, **kw):
            raise LLMUnavailableError("offline")

    # Singular outgoing "depend on" & "imports"
    out_singular = await answer_chat(
        db,
        bare_dir,
        "What does this module depend on?",
        {"type": "module", "id": "src/sub", "granularity": "submodule"},
        [],
        OfflineLLM(),
        prof,
    )
    assert out_singular.mode == "fast_path"
    assert "Module 'src/sub' depends on:" in out_singular.answer
    assert "Modules depending on 'src/sub':" not in out_singular.answer

    out_imports = await answer_chat(
        db,
        bare_dir,
        "What does this module import?",
        {"type": "module", "id": "src/sub", "granularity": "submodule"},
        [],
        OfflineLLM(),
        prof,
    )
    assert out_imports.mode == "fast_path"
    assert "Module 'src/sub' depends on:" in out_imports.answer
    assert "Modules depending on 'src/sub':" not in out_imports.answer

    # Singular incoming "depend on", "used by", "imported by"
    for q in (
        "Which modules depend on this module?",
        "What modules depend on this module?",
        "What is it used by?",
        "What is this module imported by?",
    ):
        inc = await answer_chat(
            db,
            bare_dir,
            q,
            {"type": "module", "id": "src", "granularity": "submodule"},
            [],
            OfflineLLM(),
            prof,
        )
        assert inc.mode == "fast_path"
        assert "Modules depending on 'src':" in inc.answer
        assert "src/sub" in inc.answer
        assert "Module 'src' depends on:" not in inc.answer

    # Compound queries returning BOTH outgoing and incoming sections
    for q in (
        "What are the dependencies of this module, and what is it used by?",
        "What does this module depend on, and which modules depend on it?",
    ):
        both = await answer_chat(
            db,
            bare_dir,
            q,
            {"type": "module", "id": "src/sub", "granularity": "submodule"},
            [],
            OfflineLLM(),
            prof,
        )
        assert both.mode == "fast_path"
        assert "Module 'src/sub' depends on:" in both.answer
        assert "Modules depending on 'src/sub':" in both.answer
