"""End-to-end multi-language ingestion, API, and 5-question Golden Evaluation Suite."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

from app.ai.grounding import (
    REFUSAL_MESSAGE,
    answer_chat,
    explain_commit,
    explain_range,
)
from app.analysis.code_health import compute_code_health
from app.analysis.evolution_and_path import (
    compare_branches,
    compute_learning_path,
    get_file_timeline,
    get_module_evolution,
)
from app.config import ProviderProfile, Settings
from app.ingestion.pipeline import IngestionManager
from app.main import create_app
from tests.fixtures.repo_factory import (
    build_java_fixture,
    build_python_fixture,
    build_ts_fixture,
)


def _profile() -> ProviderProfile:
    return ProviderProfile(
        name="golden-eval",
        max_diff_chars=8000,
        num_ctx=4096,
        max_evidence=8,
        max_concurrent=1,
    )


def _make_llm_response(text: str) -> Any:
    return type(
        "LLMResp",
        (),
        {
            "text": text,
            "prompt_eval_count": 40,
            "eval_count": 18,
            "cancelled": False,
        },
    )()


class GoldenEvalLLM:
    """Deterministic packet-aware mock LLM for offline Golden Evaluation."""

    async def generate_complete(
        self, system_prompt: str, user_prompt: str, trailing_rule: str, **kwargs: Any
    ) -> Any:
        _ = (system_prompt, trailing_rule, kwargs)
        if "COMMIT EVIDENCE PACKET" in user_prompt:
            sha_match = re.search(r"^Commit:\s*([0-9a-f]{40})", user_prompt, re.MULTILINE)
            sha = sha_match.group(1) if sha_match else ""
            files = re.findall(r"^- ([^\s(]+) \(", user_prompt, re.MULTILINE)
            first_file = files[0] if files else ""
            file_tag = f" touching [file:{first_file}]" if first_file else ""
            return _make_llm_response(
                json.dumps(
                    {
                        "what_changed": f"Analyzed [commit:{sha[:7]}]{file_tag}.",
                        # Deliberately supply an ungrounded quote to verify the post-validator rejects it when absent.
                        "stated_why_quote": "Invented rationale not present in commit message.",
                        "cited_files": files[:3],
                    }
                )
            )

        if "maxConnections" in user_prompt:
            # Evidence packet has no rationale for 42 -> must refuse cleanly.
            return _make_llm_response(REFUSAL_MESSAGE)

        # Grounded repo-wide synthesis citing only commits & files present in the Evidence Packet.
        packet_shas = re.findall(r"commit:([0-9a-f]{40})", user_prompt)
        packet_files: list[str] = []
        for line in user_prompt.splitlines():
            m = re.search(r"\bfiles:([^|\n]+)", line)
            if m:
                for raw_path in m.group(1).split(","):
                    cleaned = raw_path.strip()
                    if cleaned and cleaned not in packet_files:
                        packet_files.append(cleaned)

        refs: list[str] = []
        for sha in packet_shas[:2]:
            refs.append(f"[commit:{sha}]")
        for path in packet_files[:2]:
            refs.append(f"[file:{path}]")
        text = "Grounded evidence: " + ", ".join(refs) + "." if refs else REFUSAL_MESSAGE
        return _make_llm_response(text)


async def _run_golden_eval(
    tmp_path: Path,
    py_builder,
    java_builder,
    ts_builder,
) -> dict[str, dict[str, Any]]:
    fixtures_root = tmp_path / "fixtures"
    py_bare = py_builder(fixtures_root)
    java_bare = java_builder(fixtures_root)
    ts_bare = ts_builder(fixtures_root)

    settings = Settings(data_dir=tmp_path / "data")
    manager = IngestionManager(settings)

    py_id = manager.ingest_local_bare_sync(py_bare)
    java_id = manager.ingest_local_bare_sync(java_bare)
    ts_id = manager.ingest_local_bare_sync(ts_bare)

    py_db = manager.get_db(py_id)
    py_dir = manager.get_bare_dir(py_id)
    java_db = manager.get_db(java_id)
    java_dir = manager.get_bare_dir(java_id)
    ts_db = manager.get_db(ts_id)
    ts_dir = manager.get_bare_dir(ts_id)

    # Sanity-check Code Health, Evolution, and Learning Path across all 3 languages
    for db, bare_dir in ((py_db, py_dir), (java_db, java_dir), (ts_db, ts_dir)):
        health = compute_code_health(db, persist=False)
        assert health["file_hotspots"]
        assert health["module_hotspots"]
        for order in ("entrypoint_first", "bottom_up"):
            steps = compute_learning_path(db, granularity="submodule", order=order, persist=False)
            assert steps
        with db.connect() as conn:
            branches = [r["name"] for r in conn.execute("SELECT name FROM branches").fetchall()]
        assert "main" in branches and len(branches) >= 2
        comparisons = [
            compare_branches(bare_dir, db, "main", b) for b in branches if b != "main"
        ]
        assert any(comp["ahead_count"] >= 1 for comp in comparisons)

    llm = GoldenEvalLLM()
    prof = _profile()

    # Q1: Inspect merge commit in Python fixture (parents_count == 2, accurate files, no invented why)
    with py_db.connect() as conn:
        merge_row = conn.execute(
            "SELECT sha, subject FROM commits WHERE subject LIKE 'Merge branch%' LIMIT 1"
        ).fetchone()
        assert merge_row is not None
        merge_sha = merge_row["sha"]
        merge_parents = [
            r["parent_sha"]
            for r in conn.execute(
                "SELECT parent_sha FROM commit_parents WHERE commit_sha = ? ORDER BY parent_order",
                (merge_sha,),
            ).fetchall()
        ]
        merge_files = {
            r["path"]
            for r in conn.execute(
                "SELECT path FROM commit_files WHERE commit_sha = ?", (merge_sha,)
            ).fetchall()
        }

    q1_explain = await explain_commit(py_db, py_dir, merge_sha, llm, prof)
    assert q1_explain.stated_why is None
    assert {"src/app/__init__.py", "src/app/routes.py", "src/app/main.py"} <= set(q1_explain.cited_files)
    assert merge_files == {"src/app/__init__.py", "src/app/routes.py", "src/app/main.py"}

    # Q2: Understand module dependencies in Java fixture (both directions exact, zero java.util nodes)
    with java_db.connect() as conn:
        java_modules = {
            r["id"]
            for r in conn.execute(
                "SELECT id FROM modules WHERE granularity = 'submodule'"
            ).fetchall()
        }
        outgoing = {
            r["target_module"]
            for r in conn.execute(
                "SELECT target_module FROM module_dependencies WHERE source_module = 'service' AND granularity = 'submodule'"
            ).fetchall()
        }
        incoming = {
            r["source_module"]
            for r in conn.execute(
                "SELECT source_module FROM module_dependencies WHERE target_module = 'service' AND granularity = 'submodule'"
            ).fetchall()
        }

    q2_chat = await answer_chat(
        java_db,
        java_dir,
        "What are the dependencies and dependents of this module?",
        {"type": "module", "id": "service", "granularity": "submodule"},
        [],
        llm,
        prof,
    )
    no_external_phantoms = not any(m.startswith("java.") for m in java_modules)
    deps_exact = (
        outgoing == {"model"}
        and incoming == {"web"}
        and no_external_phantoms
        and q2_chat.mode == "fast_path"
        and "model" in q2_chat.answer
        and "web" in q2_chat.answer
    )

    # Q3: Repo-wide "When was the retry feature added?" in TS fixture finds vague "update files" commit via pickaxe
    with ts_db.connect() as conn:
        retry_row = conn.execute(
            "SELECT sha FROM commits WHERE subject = 'update files' LIMIT 1"
        ).fetchone()
        assert retry_row is not None
        retry_sha = retry_row["sha"]

    q3_chat = await answer_chat(
        ts_db,
        ts_dir,
        "When was the retry feature added?",
        {"type": "repo"},
        [],
        llm,
        prof,
    )
    pickaxe_matched = any(
        ev.get("commit_sha") == retry_sha and "pickaxe" in ev.get("source", "")
        for ev in q3_chat.evidence
    )
    cited_retry = any(
        c.get("type") == "commit" and c.get("ref") == retry_sha
        for c in q3_chat.citations
    )

    # Q4: Multi-commit/cross-module synthesis with packet-verified citations only (plus fake-SHA stripping check)
    q4_chat = await answer_chat(
        ts_db,
        ts_dir,
        "How does client use retry and config?",
        {"type": "repo"},
        [],
        llm,
        prof,
    )
    assert len(q4_chat.citations) >= 2

    class HallucinatingSynthesisLLM:
        async def generate_complete(self, *a: Any, **kw: Any) -> Any:
            return _make_llm_response(
                f"Client [file:src/app/client.ts] calls [commit:{retry_sha}] "
                "and bogus [commit:deadbeef1234] in [file:src/phantom.ts]."
            )

    q4_stripped_check = await answer_chat(
        ts_db,
        ts_dir,
        "How does client use retry and config?",
        {"type": "repo"},
        [],
        HallucinatingSynthesisLLM(),
        prof,
    )
    assert "deadbeef1234" not in q4_stripped_check.answer
    assert "src/phantom.ts" not in q4_stripped_check.answer
    assert "commit:deadbeef1234" in q4_stripped_check.stripped_unverified
    assert "file:src/phantom.ts" in q4_stripped_check.stripped_unverified

    # Q5: Unanswerable "Why was maxConnections set to 42?" -> refuses cleanly with zero citations
    q5_chat = await answer_chat(
        ts_db,
        ts_dir,
        "Why was maxConnections set to 42?",
        {"type": "repo"},
        [],
        llm,
        prof,
    )
    assert any(ev.get("path") == "src/core/config.ts" for ev in q5_chat.evidence)

    return {
        "q1_merge_commit": {
            "parents_count": len(merge_parents),
            "stated_why": q1_explain.stated_why,
            "changed_files": sorted(merge_files),
        },
        "q2_java_module": {
            "deps_exact": deps_exact,
            "outgoing": sorted(outgoing),
            "incoming": sorted(incoming),
        },
        "q3_retry_when_added": {
            "matched_retry_sha": bool(pickaxe_matched and cited_retry),
            "retry_sha": retry_sha,
        },
        "q4_cross_module": {
            "stripped_unverified": q4_chat.stripped_unverified,
            "citations": q4_chat.citations,
        },
        "q5_unanswerable_why": {
            "refused_cleanly": q5_chat.answer == REFUSAL_MESSAGE,
            "citations": q5_chat.citations,
            "stripped_unverified": q5_chat.stripped_unverified,
        },
    }


@pytest.mark.asyncio
async def test_golden_five_questions_and_multilang_coverage(tmp_path: Path):
    results = await _run_golden_eval(
        tmp_path, build_python_fixture, build_java_fixture, build_ts_fixture
    )
    assert results["q1_merge_commit"]["parents_count"] == 2
    assert results["q2_java_module"]["deps_exact"] is True
    assert results["q3_retry_when_added"]["matched_retry_sha"] is True
    assert results["q4_cross_module"]["stripped_unverified"] == []
    assert results["q5_unanswerable_why"]["refused_cleanly"] is True
    assert results["q5_unanswerable_why"]["citations"] == []


@pytest.mark.asyncio
async def test_multilang_dependencies_insights_and_why_quotes(tmp_path: Path):
    fixtures_root = tmp_path / "fixtures"
    py_bare = build_python_fixture(fixtures_root)
    java_bare = build_java_fixture(fixtures_root)
    ts_bare = build_ts_fixture(fixtures_root)

    manager = IngestionManager(Settings(data_dir=tmp_path / "data"))
    py_id = manager.ingest_local_bare_sync(py_bare)
    java_id = manager.ingest_local_bare_sync(java_bare)
    ts_id = manager.ingest_local_bare_sync(ts_bare)

    # Python: relative imports across src/app -> src/core -> src/utils + .css folder-fallback
    py_db = manager.get_db(py_id)
    py_dir = manager.get_bare_dir(py_id)
    with py_db.connect() as conn:
        py_mods = {
            r["id"]: dict(r)
            for r in conn.execute(
                "SELECT id, parsing_mode, parser_engine FROM modules WHERE granularity = 'submodule'"
            ).fetchall()
        }
        py_edges = {
            (r["source_module"], r["target_module"])
            for r in conn.execute(
                "SELECT source_module, target_module FROM module_dependencies WHERE granularity = 'submodule'"
            ).fetchall()
        }
        why_row = conn.execute(
            "SELECT sha FROM commits WHERE subject = 'feat: add app routing layer' LIMIT 1"
        ).fetchone()
        assert why_row is not None
        why_sha = why_row["sha"]

    assert py_mods["styles"]["parsing_mode"] == "folder_fallback"
    assert ("src/app", "src/core") in py_edges
    assert ("src/core", "src/utils") in py_edges

    # Explicit "why" quote preserved when grounded verbatim in commit body
    class ExactWhyLLM:
        async def generate_complete(self, *a: Any, **kw: Any) -> Any:
            return _make_llm_response(
                json.dumps(
                    {
                        "what_changed": f"Added routing in [file:src/app/routes.py] ([commit:{why_sha[:7]}]).",
                        "stated_why_quote": "Separating routes from main prevents circular imports during CLI startup.",
                        "cited_files": ["src/app/routes.py", "src/app/main.py"],
                    }
                )
            )

    prof = _profile()
    why_res = await explain_commit(py_db, py_dir, why_sha, ExactWhyLLM(), prof)
    assert why_res.stated_why == "Separating routes from main prevents circular imports during CLI startup."

    # TS: tsconfig paths @/* -> barrel index.ts + ESM .js -> .ts remap + range synthesis
    ts_db = manager.get_db(ts_id)
    ts_dir = manager.get_bare_dir(ts_id)
    with ts_db.connect() as conn:
        ts_edges = {
            (r["source_module"], r["target_module"])
            for r in conn.execute(
                "SELECT source_module, target_module FROM module_dependencies WHERE granularity = 'submodule'"
            ).fetchall()
        }
        ts_commits = [
            r["sha"]
            for r in conn.execute(
                "SELECT sha FROM commits ORDER BY row_index DESC"
            ).fetchall()
        ]
    assert ("src/app", "src/core") in ts_edges
    assert ("src/app", "src/utils") in ts_edges

    range_res = await explain_range(
        ts_db, ts_dir, ts_commits[0], ts_commits[-1], GoldenEvalLLM(), prof
    )
    assert range_res.mode == "llm"
    assert range_res.stated_why is None

    # Evolution timeline & module evolution across Java and TS
    java_db = manager.get_db(java_id)
    java_dir = manager.get_bare_dir(java_id)
    svc_evo = get_module_evolution(java_db, "service", granularity="submodule")
    assert svc_evo["summary"]["total_commits"] >= 1
    ctrl_timeline = get_file_timeline(java_dir, java_db, "src/main/java/com/acme/web/UserController.java")
    assert ctrl_timeline["summary"]["total_commits"] == 1
    assert get_file_timeline(ts_dir, ts_db, "src/utils/backoff.ts")["summary"]["total_commits"] == 1


def test_golden_api_endpoints_across_fixtures(tmp_path: Path):
    fixtures_root = tmp_path / "fixtures"
    py_bare = build_python_fixture(fixtures_root)
    java_bare = build_java_fixture(fixtures_root)
    ts_bare = build_ts_fixture(fixtures_root)

    def mock_ollama(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen2.5-coder:7b"}]})
        if request.url.path == "/api/chat":
            payload = json.loads(request.content.decode("utf-8"))
            user_msg = next(
                (m["content"] for m in payload.get("messages", []) if m.get("role") == "user"),
                "",
            )
            if payload.get("format") == "json":
                sha_m = re.search(r"^Commit:\s*([0-9a-f]{40})", user_msg, re.MULTILINE)
                sha = sha_m.group(1) if sha_m else ""
                files = re.findall(r"^- ([^\s(]+) \(", user_msg, re.MULTILINE)
                content = json.dumps(
                    {
                        "what_changed": f"Updated [commit:{sha[:7]}]"
                        + (f" at [file:{files[0]}]." if files else "."),
                        "stated_why_quote": (
                            "Separating routes from main prevents circular imports during CLI startup."
                            if "Separating routes from main" in user_msg
                            else None
                        ),
                        "cited_files": files[:2],
                    }
                )
            elif "maxConnections" in user_msg:
                content = REFUSAL_MESSAGE
            else:
                shas = re.findall(r"commit:([0-9a-f]{40})", user_msg)
                content = (
                    f"Added in [commit:{shas[0]}] at [file:src/utils/backoff.ts]."
                    if shas
                    else REFUSAL_MESSAGE
                )
            ndjson = (
                json.dumps(
                    {
                        "message": {"content": content},
                        "done": True,
                        "prompt_eval_count": 32,
                        "eval_count": 14,
                    }
                )
                + "\n"
            )
            return httpx.Response(200, text=ndjson)
        return httpx.Response(404, json={"error": "not found"})

    app = create_app(Settings(data_dir=tmp_path / "data", llm_model="qwen2.5-coder:7b"))
    app.state.llm_transport = httpx.MockTransport(mock_ollama)

    py_id = app.state.ingestion_manager.ingest_local_bare_sync(py_bare)
    java_id = app.state.ingestion_manager.ingest_local_bare_sync(java_bare)
    ts_id = app.state.ingestion_manager.ingest_local_bare_sync(ts_bare)

    client = TestClient(app)

    repos_res = client.get("/api/repos")
    assert repos_res.status_code == 200
    assert {r["id"] for r in repos_res.json()["items"]} == {py_id, java_id, ts_id}

    # Python merge commit detail & explanation via API
    py_commits = client.get(f"/api/repos/{py_id}/commits").json()["items"]
    merge_item = next(c for c in py_commits if len(c["parents"]) == 2)
    detail_res = client.get(f"/api/repos/{py_id}/commits/{merge_item['sha']}")
    assert detail_res.status_code == 200
    assert len(detail_res.json()["parents"]) == 2
    assert len(detail_res.json()["changed_files"]) == 3

    explain_merge_res = client.post(f"/api/repos/{py_id}/commits/{merge_item['sha']}/explain")
    assert explain_merge_res.status_code == 200
    assert explain_merge_res.json()["stated_why"] is None

    why_item = next(c for c in py_commits if c["subject"] == "feat: add app routing layer")
    explain_why_res = client.post(f"/api/repos/{py_id}/commits/{why_item['sha']}/explain")
    assert explain_why_res.status_code == 200
    assert explain_why_res.json()["stated_why"] == (
        "Separating routes from main prevents circular imports during CLI startup."
    )

    # Java dependencies & insights via API
    java_deps = client.get(f"/api/repos/{java_id}/dependencies?granularity=submodule").json()
    edge_pairs = {(d["source_module"], d["target_module"]) for d in java_deps["dependencies"]}
    assert edge_pairs == {("web", "service"), ("service", "model")}

    assert client.get(f"/api/repos/{java_id}/insights/health").status_code == 200
    assert (
        client.get(
            f"/api/repos/{java_id}/insights/learning-path?order=entrypoint_first"
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/repos/{py_id}/insights/branches/compare?base=main&target=feat/metrics"
        ).status_code
        == 200
    )

    # TS Q3 pickaxe + Q5 unanswerable refusal via /chat and /chat/stream
    q3_http = client.post(
        f"/api/repos/{ts_id}/chat",
        json={"question": "When was the retry feature added?", "scope": {"type": "repo"}, "history": []},
    )
    assert q3_http.status_code == 200
    assert q3_http.json()["mode"] == "llm"
    assert len(q3_http.json()["citations"]) >= 1

    q5_http = client.post(
        f"/api/repos/{ts_id}/chat",
        json={"question": "Why was maxConnections set to 42?", "scope": {"type": "repo"}, "history": []},
    )
    assert q5_http.status_code == 200
    assert q5_http.json()["answer"] == REFUSAL_MESSAGE
    assert q5_http.json()["citations"] == []

    stream_http = client.post(
        f"/api/repos/{ts_id}/chat/stream",
        json={"question": "When was the retry feature added?", "scope": {"type": "repo"}, "history": []},
    )
    assert stream_http.status_code == 200
    assert '"type": "done"' in stream_http.text
