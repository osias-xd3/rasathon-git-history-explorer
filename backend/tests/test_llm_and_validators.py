"""Tests for unified LLM client, token budgeting, disconnect cancellation, and citation/quote validators."""

import asyncio
import gc
import json
import math
from typing import Any

import httpx
import pytest

from app.ai.citation_validator import (
    parse_structured_explanation,
    validate_packet_citations,
    verify_range_why_quotes,
    verify_stated_why_quote,
)
from app.ai.llm_client import (
    LLMClient,
    LLMResponse,
    LLMUnavailableError,
    budget_prompt,
    estimate_tokens,
)
from app.config import ProviderProfile, Settings


def test_stated_why_and_broken_json_fallback():
    msg = "Fix timeout\n\nRetries were failing under 429 burst traffic."
    assert (
        verify_stated_why_quote("Retries were failing under   429 burst traffic.", msg)
        == "Retries were failing under 429 burst traffic."
    )
    assert verify_stated_why_quote("Improved performance for users", msg) is None

    parsed = parse_structured_explanation(
        "Not valid JSON: updated retry handler because traffic spiked", msg
    )
    assert "updated retry handler" in parsed["what_changed"]
    assert parsed["stated_why"] is None  # fallback never accepts unverified paraphrase


def test_verify_stated_why_quote_preserves_exact_original_slice_and_rejects_empty():
    msg = "Refactor auth\n\nBecause   tokens\nEXPIRED during clock skew."
    assert (
        verify_stated_why_quote("because tokens expired during clock skew.", msg)
        == "Because   tokens\nEXPIRED during clock skew."
    )
    assert verify_stated_why_quote(None, msg) is None
    assert verify_stated_why_quote("   \n\t ", msg) is None
    assert verify_stated_why_quote("tokens", "") is None


def test_parse_structured_explanation_fenced_json_and_truncated_json():
    msg = "Add backoff\n\nPrevent thundering herd on reconnect."
    fenced = (
        "Sure, here is the JSON:\n"
        "```json\n"
        '{"what_changed": "Added exponential backoff.", '
        '"stated_why_quote": "prevent thundering   herd on reconnect.", '
        '"cited_files": ["src/retry.py", " ", 42]}\n'
        "```\nDone!"
    )
    parsed = parse_structured_explanation(fenced, msg)
    assert parsed["what_changed"] == "Added exponential backoff."
    assert parsed["stated_why"] == "Prevent thundering herd on reconnect."
    assert parsed["cited_files"] == ["src/retry.py"]

    paraphrase_json = (
        '{"what_changed": "Added backoff.", '
        '"stated_why_quote": "To make the app faster", '
        '"cited_files": ["src/retry.py"]}'
    )
    parsed_para = parse_structured_explanation(paraphrase_json, msg)
    assert parsed_para["what_changed"] == "Added backoff."
    assert parsed_para["stated_why"] is None

    truncated = '{"what_changed": "Updated retry delay", "stated_why_quote": "Prevent'
    parsed_trunc = parse_structured_explanation(truncated, msg)
    assert "Updated retry delay" in parsed_trunc["what_changed"]
    assert parsed_trunc["stated_why"] is None
    assert parsed_trunc["cited_files"] == []


def test_verify_range_why_quotes_prefix_ambiguity_and_cross_commit_mismatch():
    sha_a = "abc1234111111111111111111111111111111111"
    sha_b = "abc1234999999999999999999999999999999999"
    sha_c = "def5678000000000000000000000000000000000"
    commits = {
        sha_a: "Fix race\n\nWorkers raced on lock init.",
        sha_b: "Tune pool\n\nPool exhausted under burst traffic.",
        sha_c: "Cleanup logs\n\nNoise obscured real errors.",
    }
    quotes = [
        {"sha": "abc12341", "quote": "workers raced on   lock init."},  # unambiguous 8-char
        {"sha": "abc1234", "quote": "Pool exhausted under burst traffic."},  # ambiguous 7-char!
        {"sha": sha_c, "quote": "Workers raced on lock init."},  # wrong commit!
        {"sha": "def567", "quote": "Noise obscured real errors."},  # <7 chars prefix rejected
        {"sha": sha_c, "quote": "noise obscured real errors."},  # exact full SHA valid
        {"sha": sha_c, "quote": "noise obscured real errors."},  # duplicate collapsed
    ]
    verified = verify_range_why_quotes(quotes, commits)
    assert verified == [
        {"sha": sha_a, "quote": "Workers raced on lock init."},
        {"sha": sha_c, "quote": "Noise obscured real errors."},
    ]


def test_packet_scoped_citation_validator_rejects_out_of_packet_real_refs():
    text = "Changed in [commit:aaa1111] and [commit:bbb2222] touching [file:src/ok.py] and [file:src/other.py]."
    cleaned, verified, stripped = validate_packet_citations(
        text, allowed_shas={"aaa1111"}, allowed_paths={"src/ok.py"}
    )
    assert "[commit:aaa1111]" in cleaned and "[file:src/ok.py]" in cleaned
    assert "bbb2222" not in cleaned and "src/other.py" not in cleaned
    assert set(stripped) == {"commit:bbb2222", "file:src/other.py"}
    assert len(verified) == 2


def test_packet_citation_validator_prefixes_ambiguity_unicode_and_bare_refs():
    full_a = "a1b2c3d400000000000000000000000000000001"
    full_b = "a1b2c3d900000000000000000000000000000002"
    fake_full = "deadbeef00000000000000000000000000000000"
    text = (
        "Fixed in [commit:a1b2c3d4] and ambiguous [commit:a1b2c3d] and [file:src/café file.py]. "
        f"Also bare commit:bad1234, bare {fake_full}, file:secret/leak.py, "
        "port 1234567, word decade1, and url file:///tmp/doc.txt."
    )
    cleaned, verified, stripped = validate_packet_citations(
        text,
        allowed_shas={full_a, full_b},
        allowed_paths={"src/café file.py"},
    )
    assert "[commit:a1b2c3d4]" in cleaned
    assert "[file:src/café file.py]" in cleaned
    assert "a1b2c3d]" not in cleaned
    assert "bad1234" not in cleaned
    assert fake_full not in cleaned
    assert "secret/leak.py" not in cleaned
    # Normal prose numbers/words/file:// URLs must stay intact
    assert "1234567" in cleaned
    assert "decade1" in cleaned
    assert "file:///tmp/doc.txt" in cleaned

    assert verified == [
        {"type": "commit", "ref": full_a, "label": "a1b2c3d"},
        {"type": "file", "ref": "src/café file.py", "label": "src/café file.py"},
    ]
    assert "commit:a1b2c3d" in stripped
    assert "commit:bad1234" in stripped
    assert f"commit:{fake_full}" in stripped
    assert "file:secret/leak.py" in stripped


def test_estimate_tokens_and_budget_prompt_preserves_system_and_trailing_rule():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == math.ceil(4 / 3.5)
    assert estimate_tokens("x" * 35) == 10

    system_prompt = "SYSTEM: Use only provided evidence."
    trailing_rule = "RULE: Cite [commit:sha] and refuse if missing."
    user_prompt = "HEAD_START " + ("middle_line\n" * 400) + "TAIL_END"

    sys_out, usr_out, rule_out = budget_prompt(
        system_prompt,
        user_prompt,
        trailing_rule,
        max_ctx_tokens=200,
        reserve_tokens=80,
    )
    assert sys_out == system_prompt
    assert rule_out == trailing_rule
    assert usr_out.startswith("HEAD_START")
    assert "TAIL_END" not in usr_out
    total_tokens = estimate_tokens(sys_out) + estimate_tokens(usr_out) + estimate_tokens(rule_out)
    assert total_tokens <= 200 - 80


async def _slow_chunks():
    for piece in ["chunk-1 ", "chunk-2 ", "chunk-3 ", "chunk-4 "]:
        await asyncio.sleep(0.01)
        yield piece


async def _fast_chunks():
    yield "ok"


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
    chunks = [
        c
        async for c in client.generate_stream(
            "sys", "usr", "rule", is_disconnected=check_disconnect
        )
    ]
    assert len(chunks) <= 2
    assert client._semaphore._value == 1  # never deadlocks subsequent calls

    monkeypatch.setattr(client, "_stream_ollama_raw", lambda *a, **kw: _fast_chunks())
    next_chunks = await asyncio.wait_for(
        _collect_stream(client.generate_stream("sys", "usr", "rule")),
        timeout=1.0,
    )
    assert next_chunks == ["ok"]
    assert client._semaphore._value == 1


async def _collect_stream(aiter):
    return [c async for c in aiter]


@pytest.mark.asyncio
async def test_ollama_streaming_payload_telemetry_and_health():
    captured_requests: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5-coder:3b"}, {"name": "llama3.2:3b"}]},
            )
        if request.url.path == "/api/chat":
            body = json.loads(request.content.decode("utf-8"))
            captured_requests.append((str(request.url), body))
            lines = [
                json.dumps({"message": {"content": '{"what_changed": '}, "done": False}),
                json.dumps({"message": {"content": '"ok"}'}, "done": False}),
                json.dumps(
                    {
                        "message": {"content": ""},
                        "done": True,
                        "prompt_eval_count": 123,
                        "eval_count": 45,
                    }
                ),
            ]
            return httpx.Response(200, content="\n".join(lines).encode("utf-8"))
        return httpx.Response(404)

    settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://ollama.local:11434",
        llm_model="qwen2.5-coder:3b",
    )
    client = LLMClient(settings, transport=httpx.MockTransport(handler))

    health = await client.check_health()
    assert health == {
        "available": True,
        "provider": "ollama",
        "models": ["qwen2.5-coder:3b", "llama3.2:3b"],
    }

    resp = await client.generate_complete("SYS", "USR", "TRAILING_RULE", json_mode=True)
    assert isinstance(resp, LLMResponse)
    assert resp.text == '{"what_changed": "ok"}'
    assert resp.prompt_eval_count == 123
    assert resp.eval_count == 45
    assert resp.cancelled is False
    assert client._semaphore._value == 1

    url, payload = captured_requests[0]
    assert url == "http://ollama.local:11434/api/chat"
    assert payload["model"] == "qwen2.5-coder:3b"
    assert payload["stream"] is True
    assert payload["format"] == "json"
    assert payload["options"] == {"num_ctx": 4096, "temperature": 0.1}
    assert payload["messages"][0] == {"role": "system", "content": "SYS"}
    assert payload["messages"][1]["role"] == "user"
    assert payload["messages"][1]["content"].endswith("TRAILING_RULE")


@pytest.mark.asyncio
async def test_openai_compatible_streaming_auth_header_and_no_auth_when_empty():
    captured_headers: list[dict[str, str]] = []
    captured_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})
        if request.url.path == "/v1/chat/completions":
            captured_headers.append({k.lower(): v for k, v in request.headers.items()})
            captured_bodies.append(json.loads(request.content.decode("utf-8")))
            sse = (
                'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"world"}}],"usage":{"prompt_tokens":22,"completion_tokens":8}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse.encode("utf-8"))
        return httpx.Response(404)

    settings_with_key = Settings(
        llm_provider="openai_compatible",
        llm_base_url="http://proxy.local:8080",
        llm_model="gpt-4o-mini",
        llm_api_key="sk-secret-test",
    )
    client_auth = LLMClient(settings_with_key, transport=httpx.MockTransport(handler))
    health = await client_auth.check_health()
    assert health == {
        "available": True,
        "provider": "openai_compatible",
        "models": ["gpt-4o-mini"],
    }
    resp = await client_auth.generate_complete("SYS", "USR", "RULE", json_mode=True)
    assert resp.text == "Hello world"
    assert resp.prompt_eval_count == 22
    assert resp.eval_count == 8
    assert captured_headers[0].get("authorization") == "Bearer sk-secret-test"
    assert captured_bodies[0]["stream"] is True
    assert captured_bodies[0]["temperature"] == 0.1
    assert captured_bodies[0]["response_format"] == {"type": "json_object"}

    settings_no_key = Settings(
        llm_provider="openai_compatible",
        llm_base_url="http://proxy.local:8080",
        llm_model="local-vllm",
        llm_api_key=None,
    )
    client_no_auth = LLMClient(settings_no_key, transport=httpx.MockTransport(handler))
    resp2 = await client_no_auth.generate_complete("SYS", "USR", "RULE", json_mode=False)
    assert resp2.text == "Hello world"
    assert "authorization" not in captured_headers[1]
    assert "response_format" not in captured_bodies[1]


@pytest.mark.asyncio
async def test_errors_raise_llm_unavailable_and_release_semaphore():
    def failing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(503, text="service unavailable", request=request)

    settings = Settings(llm_provider="ollama")
    client = LLMClient(settings, transport=httpx.MockTransport(failing_handler))

    health = await client.check_health()
    assert health == {"available": False, "provider": "ollama", "models": []}

    with pytest.raises(LLMUnavailableError):
        await client.generate_complete("sys", "usr", "rule")
    assert client._semaphore._value == 1

    missing_url_settings = Settings(llm_provider="openai_compatible", llm_base_url=None)
    client_missing = LLMClient(missing_url_settings)
    assert (await client_missing.check_health())["available"] is False
    with pytest.raises(LLMUnavailableError):
        await client_missing.generate_complete("sys", "usr", "rule")
    assert client_missing._semaphore._value == client_missing.profile.max_concurrent == 3


@pytest.mark.asyncio
async def test_stalled_httpx_stream_closes_upstream_on_disconnect():
    stream_closed = asyncio.Event()
    first_chunk_sent = asyncio.Event()

    class StalledStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield (json.dumps({"message": {"content": "first "}, "done": False}) + "\n").encode(
                "utf-8"
            )
            first_chunk_sent.set()
            await asyncio.sleep(10.0)
            yield (json.dumps({"message": {"content": "never"}, "done": True}) + "\n").encode(
                "utf-8"
            )

        async def aclose(self) -> None:
            stream_closed.set()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=StalledStream())

    settings = Settings(llm_provider="ollama")
    profile = ProviderProfile(
        name="small", max_diff_chars=6000, num_ctx=4096, max_evidence=6, max_concurrent=1
    )
    client = LLMClient(
        settings,
        profile=profile,
        transport=httpx.MockTransport(handler),
        disconnect_poll_interval_s=0.05,
    )

    disconnected = False

    async def is_disconnected() -> bool:
        return disconnected

    async def trigger_disconnect():
        nonlocal disconnected
        await first_chunk_sent.wait()
        await asyncio.sleep(0.03)
        disconnected = True

    trigger_task = asyncio.create_task(trigger_disconnect())
    resp = await asyncio.wait_for(
        client.generate_complete("sys", "usr", "rule", is_disconnected=is_disconnected),
        timeout=1.5,
    )
    await trigger_task

    assert resp.cancelled is True
    assert resp.text == "first "
    assert stream_closed.is_set()
    assert client._semaphore._value == 1


@pytest.mark.asyncio
async def test_task_cancellation_closes_stream_and_semaphore_serializes_ollama():
    stream_closed = asyncio.Event()
    in_flight = 0
    max_in_flight = 0

    class SlowSingleStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self._closed = False
            self._gen = self._iterate()

        async def _iterate(self):
            yield (json.dumps({"message": {"content": "part"}, "done": False}) + "\n").encode(
                "utf-8"
            )
            await asyncio.sleep(0.05)
            yield (json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode(
                "utf-8"
            )

        async def __aiter__(self):
            async for chunk in self._gen:
                yield chunk

        async def aclose(self) -> None:
            nonlocal in_flight
            if not self._closed:
                self._closed = True
                in_flight -= 1
                stream_closed.set()
                await self._gen.aclose()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        return httpx.Response(200, stream=SlowSingleStream())

    client = LLMClient(Settings(llm_provider="ollama"), transport=httpx.MockTransport(handler))
    r1, r2 = await asyncio.gather(
        client.generate_complete("sys", "u1", "rule"),
        client.generate_complete("sys", "u2", "rule"),
    )
    assert r1.text == "part" and r2.text == "part"
    assert max_in_flight == 1  # Semaphore(1) prevents overlapping Ollama runs
    assert client._semaphore._value == 1

    # Verify external asyncio Task cancellation also closes stream and releases semaphore
    stream_closed.clear()

    class HangingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(10.0)
            yield b""

        async def aclose(self) -> None:
            stream_closed.set()

    cancel_client = LLMClient(
        Settings(llm_provider="ollama"),
        transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=HangingStream())),
    )
    task = asyncio.create_task(cancel_client.generate_complete("sys", "u", "rule"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream_closed.is_set()
    assert cancel_client._semaphore._value == 1


def test_unbracketed_file_trailing_period_preserves_prose():
    cleaned, verified, stripped = validate_packet_citations(
        "See file:secret/README. Note: file: ok here.",
        allowed_shas=set(),
        allowed_paths=set(),
    )
    assert cleaned == "See. Note: file: ok here."
    assert stripped == ["file:secret/README"]
    assert verified == []


@pytest.mark.asyncio
async def test_openai_v1_base_url_does_not_duplicate_v1_segment():
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            200,
            content=b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
        )

    client = LLMClient(
        Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://api.example.com/v1/",
            llm_model="gpt-4o-mini",
        ),
        transport=httpx.MockTransport(handler),
    )
    resp = await client.generate_complete("sys", "usr", "rule")
    assert resp.text == "ok"
    assert seen_urls == ["https://api.example.com/v1/chat/completions"]


@pytest.mark.asyncio
async def test_llm_client_budgets_oversized_user_prompt_preserving_trailing_rule():
    captured_payload: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payload.update(json.loads(request.content.decode("utf-8")))
        line = json.dumps({"message": {"content": "done"}, "done": True})
        return httpx.Response(200, content=(line + "\n").encode("utf-8"))

    small_profile = ProviderProfile(
        name="tiny", max_diff_chars=500, num_ctx=900, max_evidence=2, max_concurrent=1
    )
    client = LLMClient(
        Settings(llm_provider="ollama"),
        profile=small_profile,
        transport=httpx.MockTransport(handler),
    )
    huge_user = "IMPORTANT_HEAD " + ("diff_line\n" * 500) + "DROPPED_TAIL"
    resp = await client.generate_complete("SYS_KEEP", huge_user, "MUST_KEEP_TRAILING_RULE")
    assert resp.text == "done"
    assert captured_payload["messages"][0] == {"role": "system", "content": "SYS_KEEP"}
    sent_user = captured_payload["messages"][1]["content"]
    assert "IMPORTANT_HEAD" in sent_user
    assert "DROPPED_TAIL" not in sent_user
    assert sent_user.endswith("MUST_KEEP_TRAILING_RULE")
    assert (
        estimate_tokens("SYS_KEEP") + estimate_tokens(sent_user)
        <= small_profile.num_ctx - 768
    )


def test_validate_packet_citations_preserves_function_calls_and_strips_empty_citation_parens():
    text = (
        "Called withRetry(), main(), and listUsers() ( [commit:fake1234] ) "
        "while keeping [commit:abc1234] ([commit:abc1234], [file:missing.py]) and foo()."
    )
    cleaned, verified, stripped = validate_packet_citations(
        text,
        allowed_shas={"abc1234"},
        allowed_paths=set(),
    )
    assert "withRetry()" in cleaned
    assert "main()" in cleaned
    assert "listUsers()" in cleaned
    assert "foo()" in cleaned
    assert (
        cleaned
        == "Called withRetry(), main(), and listUsers() while keeping [commit:abc1234] ([commit:abc1234]) and foo()."
    )
    assert set(stripped) == {"commit:fake1234", "file:missing.py"}
    assert verified == [{"type": "commit", "ref": "abc1234", "label": "abc1234"}]


@pytest.mark.asyncio
async def test_disconnect_race_with_failing_task_never_leaks_unretrieved_exception(monkeypatch):
    loop = asyncio.get_running_loop()
    unretrieved: list[dict[str, Any]] = []
    prev_handler = loop.get_exception_handler()

    def capture_handler(current_loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        unretrieved.append(context)
        if prev_handler is not None:
            prev_handler(current_loop, context)

    loop.set_exception_handler(capture_handler)
    try:
        async def failing_stream(*_args: Any, **_kwargs: Any):
            await asyncio.sleep(0.015)
            raise RuntimeError("upstream stream failure")
            yield ""  # pragma: no cover

        async def slow_disconnect() -> bool:
            await asyncio.sleep(0.04)
            return True

        client = LLMClient(Settings(), disconnect_poll_interval_s=0.01)
        monkeypatch.setattr(client, "_stream_ollama_raw", failing_stream)

        resp = await client.generate_complete(
            "sys", "usr", "rule", is_disconnected=slow_disconnect
        )
        gc.collect()
        await asyncio.sleep(0)

        assert resp.cancelled is True
        assert client._semaphore._value == 1
        assert unretrieved == []
    finally:
        loop.set_exception_handler(prev_handler)
